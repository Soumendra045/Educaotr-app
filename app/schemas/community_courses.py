from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class AdminCourseGenerateRequest(BaseModel):
    topic: str = Field(..., min_length=3, max_length=255)
    category_tag: str = Field("Educator Development", max_length=150)
    provider_name: str = Field("EduSkills", max_length=150)
    level: str = Field("beginner", description="beginner | intermediate | advanced")
    duration_hours: float = Field(4.0, ge=1.0, le=20.0, description="Target duration (recommended 4 to 6 hours)")
    reference_notes: Optional[str] = Field(
        None,
        description="Optional context, syllabus bullets, or reference links to guide generation.",
    )
    include_quiz: bool = True
    quiz_question_count: int = Field(15, ge=5, le=30)
    certificate_name: Optional[str] = None
    thumbnail_url: Optional[str] = None
    external_url: Optional[str] = None


class AdminCourseCreateRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    short_description: Optional[str] = None
    overview: Optional[str] = None
    category_tag: Optional[str] = None
    provider_name: str = "EduSkills"
    thumbnail_url: Optional[str] = None
    level: str = "beginner"
    duration_hours: float = Field(4.0, ge=0.5, le=40.0)
    duration_label: Optional[str] = None
    learning_outcomes: Optional[List[str]] = None
    skills: Optional[List[str]] = None
    certificate_name: Optional[str] = None
    external_url: Optional[str] = None
    is_published: bool = False


class AdminCourseUpdateRequest(BaseModel):
    title: Optional[str] = None
    short_description: Optional[str] = None
    overview: Optional[str] = None
    category_tag: Optional[str] = None
    provider_name: Optional[str] = None
    thumbnail_url: Optional[str] = None
    level: Optional[str] = None
    duration_hours: Optional[float] = None
    duration_label: Optional[str] = None
    learning_outcomes: Optional[List[str]] = None
    skills: Optional[List[str]] = None
    certificate_name: Optional[str] = None
    external_url: Optional[str] = None
    is_published: Optional[bool] = None


class AdminModuleCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = None
    duration_minutes: int = Field(60, ge=5, le=600)
    sort_order: Optional[int] = None


class AdminLessonCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    content_type: str = "article"  # article | video | pdf | link
    content_text: Optional[str] = None
    educator_tip: Optional[str] = None
    key_takeaways: Optional[List[str]] = None
    content_url: Optional[str] = None
    duration_minutes: int = Field(15, ge=1, le=240)
    sort_order: Optional[int] = None


class AdminLessonUpdateRequest(BaseModel):
    title: Optional[str] = None
    content_type: Optional[str] = None
    content_text: Optional[str] = None
    educator_tip: Optional[str] = None
    key_takeaways: Optional[List[str]] = None
    content_url: Optional[str] = None
    duration_minutes: Optional[int] = None
    sort_order: Optional[int] = None


class LessonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    lesson_id: int
    module_id: int
    title: str
    content_type: str
    content_text: Optional[str] = None
    educator_tip: Optional[str] = None
    key_takeaways: Optional[List[str]] = None
    content_url: Optional[str] = None
    video_status: str = "none"
    video_error: Optional[str] = None
    duration_minutes: int
    sort_order: int
    is_completed: bool = False


class AdminQuizQuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    question_id: int
    module_id: Optional[int] = None
    question_text: str
    options: List[str]
    correct_option_index: int
    explanation: Optional[str] = None
    sort_order: int


class ModuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    module_id: int
    course_id: int
    title: str
    description: Optional[str] = None
    duration_minutes: int
    sort_order: int
    lessons: List[LessonResponse] = []
    questions: List[AdminQuizQuestionResponse] = []


class MemberQuizQuestionResponse(BaseModel):
    question_id: int
    question_text: str
    options: List[str]
    sort_order: int


class CommunityCourseSummary(BaseModel):
    course_id: int
    course_source: str = "community"
    title: str
    slug: str
    short_description: Optional[str] = None
    category_tag: Optional[str] = None
    provider_name: str
    thumbnail_url: Optional[str] = None
    level: str
    duration_hours: float
    duration_label: str
    certificate_name: Optional[str] = None
    generated_by_ai: bool = False
    ai_model: Optional[str] = None
    is_published: bool
    modules_count: int = 0
    lessons_count: int = 0
    questions_count: int = 0
    is_enrolled: bool = False
    is_wishlisted: bool = False
    progress_percent: int = 0
    created_at: datetime
    updated_at: datetime


class AdminCourseDetailResponse(CommunityCourseSummary):
    overview: Optional[str] = None
    learning_outcomes: List[str] = []
    skills: List[str] = []
    external_url: Optional[str] = None
    modules: List[ModuleResponse] = []
    questions: List[AdminQuizQuestionResponse] = []


class MemberCourseDetailResponse(CommunityCourseSummary):
    overview: Optional[str] = None
    learning_outcomes: List[str] = []
    skills: List[str] = []
    external_url: Optional[str] = None
    enrollment_id: Optional[int] = None
    enrollment_status: Optional[str] = None
    assessment_status: Optional[str] = None
    assessment_score: Optional[float] = None
    grade: Optional[str] = None
    completed_lesson_ids: List[int] = []
    modules: List[ModuleResponse] = []


class QuizAnswerItem(BaseModel):
    question_id: int
    selected_option_index: int = Field(..., ge=0, le=3)


class CommunityQuizSubmitRequest(BaseModel):
    answers: List[QuizAnswerItem]
