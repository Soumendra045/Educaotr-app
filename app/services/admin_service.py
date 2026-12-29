from datetime import date, datetime, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.blacklist import BlacklistedUser
from app.models.enums import RequestStatus
from app.models.system import Role, UserRole
from app.models.users import (
    Institution,
    RegistrationRequest,
    User,
    UserInstitution,
)
from app.schemas.admin import RegistrationRequestItem
from app.services.activity_log_service import stage_activity_log

VALID_LIST_STATUSES = {"all", "pending", "approved", "rejected", "blacklisted"}
VALID_SORT_FIELDS = {"created_at", "approved_at", "name"}
VALID_SORT_ORDERS = {"asc", "desc"}


def user_to_item(
    user: User,
    blacklist_entry: BlacklistedUser | None = None,
) -> RegistrationRequestItem:
    current_inst = next(
        (ui for ui in user.institutions if ui.is_current_institution),
        user.institutions[0] if user.institutions else None,
    )
    inst = current_inst.institution if current_inst else None
    profile = user.profile

    return RegistrationRequestItem(
        request_id=None,
        user_id=user.user_id,
        blacklist_id=blacklist_entry.id if blacklist_entry else None,
        name=user.name,
        email=user.email,
        phone_number=profile.phone_number if profile else None,
        institution_name=inst.institution_name if inst else None,
        designation=current_inst.designation if current_inst else None,
        state_id=user.state_id,
        state_name=user.state.state_name if user.state else None,
        status="blacklisted" if blacklist_entry else "approved",
        submission_source=user.submission_source,
        reason_for_rejection=blacklist_entry.reason if blacklist_entry else None,
        created_at=user.created_at,
        reviewed_at=user.approved_at,
    )


def request_to_item(row: RegistrationRequest) -> RegistrationRequestItem:
    return RegistrationRequestItem(
        request_id=row.request_id,
        user_id=row.approved_user_id,
        blacklist_id=None,
        name=row.name,
        email=row.email,
        phone_number=row.phone_number,
        institution_name=row.institution_name,
        designation=row.designation,
        state_id=row.state_id,
        state_name=row.state.state_name if row.state else None,
        status=row.status.value,
        submission_source=row.submission_source,
        reason_for_rejection=row.reason_for_rejection,
        created_at=row.created_at,
        reviewed_at=row.reviewed_at,
    )


def matches_search(item: RegistrationRequestItem, term: str) -> bool:
    needle = term.lower()
    return any(
        needle in (field or "").lower()
        for field in (item.name, item.email, item.institution_name)
    )


async def fetch_requests(
    db: AsyncSession,
    statuses: list[RequestStatus],
    search: str | None = None,
    state_id: int | None = None,
    source: str | None = None,
) -> list[RegistrationRequestItem]:
    is_blacklisted = exists(
        select(1).where(
            func.lower(BlacklistedUser.email) == func.lower(RegistrationRequest.email)
        )
    )
    stmt = (
        select(RegistrationRequest)
        .where(
            RegistrationRequest.status.in_(statuses),
            RegistrationRequest.is_deleted.is_(False),
            ~is_blacklisted,
        )
        .order_by(RegistrationRequest.created_at.desc())
    )
    if state_id is not None:
        stmt = stmt.where(RegistrationRequest.state_id == state_id)
    if source:
        stmt = stmt.where(func.lower(RegistrationRequest.submission_source) == source.lower())
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            or_(
                RegistrationRequest.name.ilike(pattern),
                RegistrationRequest.email.ilike(pattern),
                RegistrationRequest.institution_name.ilike(pattern),
            )
        )
    rows = (await db.execute(stmt)).scalars().all()
    return [request_to_item(row) for row in rows]


