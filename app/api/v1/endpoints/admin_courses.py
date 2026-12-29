import asyncio
import logging
import time
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import require_admin
from app.core.config import settings
from app.db.session import get_async_db
from decimal import Decimal
from app.models.community_courses import (
    AIUsageLog,
    CommunityCourse,
    CommunityCourseLesson,
    CommunityCourseModule,
    CommunityCourseQuestion,
)
from app.models.users import User
from app.schemas.community_courses import (
    AdminCourseCreateRequest,
    AdminCourseDetailResponse,
    AdminCourseGenerateRequest,
    AdminCourseUpdateRequest,
    AdminLessonCreateRequest,
    AdminLessonUpdateRequest,
    AdminModuleCreateRequest,
    AdminQuizQuestionResponse,
    CommunityCourseSummary,
    LessonResponse,
    ModuleResponse,
)
from app.services.admin_service import log_activity
from app.services.course_generator_service import (
    format_duration_label,
    generate_course_outline,
    generate_course_quiz,
    generate_module_lessons_content,
    normalize_gemini_model,
    slugify_title,
)
from app.services.s3 import delete_from_s3, generate_presigned_url, upload_to_s3
from app.services.thumbnail_service import generate_and_upload_course_thumbnail

router = APIRouter()
logger = logging.getLogger(__name__)

VALID_LEVELS = {"beginner", "intermediate", "advanced"}
VALID_LESSON_TYPES = {"article", "video", "pdf", "link"}

ALLOWED_VIDEO_TYPES = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}
ALLOWED_PDF_TYPES = {
    "application/pdf": ".pdf",
}
MAX_VIDEO_BYTES = 200 * 1024 * 1024  # 200 MB
MAX_PDF_BYTES = 25 * 1024 * 1024     # 25 MB


async def _ensure_unique_slug(db: AsyncSession, base_slug: str) -> str:
    candidate = base_slug
    counter = 1
    while True:
        exists = (
            await db.execute(
                select(CommunityCourse.course_id).where(CommunityCourse.slug == candidate).limit(1)
            )
        ).scalar_one_or_none()
        if not exists:
            return candidate
        counter += 1
        candidate = f"{base_slug[:230]}-{counter}"


def _presign_thumbnail(url: str | None) -> str | None:
    if url and url.startswith("community_courses/"):
        return generate_presigned_url(url, expiration=3600)
    return url


def _lesson_to_response(les: CommunityCourseLesson) -> LessonResponse:
    lr = LessonResponse.model_validate(les)
    if lr.content_url and lr.content_url.startswith("community_courses/"):
        lr.content_url = generate_presigned_url(lr.content_url, expiration=3600)
    return lr


def _build_admin_detail(course: CommunityCourse) -> AdminCourseDetailResponse:
    modules_resp: list[ModuleResponse] = []
    lessons_total = 0
    for mod in course.modules:
        lessons_resp = [_lesson_to_response(les) for les in mod.lessons]
        lessons_total += len(lessons_resp)
        modules_resp.append(
            ModuleResponse(
                module_id=mod.module_id,
                course_id=mod.course_id,
                title=mod.title,
                description=mod.description,
                duration_minutes=mod.duration_minutes,
                sort_order=mod.sort_order,
                lessons=lessons_resp,
            )
        )

    questions_resp = [AdminQuizQuestionResponse.model_validate(q) for q in course.questions]
    return AdminCourseDetailResponse(
        course_id=course.course_id,
        course_source="community",
        title=course.title,
        slug=course.slug,
        short_description=course.short_description,
        overview=course.overview,
        category_tag=course.category_tag,
        provider_name=course.provider_name,
        thumbnail_url=_presign_thumbnail(course.thumbnail_url),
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
        questions_count=len(questions_resp),
        created_at=course.created_at,
        updated_at=course.updated_at,
        modules=modules_resp,
        questions=questions_resp,
    )


