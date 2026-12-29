from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.security import JWTError, decode_verification_token
from app.db.session import get_async_db
from app.models.system import UserRole
from app.models.users import User
from app.services.activity_log_service import set_current_actor


def _extract_token(request: Request) -> str | None:
    """Extract JWT from Authorization Bearer header (mobile) or HttpOnly cookie (web)."""
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    return request.cookies.get(settings.ACCESS_TOKEN_COOKIE_NAME)


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_async_db),
) -> User:
    token = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    try:
        payload = decode_verification_token(token)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )

    user_id = payload.get("user_id")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload.",
        )

    stmt = (
        select(User)
        .options(
            selectinload(User.profile),
            selectinload(User.user_roles).joinedload(UserRole.role),
        )
        .where(User.user_id == user_id)
        .limit(1)
    )
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
        )

    if user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    set_current_actor(user)
    return user


async def require_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    if "admin" not in [r.role.role_name for r in current_user.user_roles]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return current_user
