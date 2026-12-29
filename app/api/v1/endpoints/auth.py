import logging
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import (
    JWTError,
    create_verification_token,
    decode_verification_token,
    hash_otp,
)
from app.db.session import get_async_db
from app.models.common import States
from app.models.enums import RequestStatus
from app.models.users import OTPVerification, RegistrationRequest, User, UserProfile
from app.schemas.auth import (
    EmailOnlyRequest,
    GoogleAuthCodeRequest,
    GoogleOAuthVerifyRequest,
    LoginOTPVerify,
    LoginRequest,
    LoginResponse,
    OTPVerifyRequest,
    PhoneOnlyRequest,
    PhoneOTPVerifyRequest,
    RegisterRequest,
    RegisterResponse,
)
from app.services.auth_service import (
    build_login_response,
    ensure_not_blacklisted,
    extract_login_identifier,
    find_user_by_identifier,
    handle_google_identity,
    phone_variants,
    verify_google_id_token,
)
from app.services.notification_service import send_whatsapp_otp
from app.tasks.email_tasks import send_email_otp_task
from app.utils.helpers import (
    extract_domain_from_email,
    generate_otp,
    is_valid_phone_number,
    normalize_email,
    normalize_linkedin_url,
    normalize_phone_number,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# =====================================================
# 1. EMAIL VERIFICATION (INITIATE & VERIFY)
# =====================================================

@router.post("/verify-email/initiate", response_model=dict)
async def initiate_email_verification(
    payload: EmailOnlyRequest,
    db: AsyncSession = Depends(get_async_db),
):
    if not payload.email_verification_consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification processing consent is required before requesting an OTP.",
        )

    email = normalize_email(payload.email)

    # 1. Block blacklisted applicants
    await ensure_not_blacklisted(db, email=email)

    # 2. Block already-approved educators in `users`
    existing_user = await db.execute(
        select(User.user_id)
        .where(func.lower(User.email) == email, User.is_deleted.is_(False))
        .limit(1)
    )
    if existing_user.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already registered. Please log in.",
        )

    # 3. Block applicants with an active pending request
    pending_req = await db.execute(
        select(RegistrationRequest.request_id)
        .where(
            func.lower(RegistrationRequest.email) == email,
            RegistrationRequest.status == RequestStatus.pending,
            RegistrationRequest.is_deleted.is_(False),
        )
        .limit(1)
    )
    if pending_req.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A registration request with this email is already pending approval.",
        )

    # 4. Generate and store OTP (no User row created)
    otp = generate_otp()
    otp_record = OTPVerification(
        user_id=None,
        identifier=email,
        otp=hash_otp(otp),
        otp_type="email_verification",
        expires_at=datetime.utcnow() + timedelta(minutes=5),
        is_used=False,
    )
    db.add(otp_record)
    await db.commit()

    send_email_otp_task.delay(email=email, otp=otp, name=payload.name, purpose="verification")

    return {"success": True, "message": "OTP sent"}


@router.post("/verify-email/verify", response_model=dict)
async def verify_email_otp(
    payload: OTPVerifyRequest,
    db: AsyncSession = Depends(get_async_db),
):
    email = normalize_email(payload.email)

    stmt = (
        select(OTPVerification)
        .where(
            OTPVerification.identifier == email,
            OTPVerification.otp == hash_otp(payload.otp),
            OTPVerification.otp_type == "email_verification",
            OTPVerification.is_used.is_(False),
        )
        .order_by(OTPVerification.id.desc())
        .with_for_update()
        .limit(1)
    )
    result = await db.execute(stmt)
    otp_record = result.scalar_one_or_none()

    if not otp_record:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP")

    if otp_record.expires_at < datetime.utcnow():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OTP expired")

    otp_record.is_used = True
    otp_record.expires_at = datetime.utcnow() + timedelta(minutes=30)
    await db.commit()

    signup_verification_token = create_verification_token(
        {"scope": "email_verification", "email": email, "otp_id": otp_record.id},
        expires_minutes=30,
    )
    return {
        "success": True,
        "message": "OTP verified",
        "signup_verification_token": signup_verification_token,
    }


# =====================================================
# 2. PHONE VERIFICATION (INITIATE & VERIFY)
# =====================================================

