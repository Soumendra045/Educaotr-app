from datetime import datetime, timedelta

from fastapi import HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import create_access_token, create_verification_token
from app.models.blacklist import BlacklistedUser
from app.models.enums import RequestStatus
from app.models.system import UserRole
from app.models.users import (
    OTPVerification,
    RegistrationRequest,
    User,
    UserInstitution,
    UserProfile,
)
from app.schemas.auth import LoginResponse
from app.utils.helpers import is_valid_phone_number, normalize_email, normalize_phone_number


def phone_variants(norm_phone: str) -> list[str]:
    return [norm_phone, f"+91{norm_phone}", f"91{norm_phone}"]


async def ensure_not_blacklisted(
    db: AsyncSession,
    email: str | None = None,
    phone_number: str | None = None,
) -> None:
    """Raise 403 if the email or normalized phone number is in `blacklisted_users`."""
    conditions = []
    if email:
        conditions.append(func.lower(BlacklistedUser.email) == normalize_email(email))
    if phone_number:
        norm = normalize_phone_number(phone_number)
        if norm:
            conditions.append(BlacklistedUser.phone_number.in_(phone_variants(norm)))
    if not conditions:
        return

    stmt = select(BlacklistedUser).where(or_(*conditions)).limit(1)
    result = await db.execute(stmt)
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are blacklisted and cannot apply to the Educator Community.",
        )


def verify_google_id_token(token_str: str, client_id: str | None) -> dict:
    """Verify a Google OAuth ID token and ensure the email is verified."""
    if not client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth client ID is not configured.",
        )
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token

        id_info = google_id_token.verify_oauth2_token(
            token_str,
            google_requests.Request(),
            client_id,
            clock_skew_in_seconds=60,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google token verification failed: {exc}",
        )

    if not id_info or not id_info.get("email"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google token does not contain a valid email.",
        )
    if not id_info.get("email_verified"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google email is not verified. Please verify your Google account email first.",
        )
    return id_info


def extract_login_identifier(
    identifier: str | None,
    email: str | None,
    phone: str | None,
) -> tuple[str, bool]:
    """Return (raw_identifier, is_email) or raise 400 if missing/invalid."""
    raw = (identifier or email or phone or "").strip()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide an email or mobile number.",
        )
    is_email = "@" in raw
    if not is_email:
        norm_phone = normalize_phone_number(raw)
        if not is_valid_phone_number(norm_phone):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter a valid email or 10-digit mobile number.",
            )
        return norm_phone, False
    return normalize_email(raw), True


def _user_eager_options():
    return (
        selectinload(User.profile),
        selectinload(User.institutions).joinedload(UserInstitution.institution),
        selectinload(User.user_roles).joinedload(UserRole.role),
        selectinload(User.state),
    )


async def find_user_by_identifier(
    db: AsyncSession,
    identifier: str,
    is_email: bool,
) -> User | None:
    """Look up an approved educator in `users` by normalized email or phone."""
    if is_email:
        stmt = (
            select(User)
            .options(*_user_eager_options())
            .where(func.lower(User.email) == identifier)
            .limit(1)
        )
    else:
        variants = phone_variants(identifier)
        stmt = (
            select(User)
            .join(UserProfile, UserProfile.user_id == User.user_id)
            .options(*_user_eager_options())
            .where(UserProfile.phone_number.in_(variants))
            .limit(1)
        )
    return (await db.execute(stmt)).scalar_one_or_none()


def build_login_response(
    request: Request,
    response: Response,
    user: User,
    message: str = "Login successful",
) -> LoginResponse:
    """Issue JWT, set HttpOnly cookie for web clients, and build the LoginResponse."""
    is_mobile = request.headers.get("X-Client-Type", "").strip().lower() == "mobile"
    access_token = create_access_token(user_id=user.user_id, email=user.email)

    if not is_mobile:
        response.set_cookie(
            key=settings.ACCESS_TOKEN_COOKIE_NAME,
            value=access_token,
            httponly=settings.COOKIE_HTTPONLY,
            secure=settings.COOKIE_SECURE,
            samesite=settings.COOKIE_SAMESITE,
            domain=settings.COOKIE_DOMAIN,
            max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    current_inst = next(
        (ui for ui in user.institutions if ui.is_current_institution),
        None,
    )
    institution_name = (
        current_inst.institution.institution_name
        if current_inst and current_inst.institution
        else None
    )

    return LoginResponse(
        success=True,
        message=message,
        is_new_user=False,
        access_token=access_token if is_mobile else None,
        user={
            "user_id": user.user_id,
            "name": user.name,
            "email": user.email,
            "roles": user.roles or ["member"],
            "institution_name": institution_name,
            "phone_number": user.profile.phone_number if user.profile else None,
            "state_id": user.state_id,
            "state_name": user.state.state_name if user.state else None,
        },
    )


async def handle_google_identity(
    request: Request,
    response: Response,
    db: AsyncSession,
    email: str,
    name: str,
):
    """Handle a verified Google identity: log in existing approved users or issue signup token."""
    norm_email = normalize_email(email)

    # 1. Block blacklisted applicants/users
    await ensure_not_blacklisted(db, email=norm_email)

    # 2. Check if already an approved educator in `users`
    user = await find_user_by_identifier(db, norm_email, is_email=True)
    if user:
        if user.is_deleted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been deactivated.",
            )
        return build_login_response(
            request,
            response,
            user,
            message="Google authentication successful",
        )

    # 3. Check if a registration request is already pending review
    pending_req = (
        await db.execute(
            select(RegistrationRequest.request_id)
            .where(
                func.lower(RegistrationRequest.email) == norm_email,
                RegistrationRequest.status == RequestStatus.pending,
                RegistrationRequest.is_deleted.is_(False),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if pending_req:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your registration request is pending admin approval.",
        )

    # 4. New educator (or previously rejected & not blacklisted):
    #    record pre-verified email row so `/register` accepts the token seamlessly.
    now = datetime.utcnow()
    otp_record = OTPVerification(
        user_id=None,
        identifier=norm_email,
        otp="GOOGLE",
        otp_type="email_verification",
        expires_at=now + timedelta(minutes=30),
        is_used=True,
    )
    db.add(otp_record)
    await db.commit()
    await db.refresh(otp_record)

    signup_verification_token = create_verification_token(
        {"scope": "email_verification", "email": norm_email, "otp_id": otp_record.id},
        expires_minutes=30,
    )

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "success": True,
            "is_new_user": True,
            "signup_verification_token": signup_verification_token,
            "message": "Email verified via Google. Please verify your phone number and complete registration.",
            "user": {
                "email": norm_email,
                "name": name,
            },
        },
    )
