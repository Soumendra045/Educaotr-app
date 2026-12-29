import logging
from urllib.parse import urlparse

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import settings

logger = logging.getLogger(__name__)

_s3_client = None


def get_s3_client():
    """Lazily initialize the boto3 S3 client so startup never fails if AWS env vars are unset."""
    global _s3_client
    if _s3_client is None:
        _s3_client = boto3.client(
            "s3",
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_REGION,
            endpoint_url=f"https://s3.{settings.AWS_REGION}.amazonaws.com",
        )
    return _s3_client


def is_s3_configured() -> bool:
    return bool(
        settings.AWS_ACCESS_KEY_ID
        and settings.AWS_SECRET_ACCESS_KEY
        and settings.S3_BUCKET_NAME
    )


def upload_to_s3(
    file_content: bytes,
    object_name: str,
    bucket: str | None = None,
    content_type: str | None = None,
) -> bool:
    if not is_s3_configured():
        logger.error("AWS S3 credentials or bucket are not configured.")
        return False

    target_bucket = bucket or settings.S3_BUCKET_NAME
    try:
        extra_args = {}
        if content_type:
            extra_args["ContentType"] = content_type
        get_s3_client().put_object(
            Bucket=target_bucket,
            Key=object_name.lstrip("/"),
            Body=file_content,
            **extra_args,
        )
        return True
    except (BotoCoreError, ClientError, Exception) as exc:
        logger.error("Error uploading %s to S3: %s", object_name, exc)
        return False


def delete_from_s3(object_name: str | None, bucket: str | None = None) -> bool:
    if not object_name or not is_s3_configured():
        return False
    clean = str(object_name).strip()
    if clean.startswith(("http://", "https://", "data:")):
        return False
    target_bucket = bucket or settings.S3_BUCKET_NAME
    try:
        get_s3_client().delete_object(Bucket=target_bucket, Key=clean.lstrip("/"))
        return True
    except (BotoCoreError, ClientError, Exception) as exc:
        logger.warning("Failed to delete S3 object %s: %s", clean, exc)
        return False


def generate_presigned_url(
    object_name: str | None,
    bucket: str | None = None,
    expiration: int = 3600,
) -> str | None:
    """
    Generate a presigned S3 GET URL for stored keys.
    Returns external URLs (e.g. Google OAuth avatars) and data URLs unchanged.
    """
    if not object_name:
        return None

    clean_name = str(object_name).strip()
    if clean_name.startswith("data:"):
        return clean_name

    if clean_name.startswith(("http://", "https://")):
        try:
            parsed = urlparse(clean_name)
            path = parsed.path.lstrip("/")
            current_bucket = bucket or settings.S3_BUCKET_NAME
            if current_bucket and path.startswith(f"{current_bucket}/"):
                path = path[len(f"{current_bucket}/") :]
            if "s3" in parsed.netloc.lower() or path.startswith(("profile_images/", "uploads/")):
                clean_name = path
            else:
                return clean_name
        except Exception:
            return clean_name

    clean_name = clean_name.lstrip("/")
    if not is_s3_configured():
        return clean_name

    target_bucket = bucket or settings.S3_BUCKET_NAME
    try:
        return get_s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": target_bucket, "Key": clean_name},
            ExpiresIn=expiration,
        )
    except (BotoCoreError, ClientError, Exception) as exc:
        logger.error("Failed to generate presigned URL for %s: %s", clean_name, exc)
        return None
