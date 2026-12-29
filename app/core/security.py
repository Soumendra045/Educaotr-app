import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from jose import JWTError, jwt

from app.core.config import settings


def hash_otp(otp: str) -> str:
    """Compute a deterministic HMAC-SHA256 hex digest (64 chars) for storing/matching OTPs."""
    return hmac.new(
        settings.JWT_SECRET.encode("utf-8"),
        otp.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_access_token(user_id: int, email: str, expires_minutes: int | None = None) -> str:
    """Create a signed JWT session token for an approved educator."""
    minutes = expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    now = datetime.now(timezone.utc)
    payload = {
        "user_id": user_id,
        "email": email,
        "jti": str(uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_verification_token(payload: dict[str, Any], expires_minutes: int = 30) -> str:
    """Create a short-lived signed JWT used for email/phone signup verification."""
    data = payload.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    data["exp"] = expire
    return jwt.encode(data, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_verification_token(token: str) -> dict[str, Any]:
    """Decode and validate a verification JWT. Raises JWTError if invalid or expired."""
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])


__all__ = [
    "JWTError",
    "create_access_token",
    "create_verification_token",
    "decode_verification_token",
    "hash_otp",
]