@router.post("/verify-phone/initiate", response_model=dict)
async def initiate_phone_verification(
    payload: PhoneOnlyRequest,
    db: AsyncSession = Depends(get_async_db),
):
    norm_phone = normalize_phone_number(payload.phone_number)
    if not is_valid_phone_number(norm_phone):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid 10-digit mobile number.",
        )

    # 1. Block blacklisted phone numbers
    await ensure_not_blacklisted(db, phone_number=norm_phone)

    variants = phone_variants(norm_phone)

    # 2. Block already-approved educators using this phone
    existing_phone = await db.execute(
        select(UserProfile.profile_id)
        .join(User, User.user_id == UserProfile.user_id)
        .where(UserProfile.phone_number.in_(variants), User.is_deleted.is_(False))
        .limit(1)
    )
    if existing_phone.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This mobile number is already registered with another account.",
        )

    # 3. Block pending requests using this phone
    pending_phone = await db.execute(
        select(RegistrationRequest.request_id)
        .where(
            RegistrationRequest.phone_number.in_(variants),
            RegistrationRequest.status == RequestStatus.pending,
            RegistrationRequest.is_deleted.is_(False),
        )
        .limit(1)
    )
    if pending_phone.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A registration request with this mobile number is already pending approval.",
        )

    otp = generate_otp()
    otp_record = OTPVerification(
        user_id=None,
        identifier=norm_phone,
        otp=hash_otp(otp),
        otp_type="phone_verification",
        expires_at=datetime.utcnow() + timedelta(minutes=5),
        is_used=False,
    )
    db.add(otp_record)
    await db.commit()

    await send_whatsapp_otp(norm_phone, otp)

    return {"success": True, "message": "OTP sent via WhatsApp", "channel": "whatsapp"}


@router.post("/verify-phone/verify", response_model=dict)
async def verify_phone_otp(
    payload: PhoneOTPVerifyRequest,
    db: AsyncSession = Depends(get_async_db),
):
    norm_phone = normalize_phone_number(payload.phone_number)
    if not is_valid_phone_number(norm_phone):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid 10-digit mobile number.",
        )

    stmt = (
        select(OTPVerification)
        .where(
            OTPVerification.identifier == norm_phone,
            OTPVerification.otp == hash_otp(payload.otp),
            OTPVerification.otp_type == "phone_verification",
            OTPVerification.is_used.is_(False),
        )
        .order_by(OTPVerification.id.desc())
        .with_for_update()
        .limit(1)
    )
    result = await db.execute(stmt)
    otp_record = result.scalar_one_or_none()

    if not otp_record:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP")

    if otp_record.expires_at < datetime.utcnow():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OTP expired")

    otp_record.is_used = True
    otp_record.expires_at = datetime.utcnow() + timedelta(minutes=30)
    await db.commit()

    phone_verification_token = create_verification_token(
        {"scope": "phone_verification", "phone_number": norm_phone, "otp_id": otp_record.id},
        expires_minutes=30,
    )
    return {
        "success": True,
        "message": "Phone number verified",
        "phone_verification_token": phone_verification_token,
    }


# =====================================================
# 3. REGISTER (STORES IN `registration_requests` ONLY)
# =====================================================

