from sqlalchemy import Boolean, Column, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.db.session import Base


class FacultyLearningEnrollment(Base):
    __tablename__ = "faculty_learning_enrollments"

    enrollment_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    domain_id = Column(Integer, nullable=False, index=True)
    course_source = Column(String(32), nullable=False, default="corporate", index=True)

    status = Column(
        Enum("not_started", "in_progress", "completed", name="faculty_learning_status_enum"),
        nullable=False,
        default="not_started",
    )
    progress_percent = Column(Integer, nullable=False, default=0)
    hours_spent = Column(Float, nullable=False, default=0.0)
    completed_step_ids = Column(Text, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    verification_status = Column(
        Enum("pending", "submitted", "verified", "rejected", "not completed", name="faculty_cert_verification_enum"),
        nullable=False,
        default="not completed",
    )
    verification_completed = Column(Boolean, nullable=False, default=False)

    assessment_status = Column(
        Enum("locked", "unlocked", "passed", "failed", name="faculty_assessment_status_enum"),
        nullable=False,
        default="locked",
    )
    assessment_score = Column(Float, nullable=True)
    grade = Column(String(45), nullable=True)
    assessment_attempts = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())


class FacultyCourseReview(Base):
    __tablename__ = "faculty_course_reviews"

    review_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    domain_id = Column(Integer, nullable=False, index=True)
    enrollment_id = Column(Integer, nullable=True, index=True)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())


class FacultyCourseCompletion(Base):
    __tablename__ = "faculty_course_completions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    enrollment_id = Column(
        Integer,
        ForeignKey("faculty_learning_enrollments.enrollment_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    domain_id = Column(Integer, nullable=False, index=True)
    course_id = Column(Integer, nullable=False, index=True)
    is_verified = Column(
        Enum("1", "0", name="faculty_course_is_verified_enum"),
        nullable=True,
        default="0",
    )
    verify_key = Column(Text, nullable=True)
    verify_url = Column(String(500), nullable=True)
    verify_type = Column(
        Enum("1", "0", "2", name="faculty_course_verify_type_enum"),
        nullable=True,
        default="0",
    )
    verify_date = Column(DateTime, nullable=True)
    last_update = Column(DateTime, nullable=True, default=func.now(), onupdate=func.now())
    reason = Column(String(250), nullable=True)


class FacultyCourseWishlist(Base):
    __tablename__ = "faculty_course_wishlist"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "course_source",
            "domain_id",
            name="uq_faculty_wishlist_user_source_domain",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    domain_id = Column(Integer, nullable=False, index=True)
    course_source = Column(String(32), nullable=False, default="corporate", index=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)
