"""Centralized async activity logging service capturing actor, target, device, IP, and request context."""

import ipaddress
import logging
import re
import uuid
from contextvars import ContextVar
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import AsyncSessionLocal
from app.models.system import ActivityLog, UserRole
from app.models.users import User

logger = logging.getLogger(__name__)

_request_ctx_var: ContextVar[dict[str, Any] | None] = ContextVar("activity_request_ctx", default=None)
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$|^[0-9A-Fa-f]{12}$")


def init_request_context(request: Request) -> dict[str, Any]:
    ctx = extract_client_context(request)
    ctx["actor_user_id"] = None
    ctx["actor_snapshot"] = None
    ctx["audited"] = False
    _request_ctx_var.set(ctx)
    return ctx


def get_request_context() -> dict[str, Any]:
    return _request_ctx_var.get() or {}


def clear_request_context() -> None:
    _request_ctx_var.set(None)


def set_current_actor(user: User) -> None:
    ctx = _request_ctx_var.get()
    if ctx is None:
        return
    roles = list(getattr(user, "roles", None) or [])
    profile = getattr(user, "profile", None)
    phone = (profile.phone_number or profile.whatsapp_number) if profile is not None else None
    ctx["actor_user_id"] = user.user_id
    ctx["actor_snapshot"] = {
        "actor_user_id": user.user_id,
        "actor_type": "admin" if "admin" in roles else (roles[0] if roles else "member"),
        "actor_name": user.name,
        "actor_email": user.email,
        "actor_phone": phone,
        "actor_roles": roles,
    }


def mark_request_audited() -> None:
    ctx = _request_ctx_var.get()
    if ctx is not None:
        ctx["audited"] = True


def is_request_audited() -> bool:
    ctx = _request_ctx_var.get()
    return bool(ctx and ctx.get("audited"))


def normalize_mac_address(raw_mac: str | None) -> str | None:
    if not raw_mac or not isinstance(raw_mac, str):
        return None
    cleaned = raw_mac.strip()
    if not _MAC_RE.match(cleaned):
        return None
    hex_only = re.sub(r"[:-]", "", cleaned).upper()
    return ":".join(hex_only[i : i + 2] for i in range(0, 12, 2))


