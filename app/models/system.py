from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text, event, func
from sqlalchemy.orm import relationship

from app.db.session import Base


class Role(Base):
    __tablename__ = "roles"

    role_id = Column(Integer, primary_key=True, autoincrement=True)
    role_name = Column(String(100), unique=True, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    user_roles = relationship(
        "UserRole",
        back_populates="role",
        cascade="all, delete-orphan",
    )


class UserRole(Base):
    __tablename__ = "user_roles"

    user_role_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    role_id = Column(Integer, ForeignKey("roles.role_id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    user = relationship("User", back_populates="user_roles")
    role = relationship("Role", back_populates="user_roles")


class ActivityLog(Base):
    """Immutable append-only audit log capturing actor, target, device, IP, and request metadata."""

    __tablename__ = "activity_logs"

    log_id = Column(Integer, primary_key=True, autoincrement=True)

    # Actor snapshot ("Who")
    actor_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True, index=True)
    actor_type = Column(String(50), nullable=False, default="admin", index=True)
    actor_name = Column(String(255), nullable=True)
    actor_email = Column(String(255), nullable=True, index=True)
    actor_phone = Column(String(50), nullable=True)
    actor_roles = Column(JSON, nullable=True)

    # Action metadata ("What")
    module = Column(String(100), nullable=False, index=True)
    action_type = Column(String(100), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="info", index=True)
    status = Column(String(20), nullable=False, default="success", index=True)

    # Target snapshot ("On Whom / What Record")
    target_type = Column(String(100), nullable=True, index=True)
    target_id = Column(Integer, nullable=True, index=True)
    target_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True, index=True)
    target_label = Column(String(255), nullable=True)
    requested_fields = Column(JSON, nullable=True)
    reason = Column(Text, nullable=True)
    details = Column(JSON, nullable=True)

    # Device & Network context ("From Which Device")
    ip_address = Column(String(45), nullable=True, index=True)
    client_reported_public_ip = Column(String(45), nullable=True)
    mac_address = Column(String(64), nullable=True, index=True)
    device_id = Column(String(128), nullable=True, index=True)
    device_type = Column(String(50), nullable=True)
    os_name = Column(String(100), nullable=True)
    browser_name = Column(String(100), nullable=True)
    device_name = Column(String(255), nullable=True)
    user_agent = Column(Text, nullable=True)

    # Request correlation
    http_method = Column(String(16), nullable=True)
    endpoint_path = Column(String(255), nullable=True)
    request_id = Column(String(64), nullable=True, index=True)

    # Timestamp ("When" — UTC)
    created_at = Column(DateTime, default=func.now(), nullable=False, index=True)

    actor = relationship("User", foreign_keys=[actor_user_id])
    target_user = relationship("User", foreign_keys=[target_user_id])


def _immutable_activity_log(mapper, connection, target):
    raise ValueError("Activity logs are immutable and cannot be modified or deleted.")


event.listen(ActivityLog, "before_update", _immutable_activity_log)
event.listen(ActivityLog, "before_delete", _immutable_activity_log)
