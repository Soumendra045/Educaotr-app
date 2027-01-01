import json
import logging
import math
import os
import random
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_async_db, get_erp_db
from app.tasks.email_tasks import build_fdp_enrollment_email_html, send_email_task

logger = logging.getLogger(__name__)
from app.models.community_courses import CommunityCourse
from app.models.erp_content import (
    ErpAcademyModule,
    ErpAcademyWeek,
    ErpCorporateAcademy,
    ErpCourse,
    ErpDomain,
    ErpMcqBank,
    ErpStep,
)
from app.models.fdp_learning import (
    FacultyCourseCompletion,
    FacultyCourseReview,
    FacultyCourseWishlist,
    FacultyLearningEnrollment,
)
from app.models.users import User
from app.schemas.fdp_learning import (
    CourseReviewRequest,
    FacultyAssessmentSubmitRequest,
    FacultyCertificateUploadRequest,
)
from app.services.certificate_verifiers import clean_text
from app.services.s3 import generate_presigned_url
from app.services.fdp_learning_service import (
    HYBRID_PDF_COURSE_IDS,
    HYBRID_UPLOAD_DOMAINS,
    MANUAL_REVIEW_DOMAINS,
    PDF_UPLOAD_DOMAINS,
    URL_COURSE_IDS,
    decode_base64_payload,
    get_certificate_upload_mode,
    get_faculty_enrollment,
    get_ordered_modules_and_steps,
    parse_completed_step_ids,
    parse_outcomes,
    parse_skills,
    save_faculty_certificate_pdf,
    split_category_tags,
    verify_certificate_by_domain,
)

router = APIRouter()

FDP_ASSESSMENT_TOTAL_MCQ = 50
FDP_ASSESSMENT_TYPE_2_MCQ = 10
FDP_ASSESSMENT_DURATION_MINUTES = 60
FDP_ASSESSMENT_SECONDS_PER_MCQ = 72
FDP_ASSESSMENT_PASS_PERCENTAGE = 10.0
FDP_ASSESSMENT_MAX_REATTEMPTS = 2
FDP_ASSESSMENT_MAX_ATTEMPTS = 1 + FDP_ASSESSMENT_MAX_REATTEMPTS


def _calculate_fdp_grade(percentage: float) -> str:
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
    if percentage >= 40:
        return "D"
    return "F"


def _corporate_domain_filters():
    """Only active, open corporate courses (ignores institute assignment)."""
    return [
        ErpDomain.is_status == "1",
        ErpDomain.reg_open == "1",
        ErpDomain.academy_id.is_not(None),
        ErpDomain.academy_id != 32,
    ]


