from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.db.session import get_async_db
from app.models.common import States
from app.models.enums import GenderEnum, RequestStatus
from app.models.member import Notification, PointTransaction
from app.models.users import (
    Institution,
    OTPVerification,
    RegistrationRequest,
    User,
    UserInstitution,
    UserProfile,
)
from app.schemas.member import (
    MemberDashboardResponse,
    MemberPointsResponse,
    MemberProfileResponse,
    MemberProfileUpdateRequest,
    MemberReferralsResponse,
    NotificationItem,
    NotificationListResponse,
    NotificationReadResponse,
    PointTransactionResponse,
    ProfileCommunityDetails,
    ProfileEmailChangeResponse,
    ProfileEmailOtpRequest,
    ProfileEmailOtpVerifyRequest,
    ProfileOverview,
    ProfilePersonalDetails,
    ProfilePrivacySettings,
    ProfileProfessionalDetails,
    ReferralItem,
)
from app.services.auth_service import ensure_not_blacklisted
from app.services.member_service import (
    POINT_RULES,
    REFERRAL_APPROVED_POINTS,
    _compute_initials,
    build_referral_link,
    ensure_user_referral_code,
    get_member_dashboard_data,
    get_unread_notifications_count,
    get_user_total_points,
    mask_email,
)
from app.services.s3 import delete_from_s3, generate_presigned_url, upload_to_s3
from app.tasks.email_tasks import send_email_task
from app.utils.helpers import generate_otp, normalize_email
from app.utils.image_validator import validate_image_upload

router = APIRouter()


