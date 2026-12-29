import hashlib
import logging

import httpx

from app.celery_app import celery_app
from app.core.config import settings

logger = logging.getLogger(__name__)


def _build_backup_email_payload(
    recipient: str,
    recipient_name: str,
    subject: str,
    htmlbody: str,
    company_name: str = "N/A",
) -> dict[str, str]:
    """Build the form payload + SHA-256 integrity hash expected by BACKUP_EMAIL_URL."""
    clean_subject = (subject or "").replace("–", "-").replace("—", "-")
    email_hash = hashlib.sha256(
        f"{clean_subject}||{recipient}||{recipient_name}||{htmlbody}".encode("utf-8")
    ).hexdigest()
    return {
        "recipient": recipient,
        "recipient_name": recipient_name,
        "subject": clean_subject,
        "htmlbody": htmlbody,
        "email_hash": email_hash,
        "company_name": company_name or "N/A",
    }


def _parse_backup_email_response(res: httpx.Response) -> bool:
    try:
        res_json = res.json()
        return (
            res_json.get("status") in ("1", 1, True, "true", "success")
            or res_json.get("success") is True
        )
    except Exception:
        return res.status_code == 200


@celery_app.task(
    bind=True,
    name="app.tasks.email_tasks.send_email_otp_task",
    max_retries=3,
    default_retry_delay=5,
)
def send_email_otp_task(
    self,
    email: str,
    otp: str,
    name: str | None = None,
    purpose: str = "verification",
) -> bool:
    """Send an OTP email via `BACKUP_EMAIL_URL` in a Celery background worker."""
    if not settings.BACKUP_EMAIL_URL:
        logger.warning("[Email OTP] BACKUP_EMAIL_URL not configured; skipping send.")
        return False

    display_name = name.strip() if name and name.strip() else "Educator"
    if purpose == "login":
        subject = "Your Educator Community Login OTP"
        action_text = "to log in to your Educator Community account"
    else:
        subject = "Verify Your Email - Educator Community"
        action_text = "to verify your email address for Educator Community registration"

    html_body = (
        f"<p>Hello {display_name},</p>"
        f"<p>Your OTP {action_text} is:</p>"
        f"<h2 style='letter-spacing:4px;'>{otp}</h2>"
        f"<p>This OTP is valid for 5 minutes. Do not share it with anyone.</p>"
    )

    data = _build_backup_email_payload(
        recipient=email,
        recipient_name=display_name,
        subject=subject,
        htmlbody=html_body,
    )

    try:
        res = httpx.post(
            settings.BACKUP_EMAIL_URL,
            data=data,
            timeout=30,
        )
    except httpx.RequestError as exc:
        logger.error("[Email OTP] Network error sending OTP to %s: %s", email, exc)
        raise self.retry(exc=exc)

    if not _parse_backup_email_response(res):
        logger.error(
            "[Email OTP] Failed status=%s email=%s body=%s",
            res.status_code,
            email,
            res.text[:500],
        )
        raise self.retry(exc=RuntimeError(f"Email API rejected request: {res.status_code}"))

    return True


@celery_app.task(
    bind=True,
    name="app.tasks.email_tasks.send_email_task",
    max_retries=3,
    default_retry_delay=5,
)
def send_email_task(
    self,
    email: str,
    name: str,
    subject: str,
    html_body: str,
    company_name: str = "N/A",
) -> bool:
    """Send a general notification email via `BACKUP_EMAIL_URL` in Celery."""
    if not settings.BACKUP_EMAIL_URL:
        logger.warning(
            "[Email] BACKUP_EMAIL_URL not configured; skipping '%s' to %s",
            subject,
            email,
        )
        return False

    display_name = name.strip() if name and name.strip() else "Educator"
    data = _build_backup_email_payload(
        recipient=email,
        recipient_name=display_name,
        subject=subject,
        htmlbody=html_body,
        company_name=company_name,
    )

    try:
        res = httpx.post(settings.BACKUP_EMAIL_URL, data=data, timeout=30)
    except httpx.RequestError as exc:
        logger.error("[Email] Network error sending '%s' to %s: %s", subject, email, exc)
        raise self.retry(exc=exc)

    if not _parse_backup_email_response(res):
        logger.error(
            "[Email] Failed status=%s email=%s subject='%s' body=%s",
            res.status_code,
            email,
            subject,
            res.text[:500],
        )
        raise self.retry(exc=RuntimeError(f"Email API rejected request: {res.status_code}"))

    return True


def build_approval_email_html(
    name: str,
    membership_id: str,
    institution_name: str | None = None,
) -> str:
    display_name = name.strip() if name and name.strip() else "Educator"
    inst_line = f"<p><strong>Institution:</strong> {institution_name}</p>" if institution_name else ""
    return (
        f"<p>Hello {display_name},</p>"
        f"<p>Congratulations! Your application to join the <strong>EduSkills Educator Community</strong> has been <strong>approved</strong>.</p>"
        f"<p><strong>Membership ID:</strong> {membership_id}</p>"
        f"{inst_line}"
        f"<p>You can now log in to the Educator Community portal using your registered email or WhatsApp number.</p>"
        f"<p>Warm regards,<br/>EduSkills Educator Community Team</p>"
    )


def build_rejection_email_html(
    name: str,
    reason: str | None = None,
) -> str:
    display_name = name.strip() if name and name.strip() else "Educator"
    reason_block = (
        f"<p><strong>Reason:</strong> {reason}</p>"
        if reason and reason.strip()
        else ""
    )
    return (
        f"<p>Hello {display_name},</p>"
        f"<p>Thank you for your interest in joining the <strong>EduSkills Educator Community</strong>.</p>"
        f"<p>After reviewing your application, we are unable to approve your request at this time.</p>"
        f"{reason_block}"
        f"<p>You are welcome to update your details and re-apply.</p>"
        f"<p>Warm regards,<br/>EduSkills Educator Community Team</p>"
    )


def build_fdp_enrollment_email_html(
    name: str,
    course_name: str,
    is_re_enroll: bool = False,
) -> str:
    import html

    safe_name = html.escape(name.strip() if name and name.strip() else "Faculty Member")
    safe_course = html.escape(course_name.strip() if course_name else "FDP Course")
    action_text = "re-enrolled" if is_re_enroll else "enrolled"
    return f"""
    <div style="font-family: Arial, Helvetica, sans-serif; color: #222; line-height: 1.6; max-width: 600px; margin: 0 auto;">
        <p>Dear {safe_name},</p>
        <p>
            Congratulations! We are pleased to confirm that you have successfully
            {action_text} in the course <strong>{safe_course}</strong>.
        </p>
        <p style="background-color: #f8f9fa; border-left: 4px solid #0b5ed7; padding: 12px 16px;">
            <strong>Important Notice:</strong> This course is available for
            <strong>1 month only</strong> from the date of enrollment. Please ensure
            that you complete all learning modules, certificate verification, and the
            final assessment within this one-month period.
        </p>
        <p>We wish you a productive and enriching learning experience.</p>
        <p>
            Warm regards,<br/>
            <strong>EduSkills Foundation</strong>
        </p>
    </div>
    """
