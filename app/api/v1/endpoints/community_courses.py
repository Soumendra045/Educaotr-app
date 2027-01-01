import json
import random
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.session import get_async_db
from app.models.community_courses import (
    CommunityCourse,
    CommunityCourseAssessmentQuestion,
    CommunityCourseLesson,
    CommunityCourseModule,
    CommunityCourseQuestion,
    CommunityCourseQuizAttempt,
)
from app.models.fdp_learning import FacultyCourseWishlist, FacultyLearningEnrollment
from app.models.users import User
from app.schemas.community_courses import (
    CommunityCourseSummary,
    CommunityQuizSubmitRequest,
    LessonResponse,
    MemberCourseDetailResponse,
    MemberQuizQuestionResponse,
    ModuleResponse,
)
from app.services.s3 import generate_presigned_url

router = APIRouter()

COMMUNITY_SOURCE = "community"
QUIZ_PASS_PERCENTAGE = 10.0


def _parse_completed_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [int(x) for x in data]
    except (ValueError, TypeError):
        pass
    return []


def _grade_for_score(percentage: float) -> str:
    if percentage >= 90:
        return "O"
    if percentage >= 80:
        return "E"
    if percentage >= 70:
        return "A"
    if percentage >= 60:
        return "B"
    if percentage >= 50:
        return "C"
    return "F"


