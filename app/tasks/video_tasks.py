import asyncio
import logging
import os
import shutil
import time
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.celery_app import celery_app
from app.core.config import settings
from app.db.session import AsyncSessionLocal, async_engine
from app.models.community_courses import (
    AIUsageLog,
    CommunityCourse,
    CommunityCourseLesson,
    CommunityCourseModule,
)
from app.services.course_generator_service import generate_lesson_video_scenes
from app.services.gdrive import delete_from_drive, upload_video_to_drive
from app.services.s3 import delete_from_s3, upload_to_s3
from app.services.video_generator_service import build_lesson_video_mp4

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


async def _run_lesson_video_pipeline(lesson_id: int, admin_user_id: int | None = None) -> dict:
    t_start = time.perf_counter()
    usage_records: list[dict] = []
    tmp_dir: str | None = None

    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                select(CommunityCourseLesson, CommunityCourseModule, CommunityCourse)
                .join(
                    CommunityCourseModule,
                    CommunityCourseModule.module_id == CommunityCourseLesson.module_id,
                )
                .join(
                    CommunityCourse,
                    CommunityCourse.course_id == CommunityCourseModule.course_id,
                )
                .where(CommunityCourseLesson.lesson_id == lesson_id)
            )
        ).first()
        if not row:
            return {"status": "skipped", "reason": "lesson_not_found", "lesson_id": lesson_id}

        lesson, module, course = row
        course_id = course.course_id
        course_title = course.title
        course_level = course.level
        module_title = module.title
        lesson_title = lesson.title
        lesson_content = lesson.content_text
        educator_tip = lesson.educator_tip
        target_minutes = int(lesson.duration_minutes or 8)
        old_url = lesson.content_url

        lesson.video_status = "rendering"
        lesson.video_error = None
        lesson.updated_at = datetime.utcnow()
        await db.commit()

    try:
        # 0. Fail fast if Google Drive storage is selected without valid config/key
        storage_backend = (settings.VIDEO_STORAGE_BACKEND or "s3").strip().lower()
        if storage_backend == "gdrive":
            import os
            if not (settings.GOOGLE_DRIVE_FOLDER_ID or "").strip():
                raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID is not configured in .env.")
            creds_path = (settings.GOOGLE_DRIVE_CREDENTIALS_PATH or "").strip()
            if not creds_path or not os.path.isfile(creds_path):
                raise RuntimeError(f"Google Drive credentials file not found: {creds_path or '(not set)'}")

        # 1. Generate storyboard + female narration script via Gemini
        logger.info("[VideoTask] START lesson_id=%d title=%r", lesson_id, lesson_title)
        scenes = await generate_lesson_video_scenes(
            course_title=course_title,
            level=course_level,
            module_title=module_title,
            lesson_title=lesson_title,
            lesson_content=lesson_content,
            educator_tip=educator_tip,
            target_minutes=target_minutes,
            usage_collector=usage_records,
        )
        if not scenes:
            raise RuntimeError("Gemini returned empty storyboard scenes.")

        # 2. Synthesize female Indian English voiceover (edge-tts) + bespoke scenes + audio mix + HyperFrames MP4
        tmp_dir, mp4_path, duration_sec = await build_lesson_video_mp4(
            course_title=course_title,
            lesson_title=lesson_title,
            scenes=scenes,
            voice=settings.EDGE_TTS_VOICE,
            usage_collector=usage_records,
        )

        # Itemized AI cost calculation (saved to AIUsageLog AND logged clearly)
        storyboard_cost = sum(
            float(r.get("total_cost_usd") or 0)
            for r in usage_records
            if r.get("purpose") == "lesson_video_scenes"
        )
        bespoke_cost = sum(
            float(r.get("total_cost_usd") or 0)
            for r in usage_records
            if str(r.get("purpose") or "").startswith("bespoke_scene_")
        )
        total_ai_cost = storyboard_cost + bespoke_cost
        total_tokens = sum(int(r.get("total_tokens") or 0) for r in usage_records)
        logger.info(
            "[VideoTask] COST lesson_id=%d model=%s tokens=%d storyboard=$%.6f bespoke_scenes=$%.6f total_cost=$%.6f",
            lesson_id,
            settings.GEMINI_MODEL,
            total_tokens,
            storyboard_cost,
            bespoke_cost,
            total_ai_cost,
        )

        # 3. Upload final compressed MP4 to configured storage (Google Drive or AWS S3)
        file_size = os.path.getsize(mp4_path)
        storage_backend = (settings.VIDEO_STORAGE_BACKEND or "s3").strip().lower()
        if storage_backend == "gdrive":
            filename = f"course_{course_id}_lesson_{lesson_id}_{uuid4().hex[:8]}.mp4"
            _, content_url = await asyncio.to_thread(upload_video_to_drive, mp4_path, filename)
        else:
            with open(mp4_path, "rb") as fh:
                mp4_bytes = fh.read()
            s3_key = f"community_courses/{course_id}/{lesson_id}_{uuid4().hex}.mp4"
            if not upload_to_s3(file_content=mp4_bytes, object_name=s3_key, content_type="video/mp4"):
                raise RuntimeError("Failed to upload rendered MP4 to AWS S3.")
            content_url = s3_key

        # 4. Update DB & log AI usage/cost
        async with AsyncSessionLocal() as db:
            lesson = (
                await db.execute(
                    select(CommunityCourseLesson).where(CommunityCourseLesson.lesson_id == lesson_id)
                )
            ).scalar_one()
            lesson.content_type = "video"
            lesson.content_url = content_url
            lesson.duration_minutes = max(1, round(duration_sec / 60))
            lesson.video_status = "ready"
            lesson.video_error = None
            lesson.updated_at = datetime.utcnow()

            for rec in usage_records:
                db.add(AIUsageLog(user_id=admin_user_id, course_id=course_id, **rec))
            await db.commit()

        if old_url and old_url != content_url:
            if old_url.startswith("community_courses/"):
                delete_from_s3(old_url)
            elif "drive.google.com" in old_url:
                await asyncio.to_thread(delete_from_drive, old_url)

        elapsed = time.perf_counter() - t_start
        logger.info(
            "[VideoTask] COMPLETE lesson_id=%d storage=%s url=%s duration=%.1fs size=%d bytes elapsed=%.1fs",
            lesson_id,
            storage_backend,
            content_url,
            duration_sec,
            file_size,
            elapsed,
        )
        return {
            "status": "ready",
            "lesson_id": lesson_id,
            "storage": storage_backend,
            "content_url": content_url,
            "duration_seconds": round(duration_sec, 1),
            "size_bytes": file_size,
            "ai_tokens": total_tokens,
            "storyboard_cost_usd": round(storyboard_cost, 6),
            "bespoke_scenes_cost_usd": round(bespoke_cost, 6),
            "total_ai_cost_usd": round(total_ai_cost, 6),
        }
    except Exception as exc:
        err_msg = str(exc)[:1000]
        logger.error("[VideoTask] FAILED lesson_id=%d: %s", lesson_id, err_msg)
        async with AsyncSessionLocal() as db:
            lesson = (
                await db.execute(
                    select(CommunityCourseLesson).where(CommunityCourseLesson.lesson_id == lesson_id)
                )
            ).scalar_one_or_none()
            if lesson:
                lesson.video_status = "failed"
                lesson.video_error = err_msg
                lesson.updated_at = datetime.utcnow()
            for rec in usage_records:
                db.add(AIUsageLog(user_id=admin_user_id, course_id=course_id, **rec))
            await db.commit()
        raise
    finally:
        await async_engine.dispose()
        if tmp_dir and shutil.os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)


@celery_app.task(
    name="app.tasks.video_tasks.generate_lesson_video_task",
    bind=True,
    max_retries=1,
    default_retry_delay=30,
)
def generate_lesson_video_task(self, lesson_id: int, admin_user_id: int | None = None):
    """Celery task that renders one HyperFrames lesson video with female voiceover and uploads to S3."""
    try:
        return asyncio.run(_run_lesson_video_pipeline(lesson_id, admin_user_id))
    except Exception as exc:
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        return {"status": "failed", "lesson_id": lesson_id, "error": str(exc)[:500]}