@router.get("/courses", status_code=status.HTTP_200_OK)
async def get_corporate_courses(
    search: Optional[str] = Query(None, description="Search by course name or partner"),
    category: Optional[str] = Query(None, description="Filter by category tag"),
    source: str = Query("all", pattern="^(all|community|corporate)$", description="Filter course source"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(12, ge=1, le=100, description="Courses per page"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """
    Unified home learning catalog for authenticated educators.
    Returns published Community/EduSkills courses FIRST, followed by active Corporate ERP courses,
    excluding courses already enrolled by the user.
    """
    # Separate enrolled/wishlisted IDs by course_source so IDs never collide across DBs
    enrolled_rows = (
        await db.execute(
            select(FacultyLearningEnrollment.course_source, FacultyLearningEnrollment.course_id)
            .where(FacultyLearningEnrollment.user_id == current_user.user_id)
        )
    ).all()
    enrolled_corp_ids = {
        did for src, did in enrolled_rows if (src or "corporate") != "community"
    }
    enrolled_comm_ids = {
        did for src, did in enrolled_rows if src == "community"
    }

    wishlist_rows = (
        await db.execute(
            select(FacultyCourseWishlist.course_source, FacultyCourseWishlist.domain_id)
            .where(FacultyCourseWishlist.user_id == current_user.user_id)
        )
    ).all()
    wishlisted_corp_ids = {
        did for src, did in wishlist_rows if (src or "corporate") != "community"
    }
    wishlisted_comm_ids = {
        did for src, did in wishlist_rows if src == "community"
    }

    category_filter = category.strip().lower() if category and category.strip() else None
    search_term = search.strip() if search and search.strip() else None
    categories_map: dict[str, str] = {}
    courses: list[dict] = []

    # 1. Published Community / EduSkills courses FIRST
    if source in ("all", "community"):
        comm_filters = [
            CommunityCourse.is_deleted.is_(False),
            CommunityCourse.is_published.is_(True),
        ]
        if enrolled_comm_ids:
            comm_filters.append(CommunityCourse.course_id.notin_(enrolled_comm_ids))

        comm_all_tags = (
            await db.execute(select(CommunityCourse.category_tag).where(*comm_filters))
        ).scalars().all()
        for raw_tag in comm_all_tags:
            for tag in split_category_tags(raw_tag):
                categories_map.setdefault(tag.lower(), tag)

        comm_query = select(CommunityCourse).where(*comm_filters)
        if search_term:
            term = f"%{search_term}%"
            comm_query = comm_query.where(
                or_(
                    CommunityCourse.title.ilike(term),
                    CommunityCourse.provider_name.ilike(term),
                    CommunityCourse.category_tag.ilike(term),
                )
            )
        comm_rows = (
            await db.execute(comm_query.order_by(CommunityCourse.created_at.desc()))
        ).scalars().all()

        for c in comm_rows:
            c_tags = split_category_tags(c.category_tag)
            if category_filter and category_filter not in {t.lower() for t in c_tags}:
                continue
            thumb = (
                generate_presigned_url(c.thumbnail_url)
                if c.thumbnail_url and not str(c.thumbnail_url).startswith(("http://", "https://"))
                else c.thumbnail_url
            )
            courses.append({
                "course_source": "community",
                "course_id": c.course_id,
                "domain_id": c.course_id,
                "domain_name": c.title,
                "domain_description": c.short_description,
                "domain_thumbnail": thumb,
                "thumbnail_url": thumb,
                "logo_info": None,
                "category_tag": c.category_tag,
                "category_tags": c_tags,
                "academy_id": None,
                "academy_name": c.provider_name or "EduSkills",
                "academy_brand": c.provider_name or "EduSkills",
                "level": c.level,
                "duration_label": c.duration_label or f"{c.duration_hours} hrs",
                "is_wishlisted": c.course_id in wishlisted_comm_ids,
            })

    # 2. Corporate ERP courses
    if source in ("all", "corporate"):
        base_filter = _corporate_domain_filters()
        if enrolled_corp_ids:
            base_filter.append(ErpDomain.domain_id.notin_(enrolled_corp_ids))

        tag_stmt = select(ErpDomain.category_tag).where(*base_filter)
        all_tag_rows = (await erp_db.execute(tag_stmt)).scalars().all()
        for raw_tag in all_tag_rows:
            for tag in split_category_tags(raw_tag):
                categories_map.setdefault(tag.lower(), tag)

        query = (
            select(ErpDomain, ErpCorporateAcademy)
            .outerjoin(ErpCorporateAcademy, ErpDomain.academy_id == ErpCorporateAcademy.academy_id)
            .where(*base_filter)
        )

        if search_term:
            term = f"%{search_term}%"
            query = query.where(
                or_(
                    ErpDomain.domain_name.ilike(term),
                    ErpCorporateAcademy.academy_name.ilike(term),
                    ErpCorporateAcademy.academy_brand.ilike(term),
                )
            )

        query = query.order_by(ErpDomain.domain_name.asc())
        domain_rows = (await erp_db.execute(query)).all()

        for domain, academy in domain_rows:
            course_tags = split_category_tags(domain.category_tag)
            if category_filter and category_filter not in {t.lower() for t in course_tags}:
                continue
            courses.append({
                "course_source": "corporate",
                "course_id": domain.domain_id,
                "domain_id": domain.domain_id,
                "domain_name": domain.domain_name,
                "domain_description": domain.domain_description,
                "domain_thumbnail": domain.domain_thumbnail,
                "thumbnail_url": domain.domain_thumbnail,
                "logo_info": os.path.basename(domain.domain_thumbnail) if domain.domain_thumbnail else None,
                "category_tag": domain.category_tag,
                "category_tags": course_tags,
                "academy_id": domain.academy_id,
                "academy_name": academy.academy_name if academy else None,
                "academy_brand": academy.academy_brand if academy else None,
                "level": None,
                "duration_label": "1 month",
                "is_wishlisted": domain.domain_id in wishlisted_corp_ids,
            })

    categories = sorted(categories_map.values(), key=str.lower)
    total_courses = len(courses)
    total_pages = math.ceil(total_courses / page_size) if total_courses > 0 else 0
    start = (page - 1) * page_size
    end = start + page_size

    return {
        "total_courses": total_courses,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "categories": categories,
        "courses": courses[start:end],
    }


@router.get("/courses/{domain_id}", status_code=status.HTTP_200_OK)
async def get_corporate_course_details(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """
    Course View Details API returning header metadata and 4 tabs:
    About & Objectives, Skills You'll Gain, Syllabus, and Reviews.
    """
    stmt = (
        select(ErpDomain, ErpCorporateAcademy)
        .outerjoin(ErpCorporateAcademy, ErpDomain.academy_id == ErpCorporateAcademy.academy_id)
        .where(
            ErpDomain.domain_id == domain_id,
            *_corporate_domain_filters(),
        )
        .limit(1)
    )
    row = (await erp_db.execute(stmt)).first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found",
        )

    domain, academy = row

    week_stmt = (
        select(ErpAcademyWeek.week_id)
        .where(ErpAcademyWeek.domain_id == domain_id)
        .order_by(ErpAcademyWeek.week_sequence_number.asc(), ErpAcademyWeek.week_id.asc())
    )
    week_ids = list((await erp_db.execute(week_stmt)).scalars().all())
    week_order = {wid: idx for idx, wid in enumerate(week_ids)}

    modules: list[ErpAcademyModule] = []
    if week_ids:
        mod_stmt = (
            select(ErpAcademyModule)
            .where(ErpAcademyModule.week_id.in_(week_ids))
            .order_by(ErpAcademyModule.module_sequence_number.asc(), ErpAcademyModule.module_id.asc())
        )
        modules = list((await erp_db.execute(mod_stmt)).scalars().all())
        modules.sort(
            key=lambda m: (
                week_order.get(m.week_id, len(week_order)),
                m.module_sequence_number or 0,
                m.module_id,
            )
        )

    module_ids = [mod.module_id for mod in modules]
    steps: list[ErpStep] = []
    if module_ids:
        step_stmt = (
            select(ErpStep)
            .where(ErpStep.module_id.in_(module_ids))
            .order_by(ErpStep.steps_sequence_number.asc(), ErpStep.step_id.asc())
        )
        steps = list((await erp_db.execute(step_stmt)).scalars().all())

    steps_by_module: dict[int, list[dict]] = {}
    for step in steps:
        if step.module_id is None:
            continue
        steps_by_module.setdefault(step.module_id, []).append({
            "step_id": step.step_id,
            "steps_sequence_number": step.steps_sequence_number,
            "steps_subject": step.steps_subject,
            "description": step.description,
            "is_assessment": step.is_assessment == "1",
        })

    syllabus_modules = []
    module_subjects: list[str] = []
    for idx, mod in enumerate(modules, start=1):
        if mod.module_subject:
            module_subjects.append(mod.module_subject)
        syllabus_modules.append({
            "module_id": mod.module_id,
            "module_sequence_number": idx,
            "module_subject": mod.module_subject,
            "steps": steps_by_module.get(mod.module_id, []),
        })

    review_stmt = (
        select(
            FacultyCourseReview.review_id,
            FacultyCourseReview.rating,
            FacultyCourseReview.comment,
            FacultyCourseReview.created_at,
            User.name,
        )
        .outerjoin(User, FacultyCourseReview.user_id == User.user_id)
        .where(FacultyCourseReview.domain_id == domain_id)
        .order_by(FacultyCourseReview.created_at.desc(), FacultyCourseReview.review_id.desc())
    )
    review_rows = (await db.execute(review_stmt)).all()

    ratings = [r.rating for r in review_rows if r.rating is not None]
    average_rating = round(sum(ratings) / len(ratings), 1) if ratings else None
    total_reviews = len(ratings)

    review_items = [
        {
            "review_id": r.review_id,
            "reviewer_name": (r.name or "").strip() or "Faculty Member",
            "rating": r.rating,
            "comment": r.comment,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in review_rows[:20]
    ]

    academy_name = academy.academy_name if academy else None
    academy_brand = academy.academy_brand if academy else None
    outcomes = parse_outcomes(domain.outcome_of_course)
    skills = parse_skills(domain.category_tag, module_subjects)

    return {
        "course": {
            "domain_id": domain.domain_id,
            "domain_name": domain.domain_name,
            "domain_description": domain.domain_description,
            "domain_thumbnail": domain.domain_thumbnail,
            "logo_info": os.path.basename(domain.domain_thumbnail) if domain.domain_thumbnail else None,
            "category_tag": domain.category_tag,
            "academy_id": domain.academy_id,
            "academy_name": academy_name,
            "academy_brand": academy_brand,
            "duration_label": "1 month",
            "average_rating": average_rating,
            "total_reviews": total_reviews,
            "credential_label": domain.certificate_to_be_earned or "Verified FDP Credential",
            "is_wishlisted": (
                await db.execute(
                    select(FacultyCourseWishlist.id).where(
                        FacultyCourseWishlist.user_id == current_user.user_id,
                        FacultyCourseWishlist.domain_id == domain_id,
                        FacultyCourseWishlist.course_source == "corporate",
                    ).limit(1)
                )
            ).scalar_one_or_none() is not None,
            "course_access_link": domain.course_access_link,
            "doc_link": domain.doc_link,
            "record_link": domain.record_link,
        },
        "about_and_objectives": {
            "what_you_will_learn": outcomes,
            "course_overview_and_scope": domain.offerletter_description or domain.domain_description,
            "verified_certificate": {
                "title": "Earn a Professional Certificate",
                "certificate_name": domain.certificate_to_be_earned,
                "issuer": academy_brand or academy_name,
                "description": (
                    f"Add this official EduSkills & {academy_brand or academy_name or 'Partner'} "
                    "credential to your academic portfolio, LinkedIn profile, or FDP dossier upon "
                    "passing all module assessments."
                ),
            },
        },
        "skills_you_will_gain": {
            "count": len(skills),
            "skills": skills,
        },
        "syllabus": {
            "total_modules": len(syllabus_modules),
            "modules": syllabus_modules,
        },
        "reviews": {
            "average_rating": average_rating,
            "total_reviews": total_reviews,
            "items": review_items,
        },
    }


@router.post("/courses/{domain_id}/enroll", status_code=status.HTTP_200_OK)
async def enroll_corporate_course(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Enroll the logged-in educator into an active & open corporate course."""
    domain_stmt = (
        select(ErpDomain.domain_id, ErpDomain.domain_name)
        .where(ErpDomain.domain_id == domain_id, *_corporate_domain_filters())
        .limit(1)
    )
    domain = (await erp_db.execute(domain_stmt)).first()
    if not domain:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found",
        )

    latest_stmt = (
        select(FacultyLearningEnrollment)
        .where(
            FacultyLearningEnrollment.user_id == current_user.user_id,
            FacultyLearningEnrollment.course_id == domain_id,
            FacultyLearningEnrollment.course_source == "corporate",
        )
        .order_by(FacultyLearningEnrollment.enrollment_id.desc())
        .limit(1)
    )
    latest_enrollment = (await db.execute(latest_stmt)).scalar_one_or_none()

    if latest_enrollment and latest_enrollment.assessment_status != "failed":
        return {
            "message": "Already enrolled in this course",
            "enrollment_id": latest_enrollment.enrollment_id,
            "domain_id": domain_id,
            "status": latest_enrollment.status,
            "already_enrolled": True,
            "re_enrolled": False,
        }

    is_re_enroll = latest_enrollment is not None and latest_enrollment.assessment_status == "failed"

    enrollment = FacultyLearningEnrollment(
        user_id=current_user.user_id,
        course_id=domain_id,
        course_source="corporate",
    )
    try:
        db.add(enrollment)
        await db.commit()
        await db.refresh(enrollment)
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to enroll in course: {str(e)}",
        )

    if current_user.email:
        try:
            faculty_name = (current_user.name or "").strip() or "Faculty Member"
            course_name = clean_text(domain.domain_name or "FDP Course")
            html_body = build_fdp_enrollment_email_html(
                name=faculty_name,
                course_name=course_name,
                is_re_enroll=is_re_enroll,
            )
            send_email_task.delay(
                email=current_user.email,
                name=faculty_name,
                subject=f"Congratulations! Course Enrollment Confirmation - {course_name}",
                html_body=html_body,
            )
        except Exception as exc:
            logger.warning("Failed to queue enrollment email for %s: %s", current_user.email, exc)

    return {
        "message": "Re-enrolled successfully" if is_re_enroll else "Enrolled successfully",
        "enrollment_id": enrollment.enrollment_id,
        "domain_id": domain_id,
        "status": enrollment.status,
        "already_enrolled": False,
        "re_enrolled": is_re_enroll,
    }


@router.post("/courses/{domain_id}/review", status_code=status.HTTP_200_OK)
async def submit_course_review(
    domain_id: int,
    payload: CourseReviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Create or update a faculty member's rating & review for an enrolled course."""
    enrolled_stmt = (
        select(FacultyLearningEnrollment.enrollment_id)
        .where(
            FacultyLearningEnrollment.user_id == current_user.user_id,
            FacultyLearningEnrollment.course_id == domain_id,
            FacultyLearningEnrollment.course_source == "corporate",
        )
        .limit(1)
    )
    enrollment_id = (await db.execute(enrolled_stmt)).scalar_one_or_none()
    if not enrollment_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You must be enrolled in this course to submit a review",
        )

    cleaned_comment = payload.comment.strip() if payload.comment else None
    existing_stmt = (
        select(FacultyCourseReview)
        .where(
            FacultyCourseReview.user_id == current_user.user_id,
            FacultyCourseReview.domain_id == domain_id,
        )
        .limit(1)
    )
    existing_review = (await db.execute(existing_stmt)).scalar_one_or_none()

    try:
        if existing_review:
            existing_review.rating = payload.rating
            existing_review.comment = cleaned_comment
            await db.commit()
            await db.refresh(existing_review)
            review = existing_review
            message = "Review updated successfully"
        else:
            review = FacultyCourseReview(
                user_id=current_user.user_id,
                domain_id=domain_id,
                enrollment_id=enrollment_id,
                rating=payload.rating,
                comment=cleaned_comment,
            )
            db.add(review)
            await db.commit()
            await db.refresh(review)
            message = "Review submitted successfully"
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save review: {str(e)}",
        )

    return {
        "message": message,
        "review_id": review.review_id,
        "domain_id": domain_id,
        "rating": review.rating,
        "comment": review.comment,
    }


@router.get("/my-learning", status_code=status.HTTP_200_OK)
async def get_my_learning_dashboard(
    tab: str = Query("my_learning", description="Tab filter: my_learning, completed, or certificates"),
    search: Optional[str] = Query(None, description="Search enrolled courses by name, category, or partner"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(10, ge=1, le=100, description="Courses per page"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """My Learning Dashboard API returning tab counts and paginated enrolled courses."""
    valid_tabs = {"my_learning", "completed", "certificates"}
    normalized_tab = tab.strip().lower()
    if normalized_tab not in valid_tabs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid tab. Must be one of: my_learning, completed, certificates",
        )

    enr_stmt = (
        select(FacultyLearningEnrollment)
        .where(FacultyLearningEnrollment.user_id == current_user.user_id)
        .order_by(FacultyLearningEnrollment.enrollment_id.desc())
    )
    enrollments = (await db.execute(enr_stmt)).scalars().all()

    # Group by (course_source, course_id) so Community IDs never collide with Corporate ERP IDs
    latest_by_key: dict[tuple[str, int], FacultyLearningEnrollment] = {}
    for enr in enrollments:
        src = "community" if enr.course_source == "community" else "corporate"
        key = (src, enr.course_id)
        if key not in latest_by_key:
            latest_by_key[key] = enr

    corp_ids = [cid for (src, cid) in latest_by_key if src == "corporate"]
    comm_ids = [cid for (src, cid) in latest_by_key if src == "community"]

    domains_map: dict[int, tuple[ErpDomain, Optional[ErpCorporateAcademy]]] = {}
    if corp_ids:
        dom_stmt = (
            select(ErpDomain, ErpCorporateAcademy)
            .outerjoin(ErpCorporateAcademy, ErpDomain.academy_id == ErpCorporateAcademy.academy_id)
            .where(ErpDomain.domain_id.in_(corp_ids))
        )
        for dom, acad in (await erp_db.execute(dom_stmt)).all():
            domains_map[dom.domain_id] = (dom, acad)

    comm_map: dict[int, CommunityCourse] = {}
    comm_lessons_map: dict[int, int] = {}
    if comm_ids:
        from app.models.community_courses import CommunityCourseLesson, CommunityCourseModule

        comm_rows = (
            await db.execute(
                select(CommunityCourse).where(
                    CommunityCourse.course_id.in_(comm_ids),
                    CommunityCourse.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        comm_map = {c.course_id: c for c in comm_rows}

        if comm_map:
            cnt_rows = (
                await db.execute(
                    select(CommunityCourseModule.course_id, func.count(CommunityCourseLesson.lesson_id))
                    .join(CommunityCourseLesson, CommunityCourseLesson.module_id == CommunityCourseModule.module_id)
                    .where(CommunityCourseModule.course_id.in_(list(comm_map.keys())))
                    .group_by(CommunityCourseModule.course_id)
                )
            ).all()
            comm_lessons_map = {cid: cnt for cid, cnt in cnt_rows}

    def _is_fully_completed(enr: FacultyLearningEnrollment) -> bool:
        if enr.course_source == "community":
            return enr.status == "completed" and enr.assessment_status == "passed"
        return (
            enr.status == "completed"
            and enr.verification_status == "verified"
            and bool(enr.verification_completed)
            and enr.assessment_status == "passed"
        )

    all_items: list[dict] = []
    for (src, cid), enr in latest_by_key.items():
        if src == "community":
            c = comm_map.get(cid)
            if not c:
                continue
            thumb = (
                generate_presigned_url(c.thumbnail_url)
                if c.thumbnail_url and not str(c.thumbnail_url).startswith(("http://", "https://"))
                else c.thumbnail_url
            )
            all_items.append({
                "enr": enr,
                "course_source": "community",
                "course_id": c.course_id,
                "domain_id": c.course_id,
                "domain_name": c.title,
                "domain_thumbnail": thumb,
                "thumbnail_url": thumb,
                "logo_info": None,
                "category_tag": c.category_tag,
                "category_tags": split_category_tags(c.category_tag),
                "academy_name": c.provider_name or "EduSkills",
                "academy_brand": c.provider_name or "EduSkills",
                "duration_label": c.duration_label or f"{c.duration_hours} hrs",
                "lessons_count": comm_lessons_map.get(c.course_id, 0),
                "course_access_link": None,
            })
        else:
            pair = domains_map.get(cid)
            if not pair:
                continue
            dom, acad = pair
            all_items.append({
                "enr": enr,
                "course_source": "corporate",
                "course_id": dom.domain_id,
                "domain_id": dom.domain_id,
                "domain_name": dom.domain_name,
                "domain_thumbnail": dom.domain_thumbnail,
                "thumbnail_url": dom.domain_thumbnail,
                "logo_info": os.path.basename(dom.domain_thumbnail) if dom.domain_thumbnail else None,
                "category_tag": dom.category_tag,
                "category_tags": split_category_tags(dom.category_tag),
                "academy_name": acad.academy_name if acad else None,
                "academy_brand": acad.academy_brand if acad else None,
                "duration_label": "1 month",
                "lessons_count": 0,
                "course_access_link": dom.course_access_link,
            })

    my_learning_count = sum(1 for item in all_items if not _is_fully_completed(item["enr"]))
    completed_count = sum(1 for item in all_items if _is_fully_completed(item["enr"]))
    certificates_count = sum(1 for item in all_items if item["enr"].assessment_status == "passed")

    if normalized_tab == "my_learning":
        filtered_items = [item for item in all_items if not _is_fully_completed(item["enr"])]
    elif normalized_tab == "completed":
        filtered_items = [item for item in all_items if _is_fully_completed(item["enr"])]
    else:
        filtered_items = [item for item in all_items if item["enr"].assessment_status == "passed"]

    if search and search.strip():
        term = search.strip().lower()
        filtered_items = [
            item
            for item in filtered_items
            if term in (item["domain_name"] or "").lower()
            or term in (item["category_tag"] or "").lower()
            or term in (item["academy_name"] or "").lower()
            or term in (item["academy_brand"] or "").lower()
        ]

    total_courses = len(filtered_items)
    total_pages = math.ceil(total_courses / page_size) if total_courses > 0 else 0
    start = (page - 1) * page_size
    paginated_items = filtered_items[start : start + page_size]

    page_domain_ids = [item["domain_id"] for item in paginated_items if item["course_source"] == "corporate"]
    lessons_count_map: dict[int, int] = {}
    if page_domain_ids:
        lesson_stmt = (
            select(ErpAcademyWeek.domain_id, func.count(ErpStep.step_id))
            .join(ErpAcademyModule, ErpAcademyModule.week_id == ErpAcademyWeek.week_id)
            .join(ErpStep, ErpStep.module_id == ErpAcademyModule.module_id)
            .where(
                ErpAcademyWeek.domain_id.in_(page_domain_ids),
                or_(
                    ErpAcademyWeek.week_sequence_number.is_(None),
                    ErpAcademyWeek.week_sequence_number.notin_([9, 10]),
                ),
                or_(ErpStep.is_assessment.is_(None), ErpStep.is_assessment != "1"),
                or_(ErpStep.isquiz.is_(None), ErpStep.isquiz != "1"),
                ErpStep.button_name.is_(None),
            )
            .group_by(ErpAcademyWeek.domain_id)
        )
        lessons_count_map = {
            domain_id: count for domain_id, count in (await erp_db.execute(lesson_stmt)).all()
        }

    courses = [
        {
            "enrollment_id": item["enr"].enrollment_id,
            "course_source": item["course_source"],
            "course_id": item["course_id"],
            "domain_id": item["domain_id"],
            "domain_name": item["domain_name"],
            "domain_thumbnail": item["domain_thumbnail"],
            "thumbnail_url": item["thumbnail_url"],
            "logo_info": item["logo_info"],
            "category_tag": item["category_tag"],
            "category_tags": item["category_tags"],
            "academy_name": item["academy_name"],
            "academy_brand": item["academy_brand"],
            "duration_label": item["duration_label"],
            "lessons_count": (
                lessons_count_map.get(item["domain_id"], 0)
                if item["course_source"] == "corporate"
                else item["lessons_count"]
            ),
            "progress_percent": item["enr"].progress_percent,
            "status": item["enr"].status,
            "verification_status": item["enr"].verification_status,
            "verification_completed": item["enr"].verification_completed,
            "assessment_status": item["enr"].assessment_status,
            "assessment_score": item["enr"].assessment_score,
            "grade": item["enr"].grade,
            "assessment_attempts": item["enr"].assessment_attempts or 0,
            "attempts_remaining": max(0, FDP_ASSESSMENT_MAX_ATTEMPTS - (item["enr"].assessment_attempts or 0)),
            "course_access_link": item["course_access_link"],
        }
        for item in paginated_items
    ]

    return {
        "summary": {
            "enrolled": len(all_items),
            "completions": completed_count,
            "certificates": certificates_count,
        },
        "tab": normalized_tab,
        "tab_counts": {
            "my_learning": my_learning_count,
            "completed": completed_count,
            "certificates": certificates_count,
        },
        "total_courses": total_courses,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "courses": courses,
    }


@router.get("/enrollments/{enrollment_id}", status_code=status.HTTP_200_OK)
async def get_enrolled_course_player(
    enrollment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Course Learning View API with ordered modules, steps, and sequential locking."""
    enr_stmt = (
        select(FacultyLearningEnrollment)
        .where(
            FacultyLearningEnrollment.enrollment_id == enrollment_id,
            FacultyLearningEnrollment.user_id == current_user.user_id,
        )
        .limit(1)
    )
    enrollment = (await db.execute(enr_stmt)).scalar_one_or_none()
    if not enrollment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Enrollment not found",
        )

    dom_stmt = (
        select(ErpDomain, ErpCorporateAcademy)
        .outerjoin(ErpCorporateAcademy, ErpDomain.academy_id == ErpCorporateAcademy.academy_id)
        .where(ErpDomain.domain_id == enrollment.course_id)
        .limit(1)
    )
    dom_row = (await erp_db.execute(dom_stmt)).first()
    if not dom_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found",
        )
    domain, academy = dom_row

    modules, steps_by_module = await get_ordered_modules_and_steps(erp_db, domain.domain_id)
    curriculum_modules = []
    for idx, mod in enumerate(modules, start=1):
        step_items = [
            {
                "step_id": step.step_id,
                "steps_sequence_number": step.steps_sequence_number,
                "steps_subject": step.steps_subject,
                "description": step.description,
                "process_document_filename": step.process_document_filename,
                "process_user_manual": (
                    f"https://erpapi.eduskillsfoundation.org/ongoingstudent/{step.process_document_filename}"
                    if step.process_document_filename is not None
                    else None
                ),
                "is_quiz": step.isquiz == "1",
                "quiz": step.quiz,
                "courses": 1 if step.button_name is not None else 0,
            }
            for step in steps_by_module.get(mod.module_id, [])
        ]
        curriculum_modules.append({
            "module_id": mod.module_id,
            "module_sequence_number": idx,
            "module_subject": mod.module_subject,
            "steps": step_items,
        })

    completed_ids = parse_completed_step_ids(enrollment.completed_step_ids)
    completed_set = set(completed_ids)
    ordered_step_ids = [
        step["step_id"]
        for mod in curriculum_modules
        for step in mod.get("steps", [])
    ]
    current_step_id = next((sid for sid in ordered_step_ids if sid not in completed_set), None)

    module_items = []
    for mod in curriculum_modules:
        step_items = []
        for step in mod.get("steps", []):
            is_completed = step["step_id"] in completed_set
            is_locked = not is_completed and step["step_id"] != current_step_id
            step_items.append({
                **step,
                "is_completed": is_completed,
                "is_locked": is_locked,
            })
        module_items.append({
            "module_id": mod["module_id"],
            "module_sequence_number": mod["module_sequence_number"],
            "module_subject": mod["module_subject"],
            "steps": step_items,
        })

    return {
        "enrollment_id": enrollment.enrollment_id,
        "domain_id": domain.domain_id,
        "domain_name": domain.domain_name,
        "domain_description": domain.domain_description,
        "domain_thumbnail": domain.domain_thumbnail,
        "logo_info": os.path.basename(domain.domain_thumbnail) if domain.domain_thumbnail else None,
        "academy_name": academy.academy_name if academy else None,
        "academy_brand": academy.academy_brand if academy else None,
        "duration_label": "1 month",
        "course_access_link": domain.course_access_link,
        "doc_link": domain.doc_link,
        "record_link": domain.record_link,
        "status": enrollment.status,
        "progress_percent": enrollment.progress_percent,
        "total_steps": len(ordered_step_ids),
        "completed_steps": sum(1 for sid in ordered_step_ids if sid in completed_set),
        "current_step_id": current_step_id,
        "modules": module_items,
    }


@router.post("/enrollments/{enrollment_id}/steps/{step_id}/complete", status_code=status.HTTP_200_OK)
async def complete_enrollment_step(
    enrollment_id: int,
    step_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Mark the current unlocked step as completed (enforces sequential order)."""
    enr_stmt = (
        select(FacultyLearningEnrollment)
        .where(
            FacultyLearningEnrollment.enrollment_id == enrollment_id,
            FacultyLearningEnrollment.user_id == current_user.user_id,
        )
        .limit(1)
    )
    enrollment = (await db.execute(enr_stmt)).scalar_one_or_none()
    if not enrollment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Enrollment not found",
        )

    modules, steps_by_module = await get_ordered_modules_and_steps(erp_db, enrollment.course_id)
    ordered_step_ids = [
        step.step_id
        for mod in modules
        for step in steps_by_module.get(mod.module_id, [])
    ]

    if step_id not in ordered_step_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Step not found in this course",
        )

    completed_ids = parse_completed_step_ids(enrollment.completed_step_ids)
    completed_set = set(completed_ids)

    if step_id in completed_set:
        next_step_id = next((sid for sid in ordered_step_ids if sid not in completed_set), None)
        return {
            "message": "Step already completed",
            "enrollment_id": enrollment.enrollment_id,
            "step_id": step_id,
            "already_completed": True,
            "status": enrollment.status,
            "progress_percent": enrollment.progress_percent,
            "completed_steps": sum(1 for sid in ordered_step_ids if sid in completed_set),
            "total_steps": len(ordered_step_ids),
            "next_step_id": next_step_id,
        }

    expected_step_id = next((sid for sid in ordered_step_ids if sid not in completed_set), None)
    if step_id != expected_step_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please complete the previous step before proceeding",
        )

    completed_ids.append(step_id)
    completed_set.add(step_id)

    total_steps = len(ordered_step_ids)
    completed_count = sum(1 for sid in ordered_step_ids if sid in completed_set)
    progress_percent = round((completed_count / total_steps) * 100) if total_steps > 0 else 100

    enrollment.completed_step_ids = json.dumps(completed_ids)
    enrollment.progress_percent = progress_percent
    if completed_count >= total_steps:
        enrollment.status = "completed"
        if not enrollment.completed_at:
            enrollment.completed_at = datetime.utcnow()
    else:
        enrollment.status = "in_progress"

    try:
        await db.commit()
        await db.refresh(enrollment)
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update step progress: {str(e)}",
        )

    next_step_id = next((sid for sid in ordered_step_ids if sid not in completed_set), None)

    return {
        "message": "Step completed successfully",
        "enrollment_id": enrollment.enrollment_id,
        "step_id": step_id,
        "already_completed": False,
        "status": enrollment.status,
        "progress_percent": enrollment.progress_percent,
        "completed_steps": completed_count,
        "total_steps": total_steps,
        "next_step_id": next_step_id,
    }


@router.get("/courses/{domain_id}/certificate-courses", status_code=status.HTTP_200_OK)
async def get_faculty_certificate_courses(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Return sub-courses along with certificate upload mode (0=PDF, 1=URL, 2=Hybrid) and status."""
    enrollment = await get_faculty_enrollment(db, current_user.user_id, domain_id)

    course_stmt = (
        select(ErpCourse)
        .where(ErpCourse.domain_id == domain_id, ErpCourse.is_active == "1")
        .order_by(ErpCourse.order_id.asc(), ErpCourse.course_id.asc())
    )
    courses = (await erp_db.execute(course_stmt)).scalars().all()

    comp_stmt = select(FacultyCourseCompletion).where(
        FacultyCourseCompletion.enrollment_id == enrollment.enrollment_id,
        FacultyCourseCompletion.domain_id == domain_id,
        FacultyCourseCompletion.user_id == current_user.user_id,
    )
    completions = (await db.execute(comp_stmt)).scalars().all()
    completion_by_course = {comp.course_id: comp for comp in completions}

    course_items = []
    for course in courses:
        comp = completion_by_course.get(course.course_id)
        course_status = "0"
        reason = None

        if comp and comp.verify_url is not None:
            if comp.is_verified == "1" and comp.verify_type == "2":
                course_status = "2"
            elif comp.is_verified == "0" and comp.verify_type == "2":
                course_status = "1"
            elif comp.is_verified == "0" and comp.verify_type == "0":
                course_status = "3"
                reason = comp.reason

        is_url = "1" if (course.course_id in URL_COURSE_IDS and domain_id != 13) or domain_id == 121 else "0"
        course_items.append({
            "course_id": course.course_id,
            "course_name": course.course_name,
            "domain_id": course.domain_id,
            "order_id": course.order_id,
            "doc_url": course.doc_url,
            "verify_name": course.verify_name,
            "status": course_status,
            "reason": reason,
            "is_url": is_url,
            "verify_url": comp.verify_url if comp else None,
        })

    return {
        "status": get_certificate_upload_mode(domain_id),
        "enrollment_id": enrollment.enrollment_id,
        "verification_status": enrollment.verification_status,
        "verification_completed": enrollment.verification_completed,
        "courses": course_items,
    }


@router.post("/courses/{domain_id}/certificate-upload", status_code=status.HTTP_200_OK)
async def upload_faculty_certificates(
    domain_id: int,
    request_model: FacultyCertificateUploadRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Upload and verify faculty course certificates (PDF, URL, or hybrid)."""
    enrollment = await get_faculty_enrollment(
        db, current_user.user_id, domain_id, request_model.enrollment_id
    )
    if enrollment.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete all course learning steps before uploading certificates",
        )

    if not request_model.data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No certificate items provided",
        )

    domain_stmt = select(ErpDomain).where(ErpDomain.domain_id == domain_id).limit(1)
    domain = (await erp_db.execute(domain_stmt)).scalar_one_or_none()
    if not domain:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course domain not found")
    if domain.academy_id == 32:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No need to verify this domain.",
        )

    name = (current_user.name or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Faculty name is missing")

    course_stmt = select(ErpCourse).where(ErpCourse.domain_id == domain_id, ErpCourse.is_active == "1")
    active_courses = (await erp_db.execute(course_stmt)).scalars().all()
    if not active_courses:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active courses found for this domain",
        )
    course_by_id = {course.course_id: course for course in active_courses}

    invalid_course_ids = [item.course_id for item in request_model.data if item.course_id not in course_by_id]
    if invalid_course_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid course_id(s) for this domain: {invalid_course_ids}",
        )

    comp_stmt = select(FacultyCourseCompletion).where(
        FacultyCourseCompletion.enrollment_id == enrollment.enrollment_id,
        FacultyCourseCompletion.domain_id == domain_id,
        FacultyCourseCompletion.user_id == current_user.user_id,
    )
    existing_completions = (await db.execute(comp_stmt)).scalars().all()
    completion_by_course = {comp.course_id: comp for comp in existing_completions}

    for course in active_courses:
        if course.course_id not in completion_by_course:
            comp = FacultyCourseCompletion(
                enrollment_id=enrollment.enrollment_id,
                user_id=current_user.user_id,
                domain_id=domain_id,
                course_id=course.course_id,
                verify_type="0",
                is_verified="0",
            )
            db.add(comp)
            completion_by_course[course.course_id] = comp

    await db.commit()

    final_results = []
    any_rejected = False

    try:
        for item in request_model.data:
            cour_comp = completion_by_course.get(item.course_id)
            if not cour_comp:
                cour_comp = FacultyCourseCompletion(
                    enrollment_id=enrollment.enrollment_id,
                    user_id=current_user.user_id,
                    domain_id=domain_id,
                    course_id=item.course_id,
                    verify_type="0",
                    is_verified="0",
                )
                db.add(cour_comp)
                await db.commit()
                await db.refresh(cour_comp)
                completion_by_course[item.course_id] = cour_comp

            if cour_comp.is_verified == "1":
                continue

            is_pdf_item = (
                domain_id in PDF_UPLOAD_DOMAINS
                or (domain_id in HYBRID_UPLOAD_DOMAINS and item.course_id in HYBRID_PDF_COURSE_IDS)
            )
            if is_pdf_item and not item.file:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Certificate PDF file is required for course_id {item.course_id}",
                )
            if not is_pdf_item and not (item.text and item.text.strip()):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Certificate URL is required for course_id {item.course_id}",
                )

            verify_type = cour_comp.verify_type or "0"
            if verify_type == "0" or cour_comp.verify_url is None or cour_comp.is_verified == "0":
                if is_pdf_item and item.file:
                    cour_comp.verify_url = save_faculty_certificate_pdf(
                        current_user.user_id, item.course_id, item.file
                    )
                    cour_comp.verify_type = "2"
                    cour_comp.is_verified = "0"
                elif not is_pdf_item:
                    cour_comp.verify_url = item.text.strip()
                    cour_comp.verify_type = "2"
                    cour_comp.is_verified = "0"
                await db.commit()

            if domain_id in MANUAL_REVIEW_DOMAINS:
                continue

            course_obj = course_by_id.get(item.course_id)
            cernm = course_obj.verify_name if course_obj else ""
            url_link = item.text.strip() if item.text else ""
            multipart_file = decode_base64_payload(item.file) if item.file else None

            try:
                result = await verify_certificate_by_domain(
                    domain_id, multipart_file, url_link, name, cernm
                )
            except Exception:
                result = {"nstatus": False, "cstatus": False}

            if result and result.get("cstatus") is True and result.get("nstatus") is True:
                cour_comp.is_verified = "1"
                cour_comp.verify_type = "2"
                cour_comp.verify_date = datetime.utcnow()
                cour_comp.reason = None
            elif result:
                cstatus = result.get("cstatus")
                nstatus = result.get("nstatus")
                if not cstatus and nstatus:
                    cour_comp.reason = "Incorrect Certificate Uploaded"
                elif not nstatus and cstatus:
                    cour_comp.reason = "Name mismatch"
                else:
                    cour_comp.reason = "Name mismatch and Incorrect Certificate Uploaded"
                cour_comp.is_verified = "0"
                cour_comp.verify_type = "0"
                cour_comp.verify_date = datetime.utcnow()
                any_rejected = True

            await db.commit()
            if result:
                final_results.append({"course_id": item.course_id, **result})

        uploaded_count_stmt = select(func.count(FacultyCourseCompletion.id)).where(
            FacultyCourseCompletion.enrollment_id == enrollment.enrollment_id,
            FacultyCourseCompletion.user_id == current_user.user_id,
        )
        uploaded_count = (await db.execute(uploaded_count_stmt)).scalar() or 0

        unverified_count_stmt = select(func.count(FacultyCourseCompletion.id)).where(
            FacultyCourseCompletion.enrollment_id == enrollment.enrollment_id,
            FacultyCourseCompletion.user_id == current_user.user_id,
            or_(
                FacultyCourseCompletion.is_verified != "1",
                FacultyCourseCompletion.is_verified.is_(None),
            ),
        )
        unverified_count = (await db.execute(unverified_count_stmt)).scalar() or 0

        if uploaded_count > 0 and unverified_count == 0:
            enrollment.verification_status = "verified"
            enrollment.verification_completed = True
            if enrollment.assessment_status == "locked":
                enrollment.assessment_status = "unlocked"
        elif any_rejected:
            enrollment.verification_status = "rejected"
            enrollment.verification_completed = False
        else:
            enrollment.verification_status = "submitted"
            enrollment.verification_completed = False

        await db.commit()
        await db.refresh(enrollment)

        return {
            "message": "verification completed",
            "enrollment_id": enrollment.enrollment_id,
            "verification_status": enrollment.verification_status,
            "verification_completed": enrollment.verification_completed,
            "assessment_status": enrollment.assessment_status,
            "results": final_results,
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Certificate verification failed: {str(e)}",
        )