@router.get("", response_model=list[CommunityCourseSummary])
async def list_community_courses(
    search: str | None = Query(None),
    category: str | None = Query(None),
    level: str | None = Query(None),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    conditions = [
        CommunityCourse.is_deleted.is_(False),
        CommunityCourse.is_published.is_(True),
    ]
    if level:
        conditions.append(CommunityCourse.level == level.strip().lower())
    if category:
        conditions.append(CommunityCourse.category_tag.ilike(f"%{category.strip()}%"))
    if search and search.strip():
        term = f"%{search.strip()}%"
        conditions.append(
            or_(
                CommunityCourse.title.ilike(term),
                CommunityCourse.short_description.ilike(term),
                CommunityCourse.provider_name.ilike(term),
            )
        )

    courses = (
        await db.execute(
            select(CommunityCourse)
            .options(
                selectinload(CommunityCourse.modules).selectinload(CommunityCourseModule.lessons),
                selectinload(CommunityCourse.questions),
            )
            .where(*conditions)
            .order_by(CommunityCourse.created_at.desc())
        )
    ).scalars().all()

    enrollments = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalars().all()
    enroll_map = {e.domain_id: e for e in enrollments}

    wishlist_ids = set(
        (
            await db.execute(
                select(FacultyCourseWishlist.domain_id).where(
                    FacultyCourseWishlist.user_id == current_user.user_id,
                    FacultyCourseWishlist.course_source == COMMUNITY_SOURCE,
                )
            )
        ).scalars().all()
    )

    result: list[CommunityCourseSummary] = []
    for c in courses:
        enr = enroll_map.get(c.course_id)
        result.append(
            CommunityCourseSummary(
                course_id=c.course_id,
                course_source=COMMUNITY_SOURCE,
                title=c.title,
                slug=c.slug,
                short_description=c.short_description,
                category_tag=c.category_tag,
                provider_name=c.provider_name,
                thumbnail_url=(
                    generate_presigned_url(c.thumbnail_url, expiration=3600)
                    if c.thumbnail_url and c.thumbnail_url.startswith("community_courses/")
                    else c.thumbnail_url
                ),
                level=c.level,
                duration_hours=c.duration_hours,
                duration_label=c.duration_label,
                certificate_name=c.certificate_name,
                generated_by_ai=c.generated_by_ai,
                ai_model=c.ai_model,
                is_published=c.is_published,
                modules_count=len(c.modules),
                lessons_count=sum(len(m.lessons) for m in c.modules),
                questions_count=len(c.questions),
                is_enrolled=enr is not None,
                is_wishlisted=c.course_id in wishlist_ids,
                progress_percent=enr.progress_percent if enr else 0,
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
        )
    return result


@router.get("/{course_id}", response_model=MemberCourseDetailResponse)
async def get_community_course_detail(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    course = (
        await db.execute(
            select(CommunityCourse)
            .options(
                selectinload(CommunityCourse.modules).selectinload(CommunityCourseModule.lessons),
                selectinload(CommunityCourse.questions),
            )
            .where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
                CommunityCourse.is_published.is_(True),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    enr = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_id == course_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()

    is_wishlisted = (
        await db.execute(
            select(FacultyCourseWishlist.id).where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.domain_id == course_id,
                FacultyCourseWishlist.course_source == COMMUNITY_SOURCE,
            ).limit(1)
        )
    ).scalar_one_or_none() is not None

    completed_ids = _parse_completed_ids(enr.completed_step_ids) if enr else []
    completed_set = set(completed_ids)

    from app.schemas.community_courses import AdminQuizQuestionResponse

    mod_q_map: dict[int, list[AdminQuizQuestionResponse]] = {}
    final_q_count = 0
    for q in course.questions:
        if q.module_id is not None:
            mod_q_map.setdefault(q.module_id, []).append(AdminQuizQuestionResponse.model_validate(q))
        else:
            final_q_count += 1

    modules_resp: list[ModuleResponse] = []
    lessons_total = 0
    for mod in course.modules:
        lessons_resp: list[LessonResponse] = []
        for les in mod.lessons:
            lessons_total += 1
            lr = LessonResponse.model_validate(les)
            lr.is_completed = les.lesson_id in completed_set
            if lr.content_url and lr.content_url.startswith("community_courses/"):
                lr.content_url = generate_presigned_url(lr.content_url, expiration=3600)
            lessons_resp.append(lr)
        modules_resp.append(
            ModuleResponse(
                module_id=mod.module_id,
                course_id=mod.course_id,
                title=mod.title,
                description=mod.description,
                duration_minutes=mod.duration_minutes,
                sort_order=mod.sort_order,
                lessons=lessons_resp,
                questions=mod_q_map.get(mod.module_id, []),
            )
        )

    return MemberCourseDetailResponse(
        course_id=course.course_id,
        course_source=COMMUNITY_SOURCE,
        title=course.title,
        slug=course.slug,
        short_description=course.short_description,
        overview=course.overview,
        category_tag=course.category_tag,
        provider_name=course.provider_name,
        thumbnail_url=(
            generate_presigned_url(course.thumbnail_url, expiration=3600)
            if course.thumbnail_url and course.thumbnail_url.startswith("community_courses/")
            else course.thumbnail_url
        ),
        level=course.level,
        duration_hours=course.duration_hours,
        duration_label=course.duration_label,
        learning_outcomes=course.learning_outcomes or [],
        skills=course.skills or [],
        certificate_name=course.certificate_name,
        external_url=course.external_url,
        generated_by_ai=course.generated_by_ai,
        ai_model=course.ai_model,
        is_published=course.is_published,
        modules_count=len(modules_resp),
        lessons_count=lessons_total,
        questions_count=final_q_count,
        is_enrolled=enr is not None,
        is_wishlisted=is_wishlisted,
        progress_percent=enr.progress_percent if enr else 0,
        enrollment_id=enr.enrollment_id if enr else None,
        enrollment_status=enr.status if enr else None,
        assessment_status=enr.assessment_status if enr else None,
        assessment_score=enr.assessment_score if enr else None,
        grade=enr.grade if enr else None,
        completed_lesson_ids=completed_ids,
        created_at=course.created_at,
        updated_at=course.updated_at,
        modules=modules_resp,
    )


@router.post("/{course_id}/enroll", status_code=status.HTTP_200_OK)
async def enroll_community_course(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    course = (
        await db.execute(
            select(CommunityCourse).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
                CommunityCourse.is_published.is_(True),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    existing = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_id == course_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return {
            "message": "Already enrolled in this course.",
            "enrollment_id": existing.enrollment_id,
            "course_id": course_id,
            "course_source": COMMUNITY_SOURCE,
            "status": existing.status,
            "progress_percent": existing.progress_percent,
        }

    enr = FacultyLearningEnrollment(
        user_id=current_user.user_id,
        course_id=course_id,
        course_source=COMMUNITY_SOURCE,
        status="not_started",
        progress_percent=0,
        completed_step_ids=json.dumps([]),
        assessment_status="locked",
    )
    db.add(enr)
    await db.commit()
    await db.refresh(enr)

    return {
        "message": "Enrolled successfully.",
        "enrollment_id": enr.enrollment_id,
        "course_id": course_id,
        "course_source": COMMUNITY_SOURCE,
        "status": enr.status,
        "progress_percent": enr.progress_percent,
    }


@router.post("/{course_id}/lessons/{lesson_id}/complete", status_code=status.HTTP_200_OK)
async def complete_community_lesson(
    course_id: int,
    lesson_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    enr = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_id == course_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if not enr:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enroll in this course first.",
        )

    lesson_ids = list(
        (
            await db.execute(
                select(CommunityCourseLesson.lesson_id)
                .join(
                    CommunityCourseModule,
                    CommunityCourseModule.module_id == CommunityCourseLesson.module_id,
                )
                .where(CommunityCourseModule.course_id == course_id)
            )
        ).scalars().all()
    )
    if lesson_id not in lesson_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lesson not found in this course.")

    completed = set(_parse_completed_ids(enr.completed_step_ids))
    completed.add(lesson_id)
    total = len(lesson_ids) or 1
    percent = int(round((len(completed) / total) * 100))

    enr.completed_step_ids = json.dumps(sorted(completed))
    enr.progress_percent = min(percent, 100)
    if enr.progress_percent >= 100:
        enr.status = "completed"
        enr.completed_at = enr.completed_at or datetime.utcnow()
        if enr.assessment_status == "locked":
            enr.assessment_status = "unlocked"
    else:
        enr.status = "in_progress"

    await db.commit()
    return {
        "message": "Lesson marked as completed.",
        "course_id": course_id,
        "lesson_id": lesson_id,
        "progress_percent": enr.progress_percent,
        "status": enr.status,
        "assessment_status": enr.assessment_status,
        "completed_lesson_ids": sorted(completed),
    }


@router.get("/{course_id}/quiz", response_model=list[MemberQuizQuestionResponse])
async def get_community_course_quiz(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    enr = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_id == course_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if not enr:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enroll in this course before taking the quiz.",
        )

    # Prefer the dedicated 100-120 Q final assessment bank (random balanced subset per learner)
    bank_questions = (
        await db.execute(
            select(CommunityCourseAssessmentQuestion).where(
                CommunityCourseAssessmentQuestion.course_source == COMMUNITY_SOURCE,
                CommunityCourseAssessmentQuestion.course_id == course_id,
            )
        )
    ).scalars().all()

    if bank_questions:
        exam_size = max(1, int(getattr(settings, "FINAL_EXAM_QUESTION_COUNT", 50)))
        open_attempt = (
            await db.execute(
                select(CommunityCourseQuizAttempt)
                .where(
                    CommunityCourseQuizAttempt.user_id == current_user.user_id,
                    CommunityCourseQuizAttempt.course_source == COMMUNITY_SOURCE,
                    CommunityCourseQuizAttempt.course_id == course_id,
                    CommunityCourseQuizAttempt.submitted_at.is_(None),
                )
                .order_by(CommunityCourseQuizAttempt.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        bank_by_id = {q.question_id: q for q in bank_questions}
        if open_attempt and open_attempt.assigned_question_ids:
            chosen_ids = [qid for qid in open_attempt.assigned_question_ids if qid in bank_by_id]
        else:
            chosen_ids = []

        if not chosen_ids:
            # Pick evenly across modules for a balanced random set
            by_mod: dict[int | None, list[int]] = {}
            for q in bank_questions:
                by_mod.setdefault(q.module_id, []).append(q.question_id)
            for ids in by_mod.values():
                random.shuffle(ids)
            target = min(exam_size, len(bank_questions))
            chosen_ids = []
            while len(chosen_ids) < target:
                progressed = False
                for ids in by_mod.values():
                    if ids and len(chosen_ids) < target:
                        chosen_ids.append(ids.pop())
                        progressed = True
                if not progressed:
                    break
            random.shuffle(chosen_ids)

            if open_attempt:
                open_attempt.assigned_question_ids = chosen_ids
                open_attempt.total = len(chosen_ids)
            else:
                db.add(
                    CommunityCourseQuizAttempt(
                        user_id=current_user.user_id,
                        course_source=COMMUNITY_SOURCE,
                        course_id=course_id,
                        assigned_question_ids=chosen_ids,
                        total=len(chosen_ids),
                    )
                )
            await db.commit()

        return [
            MemberQuizQuestionResponse(
                question_id=qid,
                question_text=bank_by_id[qid].question_text,
                options=bank_by_id[qid].options,
                sort_order=idx,
            )
            for idx, qid in enumerate(chosen_ids, start=1)
        ]

    # Legacy fallback: courses using the old 10-Q final exam in community_course_questions
    questions = (
        await db.execute(
            select(CommunityCourseQuestion)
            .where(
                CommunityCourseQuestion.course_id == course_id,
                CommunityCourseQuestion.module_id.is_(None),
            )
            .order_by(CommunityCourseQuestion.sort_order.asc())
        )
    ).scalars().all()

    return [
        MemberQuizQuestionResponse(
            question_id=q.question_id,
            question_text=q.question_text,
            options=q.options,
            sort_order=q.sort_order,
        )
        for q in questions
    ]


@router.post("/{course_id}/quiz/submit", status_code=status.HTTP_200_OK)
async def submit_community_course_quiz(
    course_id: int,
    payload: CommunityQuizSubmitRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    enr = (
        await db.execute(
            select(FacultyLearningEnrollment).where(
                FacultyLearningEnrollment.user_id == current_user.user_id,
                FacultyLearningEnrollment.course_id == course_id,
                FacultyLearningEnrollment.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if not enr:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enroll in this course first.",
        )

    answer_map = {a.question_id: a.selected_option_index for a in payload.answers}

    # Check if learner has an open attempt against the dedicated assessment bank
    open_attempt = (
        await db.execute(
            select(CommunityCourseQuizAttempt)
            .where(
                CommunityCourseQuizAttempt.user_id == current_user.user_id,
                CommunityCourseQuizAttempt.course_source == COMMUNITY_SOURCE,
                CommunityCourseQuizAttempt.course_id == course_id,
                CommunityCourseQuizAttempt.submitted_at.is_(None),
            )
            .order_by(CommunityCourseQuizAttempt.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if open_attempt and open_attempt.assigned_question_ids:
        assigned_ids = [int(qid) for qid in open_attempt.assigned_question_ids]
        questions = (
            await db.execute(
                select(CommunityCourseAssessmentQuestion).where(
                    CommunityCourseAssessmentQuestion.course_source == COMMUNITY_SOURCE,
                    CommunityCourseAssessmentQuestion.course_id == course_id,
                    CommunityCourseAssessmentQuestion.question_id.in_(assigned_ids),
                )
            )
        ).scalars().all()
        if not questions:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned quiz questions not found.")
        q_map = {q.question_id: q for q in questions}
        correct = sum(1 for qid, q in q_map.items() if answer_map.get(qid) == q.correct_option_index)
        total = len(q_map)
        score_pct = round((correct / total) * 100, 2)
        passed = score_pct >= QUIZ_PASS_PERCENTAGE
        grade = _grade_for_score(score_pct)

        open_attempt.answers = {str(k): v for k, v in answer_map.items()}
        open_attempt.score = score_pct
        open_attempt.total = total
        open_attempt.passed = passed
        open_attempt.submitted_at = datetime.utcnow()
    else:
        questions = (
            await db.execute(
                select(CommunityCourseQuestion).where(
                    CommunityCourseQuestion.course_id == course_id,
                    CommunityCourseQuestion.module_id.is_(None),
                )
            )
        ).scalars().all()
        if not questions:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No quiz found for this course.")
        q_map = {q.question_id: q for q in questions}
        correct = sum(1 for qid, q in q_map.items() if answer_map.get(qid) == q.correct_option_index)
        total = len(q_map)
        score_pct = round((correct / total) * 100, 2)
        passed = score_pct >= QUIZ_PASS_PERCENTAGE
        grade = _grade_for_score(score_pct)

    enr.assessment_attempts = (enr.assessment_attempts or 0) + 1
    enr.assessment_score = score_pct
    enr.grade = grade
    enr.assessment_status = "passed" if passed else "failed"
    await db.commit()

    return {
        "passed": passed,
        "score": score_pct,
        "grade": grade,
        "correct": correct,
        "total_questions": total,
        "assessment_status": enr.assessment_status,
        "attempts": enr.assessment_attempts,
    }


@router.post("/{course_id}/wishlist", status_code=status.HTTP_200_OK)
async def add_community_course_to_wishlist(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    course = (
        await db.execute(
            select(CommunityCourse.course_id).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
                CommunityCourse.is_published.is_(True),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    existing = (
        await db.execute(
            select(FacultyCourseWishlist).where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.domain_id == course_id,
                FacultyCourseWishlist.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return {
            "message": "Course is already in your wishlist.",
            "course_id": course_id,
            "course_source": COMMUNITY_SOURCE,
            "is_wishlisted": True,
        }

    entry = FacultyCourseWishlist(
        user_id=current_user.user_id,
        domain_id=course_id,
        course_source=COMMUNITY_SOURCE,
    )
    db.add(entry)
    await db.commit()
    return {
        "message": "Course added to wishlist.",
        "course_id": course_id,
        "course_source": COMMUNITY_SOURCE,
        "is_wishlisted": True,
    }


@router.delete("/{course_id}/wishlist", status_code=status.HTTP_200_OK)
async def remove_community_course_from_wishlist(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user),
):
    existing = (
        await db.execute(
            select(FacultyCourseWishlist).where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.domain_id == course_id,
                FacultyCourseWishlist.course_source == COMMUNITY_SOURCE,
            )
        )
    ).scalar_one_or_none()
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found in your wishlist.",
        )

    await db.delete(existing)
    await db.commit()
    return {
        "message": "Course removed from wishlist.",
        "course_id": course_id,
        "course_source": COMMUNITY_SOURCE,
        "is_wishlisted": False,
    }