@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_educator(
    body: RegisterRequest,
    db: AsyncSession = Depends(get_async_db),
):
    # 1. Validate required consents (same policy as HR Community)
    if not all((body.essential_consent, body.membership_accepted, body.adult_declaration)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Membership acceptance, essential processing consent, and adult declaration are required.",
        )
    if not all((body.public_profile, body.public_photo, body.promotional_image)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Publication and promotional photograph permissions are required for registration.",
        )

    email = normalize_email(body.email)
    norm_whatsapp = normalize_phone_number(body.whatsapp_number)
    if not is_valid_phone_number(norm_whatsapp):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid 10-digit WhatsApp number.",
        )

    if body.phone_number and body.phone_number.strip():
        norm_phone = normalize_phone_number(body.phone_number)
        if not is_valid_phone_number(norm_phone):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter a valid 10-digit mobile number.",
            )
    else:
        norm_phone = norm_whatsapp

    # 2. Validate email verification JWT (required)
    try:
        email_claims = decode_verification_token(body.signup_verification_token)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired email verification token. Please verify your email again.",
        )
    if email_claims.get("scope") != "email_verification" or email_claims.get("email") != email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification token does not match the submitted email.",
        )

    # 3. Validate WhatsApp verification JWT (required)
    try:
        whatsapp_claims = decode_verification_token(body.phone_verification_token)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired WhatsApp verification token. Please verify your WhatsApp number again.",
        )
    if (
        whatsapp_claims.get("scope") != "phone_verification"
        or whatsapp_claims.get("phone_number") != norm_whatsapp
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WhatsApp verification token does not match the submitted WhatsApp number.",
        )

    # 4. Block blacklisted email or phone (even if previously rejected)
    await ensure_not_blacklisted(db, email=email, phone_number=norm_phone)

    # 5. Ensure email & phone are not already approved in `users`
    existing_user = await db.execute(
        select(User.user_id)
        .where(func.lower(User.email) == email, User.is_deleted.is_(False))
        .limit(1)
    )
    if existing_user.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already registered. Please log in.",
        )

    variants = phone_variants(norm_phone)
    existing_phone = await db.execute(
        select(UserProfile.profile_id)
        .join(User, User.user_id == UserProfile.user_id)
        .where(UserProfile.phone_number.in_(variants), User.is_deleted.is_(False))
        .limit(1)
    )
    if existing_phone.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This mobile number is already registered with another account.",
        )

    # 6. Ensure no pending request already exists for this email or phone
    pending_existing = await db.execute(
        select(RegistrationRequest.request_id)
        .where(
            RegistrationRequest.status == RequestStatus.pending,
            RegistrationRequest.is_deleted.is_(False),
            or_(
                func.lower(RegistrationRequest.email) == email,
                RegistrationRequest.phone_number.in_(variants),
            ),
        )
        .limit(1)
    )
    if pending_existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A registration request with this email or mobile number is already pending approval.",
        )

    # 6b. Check duplicate LinkedIn profile against active users & pending requests
    norm_linkedin = normalize_linkedin_url(body.linkedin_profile)
    if norm_linkedin:
        existing_user_linkedin = (
            await db.execute(
                select(UserProfile.linkedin_profile)
                .join(User, User.user_id == UserProfile.user_id)
                .where(
                    User.is_deleted.is_(False),
                    UserProfile.linkedin_profile.isnot(None),
                )
            )
        ).scalars().all()
        if any(normalize_linkedin_url(u_li) == norm_linkedin for u_li in existing_user_linkedin):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This LinkedIn profile is already registered with another account.",
            )

        existing_pending_linkedin = (
            await db.execute(
                select(RegistrationRequest.linkedin_profile).where(
                    RegistrationRequest.status == RequestStatus.pending,
                    RegistrationRequest.is_deleted.is_(False),
                    RegistrationRequest.linkedin_profile.isnot(None),
                )
            )
        ).scalars().all()
        if any(normalize_linkedin_url(p_li) == norm_linkedin for p_li in existing_pending_linkedin):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A registration request with this LinkedIn profile is already pending approval.",
            )

    # 7. Validate state_id
    state_result = await db.execute(select(States.id).where(States.id == body.state_id).limit(1))
    if not state_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid state_id.",
        )

    # 8. Confirm both email & WhatsApp OTP records are still valid (used + unexpired) and lock them
    now = datetime.utcnow()
    email_otp_id = email_claims.get("otp_id")
    whatsapp_otp_id = whatsapp_claims.get("otp_id")
    if type(email_otp_id) is not int or type(whatsapp_otp_id) is not int:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid verification token payload.")

    email_otp_row = (
        await db.execute(
            select(OTPVerification)
            .where(
                OTPVerification.id == email_otp_id,
                OTPVerification.identifier == email,
                OTPVerification.otp_type == "email_verification",
                OTPVerification.is_used.is_(True),
                OTPVerification.expires_at > now,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not email_otp_row:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification has expired or is invalid. Please verify your email again.",
        )

    whatsapp_otp_row = (
        await db.execute(
            select(OTPVerification)
            .where(
                OTPVerification.id == whatsapp_otp_id,
                OTPVerification.identifier == norm_whatsapp,
                OTPVerification.otp_type == "phone_verification",
                OTPVerification.is_used.is_(True),
                OTPVerification.expires_at > now,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not whatsapp_otp_row:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WhatsApp verification has expired or is invalid. Please verify your WhatsApp number again.",
        )

    # 9. Track resubmission count if previously rejected
    prev_rejected_count = (
        await db.execute(
            select(func.count(RegistrationRequest.request_id)).where(
                func.lower(RegistrationRequest.email) == email,
                RegistrationRequest.status == RequestStatus.rejected,
            )
        )
    ).scalar() or 0

    # 10. Create the staging row in `registration_requests` (NOT in `users`)
    dob_dt = (
        datetime.combine(body.date_of_birth, datetime.min.time())
        if body.date_of_birth
        else None
    )
    start_dt = (
        datetime.combine(body.start_date, datetime.min.time())
        if body.start_date
        else None
    )
    end_dt = (
        datetime.combine(body.end_date, datetime.min.time())
        if body.end_date
        else None
    )

    consent_snapshot = {
        "privacy_notice_version": body.privacy_notice_version,
        "privacy_notice_language": body.privacy_notice_language,
        "membership_version": body.membership_version,
        "membership_language": body.membership_language,
        "membership_accepted": body.membership_accepted,
        "essential_consent": body.essential_consent,
        "adult_declaration": body.adult_declaration,
        "public_profile": body.public_profile,
        "public_photo": body.public_photo,
        "promotional_image": body.promotional_image,
        "marketing_email": body.marketing_email,
        "marketing_whatsapp": body.marketing_whatsapp,
        "marketing_sms": body.marketing_sms,
        "accepted_at": now.isoformat(),
    }

    reg_request = RegistrationRequest(
        status=RequestStatus.pending,
        name=body.name,
        email=email,
        is_email_verified=True,
        date_of_birth=dob_dt,
        gender=body.gender,
        state_id=body.state_id,
        profile_image=body.profile_image,
        phone_number=norm_phone,
        whatsapp_number=norm_whatsapp,
        working_address=body.working_address,
        city=body.city.strip() if body.city and body.city.strip() else None,
        experience_tier=(
            body.experience_tier.strip()
            if body.experience_tier and body.experience_tier.strip()
            else None
        ),
        linkedin_profile=body.linkedin_profile,
        personal_email=normalize_email(body.personal_email) if body.personal_email else None,
        why_you_want_to_join=body.why_you_want_to_join,
        where_did_you_hear_about_us=body.where_did_you_hear_about_us,
        institution_name=body.institution_name,
        institution_domain=body.institution_domain or extract_domain_from_email(email),
        institution_website=body.institution_website,
        institution_type=body.institution_type,
        designation=body.designation,
        department=body.department,
        employment_type=body.employment_type,
        start_date=start_dt,
        end_date=end_dt,
        referred_by_code=body.referral_code.strip() if body.referral_code else None,
        submission_source="signup",
        consent_metadata=consent_snapshot,
        resubmission_count=prev_rejected_count,
    )
    db.add(reg_request)

    # Consume both email & WhatsApp verification OTPs so the same tokens cannot be reused
    email_otp_row.expires_at = now
    whatsapp_otp_row.expires_at = now

    await db.commit()
    await db.refresh(reg_request)

    return RegisterResponse(
        success=True,
        message="Registration request submitted successfully and is pending admin approval.",
        application_status=reg_request.status.value,
        request_id=reg_request.request_id,
        submitted_at=reg_request.created_at,
    )


# =====================================================
# 4. GOOGLE OAUTH VERIFICATION (ID TOKEN & AUTH CODE)
# =====================================================

@router.post("/google/verify", response_model=LoginResponse, response_model_exclude_none=True)
async def google_oauth_verify(
    request: Request,
    response: Response,
    body: GoogleOAuthVerifyRequest,
    db: AsyncSession = Depends(get_async_db),
):
    if not body.email_verification_consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification consent is required.",
        )

    is_mobile = request.headers.get("X-Client-Type", "").strip().lower() == "mobile"
    client_id = (
        settings.GOOGLE_OAUTH_CLIENT_ID_MOBILE
        if is_mobile
        else settings.GOOGLE_OAUTH_CLIENT_ID
    )
    id_info = verify_google_id_token(body.credential, client_id)

    email = id_info["email"]
    name = id_info.get("name") or email.split("@")[0]
    return await handle_google_identity(request, response, db, email, name)


@router.post("/google/code", response_model=LoginResponse, response_model_exclude_none=True)
async def google_oauth_code_exchange(
    request: Request,
    response: Response,
    body: GoogleAuthCodeRequest,
    db: AsyncSession = Depends(get_async_db),
):
    if not body.email_verification_consent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email verification consent is required.",
        )

    if not settings.GOOGLE_OAUTH_CLIENT_ID or not settings.GOOGLE_OAUTH_SECRET:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth credentials are not configured.",
        )

    token_url = "https://oauth2.googleapis.com/token"
    token_payload = {
        "code": body.code,
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
        "client_secret": settings.GOOGLE_OAUTH_SECRET,
        "redirect_uri": "postmessage",
        "grant_type": "authorization_code",
    }

    try:
        async with httpx.AsyncClient() as client:
            token_res = await client.post(token_url, data=token_payload, timeout=10)
        if token_res.status_code != 200:
            err_data = (
                token_res.json()
                if "application/json" in token_res.headers.get("content-type", "")
                else {}
            )
            err_msg = (
                err_data.get("error_description")
                or err_data.get("error")
                or "Failed to exchange authorization code with Google."
            )
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err_msg)
        token_data = token_res.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google code exchange failed: {exc}",
        )

    id_token_str = token_data.get("id_token")
    if not id_token_str:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google authentication did not return an ID token.",
        )

    id_info = verify_google_id_token(id_token_str, settings.GOOGLE_OAUTH_CLIENT_ID)
    email = id_info["email"]
    name = id_info.get("name") or email.split("@")[0]
    return await handle_google_identity(request, response, db, email, name)