async def fetch_users(
    db: AsyncSession,
    exclude_user_id: int | None = None,
    search: str | None = None,
    state_id: int | None = None,
    source: str | None = None,
    approved_from: date | None = None,
    approved_to: date | None = None,
    blacklist_by_email: dict[str, BlacklistedUser] | None = None,
) -> list[RegistrationRequestItem]:
    is_admin = exists(
        select(1)
        .select_from(UserRole)
        .join(Role, Role.role_id == UserRole.role_id)
        .where(
            UserRole.user_id == User.user_id,
            func.lower(Role.role_name) == "admin",
        )
    )
    stmt = (
        select(User)
        .options(
            selectinload(User.profile),
            selectinload(User.institutions).joinedload(UserInstitution.institution),
            selectinload(User.user_roles).joinedload(UserRole.role),
            selectinload(User.state),
        )
        .where(~is_admin, User.is_deleted.is_(False))
        .order_by(User.created_at.desc())
    )
    if blacklist_by_email is None:
        is_blacklisted = exists(
            select(1).where(
                or_(
                    BlacklistedUser.user_id == User.user_id,
                    func.lower(BlacklistedUser.email) == func.lower(User.email),
                )
            )
        )
        stmt = stmt.where(~is_blacklisted)
    if exclude_user_id is not None:
        stmt = stmt.where(User.user_id != exclude_user_id)
    if state_id is not None:
        stmt = stmt.where(User.state_id == state_id)
    if source:
        stmt = stmt.where(func.lower(User.submission_source) == source.lower())
    if approved_from is not None:
        stmt = stmt.where(User.approved_at >= datetime.combine(approved_from, datetime.min.time()))
    if approved_to is not None:
        stmt = stmt.where(
            User.approved_at < datetime.combine(approved_to + timedelta(days=1), datetime.min.time())
        )
    if search:
        pattern = f"%{search}%"
        inst_match = exists(
            select(1)
            .select_from(UserInstitution)
            .join(Institution, Institution.institution_id == UserInstitution.institution_id)
            .where(
                UserInstitution.user_id == User.user_id,
                Institution.institution_name.ilike(pattern),
            )
        )
        stmt = stmt.where(
            or_(
                User.name.ilike(pattern),
                User.email.ilike(pattern),
                inst_match,
            )
        )
    users = (await db.execute(stmt)).scalars().all()
    bl_map = blacklist_by_email or {}
    return [user_to_item(u, bl_map.get(u.email.strip().lower())) for u in users]


async def fetch_blacklisted(
    db: AsyncSession,
    search: str | None = None,
    state_id: int | None = None,
    source: str | None = None,
) -> list[RegistrationRequestItem]:
    bl_rows = (
        await db.execute(
            select(BlacklistedUser).order_by(BlacklistedUser.blacklisted_at.desc())
        )
    ).scalars().all()
    if not bl_rows:
        return []

    user_ids = [b.user_id for b in bl_rows if b.user_id is not None]
    users_by_id: dict[int, User] = {}
    if user_ids:
        users = (
            await db.execute(
                select(User)
                .options(
                    selectinload(User.profile),
                    selectinload(User.institutions).joinedload(UserInstitution.institution),
                    selectinload(User.user_roles).joinedload(UserRole.role),
                    selectinload(User.state),
                )
                .where(User.user_id.in_(user_ids))
            )
        ).scalars().all()
        users_by_id = {u.user_id: u for u in users}

    missing_emails = [
        b.email.strip().lower()
        for b in bl_rows
        if b.user_id is None or b.user_id not in users_by_id
    ]
    reqs_by_email: dict[str, RegistrationRequest] = {}
    if missing_emails:
        reqs = (
            await db.execute(
                select(RegistrationRequest)
                .where(func.lower(RegistrationRequest.email).in_(missing_emails))
                .order_by(RegistrationRequest.created_at.desc())
            )
        ).scalars().all()
        for req in reqs:
            key = req.email.strip().lower()
            if key not in reqs_by_email:
                reqs_by_email[key] = req

    items: list[RegistrationRequestItem] = []
    for bl in bl_rows:
        user = users_by_id.get(bl.user_id) if bl.user_id is not None else None
        if user:
            item = user_to_item(user, blacklist_entry=bl)
            item.created_at = bl.blacklisted_at
        else:
            req = reqs_by_email.get(bl.email.strip().lower())
            if req:
                item = request_to_item(req)
                item.blacklist_id = bl.id
                item.status = "blacklisted"
                item.reason_for_rejection = bl.reason
                item.phone_number = bl.phone_number or item.phone_number
                item.created_at = bl.blacklisted_at
            else:
                item = RegistrationRequestItem(
                    blacklist_id=bl.id,
                    user_id=bl.user_id,
                    status="blacklisted",
                    email=bl.email,
                    phone_number=bl.phone_number,
                    reason_for_rejection=bl.reason,
                    created_at=bl.blacklisted_at,
                )
        if state_id is not None and item.state_id != state_id:
            continue
        if source and (item.submission_source or "").lower() != source.lower():
            continue
        if not search or matches_search(item, search):
            items.append(item)
    return items