async def _load_course_full(db: AsyncSession, course_id: int) -> CommunityCourse | None:
    return (
        await db.execute(
            select(CommunityCourse)
            .options(
                selectinload(CommunityCourse.modules).selectinload(CommunityCourseModule.lessons),
                selectinload(CommunityCourse.questions),
            )
            .where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


@router.post("/generate", response_model=AdminCourseDetailResponse, status_code=status.HTTP_201_CREATED)
async def generate_course_with_gemini(
    payload: AdminCourseGenerateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """
    Generate a complete 4-6 hour Educator course draft using Gemini (default: gemini-2.5-flash-lite).
    Saved with `is_published = False` so admin can review/edit before publishing.
    """
    level = payload.level.strip().lower()
    if level not in VALID_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid level. Must be one of: {', '.join(sorted(VALID_LEVELS))}.",
        )

    # Step 1: Course outline
    gen_start = time.perf_counter()
    usage_records: list[dict] = []
    created_course_id: int | None = None
    admin_user_id = admin.user_id

    logger.info(
        "[CourseGen] START topic=%r level=%s duration_hours=%s include_quiz=%s",
        payload.topic.strip(),
        level,
        payload.duration_hours,
        payload.include_quiz,
    )
    try:
        logger.info("[CourseGen] Step 1/3: Generating course outline...")
        outline = await generate_course_outline(
            topic=payload.topic.strip(),
            level=level,
            duration_hours=payload.duration_hours,
            category_tag=payload.category_tag.strip(),
            reference_notes=payload.reference_notes,
            usage_collector=usage_records,
        )
        modules_plan = outline.get("modules") or []
        logger.info(
            "[CourseGen] Step 1/3 DONE: title=%r modules=%d",
            outline.get("title"),
            len(modules_plan),
        )

        title = (outline.get("title") or payload.topic).strip()[:255]
        slug = await _ensure_unique_slug(db, slugify_title(title))
        model_used = normalize_gemini_model(settings.GEMINI_MODEL)

        course = CommunityCourse(
            title=title,
            slug=slug,
            short_description=(outline.get("short_description") or "")[:500] or None,
            overview=outline.get("overview"),
            category_tag=payload.category_tag.strip(),
            provider_name=payload.provider_name.strip() or "EduSkills",
            thumbnail_url=payload.thumbnail_url,
            level=level,
            duration_hours=payload.duration_hours,
            duration_label=format_duration_label(payload.duration_hours),
            learning_outcomes=outline.get("learning_outcomes") or [],
            skills=outline.get("skills") or [],
            certificate_name=payload.certificate_name or outline.get("certificate_name"),
            external_url=payload.external_url,
            generated_by_ai=True,
            ai_model=model_used,
            is_published=False,
            created_by_user_id=admin.user_id,
        )
        db.add(course)
        await db.flush()
        created_course_id = course.course_id

        # Step 2: Generate detailed lesson content per module
        module_titles: list[str] = []
        total_modules = len(modules_plan)
        total_lessons_saved = 0
        queued_video_lesson_ids: list[int] = []
        for mod_idx, mod_data in enumerate(modules_plan, start=1):
            mod_title = (mod_data.get("title") or f"Module {mod_idx}").replace("`", "").replace("**", "").strip()[:255]
            mod_desc = (mod_data.get("description") or "").strip()
            mod_duration = int(mod_data.get("duration_minutes") or 60)
            module_titles.append(mod_title)
            logger.info(
                "[CourseGen] Step 2/3: Generating module %d/%d (%r, %d lessons)...",
                mod_idx,
                total_modules,
                mod_title,
                len(mod_data.get("lessons") or []),
            )

            mod = CommunityCourseModule(
                course_id=course.course_id,
                title=mod_title,
                description=mod_desc or None,
                duration_minutes=mod_duration,
                sort_order=mod_idx,
            )
            db.add(mod)
            await db.flush()

            lessons_plan = mod_data.get("lessons") or []
            generated_lessons = []
            if lessons_plan:
                if mod_idx > 1:
                    await asyncio.sleep(1.0)
                generated_lessons = await generate_module_lessons_content(
                    course_title=title,
                    level=level,
                    module_title=mod_title,
                    module_description=mod_desc,
                    lessons_plan=lessons_plan,
                    usage_collector=usage_records,
                )

            for les_idx, plan_item in enumerate(lessons_plan, start=1):
                gen_item = generated_lessons[les_idx - 1] if les_idx - 1 < len(generated_lessons) else {}
                les_title = (gen_item.get("title") or plan_item.get("title") or f"Lesson {les_idx}").replace("`", "").replace("**", "").strip()[:255]
                les_duration = int(plan_item.get("duration_minutes") or 8)
                les_type = str(plan_item.get("content_type") or "article").strip().lower()
                if les_type not in ("video", "article"):
                    les_type = "article"
                initial_video_status = "queued" if (les_type == "video" and settings.AUTO_QUEUE_LESSON_VIDEOS) else "none"

                lesson_obj = CommunityCourseLesson(
                    module_id=mod.module_id,
                    title=les_title,
                    content_type=les_type,
                    content_text=gen_item.get("content_text") or plan_item.get("focus"),
                    educator_tip=gen_item.get("educator_tip"),
                    key_takeaways=gen_item.get("key_takeaways") or [],
                    video_status=initial_video_status,
                    duration_minutes=les_duration,
                    sort_order=les_idx,
                )
                db.add(lesson_obj)
                await db.flush()
                if initial_video_status == "queued":
                    queued_video_lesson_ids.append(lesson_obj.lesson_id)
                total_lessons_saved += 1

        # Step 3: Optional quiz generation
        questions_saved = 0
        if payload.include_quiz and module_titles:
            logger.info(
                "[CourseGen] Step 3/3: Generating %d quiz questions...",
                payload.quiz_question_count,
            )
            quiz_items = await generate_course_quiz(
                course_title=title,
                level=level,
                module_titles=module_titles,
                question_count=payload.quiz_question_count,
                usage_collector=usage_records,
            )
            for q_idx, q in enumerate(quiz_items, start=1):
                options = q.get("options")
                if not isinstance(options, list) or len(options) != 4:
                    continue
                correct_idx = q.get("correct_option_index", 0)
                if not isinstance(correct_idx, int) or not (0 <= correct_idx <= 3):
                    correct_idx = 0
                db.add(
                    CommunityCourseQuestion(
                        course_id=course.course_id,
                        question_text=str(q.get("question_text", "")).strip(),
                        options=[str(o) for o in options],
                        correct_option_index=correct_idx,
                        explanation=q.get("explanation"),
                        sort_order=q_idx,
                    )
                )
                questions_saved += 1
            logger.info("[CourseGen] Step 3/3 DONE: saved %d quiz questions", questions_saved)
    except Exception:
        await db.rollback()
        if usage_records:
            for rec in usage_records:
                db.add(
                    AIUsageLog(
                        user_id=admin_user_id,
                        course_id=None,
                        **rec,
                    )
                )
            await db.commit()
        raise

    total_tokens = 0
    total_cost_usd = Decimal("0")
    for rec in usage_records:
        db.add(
            AIUsageLog(
                user_id=admin_user_id,
                course_id=created_course_id,
                **rec,
            )
        )
        total_tokens += rec["total_tokens"]
        total_cost_usd += rec["total_cost_usd"]

    log_activity(
        db=db,
        admin=admin,
        module="courses",
        action_type="course.generated",
        target_type="community_course",
        target_id=course.course_id,
        target_label=course.title,
        details={
            "level": level,
            "duration_hours": payload.duration_hours,
            "ai_model": model_used,
            "include_quiz": payload.include_quiz,
            "total_tokens": total_tokens,
            "total_cost_usd": str(total_cost_usd),
        },
        severity="info",
    )

    await db.commit()
    # Auto-generate custom course thumbnail wallpaper (non-fatal)
    if not payload.thumbnail_url:
        try:
            thumb_key, used_ai, thumb_model = await generate_and_upload_course_thumbnail(
                course_id=course.course_id,
                title=course.title,
                category_tag=course.category_tag,
                overview=course.overview,
                level=course.level,
                duration_label=course.duration_label,
            )
            if thumb_key:
                course.thumbnail_url = thumb_key
                await db.commit()
                logger.info(
                    "[CourseGen] Thumbnail saved for course_id=%d (ai=%s, model=%s, key=%s)",
                    course.course_id,
                    used_ai,
                    thumb_model,
                    thumb_key,
                )
        except Exception as exc:
            logger.warning("[CourseGen] Thumbnail generation failed (non-fatal): %s", exc)

    if queued_video_lesson_ids:
        from app.tasks.video_tasks import generate_lesson_video_task

        for lid in queued_video_lesson_ids:
            try:
                generate_lesson_video_task.delay(lid, admin_user_id)
            except Exception as exc:
                logger.warning("[CourseGen] Could not queue video task for lesson_id=%d: %s", lid, exc)
        logger.info(
            "[CourseGen] Queued %d HyperFrames video jobs (voice=%s)",
            len(queued_video_lesson_ids),
            settings.EDGE_TTS_VOICE,
        )

    logger.info(
        "[CourseGen] COMPLETE course_id=%d modules=%d lessons=%d questions=%d tokens=%d cost=$%s total_time=%.1fs",
        course.course_id,
        total_modules,
        total_lessons_saved,
        questions_saved,
        total_tokens,
        total_cost_usd,
        time.perf_counter() - gen_start,
    )
    full_course = await _load_course_full(db, course.course_id)
    return _build_admin_detail(full_course)


@router.get("/ai-usage", status_code=status.HTTP_200_OK)
async def get_ai_usage_summary(
    course_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Return total AI token usage, estimated USD cost, and recent call logs."""
    conditions = []
    if course_id is not None:
        conditions.append(AIUsageLog.course_id == course_id)

    totals = (
        await db.execute(
            select(
                func.count(AIUsageLog.id),
                func.coalesce(func.sum(AIUsageLog.prompt_tokens), 0),
                func.coalesce(func.sum(AIUsageLog.output_tokens), 0),
                func.coalesce(func.sum(AIUsageLog.total_tokens), 0),
                func.coalesce(func.sum(AIUsageLog.total_cost_usd), 0),
            ).where(*conditions)
        )
    ).one()

    rows = (
        await db.execute(
            select(AIUsageLog)
            .where(*conditions)
            .order_by(AIUsageLog.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()

    return {
        "total_calls": int(totals[0] or 0),
        "total_prompt_tokens": int(totals[1] or 0),
        "total_output_tokens": int(totals[2] or 0),
        "total_tokens": int(totals[3] or 0),
        "total_cost_usd": float(totals[4] or 0),
        "items": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "course_id": r.course_id,
                "purpose": r.purpose,
                "model": r.model,
                "prompt_tokens": r.prompt_tokens,
                "output_tokens": r.output_tokens,
                "total_tokens": r.total_tokens,
                "input_cost_usd": float(r.input_cost_usd),
                "output_cost_usd": float(r.output_cost_usd),
                "total_cost_usd": float(r.total_cost_usd),
                "latency_ms": r.latency_ms,
                "status": r.status,
                "error_message": r.error_message,
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


@router.post("", response_model=AdminCourseDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_community_course(
    payload: AdminCourseCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    level = payload.level.strip().lower()
    if level not in VALID_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid level. Must be one of: {', '.join(sorted(VALID_LEVELS))}.",
        )

    title = payload.title.strip()
    slug = await _ensure_unique_slug(db, slugify_title(title))
    course = CommunityCourse(
        title=title,
        slug=slug,
        short_description=payload.short_description,
        overview=payload.overview,
        category_tag=payload.category_tag,
        provider_name=payload.provider_name.strip() or "EduSkills",
        thumbnail_url=payload.thumbnail_url,
        level=level,
        duration_hours=payload.duration_hours,
        duration_label=payload.duration_label or format_duration_label(payload.duration_hours),
        learning_outcomes=payload.learning_outcomes or [],
        skills=payload.skills or [],
        certificate_name=payload.certificate_name,
        external_url=payload.external_url,
        generated_by_ai=False,
        is_published=payload.is_published,
        created_by_user_id=admin.user_id,
    )
    db.add(course)
    await db.flush()

    log_activity(
        db=db,
        admin=admin,
        module="courses",
        action_type="course.created",
        target_type="community_course",
        target_id=course.course_id,
        target_label=course.title,
        severity="info",
    )

    await db.commit()
    logger.info(
        "[CourseGen] COMPLETE course_id=%d modules=%d lessons=%d questions=%d total_time=%.1fs",
        course.course_id,
        total_modules,
        total_lessons_saved,
        questions_saved,
        time.perf_counter() - gen_start,
    )
    full_course = await _load_course_full(db, course.course_id)
    return _build_admin_detail(full_course)


@router.get("", response_model=list[CommunityCourseSummary])
async def list_admin_courses(
    is_published: bool | None = Query(None),
    level: str | None = Query(None),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    conditions = [CommunityCourse.is_deleted.is_(False)]
    if is_published is not None:
        conditions.append(CommunityCourse.is_published.is_(is_published))
    if level:
        conditions.append(CommunityCourse.level == level.strip().lower())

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

    return [
        CommunityCourseSummary(
            course_id=c.course_id,
            course_source="community",
            title=c.title,
            slug=c.slug,
            short_description=c.short_description,
            category_tag=c.category_tag,
            provider_name=c.provider_name,
            thumbnail_url=_presign_thumbnail(c.thumbnail_url),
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
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in courses
    ]


@router.get("/{course_id}", response_model=AdminCourseDetailResponse)
async def get_admin_course_detail(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    course = await _load_course_full(db, course_id)
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")
    return _build_admin_detail(course)


@router.patch("/{course_id}", response_model=AdminCourseDetailResponse)
async def update_community_course(
    course_id: int,
    payload: AdminCourseUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    course = await _load_course_full(db, course_id)
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    updates = payload.model_dump(exclude_unset=True)
    if "level" in updates and updates["level"] is not None:
        lvl = updates["level"].strip().lower()
        if lvl not in VALID_LEVELS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid level. Must be one of: {', '.join(sorted(VALID_LEVELS))}.",
            )
        course.level = lvl
        updates.pop("level")

    for field, val in updates.items():
        setattr(course, field, val)

    if "duration_hours" in updates and "duration_label" not in updates and course.duration_hours:
        course.duration_label = format_duration_label(course.duration_hours)

    course.updated_at = datetime.utcnow()

    log_activity(
        db=db,
        admin=admin,
        module="courses",
        action_type="course.updated",
        target_type="community_course",
        target_id=course.course_id,
        target_label=course.title,
        details={"updated_fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        severity="info",
    )

    await db.commit()
    logger.info(
        "[CourseGen] COMPLETE course_id=%d modules=%d lessons=%d questions=%d total_time=%.1fs",
        course.course_id,
        total_modules,
        total_lessons_saved,
        questions_saved,
        time.perf_counter() - gen_start,
    )
    full_course = await _load_course_full(db, course.course_id)
    return _build_admin_detail(full_course)


@router.delete("/{course_id}", status_code=status.HTTP_200_OK)
async def delete_community_course(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    course = (
        await db.execute(
            select(CommunityCourse)
            .where(CommunityCourse.course_id == course_id, CommunityCourse.is_deleted.is_(False))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    course.is_deleted = True
    course.is_published = False
    course.updated_at = datetime.utcnow()

    log_activity(
        db=db,
        admin=admin,
        module="courses",
        action_type="course.deleted",
        target_type="community_course",
        target_id=course.course_id,
        target_label=course.title,
        severity="warning",
    )

    await db.commit()
    return {"message": "Course deleted successfully.", "course_id": course_id}


@router.post("/{course_id}/modules", response_model=ModuleResponse, status_code=status.HTTP_201_CREATED)
async def add_course_module(
    course_id: int,
    payload: AdminModuleCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    course = (
        await db.execute(
            select(CommunityCourse.course_id).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    next_order = payload.sort_order
    if next_order is None:
        max_order = (
            await db.execute(
                select(func.coalesce(func.max(CommunityCourseModule.sort_order), 0)).where(
                    CommunityCourseModule.course_id == course_id
                )
            )
        ).scalar_one()
        next_order = int(max_order) + 1

    mod = CommunityCourseModule(
        course_id=course_id,
        title=payload.title.strip(),
        description=payload.description,
        duration_minutes=payload.duration_minutes,
        sort_order=next_order,
    )
    db.add(mod)
    await db.commit()
    await db.refresh(mod)

    return ModuleResponse(
        module_id=mod.module_id,
        course_id=mod.course_id,
        title=mod.title,
        description=mod.description,
        duration_minutes=mod.duration_minutes,
        sort_order=mod.sort_order,
        lessons=[],
    )


@router.post("/modules/{module_id}/lessons", response_model=LessonResponse, status_code=status.HTTP_201_CREATED)
async def add_module_lesson(
    module_id: int,
    payload: AdminLessonCreateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    if payload.content_type not in VALID_LESSON_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid content_type. Must be one of: {', '.join(sorted(VALID_LESSON_TYPES))}.",
        )

    mod = (
        await db.execute(
            select(CommunityCourseModule.module_id).where(
                CommunityCourseModule.module_id == module_id
            )
        )
    ).scalar_one_or_none()
    if not mod:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Module not found.")

    next_order = payload.sort_order
    if next_order is None:
        max_order = (
            await db.execute(
                select(func.coalesce(func.max(CommunityCourseLesson.sort_order), 0)).where(
                    CommunityCourseLesson.module_id == module_id
                )
            )
        ).scalar_one()
        next_order = int(max_order) + 1

    les = CommunityCourseLesson(
        module_id=module_id,
        title=payload.title.strip(),
        content_type=payload.content_type,
        content_text=payload.content_text,
        educator_tip=payload.educator_tip,
        key_takeaways=payload.key_takeaways or [],
        content_url=payload.content_url,
        duration_minutes=payload.duration_minutes,
        sort_order=next_order,
    )
    db.add(les)
    await db.commit()
    await db.refresh(les)
    return _lesson_to_response(les)


@router.post("/{course_id}/generate-thumbnail", status_code=status.HTTP_200_OK)
async def regenerate_course_thumbnail(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Generate a custom 16:9 course thumbnail/wallpaper, upload to S3, and delete the old one."""
    course = (
        await db.execute(
            select(CommunityCourse).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    old_thumb = course.thumbnail_url
    s3_key, used_ai, used_model = await generate_and_upload_course_thumbnail(
        course_id=course.course_id,
        title=course.title,
        category_tag=course.category_tag,
        overview=course.overview,
        level=course.level,
        duration_label=course.duration_label,
    )
    if not s3_key:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to upload generated thumbnail to AWS S3.",
        )

    course.thumbnail_url = s3_key
    course.updated_at = datetime.utcnow()
    await db.commit()

    if old_thumb and old_thumb != s3_key and old_thumb.startswith("community_courses/"):
        delete_from_s3(old_thumb)

    return {
        "message": "Course thumbnail generated successfully.",
        "course_id": course_id,
        "used_ai": used_ai,
        "model": used_model,
        "thumbnail_key": s3_key,
        "thumbnail_url": generate_presigned_url(s3_key, expiration=3600),
    }


@router.post("/{course_id}/generate-videos", status_code=status.HTTP_202_ACCEPTED)
async def queue_course_videos_generation(
    course_id: int,
    force: bool = Query(False, description="Re-generate even lessons whose video is already ready"),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Queue all video lessons in a course for automated HyperFrames + female voiceover rendering."""
    from app.tasks.video_tasks import generate_lesson_video_task

    course = (
        await db.execute(
            select(CommunityCourse.course_id).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    lessons = (
        await db.execute(
            select(CommunityCourseLesson)
            .join(
                CommunityCourseModule,
                CommunityCourseModule.module_id == CommunityCourseLesson.module_id,
            )
            .where(
                CommunityCourseModule.course_id == course_id,
                CommunityCourseLesson.content_type == "video",
            )
        )
    ).scalars().all()

    queued_ids: list[int] = []
    for les in lessons:
        if not force and les.video_status == "ready" and les.content_url:
            continue
        les.video_status = "queued"
        les.video_error = None
        queued_ids.append(les.lesson_id)

    await db.commit()
    for lid in queued_ids:
        generate_lesson_video_task.delay(lid, admin.user_id)

    return {
        "message": f"Queued {len(queued_ids)} lesson video(s) for rendering.",
        "course_id": course_id,
        "voice": settings.EDGE_TTS_VOICE,
        "queued_lesson_ids": queued_ids,
    }


@router.post("/lessons/{lesson_id}/generate-video", status_code=status.HTTP_202_ACCEPTED)
async def queue_single_lesson_video_generation(
    lesson_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Generate or regenerate one lesson's HyperFrames video with female voiceover (Celery background job)."""
    from app.tasks.video_tasks import generate_lesson_video_task

    les = (
        await db.execute(
            select(CommunityCourseLesson).where(CommunityCourseLesson.lesson_id == lesson_id)
        )
    ).scalar_one_or_none()
    if not les:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lesson not found.")

    les.content_type = "video"
    les.video_status = "queued"
    les.video_error = None
    les.updated_at = datetime.utcnow()
    await db.commit()

    generate_lesson_video_task.delay(lesson_id, admin.user_id)
    return {
        "message": "Lesson video queued for rendering.",
        "lesson_id": lesson_id,
        "voice": settings.EDGE_TTS_VOICE,
        "video_status": "queued",
    }


@router.patch("/lessons/{lesson_id}", response_model=LessonResponse)
async def update_module_lesson(
    lesson_id: int,
    payload: AdminLessonUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    les = (
        await db.execute(
            select(CommunityCourseLesson).where(CommunityCourseLesson.lesson_id == lesson_id)
        )
    ).scalar_one_or_none()
    if not les:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lesson not found.")

    updates = payload.model_dump(exclude_unset=True)
    if "content_type" in updates and updates["content_type"] not in VALID_LESSON_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid content_type. Must be one of: {', '.join(sorted(VALID_LESSON_TYPES))}.",
        )
    for field, val in updates.items():
        setattr(les, field, val)
    les.updated_at = datetime.utcnow()

    await db.commit()
    await db.refresh(les)
    return _lesson_to_response(les)


@router.post("/{course_id}/generate-thumbnail", status_code=status.HTTP_200_OK)
async def regenerate_course_thumbnail(
    course_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Generate a custom 16:9 course thumbnail/wallpaper, upload to S3, and delete the old one."""
    course = (
        await db.execute(
            select(CommunityCourse).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    old_thumb = course.thumbnail_url
    s3_key, used_ai, used_model = await generate_and_upload_course_thumbnail(
        course_id=course.course_id,
        title=course.title,
        category_tag=course.category_tag,
        overview=course.overview,
        level=course.level,
        duration_label=course.duration_label,
    )
    if not s3_key:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to upload generated thumbnail to AWS S3.",
        )

    course.thumbnail_url = s3_key
    course.updated_at = datetime.utcnow()
    await db.commit()

    if old_thumb and old_thumb != s3_key and old_thumb.startswith("community_courses/"):
        delete_from_s3(old_thumb)

    return {
        "message": "Course thumbnail generated successfully.",
        "course_id": course_id,
        "used_ai": used_ai,
        "model": used_model,
        "thumbnail_key": s3_key,
        "thumbnail_url": generate_presigned_url(s3_key, expiration=3600),
    }


@router.post("/{course_id}/generate-videos", status_code=status.HTTP_202_ACCEPTED)
async def queue_course_videos_generation(
    course_id: int,
    force: bool = Query(False, description="Re-generate even lessons whose video is already ready"),
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Queue all video lessons in a course for automated HyperFrames + female voiceover rendering."""
    from app.tasks.video_tasks import generate_lesson_video_task

    course = (
        await db.execute(
            select(CommunityCourse.course_id).where(
                CommunityCourse.course_id == course_id,
                CommunityCourse.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    lessons = (
        await db.execute(
            select(CommunityCourseLesson)
            .join(
                CommunityCourseModule,
                CommunityCourseModule.module_id == CommunityCourseLesson.module_id,
            )
            .where(
                CommunityCourseModule.course_id == course_id,
                CommunityCourseLesson.content_type == "video",
            )
        )
    ).scalars().all()

    queued_ids: list[int] = []
    for les in lessons:
        if not force and les.video_status == "ready" and les.content_url:
            continue
        les.video_status = "queued"
        les.video_error = None
        queued_ids.append(les.lesson_id)

    await db.commit()
    for lid in queued_ids:
        generate_lesson_video_task.delay(lid, admin.user_id)

    return {
        "message": f"Queued {len(queued_ids)} lesson video(s) for rendering.",
        "course_id": course_id,
        "voice": settings.EDGE_TTS_VOICE,
        "queued_lesson_ids": queued_ids,
    }


@router.post("/lessons/{lesson_id}/generate-video", status_code=status.HTTP_202_ACCEPTED)
async def queue_single_lesson_video_generation(
    lesson_id: int,
    db: AsyncSession = Depends(get_async_db),
    admin: User = Depends(require_admin),
):
    """Generate or regenerate one lesson's HyperFrames video with female voiceover (Celery background job)."""
    from app.tasks.video_tasks import generate_lesson_video_task

    les = (
        await db.execute(
            select(CommunityCourseLesson).where(CommunityCourseLesson.lesson_id == lesson_id)
        )
    ).scalar_one_or_none()
    if not les:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lesson not found.")

    les.content_type = "video"
    les.video_status = "queued"
    les.video_error = None
    les.updated_at = datetime.utcnow()
    await db.commit()

    generate_lesson_video_task.delay(lesson_id, admin.user_id)
    return {
        "message": "Lesson video queued for rendering.",
        "lesson_id": lesson_id,
        "voice": settings.EDGE_TTS_VOICE,
        "video_status": "queued",
    }