# =====================================================
# 5. LOGIN (EMAIL OR PHONE OTP) & LOGOUT
# =====================================================

@router.post("/login/request", response_model=dict)
async def request_login_otp(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_async_db),
):
    identifier, is_email = extract_login_identifier(
        payload.identifier, payload.email, payload.phone
    )

    # 1. Block blacklisted email/phone
    await ensure_not_blacklisted(
        db,
        email=identifier if is_email else None,
        phone_number=None if is_email else identifier,
    )

    # 2. Look up approved educator in `users`
    user = await find_user_by_identifier(db, identifier, is_email)
    if not user:
        pending_filter = (
            func.lower(RegistrationRequest.email) == identifier
            if is_email
            else RegistrationRequest.phone_number.in_(phone_variants(identifier))
        )
        pending_req = (
            await db.execute(
                select(RegistrationRequest.request_id)
                .where(
                    pending_filter,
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
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found. Please join the community first.",
        )

    if user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    # 3. Also ensure the matched user's email/phone isn't blacklisted
    await ensure_not_blacklisted(
        db,
        email=user.email,
        phone_number=user.profile.phone_number if user.profile else None,
    )

    # 4. Invalidate previous unused login OTPs for this user
    await db.execute(
        update(OTPVerification)
        .where(
            OTPVerification.user_id == user.user_id,
            OTPVerification.otp_type == "login",
            OTPVerification.is_used.is_(False),
        )
        .values(is_used=True)
    )

    login_otp = generate_otp()
    otp_record = OTPVerification(
        user_id=user.user_id,
        identifier=user.email if is_email else identifier,
        otp=hash_otp(login_otp),
        otp_type="login",
        expires_at=datetime.utcnow() + timedelta(minutes=5),
        is_used=False,
    )
    db.add(otp_record)
    await db.commit()

    if is_email:
        send_email_otp_task.delay(email=user.email, otp=login_otp, name=user.name, purpose="login")
        return {
            "success": True,
            "message": "Login OTP sent to your email.",
            "email": user.email,
            "channel": "email",
        }

    await send_whatsapp_otp(identifier, login_otp)
    return {
        "success": True,
        "message": f"Login OTP sent via WhatsApp to +91 ******{identifier[-4:]}.",
        "phone": identifier,
        "channel": "whatsapp",
    }


@router.post("/login/verify", response_model=LoginResponse, response_model_exclude_none=True)
async def verify_login_otp(
    request: Request,
    response: Response,
    payload: LoginOTPVerify,
    db: AsyncSession = Depends(get_async_db),
):
    identifier, is_email = extract_login_identifier(
        payload.identifier, payload.email, payload.phone
    )

    user = await find_user_by_identifier(db, identifier, is_email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    await ensure_not_blacklisted(
        db,
        email=user.email,
        phone_number=user.profile.phone_number if user.profile else None,
    )

    otp_stmt = (
        select(OTPVerification)
        .where(
            OTPVerification.user_id == user.user_id,
            OTPVerification.otp == hash_otp(payload.otp.strip()),
            OTPVerification.otp_type == "login",
            OTPVerification.is_used.is_(False),
        )
        .order_by(OTPVerification.id.desc())
        .with_for_update()
        .limit(1)
    )
    otp_record = (await db.execute(otp_stmt)).scalar_one_or_none()
    if not otp_record:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP.")

    if otp_record.expires_at < datetime.utcnow():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OTP expired.")

    await db.delete(otp_record)
    await db.commit()

    return build_login_response(request, response, user, message="Login successful")


@router.post("/logout", response_model=dict)
async def logout(response: Response):
    response.delete_cookie(
        key=settings.ACCESS_TOKEN_COOKIE_NAME,
        domain=settings.COOKIE_DOMAIN,
        httponly=settings.COOKIE_HTTPONLY,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )
    return {"success": True, "message": "Logged out successfully."}