@router.get("/dashboard", response_model=MemberDashboardResponse)
async def get_member_dashboard(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    data = await get_member_dashboard_data(db, current_user)
    await db.commit()
    return data


@router.get("/points", response_model=MemberPointsResponse)
async def get_member_points(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    total_points = await get_user_total_points(db, current_user.user_id)
    txs = (
        await db.execute(
            select(PointTransaction)
            .where(PointTransaction.user_id == current_user.user_id)
            .order_by(PointTransaction.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()

    return MemberPointsResponse(
        total_points=total_points,
        rules=POINT_RULES,
        transactions=[PointTransactionResponse.model_validate(tx) for tx in txs],
    )


@router.get("/referrals", response_model=MemberReferralsResponse)
async def get_member_referrals(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    referral_code = await ensure_user_referral_code(db, current_user)
    await db.commit()
    referral_link = build_referral_link(referral_code)

    requests = (
        await db.execute(
            select(RegistrationRequest)
            .where(
                func.upper(RegistrationRequest.referred_by_code) == referral_code.upper(),
                RegistrationRequest.is_deleted.is_(False),
            )
            .order_by(RegistrationRequest.created_at.desc())
        )
    ).scalars().all()

    total_points_earned = int(
        (
            await db.execute(
                select(func.coalesce(func.sum(PointTransaction.points), 0)).where(
                    PointTransaction.user_id == current_user.user_id,
                    PointTransaction.action_type == "referral_approved",
                )
            )
        ).scalar_one()
        or 0
    )

    pending_count = 0
    approved_count = 0
    rejected_count = 0
    items: list[ReferralItem] = []

    for req in requests:
        st = req.status.value if hasattr(req.status, "value") else str(req.status)
        if req.status == RequestStatus.pending:
            pending_count += 1
        elif req.status == RequestStatus.approved:
            approved_count += 1
        elif req.status == RequestStatus.rejected:
            rejected_count += 1

        items.append(
            ReferralItem(
                request_id=req.request_id,
                name=req.name,
                masked_email=mask_email(req.email),
                status=st,
                points_awarded=REFERRAL_APPROVED_POINTS if req.status == RequestStatus.approved else 0,
                created_at=req.created_at,
                reviewed_at=req.reviewed_at,
            )
        )

    return MemberReferralsResponse(
        referral_code=referral_code,
        referral_link=referral_link,
        total_referred=len(requests),
        pending_count=pending_count,
        approved_count=approved_count,
        rejected_count=rejected_count,
        total_points_earned=total_points_earned,
        referrals=items,
    )


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    unread_only: bool = Query(False),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    conditions = [Notification.user_id == current_user.user_id]
    if unread_only:
        conditions.append(Notification.is_read.is_(False))

    items = (
        await db.execute(
            select(Notification)
            .where(*conditions)
            .order_by(Notification.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()

    unread_count = await get_unread_notifications_count(db, current_user.user_id)
    return NotificationListResponse(
        unread_count=unread_count,
        items=[NotificationItem.model_validate(n) for n in items],
    )


@router.patch("/notifications/{notification_id}/read", response_model=NotificationReadResponse)
async def mark_notification_read(
    notification_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    notif = (
        await db.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == current_user.user_id,
            )
        )
    ).scalar_one_or_none()
    if not notif:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )

    if not notif.is_read:
        notif.is_read = True
        notif.read_at = datetime.utcnow()
        await db.commit()

    unread_count = await get_unread_notifications_count(db, current_user.user_id)
    return NotificationReadResponse(
        message="Notification marked as read.",
        unread_count=unread_count,
    )


@router.patch("/notifications/read-all", response_model=NotificationReadResponse)
async def mark_all_notifications_read(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    now = datetime.utcnow()
    await db.execute(
        update(Notification)
        .where(
            Notification.user_id == current_user.user_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=now)
    )
    await db.commit()

    return NotificationReadResponse(
        message="All notifications marked as read.",
        unread_count=0,
    )


async def _build_member_profile_response(
    db: AsyncSession,
    user: User,
) -> MemberProfileResponse:
    referral_code = await ensure_user_referral_code(db, user)
    referral_link = build_referral_link(referral_code)
    total_points = await get_user_total_points(db, user.user_id)

    approved_referrals_count = int(
        (
            await db.execute(
                select(func.count(RegistrationRequest.request_id)).where(
                    func.upper(RegistrationRequest.referred_by_code) == referral_code.upper(),
                    RegistrationRequest.status == RequestStatus.approved,
                    RegistrationRequest.is_deleted.is_(False),
                )
            )
        ).scalar_one()
        or 0
    )

    profile = (
        await db.execute(select(UserProfile).where(UserProfile.user_id == user.user_id).limit(1))
    ).scalar_one_or_none()

    current_inst = (
        await db.execute(
            select(UserInstitution)
            .options(selectinload(UserInstitution.institution))
            .where(UserInstitution.user_id == user.user_id)
            .order_by(
                UserInstitution.is_current_institution.desc(),
                UserInstitution.created_at.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    state_name: str | None = None
    if user.state_id:
        state_obj = (
            await db.execute(select(States.state_name).where(States.id == user.state_id).limit(1))
        ).scalar_one_or_none()
        state_name = state_obj

    gender_str = user.gender.value if hasattr(user.gender, "value") else (str(user.gender) if user.gender else None)
    inst = current_inst.institution if current_inst else None
    profile_image_url = generate_presigned_url(profile.profile_image) if profile and profile.profile_image else None

    return MemberProfileResponse(
        overview=ProfileOverview(
            user_id=user.user_id,
            name=user.name,
            initials=_compute_initials(user.name),
            profile_image=profile_image_url,
            profile_frame=profile.profile_frame if profile else None,
            official_email=user.email,
            is_email_verified=bool(user.is_email_verified),
            current_designation=current_inst.designation if current_inst else None,
            joined_on=user.approved_at or user.created_at,
        ),
        personal=ProfilePersonalDetails(
            full_name=user.name,
            personal_email=profile.personal_email if profile else None,
            phone_number=profile.phone_number if profile else None,
            whatsapp_number=profile.whatsapp_number if profile else None,
            date_of_birth=user.date_of_birth,
            gender=gender_str,
            state_id=user.state_id,
            state_name=state_name,
            city=profile.city if profile else None,
            linkedin_profile=profile.linkedin_profile if profile else None,
            linkedin_verification_status=profile.linkedin_verification_status if profile else None,
            profile_frame=profile.profile_frame if profile else None,
            profile_image=profile_image_url,
            working_address=profile.working_address if profile else None,
            privacy=ProfilePrivacySettings(
                show_phone_number=bool(profile.show_phone_number) if profile else False,
                show_whatsapp_number=bool(profile.show_whatsapp_number) if profile else False,
                show_linkedin_profile=bool(profile.show_linkedin_profile) if profile else False,
                show_working_address=bool(profile.show_working_address) if profile else False,
                show_location=bool(profile.show_location) if profile else False,
                show_experience=bool(profile.show_experience) if profile else False,
            ),
        ),
        professional=ProfileProfessionalDetails(
            institution_name=inst.institution_name if inst else None,
            institution_domain=inst.institution_domain if inst else None,
            institution_website=inst.institution_website if inst else None,
            institution_type=inst.institution_type if inst else None,
            designation=current_inst.designation if current_inst else None,
            department=current_inst.department if current_inst else None,
            employment_type=current_inst.employment_type if current_inst else None,
            start_date=current_inst.start_date if current_inst else None,
            end_date=current_inst.end_date if current_inst else None,
            experience_tier=profile.experience_tier if profile else None,
        ),
        community=ProfileCommunityDetails(
            membership_id=user.membership_id,
            referral_code=referral_code,
            referral_link=referral_link,
            total_points=total_points,
            approved_referrals_count=approved_referrals_count,
            why_you_want_to_join=profile.why_you_want_to_join if profile else None,
            where_did_you_hear_about_us=profile.where_did_you_hear_about_us if profile else None,
        ),
    )


@router.get("/profile", response_model=MemberProfileResponse)
async def get_member_profile(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    resp = await _build_member_profile_response(db, current_user)
    await db.commit()
    return resp


@router.patch("/profile", response_model=MemberProfileResponse)
async def update_member_profile(
    payload: MemberProfileUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    updates = payload.model_dump(exclude_unset=True)

    # Core User updates
    if "full_name" in updates and updates["full_name"] is not None:
        clean_name = updates["full_name"].strip()
        if len(clean_name) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Full name must be at least 2 characters.",
            )
        current_user.name = clean_name

    if "date_of_birth" in updates:
        current_user.date_of_birth = updates["date_of_birth"]

    if "gender" in updates:
        raw_gender = updates["gender"]
        if raw_gender is None or str(raw_gender).strip() == "":
            current_user.gender = None
        else:
            try:
                current_user.gender = GenderEnum(str(raw_gender).strip())
            except ValueError:
                valid = [g.value for g in GenderEnum]
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid gender. Must be one of: {', '.join(valid)}.",
                )

    if "state_id" in updates:
        sid = updates["state_id"]
        if sid is not None:
            exists = (
                await db.execute(select(States.id).where(States.id == sid).limit(1))
            ).scalar_one_or_none()
            if not exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid state_id.",
                )
        current_user.state_id = sid

    # Profile updates
    profile = (
        await db.execute(
            select(UserProfile).where(UserProfile.user_id == current_user.user_id).limit(1)
        )
    ).scalar_one_or_none()
    if not profile:
        profile = UserProfile(user_id=current_user.user_id)
        db.add(profile)
        await db.flush()

    profile_fields = (
        "personal_email",
        "phone_number",
        "whatsapp_number",
        "city",
        "linkedin_profile",
        "profile_frame",
        "profile_image",
        "working_address",
        "experience_tier",
        "why_you_want_to_join",
        "where_did_you_hear_about_us",
        "show_phone_number",
        "show_whatsapp_number",
        "show_linkedin_profile",
        "show_working_address",
        "show_location",
        "show_experience",
    )
    for field in profile_fields:
        if field in updates:
            val = updates[field]
            if isinstance(val, str):
                val = val.strip() or None
            setattr(profile, field, val)

    # Professional / institution updates
    prof_fields = {
        "institution_name",
        "institution_domain",
        "institution_website",
        "institution_type",
        "designation",
        "department",
        "employment_type",
        "start_date",
        "end_date",
    }
    if any(f in updates for f in prof_fields):
        current_inst = (
            await db.execute(
                select(UserInstitution)
                .options(selectinload(UserInstitution.institution))
                .where(UserInstitution.user_id == current_user.user_id)
                .order_by(
                    UserInstitution.is_current_institution.desc(),
                    UserInstitution.created_at.desc(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()

        inst_obj: Institution | None = current_inst.institution if current_inst else None
        if "institution_name" in updates and updates["institution_name"]:
            clean_inst_name = updates["institution_name"].strip()
            existing_inst = (
                await db.execute(
                    select(Institution)
                    .where(func.lower(Institution.institution_name) == clean_inst_name.lower())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if not existing_inst:
                existing_inst = Institution(
                    institution_name=clean_inst_name,
                    institution_domain=updates.get("institution_domain"),
                    institution_website=updates.get("institution_website"),
                    institution_type=updates.get("institution_type"),
                )
                db.add(existing_inst)
                await db.flush()
            inst_obj = existing_inst

        if inst_obj:
            for field in ("institution_domain", "institution_website", "institution_type"):
                if field in updates and updates[field] is not None:
                    setattr(inst_obj, field, updates[field].strip() or None)

        if not current_inst and inst_obj:
            current_inst = UserInstitution(
                user_id=current_user.user_id,
                institution_id=inst_obj.institution_id,
                is_current_institution=True,
            )
            db.add(current_inst)
            await db.flush()
        elif current_inst and inst_obj and current_inst.institution_id != inst_obj.institution_id:
            current_inst.institution_id = inst_obj.institution_id

        if current_inst:
            for field in ("designation", "department", "employment_type", "start_date", "end_date"):
                if field in updates:
                    val = updates[field]
                    if isinstance(val, str):
                        val = val.strip() or None
                    setattr(current_inst, field, val)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Phone number or unique field is already in use by another account.",
        )

    await db.refresh(current_user)
    return await _build_member_profile_response(db, current_user)


@router.post("/profile/email/send-otp", status_code=status.HTTP_200_OK)
async def send_email_change_otp(
    payload: ProfileEmailOtpRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    new_email = normalize_email(payload.new_email)
    if not new_email or "@" not in new_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide a valid email address.",
        )
    if new_email == normalize_email(current_user.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New email must be different from your current email.",
        )

    await ensure_not_blacklisted(db, email=new_email)

    taken = (
        await db.execute(
            select(User.user_id).where(
                func.lower(User.email) == new_email,
                User.user_id != current_user.user_id,
                User.is_deleted.is_(False),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if taken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email is already registered to another account.",
        )

    otp_code = generate_otp(6)
    expires_at = datetime.utcnow() + timedelta(minutes=10)
    db.add(
        OTPVerification(
            user_id=current_user.user_id,
            identifier=new_email,
            otp=otp_code,
            otp_type="email_change",
            expires_at=expires_at,
            is_used=False,
        )
    )
    await db.commit()

    # Send OTP email via Celery (non-fatal)
    try:
        html_body = (
            f"<p>Hello {current_user.name},</p>"
            f"<p>Your OTP to change your EduSkills Educator Community email is:</p>"
            f"<h2>{otp_code}</h2>"
            f"<p>This code expires in 10 minutes.</p>"
        )
        send_email_task.delay(
            email=new_email,
            name=current_user.name,
            subject="Verify your new EduSkills Educator Community email",
            html_body=html_body,
            company_name="EduSkills",
        )
    except Exception:
        pass

    return {"message": "OTP sent to the new email address.", "email": new_email}


@router.post("/profile/email/verify-otp", response_model=ProfileEmailChangeResponse)
async def verify_email_change_otp(
    payload: ProfileEmailOtpVerifyRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    new_email = normalize_email(payload.new_email)
    otp_input = payload.otp.strip()
    now = datetime.utcnow()

    otp_row = (
        await db.execute(
            select(OTPVerification)
            .where(
                OTPVerification.user_id == current_user.user_id,
                func.lower(OTPVerification.identifier) == new_email,
                OTPVerification.otp_type == "email_change",
                OTPVerification.is_used.is_(False),
                OTPVerification.expires_at >= now,
            )
            .order_by(OTPVerification.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if not otp_row or otp_row.otp != otp_input:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OTP.",
        )

    taken = (
        await db.execute(
            select(User.user_id).where(
                func.lower(User.email) == new_email,
                User.user_id != current_user.user_id,
                User.is_deleted.is_(False),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if taken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email is already registered to another account.",
        )

    otp_row.is_used = True
    current_user.email = new_email
    current_user.is_email_verified = True
    await db.commit()

    return ProfileEmailChangeResponse(
        message="Official email updated successfully.",
        email=new_email,
    )


@router.post("/profile/avatar", status_code=status.HTTP_200_OK)
async def upload_profile_avatar(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    """Validate and upload a member profile image to AWS S3 (matches HR backend)."""
    validated = await validate_image_upload(file)
    s3_key = f"profile_images/{current_user.user_id}_{uuid4().hex}{validated.extension}"

    uploaded = upload_to_s3(
        file_content=validated.content,
        object_name=s3_key,
        content_type=validated.content_type,
    )
    if not uploaded:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to upload profile image to S3. Check AWS credentials and bucket configuration.",
        )

    profile = (
        await db.execute(
            select(UserProfile).where(UserProfile.user_id == current_user.user_id).limit(1)
        )
    ).scalar_one_or_none()
    if not profile:
        profile = UserProfile(user_id=current_user.user_id)
        db.add(profile)
        await db.flush()

    old_key = profile.profile_image
    profile.profile_image = s3_key
    await db.commit()

    if old_key and old_key != s3_key:
        delete_from_s3(old_key)

    return {
        "message": "Profile image uploaded successfully.",
        "profile_image_key": s3_key,
        "profile_image": generate_presigned_url(s3_key),
    }