@router.get("/courses/{domain_id}/assessment/questions", status_code=status.HTTP_200_OK)
async def get_faculty_assessment_questions(
    domain_id: int,
    enrollment_id: Optional[int] = Query(None, description="Optional enrollment ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Fetch 50 randomized MCQs (60 mins total) for an unlocked/failed FDP enrollment."""
    enrollment = await get_faculty_enrollment(db, current_user.user_id, domain_id, enrollment_id)
    if enrollment.assessment_status == "locked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Assessment is locked. Complete course and certificate verification first.",
        )
    if enrollment.assessment_status == "passed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assessment already passed.",
        )

    attempts_used = enrollment.assessment_attempts or 0
    if attempts_used >= FDP_ASSESSMENT_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Maximum assessment attempts reached. No reattempts remaining.",
        )

    domain_stmt = select(ErpDomain).where(ErpDomain.domain_id == domain_id).limit(1)
    domain = (await erp_db.execute(domain_stmt)).scalar_one_or_none()
    if not domain:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course domain not found")

    name = (current_user.name or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Faculty name is missing")

    exam_detail = {
        "name": name,
        "assessment": clean_text((domain.domain_name or "").replace("VIRTUAL INTERNSHIP", "")),
        "duration": FDP_ASSESSMENT_DURATION_MINUTES,
        "munite_per_mcq": FDP_ASSESSMENT_SECONDS_PER_MCQ,
        "total_mcq": FDP_ASSESSMENT_TOTAL_MCQ,
    }

    pool_stmt = select(
        ErpMcqBank.mcq_id,
        ErpMcqBank.domain_id,
        ErpMcqBank.ques_name,
        ErpMcqBank.mcq_type,
        ErpMcqBank.difficulty,
        ErpMcqBank.a,
        ErpMcqBank.b,
        ErpMcqBank.c,
        ErpMcqBank.d,
    ).where(
        ErpMcqBank.domain_id == domain_id,
        ErpMcqBank.mcq_type.in_(["1", "2"]),
        ErpMcqBank.is_active == "1",
    )
    pool = (await erp_db.execute(pool_stmt)).all()

    pools_by_type_and_difficulty: dict[str, dict[str, list]] = {
        "2": {"3": [], "2": [], "1": []},
        "1": {"3": [], "2": [], "1": []},
    }
    for q in pool:
        if q.mcq_type in pools_by_type_and_difficulty and q.difficulty in pools_by_type_and_difficulty[q.mcq_type]:
            pools_by_type_and_difficulty[q.mcq_type][q.difficulty].append(q)

    def _pick_by_difficulty(buckets: dict[str, list], target_count: int) -> list:
        picked = []
        for level in ("3", "2", "1"):
            remaining = target_count - len(picked)
            if remaining <= 0:
                break
            candidates = buckets[level]
            if len(candidates) >= remaining:
                picked.extend(random.sample(candidates, remaining))
            else:
                picked.extend(candidates)
        return picked

    selected_mcqs = _pick_by_difficulty(pools_by_type_and_difficulty["2"], FDP_ASSESSMENT_TYPE_2_MCQ)
    remaining_for_type_1 = FDP_ASSESSMENT_TOTAL_MCQ - len(selected_mcqs)
    selected_mcqs.extend(_pick_by_difficulty(pools_by_type_and_difficulty["1"], remaining_for_type_1))

    if len(selected_mcqs) < FDP_ASSESSMENT_TOTAL_MCQ:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not enough questions available for this assessment",
        )

    random.shuffle(selected_mcqs)

    mcq_ques = [
        {
            "question_id": q.mcq_id,
            "question": q.ques_name,
            "mcqtype": q.mcq_type,
            "options": [
                {"option_id": "A", "text": q.a},
                {"option_id": "B", "text": q.b},
                {"option_id": "C", "text": q.c},
                {"option_id": "D", "text": q.d},
            ],
        }
        for q in selected_mcqs
    ]

    return {
        "detail": exam_detail,
        "question": mcq_ques,
        "enrollment_id": enrollment.enrollment_id,
        "domain_id": domain_id,
        "assessment_status": enrollment.assessment_status,
        "attempts_used": attempts_used,
        "attempts_remaining": FDP_ASSESSMENT_MAX_ATTEMPTS - attempts_used,
        "max_attempts": FDP_ASSESSMENT_MAX_ATTEMPTS,
    }


