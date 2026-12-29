from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import require_admin
from app.db.session import get_async_db
from app.models.blacklist import BlacklistedUser
from app.models.common import States
from app.models.enums import RequestStatus
from app.models.system import ActivityLog, Role, UserRole
from app.models.users import (
    Institution,
    RegistrationRequest,
    User,
    UserInstitution,
    UserProfile,
)
from app.schemas.admin import (
    ActivityLogItem,
    ActivityLogListResponse,
    ActivityLogSearchRequest,
    ApproveRegistrationResponse,
    BlacklistActionResponse,
    BlacklistCreateRequest,
    CertificatePreviewDetailsResponse,
    DashboardResponse,
    DashboardStats,
    EducatorDetailResponse,
    RecentActivityItem,
    RecentRequestItem,
    RegistrationRequestListResponse,
    RegistrationRequestSearchRequest,
    RejectRegistrationRequest,
    RejectRegistrationResponse,
    RevealPIIRequest,
    RevealPIIResponse,
    SoftDeleteResponse,
    StateItem,
    StateListResponse,
    UnblacklistResponse,
)
from app.services.admin_service import (
    VALID_LIST_STATUSES,
    VALID_SORT_FIELDS,
    VALID_SORT_ORDERS,
    fetch_blacklisted,
    fetch_requests,
    fetch_users,
    get_next_membership_id,
    log_activity,
    mask_email,
    mask_item_pii,
    mask_phone,
    sort_items,
)
from app.services.auth_service import phone_variants
from app.services.certificate_service import generate_educator_certificate_pdf
from app.services.member_service import (
    REFERRAL_APPROVED_POINTS,
    award_points,
    create_notification,
    ensure_user_referral_code,
)
from app.tasks.email_tasks import (
    build_approval_email_html,
    build_rejection_email_html,
    send_email_task,
)
from app.utils.helpers import normalize_linkedin_url, normalize_phone_number

router = APIRouter()


@router.get("/states", response_model=StateListResponse)
async def list_states(
    db: AsyncSession = Depends(get_async_db),
):
    rows = (
        await db.execute(select(States).order_by(States.state_name.asc()))
    ).scalars().all()
    items = [StateItem.model_validate(row) for row in rows]
    return StateListResponse(total=len(items), states=items)


