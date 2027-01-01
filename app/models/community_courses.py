from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.db.session import Base


class CommunityCourse(Base):
    """Educator Community-owned courses (created manually or generated with Gemini)."""

    __tablename__ = "community_courses"

    course_id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(255), nullable=False)
    slug = Column(String(255), unique=True, nullable=False, index=True)
    short_description = Column(String(500), nullable=True)
    overview = Column(Text, nullable=True)
    category_tag = Column(String(150), nullable=True, index=True)
    provider_name = Column(String(150), nullable=False, default="EduSkills")
    thumbnail_url = Column(String(500), nullable=True)
    level = Column(
        Enum("beginner", "intermediate", "advanced", name="community_course_level_enum"),
        nullable=False,
        default="beginner",
        index=True,
    )
    duration_hours = Column(Float, nullable=False, default=4.0)
    duration_label = Column(String(50), nullable=False, default="4 hours")
    learning_outcomes = Column(JSON, nullable=True)
    skills = Column(JSON, nullable=True)
    certificate_name = Column(String(255), nullable=True)
    external_url = Column(String(500), nullable=True)

    generated_by_ai = Column(Boolean, default=False, nullable=False)
    ai_model = Column(String(100), nullable=True)

    is_published = Column(Boolean, default=False, nullable=False, index=True)
    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    created_by_user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    modules = relationship(
        "CommunityCourseModule",
        back_populates="course",
        cascade="all, delete-orphan",
        order_by="CommunityCourseModule.sort_order.asc()",
    )
    questions = relationship(
        "CommunityCourseQuestion",
        back_populates="course",
        cascade="all, delete-orphan",
        order_by="CommunityCourseQuestion.sort_order.asc()",
    )


class CommunityCourseModule(Base):
    """Module/chapter inside a community course."""

    __tablename__ = "community_course_modules"

    module_id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(
        Integer,
        ForeignKey("community_courses.course_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    duration_minutes = Column(Integer, nullable=False, default=60)
    sort_order = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    course = relationship("CommunityCourse", back_populates="modules")
    lessons = relationship(
        "CommunityCourseLesson",
        back_populates="module",
        cascade="all, delete-orphan",
        order_by="CommunityCourseLesson.sort_order.asc()",
    )


class CommunityCourseLesson(Base):
    """Individual lesson inside a community course module."""

    __tablename__ = "community_course_lessons"

    lesson_id = Column(Integer, primary_key=True, autoincrement=True)
    module_id = Column(
        Integer,
        ForeignKey("community_course_modules.module_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(String(255), nullable=False)
    content_type = Column(
        Enum("article", "video", "pdf", "link", name="community_lesson_type_enum"),
        nullable=False,
        default="article",
    )
    content_text = Column(Text, nullable=True)
    educator_tip = Column(Text, nullable=True)
    key_takeaways = Column(JSON, nullable=True)
    content_url = Column(String(500), nullable=True)
    video_status = Column(String(20), nullable=False, default="none", index=True)
    video_error = Column(Text, nullable=True)
    duration_minutes = Column(Integer, nullable=False, default=15)
    sort_order = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    module = relationship("CommunityCourseModule", back_populates="lessons")


class CommunityCourseQuestion(Base):
    """Quiz MCQ question for a community course."""

    __tablename__ = "community_course_questions"

    question_id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(
        Integer,
        ForeignKey("community_courses.course_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # NULL = final course assessment; non-NULL = 3-question quick check for that module
    module_id = Column(
        Integer,
        ForeignKey("community_course_modules.module_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    question_text = Column(Text, nullable=False)
    options = Column(JSON, nullable=False)  # list[str] of 4 options
    correct_option_index = Column(Integer, nullable=False)  # 0-3
    explanation = Column(Text, nullable=True)
    sort_order = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    course = relationship("CommunityCourse", back_populates="questions")


class CommunityCourseAssessmentQuestion(Base):
    """Dedicated final assessment question bank (100-120 MCQs per community or corporate course)."""

    __tablename__ = "community_course_assessment_questions"
    __table_args__ = (
        Index("ix_assessment_q_source_course", "course_source", "course_id"),
    )

    question_id = Column(Integer, primary_key=True, autoincrement=True)
    course_source = Column(String(20), nullable=False, default="community", index=True)  # community | corporate
    course_id = Column(Integer, nullable=False, index=True)
    module_id = Column(Integer, nullable=True, index=True)
    question_text = Column(Text, nullable=False)
    options = Column(JSON, nullable=False)  # list[str] of 4 options
    correct_option_index = Column(Integer, nullable=False)  # 0-3
    explanation = Column(Text, nullable=True)
    difficulty = Column(String(16), nullable=False, default="medium")  # easy | medium | hard
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CommunityCourseQuizAttempt(Base):
    """Per-learner exam attempt locking the exact random subset (e.g. 50) of bank questions."""

    __tablename__ = "community_course_quiz_attempts"
    __table_args__ = (
        Index("ix_quiz_attempt_user_source_course", "user_id", "course_source", "course_id"),
    )

    attempt_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    course_source = Column(String(20), nullable=False, default="community", index=True)  # community | corporate
    course_id = Column(Integer, nullable=False, index=True)
    assigned_question_ids = Column(JSON, nullable=False)  # list[int]
    answers = Column(JSON, nullable=True)  # dict[str, int]
    score = Column(Numeric(5, 2), nullable=True)
    total = Column(Integer, nullable=False, default=50)
    passed = Column(Boolean, nullable=True)
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    submitted_at = Column(DateTime, nullable=True)


class AIUsageLog(Base):
    """Token usage and estimated USD cost per Gemini API call."""

    __tablename__ = "ai_usage_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    course_id = Column(
        Integer,
        ForeignKey("community_courses.course_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    purpose = Column(String(64), nullable=False, index=True)
    model = Column(String(100), nullable=False)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    input_cost_usd = Column(Numeric(12, 8), nullable=False, default=0)
    output_cost_usd = Column(Numeric(12, 8), nullable=False, default=0)
    total_cost_usd = Column(Numeric(12, 8), nullable=False, default=0)
    latency_ms = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="success")
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