def sort_items(
    items: list[RegistrationRequestItem],
    sort_by: str,
    sort_order: str,
) -> list[RegistrationRequestItem]:
    reverse = sort_order == "desc"
    if sort_by == "name":
        return sorted(items, key=lambda x: (x.name or "").lower(), reverse=reverse)
    if sort_by == "approved_at":
        return sorted(
            items,
            key=lambda x: (
                x.reviewed_at.timestamp()
                if x.reviewed_at
                else (x.created_at.timestamp() if x.created_at else 0)
            ),
            reverse=reverse,
        )
    return sorted(
        items,
        key=lambda x: x.created_at.timestamp() if x.created_at else 0,
        reverse=reverse,
    )


def mask_email(email: str) -> str:
    """Mask email for list/preview responses (e.g. s***@gmail.com)."""
    parts = (email or "").split("@", 1)
    if len(parts) != 2:
        return "***"
    local, domain = parts
    visible = local[0] if local else ""
    return f"{visible}***@{domain}"


def mask_phone(phone: str | None) -> str | None:
    """Mask phone number for list responses (e.g. ******3210)."""
    if not phone:
        return None
    cleaned = str(phone).strip()
    if len(cleaned) <= 4:
        return "*" * len(cleaned)
    return ("*" * (len(cleaned) - 4)) + cleaned[-4:]


def mask_item_pii(item: RegistrationRequestItem) -> RegistrationRequestItem:
    item.email = mask_email(item.email)
    item.phone_number = mask_phone(item.phone_number)
    return item


async def get_next_membership_id(db: AsyncSession, approved_date: datetime) -> str:
    """Generate a sequential membership ID like EC-2026-0001."""
    prefix = f"EC-{approved_date.year}-"
    existing_ids = (
        await db.execute(
            select(User.membership_id).where(User.membership_id.like(f"{prefix}%"))
        )
    ).scalars().all()
    max_seq = 0
    for mid in existing_ids:
        if not mid:
            continue
        suffix = mid[len(prefix):]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    return f"{prefix}{max_seq + 1:04d}"


def log_activity(
    db: AsyncSession,
    admin: User,
    module: str,
    action_type: str,
    target_type: str,
    target_id: int | None,
    target_user_id: int | None = None,
    target_label: str | None = None,
    requested_fields: list[str] | None = None,
    reason: str | None = None,
    details: dict | None = None,
    severity: str = "info",
    status: str = "success",
) -> None:
    stage_activity_log(
        db=db,
        actor_user=admin,
        module=module,
        action_type=action_type,
        target_type=target_type,
        target_id=target_id,
        target_user_id=target_user_id,
        target_label=target_label,
        requested_fields=requested_fields,
        reason=reason,
        details=details,
        severity=severity,
        status=status,
    )
