import base64
import io
import logging
import textwrap
from typing import Any
from uuid import uuid4

import httpx
from PIL import Image, ImageDraw, ImageFont

from app.core.config import settings
from app.services.s3 import upload_to_s3

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
IMAGE_CANDIDATE_MODELS = (
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-image",
    "gemini-3-pro-image",
)

WIDTH = 1280
HEIGHT = 720


def _build_pillow_fallback(
    title: str,
    category_tag: str | None = None,
    level: str | None = None,
    duration_label: str | None = None,
) -> bytes:
    """Create a sleek EduSkills-branded 1280x720 fallback wallpaper using Pillow."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (11, 37, 69))
    draw = ImageDraw.Draw(img)

    # Subtle vertical-diagonal navy gradient
    for y in range(HEIGHT):
        ratio = y / HEIGHT
        r = int(11 + ratio * 12)
        g = int(37 + ratio * 22)
        b = int(69 + ratio * 38)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b))

    # Decorative geometric accent shapes (orange + soft blue)
    draw.ellipse((920, -140, 1460, 400), fill=(243, 111, 33))
    draw.ellipse((-180, 440, 320, 940), fill=(32, 82, 149))
    draw.rectangle((72, 230, 176, 238), fill=(243, 111, 33))

    try:
        font_pill = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 54)
        font_meta = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        font_pill = ImageFont.load_default()
        font_title = ImageFont.load_default()
        font_meta = ImageFont.load_default()

    # Category pill
    pill_text = (category_tag or "EduSkills Educator Community").upper()[:36]
    draw.rounded_rectangle((72, 150, 72 + max(260, len(pill_text) * 16 + 44), 202), radius=26, fill=(243, 111, 33))
    draw.text((94, 163), pill_text, fill=(255, 255, 255), font=font_pill)

    # Wrapped title
    lines = textwrap.wrap(title, width=28)[:3]
    y_cursor = 268
    for line in lines:
        draw.text((72, y_cursor), line, fill=(255, 255, 255), font=font_title)
        y_cursor += 68

    # Meta line
    parts = [p for p in (level.capitalize() if level else None, duration_label, "EduSkills") if p]
    meta_text = "  •  ".join(parts)
    draw.text((72, HEIGHT - 96), meta_text, fill=(217, 226, 236), font=font_meta)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _resize_to_16_9_png(image_bytes: bytes) -> bytes:
    """Center-crop & resize generated image to crisp 1280x720 PNG."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        target_ratio = WIDTH / HEIGHT
        src_w, src_h = rgb.size
        src_ratio = src_w / src_h
        if src_ratio > target_ratio:
            new_w = int(src_h * target_ratio)
            left = (src_w - new_w) // 2
            rgb = rgb.crop((left, 0, left + new_w, src_h))
        elif src_ratio < target_ratio:
            new_h = int(src_w / target_ratio)
            top = (src_h - new_h) // 2
            rgb = rgb.crop((0, top, src_w, top + new_h))
        final = rgb.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        final.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


async def _generate_ai_artwork(
    *,
    title: str,
    category_tag: str | None = None,
    overview: str | None = None,
) -> tuple[bytes | None, str | None]:
    """Call Gemini Image (Nano Banana) to create custom text-free 16:9 course wallpaper art."""
    if not settings.GEMINI_API_KEY:
        return None, None

    topic_context = f"Course title: {title}."
    if category_tag:
        topic_context += f" Category: {category_tag}."
    if overview:
        topic_context += f" Summary: {overview[:350]}"

    prompt = (
        f"Create a modern, clean, high-resolution 16:9 editorial illustration wallpaper for an online "
        f"university educator course. {topic_context} "
        f"Style: sleek corporate-academic flat/isometric digital art with deep navy blue (#0B2545), "
        f"warm orange (#F36F21) accents, crisp lighting, subtle depth. "
        f"IMPORTANT: Include NO text, NO words, NO letters, NO numbers, NO watermarks, NO logos anywhere in the image."
    )

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["IMAGE", "TEXT"],
        },
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        for model in IMAGE_CANDIDATE_MODELS:
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            try:
                logger.info("[ThumbnailGen] Trying Gemini image model=%s for %r", model, title)
                resp = await client.post(url, params={"key": settings.GEMINI_API_KEY}, json=payload)
                if resp.status_code >= 400:
                    logger.warning(
                        "[ThumbnailGen] model=%s failed (%s): %s",
                        model,
                        resp.status_code,
                        resp.text[:250],
                    )
                    continue
                data = resp.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        raw_bytes = base64.b64decode(inline["data"])
                        png_bytes = _resize_to_16_9_png(raw_bytes)
                        logger.info("[ThumbnailGen] Generated AI wallpaper via %s (%d bytes)", model, len(png_bytes))
                        return png_bytes, model
            except Exception as exc:
                logger.warning("[ThumbnailGen] Exception with model=%s: %s", model, exc)
                continue

    return None, None


async def generate_and_upload_course_thumbnail(
    *,
    course_id: int,
    title: str,
    category_tag: str | None = None,
    overview: str | None = None,
    level: str | None = None,
    duration_label: str | None = None,
) -> tuple[str | None, bool, str]:
    """
    Generate a custom 16:9 course wallpaper (AI artwork via Gemini Image,
    with automatic Pillow EduSkills fallback) and upload it to AWS S3.
    Returns (s3_key_or_none, used_ai, model_name).
    """
    png_bytes, used_model = await _generate_ai_artwork(
        title=title,
        category_tag=category_tag,
        overview=overview,
    )
    used_ai = png_bytes is not None
    if png_bytes is None:
        logger.info("[ThumbnailGen] Falling back to branded Pillow thumbnail for course_id=%d", course_id)
        png_bytes = _build_pillow_fallback(
            title=title,
            category_tag=category_tag,
            level=level,
            duration_label=duration_label,
        )
        used_model = "pillow-fallback"

    s3_key = f"community_courses/{course_id}/thumbnail_{uuid4().hex}.png"
    uploaded = upload_to_s3(
        file_content=png_bytes,
        object_name=s3_key,
        content_type="image/png",
    )
    if not uploaded:
        logger.error("[ThumbnailGen] Failed to upload thumbnail to S3 for course_id=%d", course_id)
        return None, used_ai, used_model

    return s3_key, used_ai, used_model