def _validated_ip(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.strip().split(",")[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _parse_user_agent(ua: str, platform_hint: str | None = None) -> dict[str, str]:
    lower = (ua or "").lower()

    if any(k in lower for k in ("bot", "crawler", "curl", "python-requests", "httpx", "postman")):
        device_type = "API / Script"
    elif "ipad" in lower or "tablet" in lower:
        device_type = "Tablet"
    elif "mobile" in lower or "iphone" in lower or ("android" in lower and "mobile" in lower):
        device_type = "Mobile"
    elif ua:
        device_type = "Desktop"
    else:
        device_type = "Unknown"

    if platform_hint and platform_hint.strip():
        os_name = platform_hint.strip().strip('"')[:100]
    elif "windows" in lower:
        os_name = "Windows"
    elif "mac os x" in lower or "macintosh" in lower:
        os_name = "macOS"
    elif "android" in lower:
        os_name = "Android"
    elif "iphone" in lower or "ipad" in lower or "ios" in lower:
        os_name = "iOS"
    elif "linux" in lower:
        os_name = "Linux"
    else:
        os_name = "Unknown"

    if "edg/" in lower or "edge/" in lower:
        browser_name = "Microsoft Edge"
    elif "opr/" in lower or "opera" in lower:
        browser_name = "Opera"
    elif "chrome/" in lower and "chromium" not in lower:
        browser_name = "Google Chrome"
    elif "firefox/" in lower:
        browser_name = "Mozilla Firefox"
    elif "safari/" in lower and "chrome/" not in lower:
        browser_name = "Safari"
    elif any(k in lower for k in ("curl", "python", "httpx", "postman")):
        browser_name = "HTTP Client"
    else:
        browser_name = "Unknown"

    return {
        "device_type": device_type,
        "os_name": os_name,
        "browser_name": browser_name,
    }


def extract_client_context(request: Request | None) -> dict[str, Any]:
    if request is None:
        return {
            "ip_address": None,
            "client_reported_public_ip": None,
            "mac_address": None,
            "device_id": None,
            "device_type": "Unknown",
            "os_name": "Unknown",
            "browser_name": "Unknown",
            "device_name": None,
            "user_agent": None,
            "http_method": None,
            "endpoint_path": None,
            "request_id": uuid.uuid4().hex,
        }

    headers = request.headers
    ua = headers.get("user-agent", "")
    platform_hint = headers.get("sec-ch-ua-platform")
    parsed = _parse_user_agent(ua, platform_hint)

    forwarded_for = headers.get("x-forwarded-for") or headers.get("x-real-ip")
    client_host = request.client.host if request.client else None
    ip_address = _validated_ip(forwarded_for) or _validated_ip(client_host)
    reported_public_ip = _validated_ip(headers.get("x-client-public-ip"))
    mac_address = normalize_mac_address(headers.get("x-mac-address"))
    device_id = (headers.get("x-device-id") or "").strip()[:128] or None
    device_name = (headers.get("x-device-name") or "").strip()[:255] or None
    if not device_name:
        device_name = f"{parsed['device_type']} • {parsed['os_name']} • {parsed['browser_name']}"

    request_id = (headers.get("x-request-id") or "").strip()[:64] or uuid.uuid4().hex

    return {
        "ip_address": ip_address,
        "client_reported_public_ip": reported_public_ip,
        "mac_address": mac_address,
        "device_id": device_id,
        "device_type": parsed["device_type"],
        "os_name": parsed["os_name"],
        "browser_name": parsed["browser_name"],
        "device_name": device_name,
        "user_agent": ua[:1000] if ua else None,
        "http_method": request.method,
        "endpoint_path": request.url.path[:255],
        "request_id": request_id,
    }


def _actor_snapshot_from_user(actor_user: User | None) -> dict[str, Any]:
    if actor_user is not None:
        roles = list(getattr(actor_user, "roles", None) or [])
        profile = getattr(actor_user, "profile", None)
        phone = (profile.phone_number or profile.whatsapp_number) if profile is not None else None
        return {
            "actor_user_id": actor_user.user_id,
            "actor_type": "admin" if "admin" in roles else (roles[0] if roles else "member"),
            "actor_name": actor_user.name,
            "actor_email": actor_user.email,
            "actor_phone": phone,
            "actor_roles": roles,
        }

    ctx_snapshot = get_request_context().get("actor_snapshot")
    if ctx_snapshot:
        return ctx_snapshot

    return {
        "actor_user_id": None,
        "actor_type": "system",
        "actor_name": None,
        "actor_email": None,
        "actor_phone": None,
        "actor_roles": [],
    }


def stage_activity_log(
    db: AsyncSession,
    *,
    actor_user: User | None,
    module: str,
    action_type: str,
    target_type: str | None = None,
    target_id: int | None = None,
    target_user_id: int | None = None,
    target_label: str | None = None,
    requested_fields: list[str] | None = None,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    severity: str = "info",
    status: str = "success",
) -> ActivityLog:
    """Stage a full ActivityLog row on the active transaction (committed with the endpoint)."""
    mark_request_audited()
    ctx = get_request_context()
    actor = _actor_snapshot_from_user(actor_user)

    entry = ActivityLog(
        actor_user_id=actor["actor_user_id"],
        actor_type=actor["actor_type"],
        actor_name=actor["actor_name"],
        actor_email=actor["actor_email"],
        actor_phone=actor["actor_phone"],
        actor_roles=actor["actor_roles"],
        module=module,
        action_type=action_type,
        severity=severity,
        status=status,
        target_type=target_type,
        target_id=target_id,
        target_user_id=target_user_id,
        target_label=target_label,
        requested_fields=requested_fields,
        reason=reason,
        details=details,
        ip_address=ctx.get("ip_address"),
        client_reported_public_ip=ctx.get("client_reported_public_ip"),
        mac_address=ctx.get("mac_address"),
        device_id=ctx.get("device_id"),
        device_type=ctx.get("device_type"),
        os_name=ctx.get("os_name"),
        browser_name=ctx.get("browser_name"),
        device_name=ctx.get("device_name"),
        user_agent=ctx.get("user_agent"),
        http_method=ctx.get("http_method"),
        endpoint_path=ctx.get("endpoint_path"),
        request_id=ctx.get("request_id"),
    )
    db.add(entry)
    return entry


async def write_activity_log_isolated(
    *,
    module: str,
    action_type: str,
    target_type: str | None = None,
    target_id: int | None = None,
    target_user_id: int | None = None,
    target_label: str | None = None,
    requested_fields: list[str] | None = None,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    severity: str = "info",
    status: str = "success",
) -> None:
    """Persist an ActivityLog row in its own session (used by middleware for reads/exports)."""
    ctx = get_request_context()
    actor = _actor_snapshot_from_user(None)
    actor_user_id = ctx.get("actor_user_id")

    try:
        async with AsyncSessionLocal() as session:
            if actor["actor_user_id"] is None and actor_user_id is not None:
                user = (
                    await session.execute(
                        select(User)
                        .options(
                            selectinload(User.profile),
                            selectinload(User.user_roles).joinedload(UserRole.role),
                        )
                        .where(User.user_id == actor_user_id)
                    )
                ).scalar_one_or_none()
                if user:
                    actor = _actor_snapshot_from_user(user)

            entry = ActivityLog(
                actor_user_id=actor["actor_user_id"],
                actor_type=actor["actor_type"],
                actor_name=actor["actor_name"],
                actor_email=actor["actor_email"],
                actor_phone=actor["actor_phone"],
                actor_roles=actor["actor_roles"],
                module=module,
                action_type=action_type,
                severity=severity,
                status=status,
                target_type=target_type,
                target_id=target_id,
                target_user_id=target_user_id,
                target_label=target_label,
                requested_fields=requested_fields,
                reason=reason,
                details=details,
                ip_address=ctx.get("ip_address"),
                client_reported_public_ip=ctx.get("client_reported_public_ip"),
                mac_address=ctx.get("mac_address"),
                device_id=ctx.get("device_id"),
                device_type=ctx.get("device_type"),
                os_name=ctx.get("os_name"),
                browser_name=ctx.get("browser_name"),
                device_name=ctx.get("device_name"),
                user_agent=ctx.get("user_agent"),
                http_method=ctx.get("http_method"),
                endpoint_path=ctx.get("endpoint_path"),
                request_id=ctx.get("request_id"),
            )
            session.add(entry)
            await session.commit()
    except Exception as exc:
        logger.error("[ActivityLog] Failed to persist isolated audit entry: %s", exc)