@router.post("/courses/{domain_id}/assessment/submit", status_code=status.HTTP_200_OK)
async def submit_faculty_assessment(
    domain_id: int,
    post_data: FacultyAssessmentSubmitRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Evaluate submitted MCQ answers and update assessment score, grade, and status."""
    enrollment = await get_faculty_enrollment(db, current_user.user_id, domain_id, post_data.enrollment_id)
    if enrollment.assessment_status == "locked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Assessment is locked. Complete course and certificate verification first.",
        )
    if enrollment.assessment_status == "passed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assessment already passed.",
        )

    attempts_used = enrollment.assessment_attempts or 0
    if attempts_used >= FDP_ASSESSMENT_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Maximum assessment attempts reached. No reattempts remaining.",
        )

    try:
        if post_data.status == 3:
            enrollment.assessment_score = 0.0
            enrollment.grade = "F"
            enrollment.assessment_status = "failed"
            enrollment.assessment_attempts = attempts_used + 1
            await db.commit()
            await db.refresh(enrollment)
            attempts_remaining = max(0, FDP_ASSESSMENT_MAX_ATTEMPTS - enrollment.assessment_attempts)
            return {
                "status": False,
                "passed": False,
                "detail": "You have failed the assessment due to malpractice.",
                "enrollment_id": enrollment.enrollment_id,
                "domain_id": domain_id,
                "assessment_status": enrollment.assessment_status,
                "attempts_used": enrollment.assessment_attempts,
                "attempts_remaining": attempts_remaining,
                "max_attempts": FDP_ASSESSMENT_MAX_ATTEMPTS,
                "data": {},
            }

        question_ids = [item.question_id for item in post_data.data]
        mcqs_by_id: dict[int, str] = {}
        if question_ids:
            mcq_stmt = select(ErpMcqBank.mcq_id, ErpMcqBank.mcq_ans).where(
                ErpMcqBank.mcq_id.in_(question_ids),
                ErpMcqBank.domain_id == domain_id,
            )
            mcqs_by_id = {row.mcq_id: row.mcq_ans for row in (await erp_db.execute(mcq_stmt)).all()}

        correct_count = 0
        seen_qids = set()
        for item in post_data.data:
            if item.question_id in seen_qids:
                continue
            seen_qids.add(item.question_id)
            raw_ans = mcqs_by_id.get(item.question_id)
            if not raw_ans:
                continue
            expected = {a.strip().upper() for a in raw_ans.split(",") if a.strip()}
            submitted = {c.strip().upper() for c in item.choices if c and c.strip()}
            if expected and submitted == expected:
                correct_count += 1

        percentage = round((correct_count * 100) / FDP_ASSESSMENT_TOTAL_MCQ, 2)
        passed = percentage >= FDP_ASSESSMENT_PASS_PERCENTAGE
        grade = _calculate_fdp_grade(percentage)

        enrollment.assessment_score = percentage
        enrollment.grade = grade
        enrollment.assessment_status = "passed" if passed else "failed"
        enrollment.assessment_attempts = attempts_used + 1
        await db.commit()
        await db.refresh(enrollment)

        attempts_remaining = max(0, FDP_ASSESSMENT_MAX_ATTEMPTS - enrollment.assessment_attempts)
        if passed:
            detail_msg = f"You have passed the assessment with Grade {grade} ({percentage}%)."
        elif attempts_remaining > 0:
            detail_msg = (
                f"You scored {percentage}% (Grade {grade}). Minimum {FDP_ASSESSMENT_PASS_PERCENTAGE}% "
                f"required to pass. Please reattempt ({attempts_remaining} reattempt(s) remaining)."
            )
        else:
            detail_msg = (
                f"You scored {percentage}% (Grade {grade}). Minimum {FDP_ASSESSMENT_PASS_PERCENTAGE}% "
                "required to pass. No reattempts remaining."
            )

        return {
            "status": True,
            "passed": passed,
            "detail": detail_msg,
            "enrollment_id": enrollment.enrollment_id,
            "domain_id": domain_id,
            "assessment_status": enrollment.assessment_status,
            "attempts_used": enrollment.assessment_attempts,
            "attempts_remaining": attempts_remaining,
            "max_attempts": FDP_ASSESSMENT_MAX_ATTEMPTS,
            "data": {
                "score": percentage,
                "grade": grade,
                "total_questions": FDP_ASSESSMENT_TOTAL_MCQ,
                "attempted": len(seen_qids),
                "correct": correct_count,
                "duration": f"{FDP_ASSESSMENT_DURATION_MINUTES} min",
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to submit assessment: {str(e)}",
        )


@router.get("/wishlist", status_code=status.HTTP_200_OK)
async def get_course_wishlist(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Return all corporate courses wishlisted by the authenticated educator."""
    wishlist_rows = (
        await db.execute(
            select(FacultyCourseWishlist)
            .where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.course_source == "corporate",
            )
            .order_by(FacultyCourseWishlist.created_at.desc())
        )
    ).scalars().all()

    if not wishlist_rows:
        return {"total_wishlisted": 0, "courses": []}

    domain_ids = [row.domain_id for row in wishlist_rows]
    erp_rows = (
        await erp_db.execute(
            select(ErpDomain, ErpCorporateAcademy)
            .outerjoin(ErpCorporateAcademy, ErpDomain.academy_id == ErpCorporateAcademy.academy_id)
            .where(ErpDomain.domain_id.in_(domain_ids))
        )
    ).all()
    erp_map = {domain.domain_id: (domain, academy) for domain, academy in erp_rows}

    enrolled_ids = set(
        (
            await db.execute(
                select(FacultyLearningEnrollment.course_id).where(
                    FacultyLearningEnrollment.user_id == current_user.user_id,
                    FacultyLearningEnrollment.course_source == "corporate",
                    FacultyLearningEnrollment.course_id.in_(domain_ids),
                )
            )
        ).scalars().all()
    )

    courses = []
    for row in wishlist_rows:
        erp_entry = erp_map.get(row.domain_id)
        if not erp_entry:
            continue
        domain, academy = erp_entry
        courses.append({
            "wishlist_id": row.id,
            "domain_id": domain.domain_id,
            "domain_name": domain.domain_name,
            "domain_description": domain.domain_description,
            "domain_thumbnail": domain.domain_thumbnail,
            "logo_info": os.path.basename(domain.domain_thumbnail) if domain.domain_thumbnail else None,
            "category_tag": domain.category_tag,
            "category_tags": split_category_tags(domain.category_tag),
            "academy_id": domain.academy_id,
            "academy_name": academy.academy_name if academy else None,
            "academy_brand": academy.academy_brand if academy else None,
            "duration_label": "1 month",
            "is_enrolled": domain.domain_id in enrolled_ids,
            "is_wishlisted": True,
            "wishlisted_at": row.created_at,
        })

    return {"total_wishlisted": len(courses), "courses": courses}


