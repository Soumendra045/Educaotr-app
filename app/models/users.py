from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import relationship, validates

from app.db.session import Base
from app.models.enums import GenderEnum, RequestStatus


class User(Base):
    """
    Approved educator accounts only.
    New registrations are stored in `registration_requests` until an admin approves them,
    at which point the row is promoted atomically into `users` and its linked tables.
    """

    __tablename__ = "users"

    user_id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    date_of_birth = Column(DateTime, nullable=True)
    gender = Column(Enum(GenderEnum), nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    is_email_verified = Column(Boolean, default=True, nullable=False)

    membership_id = Column(String(20), unique=True, nullable=True)
    referral_code = Column(String(20), unique=True, nullable=True, index=True)

    approved_at = Column(DateTime, nullable=True)
    approved_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)

    submission_source = Column(String(20), nullable=False, default="signup")
    submitted_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)

    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    deleted_at = Column(DateTime, nullable=True)
    deleted_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    deletion_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=func.now(), nullable=False)

    # Relationships
    profile = relationship("UserProfile", back_populates="user", uselist=False, cascade="all, delete-orphan")
    institutions = relationship("UserInstitution", back_populates="user", cascade="all, delete-orphan")
    user_roles = relationship("UserRole", back_populates="user", cascade="all, delete-orphan")
    otp_records = relationship("OTPVerification", back_populates="user", cascade="all, delete-orphan")
    state = relationship("States", foreign_keys=[state_id], lazy="joined")
    approved_by = relationship("User", remote_side=[user_id], foreign_keys=[approved_by_user_id])
    submitted_by = relationship("User", remote_side=[user_id], foreign_keys=[submitted_by_user_id])
    deleted_by = relationship("User", remote_side=[user_id], foreign_keys=[deleted_by_user_id])

    @property
    def roles(self) -> list[str]:
        return [ur.role.role_name for ur in self.user_roles] if self.user_roles else []

    @property
    def role(self) -> str:
        roles_list = self.roles
        if "admin" in roles_list:
            return "admin"
        return roles_list[0] if roles_list else "member"


class UserProfile(Base):
    __tablename__ = "user_profiles"

    profile_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, unique=True)
    profile_image = Column(String(500), nullable=True)
    phone_number = Column(String(20), unique=True, nullable=True)
    whatsapp_number = Column(String(20), nullable=True)
    working_address = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    experience_tier = Column(String(50), nullable=True)
    linkedin_profile = Column(Text, nullable=True)
    linkedin_verification_status = Column(String(20), nullable=True)
    personal_email = Column(String(255), nullable=True)
    why_you_want_to_join = Column(Text, nullable=True)
    where_did_you_hear_about_us = Column(String(255), nullable=True)

    # Privacy visibility flags
    show_phone_number = Column(Boolean, default=False, nullable=False)
    show_whatsapp_number = Column(Boolean, default=False, nullable=False)
    show_linkedin_profile = Column(Boolean, default=False, nullable=False)
    show_working_address = Column(Boolean, default=False, nullable=False)
    show_location = Column(Boolean, default=False, nullable=False)
    show_experience = Column(Boolean, default=False, nullable=False)

    profile_frame = Column(String(20), nullable=True, default=None)

    user = relationship("User", back_populates="profile")

    @validates("phone_number")
    def validate_phone_number(self, key, value):
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned if cleaned else None


class Institution(Base):
    __tablename__ = "institutions"

    institution_id = Column(Integer, primary_key=True, autoincrement=True)
    institution_name = Column(String(255), nullable=False)
    institution_domain = Column(String(255), nullable=True, index=True)
    institution_website = Column(String(255), nullable=True)
    institution_type = Column(String(100), nullable=True)  # e.g., University, College, School
    employee_count = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    educators = relationship("UserInstitution", back_populates="institution")


class UserInstitution(Base):
    __tablename__ = "user_institutions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    institution_id = Column(
        Integer,
        ForeignKey("institutions.institution_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    designation = Column(String(255), nullable=True)
    department = Column(String(255), nullable=True)
    employment_type = Column(String(100), nullable=True)
    start_date = Column(DateTime, nullable=True)
    end_date = Column(DateTime, nullable=True)
    is_current_institution = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="institutions")
    institution = relationship("Institution", back_populates="educators")


class RegistrationRequest(Base):
    """
    Staging table for educator registration applications.
    Rows stay here while `pending` or `rejected`.
    On admin approval, details are copied into `users`, `user_profiles`,
    `institutions` / `user_institutions`, and `user_roles` in one transaction,
    and this row is retained with `status = approved` and `approved_user_id`.
    """

    __tablename__ = "registration_requests"

    request_id = Column(Integer, primary_key=True, autoincrement=True)
    status = Column(Enum(RequestStatus), default=RequestStatus.pending, nullable=False, index=True)

    # Applicant core details
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False, index=True)  # not unique: rejected can re-apply
    is_email_verified = Column(Boolean, default=False, nullable=False)
    date_of_birth = Column(DateTime, nullable=True)
    gender = Column(Enum(GenderEnum), nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)

    # Profile details
    profile_image = Column(String(500), nullable=True)
    phone_number = Column(String(20), nullable=True)
    whatsapp_number = Column(String(20), nullable=True)
    working_address = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    experience_tier = Column(String(50), nullable=True)
    linkedin_profile = Column(Text, nullable=True)
    personal_email = Column(String(255), nullable=True)
    why_you_want_to_join = Column(Text, nullable=True)
    where_did_you_hear_about_us = Column(String(255), nullable=True)

    # Institution details (copied into `institutions` + `user_institutions` on approval)
    institution_name = Column(String(255), nullable=True)
    institution_domain = Column(String(255), nullable=True)
    institution_website = Column(String(255), nullable=True)
    institution_type = Column(String(100), nullable=True)
    designation = Column(String(255), nullable=True)
    department = Column(String(255), nullable=True)
    employment_type = Column(String(100), nullable=True)
    start_date = Column(DateTime, nullable=True)
    end_date = Column(DateTime, nullable=True)

    # Referral, source, and consent snapshot
    referred_by_code = Column(String(20), nullable=True)
    submission_source = Column(String(20), nullable=False, default="signup")
    submitted_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    consent_metadata = Column(JSON, nullable=True)

    # Review & audit fields
    reason_for_rejection = Column(Text, nullable=True)
    reviewed_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    approved_user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    resubmission_count = Column(Integer, default=0, nullable=False)

    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    deleted_at = Column(DateTime, nullable=True)
    deleted_by_user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    deletion_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=func.now(), nullable=False)

    # Relationships
    state = relationship("States", foreign_keys=[state_id], lazy="joined")
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_user_id])
    submitted_by = relationship("User", foreign_keys=[submitted_by_user_id])
    approved_user = relationship("User", foreign_keys=[approved_user_id])
    deleted_by = relationship("User", foreign_keys=[deleted_by_user_id])


class OTPVerification(Base):
    __tablename__ = "otp_verifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=True, index=True)
    identifier = Column(String(255), nullable=True, index=True)
    otp = Column(String(64), nullable=False)
    otp_type = Column(String(50), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    is_used = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="otp_records")
