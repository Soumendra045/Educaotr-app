import secrets
import string
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import RequestStatus
from app.models.fdp_learning import FacultyLearningEnrollment
from app.models.member import (
    Notification,
    PointTransaction,
)
from app.models.users import RegistrationRequest, User
from app.schemas.member import (
    ActionItem,
    ActivityItem,
    DashboardUserSummary,
    LearningSpotlight,
    MemberDashboardResponse,
    PointRule,
    PointsSummary,
    ReferralEarnCard,
)

REFERRAL_APPROVED_POINTS = 100

POINT_RULES: list[PointRule] = [
    PointRule(
        action_type="referral_approved",
        label="Peer Referral Approved",
        points=REFERRAL_APPROVED_POINTS,
        description="Earn +100 points when a peer you refer has their Educator Community membership approved.",
    ),
]


def _compute_initials(name: str | None) -> str:
    if not name:
        return "EC"
    parts = [p for p in name.strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    return parts[0][:2].upper()


def mask_email(email: str) -> str:
    """Return a lightly masked email for referral listings."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "*"
    else:
        masked_local = f"{local[:2]}{'*' * min(len(local) - 2, 5)}"
    return f"{masked_local}@{domain}"


def generate_referral_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "EDU" + "".join(secrets.choice(alphabet) for _ in range(length))


def build_referral_link(referral_code: str) -> str:
    base = settings.FRONTEND_URL.rstrip("/")
    return f"{base}/register?ref={referral_code}"


async def ensure_user_referral_code(db: AsyncSession, user: User) -> str:
    """Return user's referral code, generating and saving a unique one if missing."""
    if user.referral_code:
        return user.referral_code

    for _ in range(10):
        candidate = generate_referral_code()
        exists = (
            await db.execute(
                select(User.user_id).where(User.referral_code == candidate).limit(1)
            )
        ).scalar_one_or_none()
        if not exists:
            user.referral_code = candidate
            await db.flush()
            return candidate

    raise RuntimeError("Could not generate a unique referral code.")


async def create_notification(
    db: AsyncSession,
    *,
    user_id: int,
    title: str,
    message: str,
    notification_type: str = "system",
    action_url: Optional[str] = None,
) -> Notification:
    notif = Notification(
        user_id=user_id,
        title=title,
        message=message,
        type=notification_type,
        action_url=action_url,
    )
    db.add(notif)
    await db.flush()
    return notif


async def award_points(
    db: AsyncSession,
    *,
    user_id: int,
    action_type: str,
    points: int,
    description: str,
    reference_type: Optional[str] = None,
    reference_id: Optional[int] = None,
    notify_title: Optional[str] = None,
    notify_url: Optional[str] = None,
) -> Optional[PointTransaction]:
    """
    Idempotently award points to a user inside the current DB transaction.
    Returns the created PointTransaction, or None if already awarded for the same reference.
    """
    if reference_type is not None and reference_id is not None:
        existing = (
            await db.execute(
                select(PointTransaction.id)
                .where(
                    PointTransaction.action_type == action_type,
                    PointTransaction.reference_type == reference_type,
                    PointTransaction.reference_id == reference_id,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return None

    tx = PointTransaction(
        user_id=user_id,
        action_type=action_type,
        points=points,
        reference_type=reference_type,
        reference_id=reference_id,
        description=description,
    )
    try:
        async with db.begin_nested():
            db.add(tx)
            await db.flush()
    except IntegrityError:
        return None

    if notify_title:
        await create_notification(
            db,
            user_id=user_id,
            title=notify_title,
            message=description,
            notification_type="points",
            action_url=notify_url or "/points",
        )

    return tx


async def get_user_total_points(db: AsyncSession, user_id: int) -> int:
    total = (
        await db.execute(
            select(func.coalesce(func.sum(PointTransaction.points), 0)).where(
                PointTransaction.user_id == user_id
            )
        )
    ).scalar_one()
    return int(total or 0)


async def get_unread_notifications_count(db: AsyncSession, user_id: int) -> int:
    count = (
        await db.execute(
            select(func.count(Notification.id)).where(
                Notification.user_id == user_id,
                Notification.is_read.is_(False),
            )
        )
    ).scalar_one()
    return int(count or 0)


async def get_member_dashboard_data(
    db: AsyncSession,
    user: User,
) -> MemberDashboardResponse:
    referral_code = await ensure_user_referral_code(db, user)
    referral_link = build_referral_link(referral_code)

    total_points = await get_user_total_points(db, user.user_id)
    unread_count = await get_unread_notifications_count(db, user.user_id)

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

    enrollments = (
        await db.execute(
            select(FacultyLearningEnrollment)
            .where(FacultyLearningEnrollment.user_id == user.user_id)
            .order_by(FacultyLearningEnrollment.updated_at.desc())
        )
    ).scalars().all()

    needs_action: list[ActionItem] = []
    if not enrollments:
        needs_action.append(
            ActionItem(
                id="explore_courses",
                title="Explore Educator Learning Courses",
                description="Browse curated courses and professional development modules designed for educators.",
                cta_label="Browse courses",
                cta_url="/learning",
            )
        )
    else:
        in_progress = [e for e in enrollments if e.status != "completed"]
        if in_progress:
            needs_action.append(
                ActionItem(
                    id="continue_learning",
                    title="Continue Your Learning Journey",
                    description=f"You have {len(in_progress)} course(s) in progress. Keep building your skills.",
                    cta_label="My Learning",
                    cta_url="/my-learning",
                )
            )
        else:
            needs_action.append(
                ActionItem(
                    id="explore_more_courses",
                    title="Explore More Educator Courses",
                    description="You have completed your enrolled courses. Discover your next module.",
                    cta_label="Browse courses",
                    cta_url="/learning",
                )
            )

    helper_message = (
        f"Your first {REFERRAL_APPROVED_POINTS} points are one action away."
        if total_points == 0
        else f"You have earned {total_points} points so far. Refer a peer to earn more."
    )

    # Recent activity built dynamically from points, enrollments, and membership approval
    activity_entries: list[ActivityItem] = []

    recent_points = (
        await db.execute(
            select(PointTransaction)
            .where(PointTransaction.user_id == user.user_id)
            .order_by(PointTransaction.created_at.desc())
            .limit(3)
        )
    ).scalars().all()
    for tx in recent_points:
        sign = "+" if tx.points >= 0 else ""
        activity_entries.append(
            ActivityItem(
                title=f"{sign}{tx.points} pts earned",
                message=tx.description,
                timestamp=tx.created_at,
                action_label="View points",
                action_url="/points",
            )
        )

    for enr in enrollments[:2]:
        if enr.status == "completed":
            activity_entries.append(
                ActivityItem(
                    title="Course completed",
                    message="You completed an educator learning course.",
                    timestamp=enr.completed_at or enr.updated_at,
                    action_label="My Learning",
                    action_url="/my-learning",
                )
            )
        else:
            activity_entries.append(
                ActivityItem(
                    title="Course enrolled",
                    message=f"Progress: {enr.progress_percent}% completed.",
                    timestamp=enr.updated_at or enr.created_at,
                    action_label="My Learning",
                    action_url="/my-learning",
                )
            )

    activity_entries.append(
        ActivityItem(
            title="Membership active",
            message="Welcome to the EduSkills Educator Community.",
            timestamp=user.approved_at or user.created_at,
            action_label="My Learning",
            action_url="/my-learning",
        )
    )

    # Keep newest first, max 5 items
    activity_entries.sort(
        key=lambda a: a.timestamp or datetime.min,
        reverse=True,
    )
    recent_activity = activity_entries[:5]

    return MemberDashboardResponse(
        user=DashboardUserSummary(
            user_id=user.user_id,
            name=user.name,
            email=user.email,
            initials=_compute_initials(user.name),
            membership_id=user.membership_id,
            referral_code=referral_code,
            referral_link=referral_link,
        ),
        needs_action=needs_action,
        spotlight=LearningSpotlight(
            badge="Learning Spotlight",
            title="Educator Professional Development & LMS",
            description=(
                "Enroll in self-paced courses, track your progress, and sharpen "
                "your academic & industry leadership skills."
            ),
            cta_label="Explore Catalog",
            cta_url="/learning",
        ),
        earn_points=[
            ReferralEarnCard(
                referral_code=referral_code,
                referral_link=referral_link,
                approved_referrals_count=approved_referrals_count,
            )
        ],
        points_summary=PointsSummary(
            total_points=total_points,
            helper_message=helper_message,
        ),
        recent_activity=recent_activity,
        unread_notifications_count=unread_count,
    )