@router.get("/dashboard/stats", response_model=DashboardResponse)
async def get_dashboard_stats(
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    is_admin_user = exists(
        select(1)
        .select_from(UserRole)
        .join(Role, Role.role_id == UserRole.role_id)
        .where(
            UserRole.user_id == User.user_id,
            func.lower(Role.role_name) == "admin",
        )
    )
    user_is_blacklisted = exists(
        select(1).where(
            or_(
                BlacklistedUser.user_id == User.user_id,
                func.lower(BlacklistedUser.email) == func.lower(User.email),
            )
        )
    )
    req_is_blacklisted = exists(
        select(1).where(
            func.lower(BlacklistedUser.email) == func.lower(RegistrationRequest.email)
        )
    )

    total_members = (
        await db.execute(
            select(func.count(User.user_id)).where(
                ~is_admin_user,
                User.is_deleted.is_(False),
                ~user_is_blacklisted,
            )
        )
    ).scalar() or 0

    pending_requests = (
        await db.execute(
            select(func.count(RegistrationRequest.request_id)).where(
                RegistrationRequest.status == RequestStatus.pending,
                RegistrationRequest.is_deleted.is_(False),
                ~req_is_blacklisted,
            )
        )
    ).scalar() or 0

    rejected_requests = (
        await db.execute(
            select(func.count(RegistrationRequest.request_id)).where(
                RegistrationRequest.status == RequestStatus.rejected,
                RegistrationRequest.is_deleted.is_(False),
                ~req_is_blacklisted,
            )
        )
    ).scalar() or 0

    blacklisted_count = (
        await db.execute(select(func.count(BlacklistedUser.id)))
    ).scalar() or 0

    total_institutions = (
        await db.execute(select(func.count(Institution.institution_id)))
    ).scalar() or 0

    recent_req_rows = (
        await db.execute(
            select(RegistrationRequest)
            .where(
                RegistrationRequest.is_deleted.is_(False),
                ~req_is_blacklisted,
            )
            .order_by(RegistrationRequest.created_at.desc())
            .limit(5)
        )
    ).scalars().all()

    recent_log_rows = (
        await db.execute(
            select(ActivityLog)
            .order_by(ActivityLog.created_at.desc(), ActivityLog.log_id.desc())
            .limit(5)
        )
    ).scalars().all()

    return DashboardResponse(
        stats=DashboardStats(
            total_members=total_members,
            pending_requests=pending_requests,
            rejected_requests=rejected_requests,
            blacklisted_count=blacklisted_count,
            total_institutions=total_institutions,
        ),
        recent_requests=[
            RecentRequestItem(
                request_id=r.request_id,
                name=r.name,
                email=mask_email(r.email),
                institution_name=r.institution_name,
                state_name=r.state.state_name if r.state else None,
                status=r.status.value,
                created_at=r.created_at,
            )
            for r in recent_req_rows
        ],
        recent_activity=[
            RecentActivityItem(
                log_id=l.log_id,
                actor_name=l.actor_name,
                action_type=l.action_type,
                target_label=l.target_label,
                severity=l.severity,
                created_at=l.created_at,
            )
            for l in recent_log_rows
        ],
    )


@router.post("/registration-requests", response_model=RegistrationRequestListResponse)
async def list_registration_requests(
    payload: RegistrationRequestSearchRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    normalized_status = (payload.status or "all").strip().lower()
    if normalized_status not in VALID_LIST_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid status filter. Must be one of: {', '.join(sorted(VALID_LIST_STATUSES))}.",
        )

    norm_sort_by = payload.sort_by.strip().lower()
    if norm_sort_by not in VALID_SORT_FIELDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid sort_by. Must be one of: {', '.join(sorted(VALID_SORT_FIELDS))}.",
        )

    norm_sort_order = payload.sort_order.strip().lower()
    if norm_sort_order not in VALID_SORT_ORDERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid sort_order. Must be 'asc' or 'desc'.",
        )

    term = payload.search.strip() if payload.search and payload.search.strip() else None
    source_term = payload.source.strip() if payload.source and payload.source.strip() else None
    state_id = payload.state_id
    page = payload.page
    limit = payload.limit

    if payload.approved_from or payload.approved_to:
        if normalized_status != "approved":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Approval date filters require approved status.",
            )
        if payload.approved_from and payload.approved_to and payload.approved_from > payload.approved_to:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Approval start date must be on or before end date.",
            )

    if normalized_status in ("pending", "rejected"):
        items = await fetch_requests(
            db,
            [RequestStatus(normalized_status)],
            search=term,
            state_id=state_id,
            source=source_term,
        )
    elif normalized_status == "approved":
        items = await fetch_users(
            db,
            exclude_user_id=admin.user_id,
            search=term,
            state_id=state_id,
            source=source_term,
            approved_from=payload.approved_from,
            approved_to=payload.approved_to,
        )
    elif normalized_status == "blacklisted":
        items = await fetch_blacklisted(
            db,
            search=term,
            state_id=state_id,
            source=source_term,
        )
    else:
        # "all": combine users + pending/rejected requests + standalone blacklisted entries
        blacklisted_items = await fetch_blacklisted(
            db,
            search=term,
            state_id=state_id,
            source=source_term,
        )
        bl_all = (await db.execute(select(BlacklistedUser))).scalars().all()
        bl_by_email = {b.email.strip().lower(): b for b in bl_all}

        user_items = await fetch_users(
            db,
            exclude_user_id=admin.user_id,
            search=term,
            state_id=state_id,
            source=source_term,
            blacklist_by_email=bl_by_email,
        )
        req_items = await fetch_requests(
            db,
            [RequestStatus.pending, RequestStatus.rejected],
            search=term,
            state_id=state_id,
            source=source_term,
        )

        seen_emails = {i.email.strip().lower() for i in user_items}
        seen_emails.update(i.email.strip().lower() for i in req_items)

        items = user_items + req_items + [
            b for b in blacklisted_items if b.email.strip().lower() not in seen_emails
        ]

    items = sort_items(items, norm_sort_by, norm_sort_order)

    total = len(items)
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    start = (page - 1) * limit
    paginated = [mask_item_pii(item) for item in items[start : start + limit]]

    return RegistrationRequestListResponse(
        total=total,
        page=page,
        limit=limit,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1,
        requests=paginated,
    )


