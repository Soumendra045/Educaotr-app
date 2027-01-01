import base64
import json
import os
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.erp_content import ErpAcademyModule, ErpAcademyWeek, ErpStep
from app.models.fdp_learning import FacultyLearningEnrollment
from app.services.certificate_verifiers import (
    altair_verification2,
    alteryx_verification2,
    aws_new_verifications,
    aws_verification2,
    bently_verification2,
    celonis_verification2,
    employability_verification2,
    fortinet_verification2,
    juniper_verification2,
    mendix_verification2,
    microchip_verification2,
    midas_verification2,
    paloalto_verification2,
    uipath_verification2,
    zscaler_verification2,
)

EXCLUDED_OUTCOMES = {"an aicte-eduskills certificate"}

PDF_UPLOAD_DOMAINS = {
    4, 5, 7, 8, 10, 12, 13, 21, 22, 24, 25, 33, 34, 35,
    41, 42, 43, 47, 49, 50, 51, 52, 53, 111, 112, 113,
}
HYBRID_UPLOAD_DOMAINS = {9, 17}
HYBRID_PDF_COURSE_IDS = {41, 44, 54}
URL_COURSE_IDS = {17, 18, 40, 45}
MANUAL_REVIEW_DOMAINS = {16, 18, 29, 30, 31, 32}


def split_category_tags(raw_tags: Optional[str]) -> list[str]:
    if not raw_tags:
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for part in raw_tags.split(","):
        cleaned = part.strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            tags.append(cleaned)
    return tags


def parse_outcomes(raw_outcomes: Optional[str]) -> list[str]:
    if not raw_outcomes or not raw_outcomes.strip():
        return []
    text = raw_outcomes.strip()
    items: list[str] = []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            items = [str(item).strip() for item in parsed if str(item).strip()]
    except (ValueError, TypeError):
        pass

    if not items:
        for line in text.replace(";", "\n").splitlines():
            cleaned = line.strip().lstrip("-*•").strip()
            if cleaned:
                items.append(cleaned)

    return [item for item in items if item.lower() not in EXCLUDED_OUTCOMES]


def parse_skills(category_tag: Optional[str], module_subjects: list[str]) -> list[str]:
    skills: list[str] = []
    seen: set[str] = set()

    def _add(value: Optional[str]) -> None:
        if not value:
            return
        cleaned = value.strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            skills.append(cleaned)

    if category_tag:
        for tag in category_tag.split(","):
            _add(tag)
    for subject in module_subjects:
        _add(subject)
    return skills


def parse_completed_step_ids(raw_steps: Optional[str]) -> list[int]:
    if not raw_steps:
        return []
    try:
        parsed = json.loads(raw_steps)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    result: list[int] = []
    seen: set[int] = set()
    for item in parsed:
        try:
            step_id = int(item)
        except (ValueError, TypeError):
            continue
        if step_id not in seen:
            seen.add(step_id)
            result.append(step_id)
    return result


async def get_ordered_modules_and_steps(
    erp_db: AsyncSession, domain_id: int
) -> tuple[list[ErpAcademyModule], dict[int, list[ErpStep]]]:
    week_stmt = (
        select(ErpAcademyWeek.week_id)
        .where(
            ErpAcademyWeek.domain_id == domain_id,
            or_(
                ErpAcademyWeek.week_sequence_number.is_(None),
                ErpAcademyWeek.week_sequence_number.notin_([9, 10]),
            ),
        )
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
            .where(
                ErpStep.module_id.in_(module_ids),
                or_(ErpStep.is_assessment.is_(None), ErpStep.is_assessment != "1"),
                or_(ErpStep.isquiz.is_(None), ErpStep.isquiz != "1"),
                ErpStep.button_name.is_(None),
            )
            .order_by(ErpStep.steps_sequence_number.asc(), ErpStep.step_id.asc())
        )
        steps = list((await erp_db.execute(step_stmt)).scalars().all())

    steps_by_module: dict[int, list[ErpStep]] = {}
    for step in steps:
        if step.module_id is not None:
            steps_by_module.setdefault(step.module_id, []).append(step)

    modules = [mod for mod in modules if steps_by_module.get(mod.module_id)]
    return modules, steps_by_module


def get_certificate_upload_mode(domain_id: int) -> int:
    """Return upload mode for frontend: 0=PDF, 1=URL, 2=Hybrid(URL+PDF)."""
    if domain_id in PDF_UPLOAD_DOMAINS:
        return 0
    if domain_id in HYBRID_UPLOAD_DOMAINS:
        return 2
    return 1


async def get_faculty_enrollment(
    db: AsyncSession,
    user_id: int,
    domain_id: int,
    enrollment_id: Optional[int] = None,
) -> FacultyLearningEnrollment:
    stmt = select(FacultyLearningEnrollment).where(
        FacultyLearningEnrollment.user_id == user_id,
        FacultyLearningEnrollment.course_id == domain_id,
        FacultyLearningEnrollment.course_source == "corporate",
    )
    if enrollment_id is not None:
        stmt = stmt.where(FacultyLearningEnrollment.enrollment_id == enrollment_id)
    stmt = stmt.order_by(FacultyLearningEnrollment.enrollment_id.desc()).limit(1)
    enrollment = (await db.execute(stmt)).scalar_one_or_none()
    if not enrollment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Faculty course enrollment not found",
        )
    return enrollment


async def verify_certificate_by_domain(
    domain_id: int,
    multipart_file: Optional[bytes],
    url_link: str,
    name: str,
    cernm: str,
) -> Optional[dict]:
    if domain_id in MANUAL_REVIEW_DOMAINS:
        return None

    url_verifiers = {
        **{d: aws_verification2 for d in (1, 2, 3, 56)},
        **{d: celonis_verification2 for d in (6, 20, 59)},
        **{d: microchip_verification2 for d in (11, 39, 121)},
    }
    if domain_id in url_verifiers:
        return await url_verifiers[domain_id](url_link, name, cernm)

    if domain_id == 113:
        return await mendix_verification2(multipart_file, name, cernm)

    hybrid_verifiers = {
        4: paloalto_verification2,
        **{d: juniper_verification2 for d in (7, 8, 24, 111)},
        9: alteryx_verification2,
        **{d: uipath_verification2 for d in (10, 42, 43)},
        12: fortinet_verification2,
        **{d: zscaler_verification2 for d in (13, 25, 112)},
        **{d: bently_verification2 for d in (17, 19)},
        **{d: altair_verification2 for d in (21, 22, 41)},
        33: employability_verification2,
        **{d: midas_verification2 for d in (34, 35)},
        **{d: aws_new_verifications for d in (47, 49, 50, 51, 52, 53)},
    }
    verifier = hybrid_verifiers.get(domain_id)
    if not verifier:
        return None
    return await verifier(multipart_file, url_link, name, cernm)


def decode_base64_payload(encoded_file: str) -> bytes:
    payload = encoded_file.strip()
    if "," in payload and payload.lower().startswith("data:"):
        payload = payload.split(",", 1)[1]
    return base64.b64decode(payload)


def save_faculty_certificate_pdf(user_id: int, course_id: int, encoded_file: str) -> str:
    file_data = decode_base64_payload(encoded_file)
    file_name = f"{user_id}-{course_id}.pdf"
    os.makedirs(settings.FDP_CERT_UPLOAD_DIR, exist_ok=True)
    file_path = os.path.join(settings.FDP_CERT_UPLOAD_DIR, file_name)
    with open(file_path, "wb") as pdf_file:
        pdf_file.write(file_data)
    return f"{settings.FDP_CERT_S3_BASE_URL.rstrip('/')}/{file_name}"
