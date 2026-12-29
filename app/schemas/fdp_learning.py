from typing import List, Optional

from pydantic import BaseModel, Field


class CourseReviewRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5, description="Rating between 1 and 5")
    comment: Optional[str] = Field(None, description="Optional written review")


class FacultyCourseUploadItem(BaseModel):
    course_id: int
    course_name: Optional[str] = None
    text: Optional[str] = None
    file: Optional[str] = None


class FacultyCertificateUploadRequest(BaseModel):
    enrollment_id: Optional[int] = None
    data: List[FacultyCourseUploadItem]


class FacultyAssessmentAnswerItem(BaseModel):
    question_id: int
    choices: List[str] = Field(default_factory=list)


class FacultyAssessmentSubmitRequest(BaseModel):
    enrollment_id: Optional[int] = None
    status: int = 1
    data: List[FacultyAssessmentAnswerItem] = Field(default_factory=list)