@router.post(
    "/registration-requests/{request_id}/approve",
    response_model=ApproveRegistrationResponse,
)
async def approve_registration_request(
    request_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    reg_req = (
        await db.execute(
            select(RegistrationRequest)
            .where(RegistrationRequest.request_id == request_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not reg_req or reg_req.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found.",
        )

    if reg_req.status != RequestStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve request with status '{reg_req.status.value}'.",
        )

    existing_user = (
        await db.execute(
            select(User.user_id)
            .where(
                func.lower(User.email) == reg_req.email.strip().lower(),
                User.is_deleted.is_(False),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
        )

    if reg_req.phone_number:
        norm_phone = normalize_phone_number(reg_req.phone_number)
        if norm_phone:
            existing_phone = (
                await db.execute(
                    select(UserProfile.profile_id)
                    .join(User, User.user_id == UserProfile.user_id)
                    .where(
                        UserProfile.phone_number.in_(phone_variants(norm_phone)),
                        User.is_deleted.is_(False),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing_phone:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A user with this mobile number already exists.",
                )

    if reg_req.linkedin_profile:
        norm_linkedin = normalize_linkedin_url(reg_req.linkedin_profile)
        if norm_linkedin:
            existing_linkedin_rows = (
                await db.execute(
                    select(UserProfile.linkedin_profile)
                    .join(User, User.user_id == UserProfile.user_id)
                    .where(
                        User.is_deleted.is_(False),
                        UserProfile.linkedin_profile.isnot(None),
                    )
                )
            ).scalars().all()
            if any(normalize_linkedin_url(li) == norm_linkedin for li in existing_linkedin_rows):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A user with this LinkedIn profile already exists.",
                )

    now = datetime.utcnow()

    # 1. Create approved user with atomic membership_id retry on collision
    membership_id = None
    user = None
    for attempt in range(5):
        membership_id = await get_next_membership_id(db, now)
        user = User(
            name=reg_req.name,
            date_of_birth=reg_req.date_of_birth,
            gender=reg_req.gender,
            state_id=reg_req.state_id,
            email=reg_req.email.strip().lower(),
            is_email_verified=reg_req.is_email_verified,
            membership_id=membership_id,
            approved_at=now,
            approved_by_user_id=admin.user_id,
            submission_source=reg_req.submission_source,
            submitted_by_user_id=reg_req.submitted_by_user_id,
        )
        try:
            async with db.begin_nested():
                db.add(user)
                await db.flush()
            break
        except IntegrityError as exc:
            err_msg = str(exc.orig if hasattr(exc, "orig") else exc).lower()
            if "membership_id" in err_msg and attempt < 4:
                continue
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conflict creating approved user account. Please try again.",
            )

    # 2. Create user profile
    profile = UserProfile(
        user_id=user.user_id,
        profile_image=reg_req.profile_image,
        phone_number=reg_req.phone_number,
        whatsapp_number=reg_req.whatsapp_number,
        working_address=reg_req.working_address,
        city=reg_req.city,
        experience_tier=reg_req.experience_tier,
        linkedin_profile=reg_req.linkedin_profile,
        personal_email=reg_req.personal_email,
        why_you_want_to_join=reg_req.why_you_want_to_join,
        where_did_you_hear_about_us=reg_req.where_did_you_hear_about_us,
    )
    db.add(profile)

    # 3. Link or create institution
    if reg_req.institution_name and reg_req.institution_name.strip():
        inst_name = reg_req.institution_name.strip()
        institution = (
            await db.execute(
                select(Institution)
                .where(func.lower(Institution.institution_name) == inst_name.lower())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not institution:
            institution = Institution(
                institution_name=inst_name,
                institution_domain=reg_req.institution_domain,
                institution_website=reg_req.institution_website,
                institution_type=reg_req.institution_type,
            )
            db.add(institution)
            await db.flush()

        db.add(
            UserInstitution(
                user_id=user.user_id,
                institution_id=institution.institution_id,
                designation=reg_req.designation,
                department=reg_req.department,
                employment_type=reg_req.employment_type,
                start_date=reg_req.start_date,
                end_date=reg_req.end_date,
                is_current_institution=True,
            )
        )

    # 4. Assign default 'member' role (create role if not seeded yet)
    member_role = (
        await db.execute(select(Role).where(Role.role_name == "member").limit(1))
    ).scalar_one_or_none()
    if not member_role:
        member_role = Role(role_name="member")
        db.add(member_role)
        await db.flush()

    db.add(UserRole(user_id=user.user_id, role_id=member_role.role_id))

    # 5. Update registration request record
    reg_req.status = RequestStatus.approved
    reg_req.reviewed_by_user_id = admin.user_id
    reg_req.reviewed_at = now
    reg_req.approved_user_id = user.user_id

    # 5b. Ensure new member has a referral code & welcome notification
    await ensure_user_referral_code(db, user)
    await create_notification(
        db,
        user_id=user.user_id,
        title="Membership active",
        message="Welcome to the EduSkills Educator Community.",
        notification_type="system",
        action_url="/learning",
    )

    # 5c. Award referral points to the referring member (if valid & active)
    if reg_req.referred_by_code and reg_req.referred_by_code.strip():
        ref_code = reg_req.referred_by_code.strip().upper()
        referrer = (
            await db.execute(
                select(User)
                .where(
                    func.upper(User.referral_code) == ref_code,
                    User.is_deleted.is_(False),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if referrer and referrer.user_id != user.user_id:
            await award_points(
                db,
                user_id=referrer.user_id,
                action_type="referral_approved",
                points=REFERRAL_APPROVED_POINTS,
                reference_type="user",
                reference_id=user.user_id,
                description=f"Referred {user.name} who joined the Educator Community.",
                notify_title="You earned +100 referral points!",
                notify_url="/points",
            )

    # 6. Record admin activity log
    log_activity(
        db=db,
        admin=admin,
        module="users",
        action_type="request.approved",
        target_type="user",
        target_id=user.user_id,
        target_label=user.name,
        details={
            "request_id": reg_req.request_id,
            "previous_status": "pending",
            "new_status": "approved",
            "membership_id": membership_id,
        },
        severity="info",
    )

    await db.commit()

    # 7. Queue approval email in Celery (non-fatal if broker unavailable)
    try:
        approval_html = build_approval_email_html(
            name=user.name,
            membership_id=membership_id,
            institution_name=reg_req.institution_name,
        )
        send_email_task.delay(
            email=user.email,
            name=user.name,
            subject="Your EduSkills Educator Community Membership is Approved",
            html_body=approval_html,
            company_name=reg_req.institution_name or "N/A",
        )
    except Exception:
        pass

    return ApproveRegistrationResponse(
        message="Registration request approved successfully.",
        request_id=reg_req.request_id,
        user_id=user.user_id,
        email=user.email,
        membership_id=membership_id,
        status=reg_req.status,
        approved_at=now,
        approved_by_user_id=admin.user_id,
    )


@router.post(
    "/registration-requests/{request_id}/reject",
    response_model=RejectRegistrationResponse,
)
async def reject_registration_request(
    request_id: int,
    payload: RejectRegistrationRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    reg_req = (
        await db.execute(
            select(RegistrationRequest)
            .where(RegistrationRequest.request_id == request_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not reg_req or reg_req.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found.",
        )

    if reg_req.status != RequestStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject request with status '{reg_req.status.value}'.",
        )

    now = datetime.utcnow()
    clean_reason = payload.reason.strip()
    if len(clean_reason) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A rejection reason (at least 3 characters) is required.",
        )

    reg_req.status = RequestStatus.rejected
    reg_req.reason_for_rejection = clean_reason
    reg_req.reviewed_by_user_id = admin.user_id
    reg_req.reviewed_at = now

    log_activity(
        db=db,
        admin=admin,
        module="users",
        action_type="request.rejected",
        target_type="registration_request",
        target_id=reg_req.request_id,
        target_label=reg_req.name,
        reason=clean_reason,
        details={
            "previous_status": "pending",
            "new_status": "rejected",
            "email": reg_req.email,
        },
        severity="warning",
    )

    await db.commit()

    # Queue rejection email in Celery (non-fatal)
    try:
        rejection_html = build_rejection_email_html(name=reg_req.name, reason=clean_reason)
        send_email_task.delay(
            email=reg_req.email,
            name=reg_req.name,
            subject="Update on your EduSkills Educator Community Application",
            html_body=rejection_html,
            company_name=reg_req.institution_name or "N/A",
        )
    except Exception:
        pass

    return RejectRegistrationResponse(
        message="Registration request rejected.",
        request_id=reg_req.request_id,
        email=reg_req.email,
        status=reg_req.status,
        reason_for_rejection=clean_reason,
        reviewed_at=now,
        reviewed_by_user_id=admin.user_id,
    )


@router.post("/blacklist", response_model=BlacklistActionResponse)
async def blacklist_educator(
    payload: BlacklistCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    if not payload.user_id and not payload.request_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either user_id or request_id to blacklist.",
        )

    clean_reason = payload.reason.strip() if payload.reason and payload.reason.strip() else None
    target_user_id: int | None = None
    target_email: str | None = None
    target_phone: str | None = None
    target_label: str | None = None

    if payload.user_id is not None:
        if payload.user_id == admin.user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot blacklist your own account.",
            )
        user = (
            await db.execute(
                select(User)
                .options(selectinload(User.profile))
                .where(User.user_id == payload.user_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        target_user_id = user.user_id
        target_email = user.email.strip().lower()
        target_phone = user.profile.phone_number if user.profile else None
        target_label = user.name
    else:
        reg_req = (
            await db.execute(
                select(RegistrationRequest)
                .where(RegistrationRequest.request_id == payload.request_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not reg_req:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Registration request not found.",
            )
        target_user_id = reg_req.approved_user_id
        if target_user_id == admin.user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot blacklist your own account.",
            )
        target_email = reg_req.email.strip().lower()
        target_phone = reg_req.phone_number
        target_label = reg_req.name

    # Idempotent: return existing blacklist entry if already blocked
    existing = (
        await db.execute(
            select(BlacklistedUser)
            .where(func.lower(BlacklistedUser.email) == target_email)
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing:
        return BlacklistActionResponse(
            message="User is already blacklisted.",
            blacklist_id=existing.id,
            user_id=existing.user_id,
            email=existing.email,
            phone_number=existing.phone_number,
            reason=existing.reason,
            blacklisted_at=existing.blacklisted_at,
        )

    entry = BlacklistedUser(
        user_id=target_user_id,
        email=target_email,
        phone_number=target_phone,
        reason=clean_reason,
        blacklisted_by_user_id=admin.user_id,
    )
    db.add(entry)
    await db.flush()

    log_activity(
        db=db,
        admin=admin,
        module="blacklist",
        action_type="blacklist.block",
        target_type="user" if target_user_id else "registration_request",
        target_id=target_user_id or payload.request_id,
        target_label=target_label,
        reason=clean_reason,
        details={"email": target_email, "blacklist_id": entry.id},
        severity="warning",
    )

    await db.commit()
    await db.refresh(entry)

    return BlacklistActionResponse(
        message="Educator added to blacklist.",
        blacklist_id=entry.id,
        user_id=entry.user_id,
        email=entry.email,
        phone_number=entry.phone_number,
        reason=entry.reason,
        blacklisted_at=entry.blacklisted_at,
    )


@router.delete("/blacklist/{blacklist_id}", response_model=UnblacklistResponse)
async def unblacklist_educator(
    blacklist_id: int,
    reason: str | None = Query(None, description="Optional reason for unblocking"),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    entry = (
        await db.execute(
            select(BlacklistedUser)
            .where(BlacklistedUser.id == blacklist_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Blacklist entry not found.",
        )

    removed_email = entry.email
    removed_user_id = entry.user_id
    prev_reason = entry.reason

    log_activity(
        db=db,
        admin=admin,
        module="blacklist",
        action_type="blacklist.unblock",
        target_type="user" if removed_user_id else "blacklist",
        target_id=removed_user_id or blacklist_id,
        target_label=removed_email,
        reason=reason.strip() if reason and reason.strip() else None,
        details={"email": removed_email, "previous_reason": prev_reason},
        severity="info",
    )

    await db.delete(entry)
    await db.commit()

    return UnblacklistResponse(
        message="Educator removed from blacklist.",
        blacklist_id=blacklist_id,
        email=removed_email,
    )


@router.get(
    "/registration-requests/{request_id}/preview-details",
    response_model=CertificatePreviewDetailsResponse,
)
async def preview_certificate_details(
    request_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    reg_req = (
        await db.execute(
            select(RegistrationRequest).where(RegistrationRequest.request_id == request_id)
        )
    ).scalar_one_or_none()
    if not reg_req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found.",
        )

    now = datetime.utcnow()
    expected_mid = await get_next_membership_id(db, now)
    if reg_req.approved_user_id:
        approved_user = (
            await db.execute(select(User).where(User.user_id == reg_req.approved_user_id))
        ).scalar_one_or_none()
        if approved_user and approved_user.membership_id:
            expected_mid = approved_user.membership_id

    return CertificatePreviewDetailsResponse(
        request_id=reg_req.request_id,
        name=reg_req.name,
        email=mask_email(reg_req.email),
        institution_name=reg_req.institution_name,
        designation=reg_req.designation,
        expected_membership_id=expected_mid,
        issued_date=now.isoformat(),
    )


@router.get("/registration-requests/{request_id}/preview-pdf")
async def preview_certificate_pdf(
    request_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    reg_req = (
        await db.execute(
            select(RegistrationRequest).where(RegistrationRequest.request_id == request_id)
        )
    ).scalar_one_or_none()
    if not reg_req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found.",
        )

    now = datetime.utcnow()
    expected_mid = await get_next_membership_id(db, now)
    pdf_bytes = generate_educator_certificate_pdf(
        name=reg_req.name,
        email=reg_req.email,
        institution_name=reg_req.institution_name,
        membership_id=expected_mid,
        issued_date=now,
        is_preview=True,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="preview-{expected_mid}.pdf"'},
    )


@router.get("/certificate/{user_id}/pdf")
async def get_member_certificate_pdf(
    user_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    user = (
        await db.execute(
            select(User)
            .options(selectinload(User.institutions).joinedload(UserInstitution.institution))
            .where(User.user_id == user_id)
        )
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if not user.membership_id or not user.approved_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Issued membership certificate is unavailable for this user.",
        )

    current_inst = next(
        (ui for ui in user.institutions if ui.is_current_institution),
        user.institutions[0] if user.institutions else None,
    )
    inst_name = current_inst.institution.institution_name if current_inst and current_inst.institution else None

    pdf_bytes = generate_educator_certificate_pdf(
        name=user.name,
        email=user.email,
        institution_name=inst_name,
        membership_id=user.membership_id,
        issued_date=user.approved_at,
        is_preview=False,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="membership-{user.membership_id}.pdf"'},
    )


@router.post("/activity-logs/search", response_model=ActivityLogListResponse)
async def search_activity_logs(
    payload: ActivityLogSearchRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    count_stmt = select(func.count(ActivityLog.log_id))
    data_stmt = select(ActivityLog).order_by(ActivityLog.created_at.desc(), ActivityLog.log_id.desc())

    filters = []
    if payload.module and payload.module.strip():
        filters.append(func.lower(ActivityLog.module) == payload.module.strip().lower())
    if payload.action_type and payload.action_type.strip():
        filters.append(func.lower(ActivityLog.action_type) == payload.action_type.strip().lower())
    if payload.severity and payload.severity.strip():
        filters.append(func.lower(ActivityLog.severity) == payload.severity.strip().lower())
    if payload.actor_user_id is not None:
        filters.append(ActivityLog.actor_user_id == payload.actor_user_id)
    if payload.search and payload.search.strip():
        pattern = f"%{payload.search.strip()}%"
        filters.append(
            or_(
                ActivityLog.actor_name.ilike(pattern),
                ActivityLog.actor_email.ilike(pattern),
                ActivityLog.target_label.ilike(pattern),
                ActivityLog.action_type.ilike(pattern),
                ActivityLog.reason.ilike(pattern),
                ActivityLog.ip_address.ilike(pattern),
                ActivityLog.endpoint_path.ilike(pattern),
            )
        )

    for cond in filters:
        count_stmt = count_stmt.where(cond)
        data_stmt = data_stmt.where(cond)

    page = payload.page
    limit = payload.limit
    total = (await db.execute(count_stmt)).scalar() or 0
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    rows = (await db.execute(data_stmt.offset((page - 1) * limit).limit(limit))).scalars().all()

    items = [ActivityLogItem.model_validate(row) for row in rows]

    return ActivityLogListResponse(
        total=total,
        page=page,
        limit=limit,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1,
        logs=items,
    )


ALLOWED_PII_FIELDS = {"email", "phone_number"}


@router.post("/activity-logs/reveal-pii", response_model=RevealPIIResponse)
async def reveal_pii(
    payload: RevealPIIRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    target_type = payload.target_type.strip().lower()
    if target_type not in ("user", "registration_request", "blacklist"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid target_type. Must be 'user', 'registration_request', or 'blacklist'.",
        )

    clean_reason = payload.reason.strip()
    if len(clean_reason) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A reason (at least 3 characters) is required to reveal contact details.",
        )

    requested_fields = list(dict.fromkeys(f.strip().lower() for f in payload.fields if f and f.strip()))
    invalid_fields = [f for f in requested_fields if f not in ALLOWED_PII_FIELDS]
    if not requested_fields or invalid_fields:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid fields. Allowed values: {', '.join(sorted(ALLOWED_PII_FIELDS))}.",
        )

    target_user_id: int | None = None
    target_label: str | None = None
    values: dict[str, str | None] = {}

    if target_type == "user":
        user = (
            await db.execute(
                select(User)
                .options(selectinload(User.profile))
                .where(User.user_id == payload.target_id)
            )
        ).scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        target_user_id = user.user_id
        target_label = user.name
        values = {
            "email": user.email,
            "phone_number": user.profile.phone_number if user.profile else None,
        }
    elif target_type == "registration_request":
        reg_req = (
            await db.execute(
                select(RegistrationRequest).where(
                    RegistrationRequest.request_id == payload.target_id
                )
            )
        ).scalar_one_or_none()
        if not reg_req:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Registration request not found.",
            )
        target_user_id = reg_req.approved_user_id
        target_label = reg_req.name
        values = {
            "email": reg_req.email,
            "phone_number": reg_req.phone_number,
        }
    else:
        entry = (
            await db.execute(
                select(BlacklistedUser).where(BlacklistedUser.id == payload.target_id)
            )
        ).scalar_one_or_none()
        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Blacklist entry not found.",
            )
        target_user_id = entry.user_id
        target_label = entry.email
        values = {
            "email": entry.email,
            "phone_number": entry.phone_number,
        }

    revealed = {field: values.get(field) for field in requested_fields}

    # Audit strictly before returning unmasked PII
    log_activity(
        db=db,
        admin=admin,
        module="pii_access",
        action_type="pii.reveal",
        target_type=target_type,
        target_id=payload.target_id,
        target_user_id=target_user_id,
        target_label=target_label,
        requested_fields=requested_fields,
        reason=clean_reason,
        details={"revealed_field_count": len(revealed)},
        severity="warning",
        status="success",
    )
    await db.commit()

    return RevealPIIResponse(
        target_type=target_type,
        target_id=payload.target_id,
        data=revealed,
    )


@router.delete("/users/{user_id}", response_model=SoftDeleteResponse)
async def soft_delete_user(
    user_id: int,
    reason: str | None = Query(None, max_length=500, description="Optional deletion reason"),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    if user_id == admin.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own account.",
        )

    user = (
        await db.execute(
            select(User)
            .options(selectinload(User.profile))
            .where(User.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is already deleted.",
        )

    now = datetime.utcnow()
    clean_reason = reason.strip() if reason and reason.strip() else None
    original_email = user.email
    original_phone = user.profile.phone_number if user.profile else None

    # Release unique email/phone so the same details can be registered fresh later
    user.email = f"del_{user.user_id}_{original_email}"[:255]
    if user.profile and original_phone:
        user.profile.phone_number = f"d{user.user_id}_{original_phone}"[:20]

    user.is_deleted = True
    user.deleted_at = now
    user.deleted_by_user_id = admin.user_id
    user.deletion_reason = clean_reason

    log_activity(
        db=db,
        admin=admin,
        module="users",
        action_type="user.deleted",
        target_type="user",
        target_id=user.user_id,
        target_user_id=user.user_id,
        target_label=user.name,
        reason=clean_reason,
        details={
            "email": original_email,
            "phone_number": original_phone,
            "membership_id": user.membership_id,
        },
        severity="warning",
        status="success",
    )
    await db.commit()

    return SoftDeleteResponse(
        message="User deleted successfully.",
        target_type="user",
        target_id=user.user_id,
        deleted_at=now,
        deleted_by_user_id=admin.user_id,
        deletion_reason=clean_reason,
    )


@router.delete("/registration-requests/{request_id}", response_model=SoftDeleteResponse)
async def soft_delete_registration_request(
    request_id: int,
    reason: str | None = Query(None, max_length=500, description="Optional deletion reason"),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    reg_req = (
        await db.execute(
            select(RegistrationRequest)
            .where(RegistrationRequest.request_id == request_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not reg_req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registration request not found.",
        )

    if reg_req.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration request is already deleted.",
        )

    if reg_req.status == RequestStatus.approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete an approved request. Delete the user via DELETE /api/v1/admin/users/{user_id} instead.",
        )

    now = datetime.utcnow()
    clean_reason = reason.strip() if reason and reason.strip() else None

    reg_req.is_deleted = True
    reg_req.deleted_at = now
    reg_req.deleted_by_user_id = admin.user_id
    reg_req.deletion_reason = clean_reason

    log_activity(
        db=db,
        admin=admin,
        module="users",
        action_type="request.deleted",
        target_type="registration_request",
        target_id=reg_req.request_id,
        target_label=reg_req.name,
        reason=clean_reason,
        details={"email": reg_req.email, "previous_status": reg_req.status.value},
        severity="warning",
        status="success",
    )
    await db.commit()

    return SoftDeleteResponse(
        message="User deleted successfully.",
        target_type="registration_request",
        target_id=reg_req.request_id,
        deleted_at=now,
        deleted_by_user_id=admin.user_id,
        deletion_reason=clean_reason,
    )


@router.get(
    "/view-details/{target_type}/{target_id}",
    response_model=EducatorDetailResponse,
)
async def view_educator_details(
    target_type: str,
    target_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    norm_type = target_type.strip().lower()
    if norm_type not in ("user", "registration_request", "blacklist"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid target_type. Must be 'user', 'registration_request', or 'blacklist'.",
        )

    if norm_type == "user":
        user = (
            await db.execute(
                select(User)
                .options(
                    selectinload(User.profile),
                    selectinload(User.institutions).joinedload(UserInstitution.institution),
                    selectinload(User.state),
                )
                .where(User.user_id == target_id)
            )
        ).scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        bl = (
            await db.execute(
                select(BlacklistedUser).where(BlacklistedUser.user_id == user.user_id).limit(1)
            )
        ).scalar_one_or_none()
        linked_req = (
            await db.execute(
                select(RegistrationRequest)
                .where(RegistrationRequest.approved_user_id == user.user_id)
                .limit(1)
            )
        ).scalar_one_or_none()

        current_inst = next(
            (ui for ui in user.institutions if ui.is_current_institution),
            user.institutions[0] if user.institutions else None,
        )
        profile = user.profile
        row_status = "deleted" if user.is_deleted else ("blacklisted" if bl else "approved")
        reason = user.deletion_reason if user.is_deleted else (bl.reason if bl else None)

        return EducatorDetailResponse(
            target_type="user",
            user_id=user.user_id,
            request_id=linked_req.request_id if linked_req else None,
            blacklist_id=bl.id if bl else None,
            name=user.name,
            designation=current_inst.designation if current_inst else None,
            status=row_status,
            is_email_verified=user.is_email_verified,
            created_at=linked_req.created_at if linked_req else user.created_at,
            approved_at=user.approved_at,
            reviewed_at=user.deleted_at if user.is_deleted else (bl.blacklisted_at if bl else user.approved_at),
            reason_for_rejection=reason,
            state_id=user.state_id,
            state_name=user.state.state_name if user.state else None,
            city=profile.city if profile else None,
            experience_tier=profile.experience_tier if profile else None,
            email=mask_email(user.email),
            phone_number=mask_phone(profile.phone_number if profile else None),
            institution_name=(
                current_inst.institution.institution_name
                if current_inst and current_inst.institution
                else None
            ),
            linkedin_profile=profile.linkedin_profile if profile else None,
            where_did_you_hear_about_us=profile.where_did_you_hear_about_us if profile else None,
            why_you_want_to_join=profile.why_you_want_to_join if profile else None,
        )

    if norm_type == "registration_request":
        reg_req = (
            await db.execute(
                select(RegistrationRequest).where(RegistrationRequest.request_id == target_id)
            )
        ).scalar_one_or_none()
        if not reg_req:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Registration request not found.",
            )

        bl = (
            await db.execute(
                select(BlacklistedUser)
                .where(func.lower(BlacklistedUser.email) == reg_req.email.strip().lower())
                .limit(1)
            )
        ).scalar_one_or_none()
        row_status = (
            "deleted"
            if reg_req.is_deleted
            else ("blacklisted" if bl else reg_req.status.value)
        )
        reason = (
            reg_req.deletion_reason
            if reg_req.is_deleted
            else (bl.reason if bl else reg_req.reason_for_rejection)
        )

        return EducatorDetailResponse(
            target_type="registration_request",
            user_id=reg_req.approved_user_id,
            request_id=reg_req.request_id,
            blacklist_id=bl.id if bl else None,
            name=reg_req.name,
            designation=reg_req.designation,
            status=row_status,
            is_email_verified=reg_req.is_email_verified,
            created_at=reg_req.created_at,
            approved_at=reg_req.reviewed_at if reg_req.status == RequestStatus.approved else None,
            reviewed_at=reg_req.deleted_at if reg_req.is_deleted else reg_req.reviewed_at,
            reason_for_rejection=reason,
            state_id=reg_req.state_id,
            state_name=reg_req.state.state_name if reg_req.state else None,
            city=reg_req.city,
            experience_tier=reg_req.experience_tier,
            email=mask_email(reg_req.email),
            phone_number=mask_phone(reg_req.phone_number),
            institution_name=reg_req.institution_name,
            linkedin_profile=reg_req.linkedin_profile,
            where_did_you_hear_about_us=reg_req.where_did_you_hear_about_us,
            why_you_want_to_join=reg_req.why_you_want_to_join,
        )

    # norm_type == "blacklist"
    bl = (
        await db.execute(select(BlacklistedUser).where(BlacklistedUser.id == target_id))
    ).scalar_one_or_none()
    if not bl:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Blacklist entry not found.",
        )

    user = None
    if bl.user_id is not None:
        user = (
            await db.execute(
                select(User)
                .options(
                    selectinload(User.profile),
                    selectinload(User.institutions).joinedload(UserInstitution.institution),
                    selectinload(User.state),
                )
                .where(User.user_id == bl.user_id)
            )
        ).scalar_one_or_none()

    if user:
        current_inst = next(
            (ui for ui in user.institutions if ui.is_current_institution),
            user.institutions[0] if user.institutions else None,
        )
        profile = user.profile
        return EducatorDetailResponse(
            target_type="blacklist",
            user_id=user.user_id,
            request_id=None,
            blacklist_id=bl.id,
            name=user.name,
            designation=current_inst.designation if current_inst else None,
            status="blacklisted",
            is_email_verified=user.is_email_verified,
            created_at=user.created_at,
            approved_at=user.approved_at,
            reviewed_at=bl.blacklisted_at,
            reason_for_rejection=bl.reason,
            state_id=user.state_id,
            state_name=user.state.state_name if user.state else None,
            city=profile.city if profile else None,
            experience_tier=profile.experience_tier if profile else None,
            email=mask_email(bl.email),
            phone_number=mask_phone(bl.phone_number or (profile.phone_number if profile else None)),
            institution_name=(
                current_inst.institution.institution_name
                if current_inst and current_inst.institution
                else None
            ),
            linkedin_profile=profile.linkedin_profile if profile else None,
            where_did_you_hear_about_us=profile.where_did_you_hear_about_us if profile else None,
            why_you_want_to_join=profile.why_you_want_to_join if profile else None,
        )

    req = (
        await db.execute(
            select(RegistrationRequest)
            .where(func.lower(RegistrationRequest.email) == bl.email.strip().lower())
            .order_by(RegistrationRequest.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return EducatorDetailResponse(
        target_type="blacklist",
        user_id=bl.user_id,
        request_id=req.request_id if req else None,
        blacklist_id=bl.id,
        name=req.name if req else None,
        designation=req.designation if req else None,
        status="blacklisted",
        is_email_verified=req.is_email_verified if req else None,
        created_at=req.created_at if req else bl.blacklisted_at,
        approved_at=None,
        reviewed_at=bl.blacklisted_at,
        reason_for_rejection=bl.reason,
        state_id=req.state_id if req else None,
        state_name=req.state.state_name if req and req.state else None,
        city=req.city if req else None,
        experience_tier=req.experience_tier if req else None,
        email=mask_email(bl.email),
        phone_number=mask_phone(bl.phone_number or (req.phone_number if req else None)),
        institution_name=req.institution_name if req else None,
        linkedin_profile=req.linkedin_profile if req else None,
        where_did_you_hear_about_us=req.where_did_you_hear_about_us if req else None,
        why_you_want_to_join=req.why_you_want_to_join if req else None,
    )
