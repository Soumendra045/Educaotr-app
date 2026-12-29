import io
import logging
from dataclasses import dataclass
from typing import Optional, Set

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

DEFAULT_ALLOWED_MIME_TYPES: Set[str] = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/gif",
}

FORMAT_TO_EXT = {
    "jpeg": ".jpg",
    "jpg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "gif": ".gif",
}

FORMAT_TO_MIME = {
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}


@dataclass
class ValidatedImage:
    content: bytes
    extension: str
    content_type: str
    width: int
    height: int
    size_bytes: int


async def validate_image_upload(
    file: UploadFile,
    min_size: int = 1024,             # 1 KB
    max_size: int = 500 * 1024,       # 500 KB
    allowed_mime_types: Optional[Set[str]] = None,
    max_dimension: int = 4096,
    min_dimension: int = 10,
) -> ValidatedImage:
    """
    5-stage image validator matching HR Community backend:
    1. File size bounds
    2. MIME type check
    3. Magic bytes / real image verification via Pillow
    4. Dimension bounds check
    5. Returns sanitized image metadata ready for S3 upload
    """
    if allowed_mime_types is None:
        allowed_mime_types = DEFAULT_ALLOWED_MIME_TYPES

    if not file:
        raise HTTPException(status_code=400, detail="No image file provided.")

    # Stage 1: File size
    content = await file.read()
    file_size = len(content)

    if file_size < min_size:
        raise HTTPException(
            status_code=400,
            detail=f"Image file is empty or too small. Minimum required size is {min_size // 1024} KB.",
        )

    if file_size > max_size:
        max_mb = max_size / (1024 * 1024)
        max_label = f"{max_mb:.1f} MB" if max_mb >= 1 else f"{max_size // 1024} KB"
        raise HTTPException(
            status_code=400,
            detail=f"Image size exceeds the maximum allowed limit of {max_label}.",
        )

    # Stage 2: MIME type
    raw_content_type = (file.content_type or "").lower().strip()
    if raw_content_type not in allowed_mime_types and not raw_content_type.startswith("image/"):
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Please upload a valid image (JPEG, PNG, WebP, or GIF).",
        )

    # Stage 3: Magic bytes verification with Pillow
    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
        with Image.open(io.BytesIO(content)) as img:
            img_format = (img.format or "").lower()
            width, height = img.size
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        logger.warning("Rejected invalid image upload: %s", exc)
        raise HTTPException(
            status_code=400,
            detail="File is not a valid image or is corrupted.",
        ) from exc

    if img_format not in FORMAT_TO_EXT:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image format. Please upload JPEG, PNG, WebP, or GIF.",
        )

    # Stage 4: Dimensions
    if width < min_dimension or height < min_dimension:
        raise HTTPException(
            status_code=400,
            detail=f"Image dimensions are too small. Minimum is {min_dimension}x{min_dimension} px.",
        )
    if width > max_dimension or height > max_dimension:
        raise HTTPException(
            status_code=400,
            detail=f"Image dimensions exceed maximum allowed size of {max_dimension}x{max_dimension} px.",
        )

    return ValidatedImage(
        content=content,
        extension=FORMAT_TO_EXT[img_format],
        content_type=FORMAT_TO_MIME[img_format],
        width=width,
        height=height,
        size_bytes=file_size,
    )