@router.post("/courses/{domain_id}/wishlist", status_code=status.HTTP_200_OK)
async def add_course_to_wishlist(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
    erp_db: AsyncSession = Depends(get_erp_db),
):
    """Idempotently add an active corporate course to the member's wishlist."""
    domain = (
        await erp_db.execute(
            select(ErpDomain.domain_id).where(
                ErpDomain.domain_id == domain_id,
                *_corporate_domain_filters(),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if not domain:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found.",
        )

    existing = (
        await db.execute(
            select(FacultyCourseWishlist).where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.domain_id == domain_id,
                FacultyCourseWishlist.course_source == "corporate",
            ).limit(1)
        )
    ).scalar_one_or_none()
    if existing:
        return {
            "message": "Course is already in your wishlist.",
            "domain_id": domain_id,
            "is_wishlisted": True,
            "wishlisted_at": existing.created_at,
        }

    entry = FacultyCourseWishlist(
        user_id=current_user.user_id,
        domain_id=domain_id,
        course_source="corporate",
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)

    return {
        "message": "Course added to wishlist.",
        "domain_id": domain_id,
        "is_wishlisted": True,
        "wishlisted_at": entry.created_at,
    }


@router.delete("/courses/{domain_id}/wishlist", status_code=status.HTTP_200_OK)
async def remove_course_from_wishlist(
    domain_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Remove a course from the member's wishlist."""
    existing = (
        await db.execute(
            select(FacultyCourseWishlist).where(
                FacultyCourseWishlist.user_id == current_user.user_id,
                FacultyCourseWishlist.domain_id == domain_id,
                FacultyCourseWishlist.course_source == "corporate",
            ).limit(1)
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
        "domain_id": domain_id,
        "is_wishlisted": False,
    }
