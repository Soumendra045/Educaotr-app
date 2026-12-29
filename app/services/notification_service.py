import logging

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.utils.helpers import normalize_phone_number

logger = logging.getLogger(__name__)


def _format_whatsapp_recipient(phone_number: str) -> str:
    """Return the normalized 10-digit Indian mobile number expected by MENTOR_OTP_API_URL."""
    return normalize_phone_number(phone_number)


async def send_whatsapp_otp(phone_number: str, otp: str) -> bool:
    """Send an OTP via EduSkills Foundation's OTP gateway API."""
    if not settings.MENTOR_OTP_API_URL or not settings.MENTOR_OTP_API_KEY:
        logger.warning("[WhatsApp OTP] Gateway credentials not configured; skipping send.")
        return False

    recipient = _format_whatsapp_recipient(phone_number)
    headers = {
        "x-api-key": settings.MENTOR_OTP_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "phone_number": recipient,
        "otp": otp,
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            res = await client.post(settings.MENTOR_OTP_API_URL, headers=headers, json=payload)
    except httpx.RequestError as exc:
        logger.error("[WhatsApp OTP] Network error sending OTP to %s: %s", recipient, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to reach WhatsApp OTP service. Please try again.",
        )

    if res.status_code not in (200, 201, 202):
        logger.error(
            "[WhatsApp OTP] Failed status=%s recipient=%s body=%s",
            res.status_code,
            recipient,
            res.text[:500],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send OTP via WhatsApp. Please try again.",
        )

    return True


async def send_email_otp(
    email: str,
    otp: str,
    name: str | None = None,
    purpose: str = "verification",
) -> bool:
    """Send an OTP email via `BACKUP_EMAIL_URL` using the exact form + hash format."""
    import hashlib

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

    clean_subject = subject.replace("–", "-").replace("—", "-")
    html_body = (
        f"<p>Hello {display_name},</p>"
        f"<p>Your OTP {action_text} is:</p>"
        f"<h2 style='letter-spacing:4px;'>{otp}</h2>"
        f"<p>This OTP is valid for 5 minutes. Do not share it with anyone.</p>"
    )
    email_hash = hashlib.sha256(
        f"{clean_subject}||{email}||{display_name}||{html_body}".encode("utf-8")
    ).hexdigest()

    data = {
        "recipient": email,
        "recipient_name": display_name,
        "subject": clean_subject,
        "htmlbody": html_body,
        "email_hash": email_hash,
        "company_name": "N/A",
    }

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.post(settings.BACKUP_EMAIL_URL, data=data)
    except httpx.RequestError as exc:
        logger.error("[Email OTP] Network error sending OTP to %s: %s", email, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to reach email service. Please try again.",
        )

    ok = False
    try:
        res_json = res.json()
        ok = (
            res_json.get("status") in ("1", 1, True, "true", "success")
            or res_json.get("success") is True
        )
    except Exception:
        ok = res.status_code == 200

    if not ok:
        logger.error(
            "[Email OTP] Failed status=%s email=%s body=%s",
            res.status_code,
            email,
            res.text[:500],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send OTP email. Please try again.",
        )

    return True
