import logging
import os
import re
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive"]
_DRIVE_ID_RE = re.compile(r"(?:/d/|id=)([a-zA-Z0-9_-]{10,})")


def _get_drive_service():
    """
    Build a Google Drive v3 API client.
    Automatically supports:
    - OAuth user token JSON (recommended for personal Gmail My Drive — has storage quota)
    - Service account JSON (for Google Workspace Shared Drives)
    """
    import json

    creds_path = (settings.GOOGLE_DRIVE_CREDENTIALS_PATH or "").strip()
    if not creds_path:
        raise RuntimeError("GOOGLE_DRIVE_CREDENTIALS_PATH is not configured in .env.")
    if not os.path.isfile(creds_path):
        raise RuntimeError(f"Google Drive credentials file not found: {creds_path}")

    with open(creds_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    from googleapiclient.discovery import build

    if raw.get("type") == "authorized_user" or "refresh_token" in raw:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = Credentials.from_authorized_user_info(raw, scopes=SCOPES)
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
            try:
                with open(creds_path, "w", encoding="utf-8") as fh:
                    fh.write(creds.to_json())
            except OSError:
                pass
    else:
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(raw, scopes=SCOPES)

    return build("drive", "v3", credentials=creds, cache_discovery=False)


def extract_drive_file_id(url_or_id: str | None) -> Optional[str]:
    """Extract a Google Drive file ID from a share/preview/download URL (or raw ID)."""
    if not url_or_id:
        return None
    s = str(url_or_id).strip()
    if "drive.google.com" in s:
        m = _DRIVE_ID_RE.search(s)
        return m.group(1) if m else None
    return s if re.fullmatch(r"[a-zA-Z0-9_-]{10,}", s) else None


def build_drive_video_url(file_id: str, mode: str | None = None) -> str:
    """Return either an embeddable preview URL (recommended) or direct download URL."""
    selected = (mode or settings.GOOGLE_DRIVE_URL_MODE or "preview").strip().lower()
    if selected == "direct":
        return f"https://drive.google.com/uc?export=download&id={file_id}"
    return f"https://drive.google.com/file/d/{file_id}/preview"


def upload_video_to_drive(mp4_path: str, filename: str, folder_id: str | None = None) -> tuple[str, str]:
    """
    Upload an MP4 file to Google Drive, grant anyone-with-link read access,
    and return (file_id, playable_url).
    """
    from googleapiclient.http import MediaFileUpload

    target_folder = (folder_id or settings.GOOGLE_DRIVE_FOLDER_ID or "").strip()
    if not target_folder:
        raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID is not configured in .env.")

    service = _get_drive_service()
    metadata = {
        "name": filename,
        "parents": [target_folder],
    }
    media = MediaFileUpload(mp4_path, mimetype="video/mp4", resumable=True)
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id, name", supportsAllDrives=True)
        .execute()
    )
    file_id = created["id"]

    # Allow anyone with the link to view/stream this lesson video
    service.permissions().create(
        fileId=file_id,
        body={"type": "anyone", "role": "reader"},
        supportsAllDrives=True,
    ).execute()

    playable_url = build_drive_video_url(file_id)
    logger.info("[GDrive] Uploaded %s -> file_id=%s url=%s", filename, file_id, playable_url)
    return file_id, playable_url


def delete_from_drive(file_id_or_url: str | None) -> bool:
    """Best-effort deletion of a previously uploaded Google Drive lesson video."""
    file_id = extract_drive_file_id(file_id_or_url)
    if not file_id:
        return False
    try:
        service = _get_drive_service()
        service.files().delete(fileId=file_id, supportsAllDrives=True).execute()
        logger.info("[GDrive] Deleted old video file_id=%s", file_id)
        return True
    except Exception as exc:
        logger.warning("[GDrive] Could not delete file_id=%s: %s", file_id, exc)
        return False
