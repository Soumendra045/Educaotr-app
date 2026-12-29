from typing import List, Optional, Union
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    PROJECT_NAME: str = "Educator Community API"
    SHOW_DOCS: bool = True
    FRONTEND_URL: str = "http://localhost:5173"

    JWT_SECRET: str = "change-this-secret"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # Cookie Settings
    COOKIE_DOMAIN: Optional[str] = None
    COOKIE_SECURE: bool = False  # Set to True in production (.env)
    COOKIE_HTTPONLY: bool = True
    COOKIE_SAMESITE: str = "lax"  # Set to "none" in production (.env)
    ACCESS_TOKEN_COOKIE_NAME: str = "access_token"

    # Google OAuth
    GOOGLE_OAUTH_CLIENT_ID: Optional[str] = None
    GOOGLE_OAUTH_CLIENT_ID_MOBILE: Optional[str] = None
    GOOGLE_OAUTH_SECRET: Optional[str] = None

    # Email API
    BACKUP_EMAIL_URL: Optional[str] = None

    # Gemini AI (course generation)
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL: str = "gemini-2.5-flash-lite"

    # HyperFrames Video Generation (female Indian English neural voice by default)
    EDGE_TTS_VOICE: str = "en-IN-NeerjaNeural"
    VIDEO_WIDTH: int = 1280
    VIDEO_HEIGHT: int = 720
    VIDEO_FPS: int = 24
    AUTO_QUEUE_LESSON_VIDEOS: bool = True
    VIDEO_ENGINE_MODE: str = "bespoke"  # "bespoke" (AI-written custom scenes) or "template"
    ENABLE_AUDIO_BED: bool = True  # Subtle FFmpeg ambient music bed + transition/beat SFX ($0)

    # Video Storage Backend: "s3" (default) or "gdrive"
    VIDEO_STORAGE_BACKEND: str = "s3"
    GOOGLE_DRIVE_FOLDER_ID: Optional[str] = None
    GOOGLE_DRIVE_CREDENTIALS_PATH: Optional[str] = None
    GOOGLE_DRIVE_URL_MODE: str = "preview"  # "preview" (iframe) or "direct" (uc?export=download)

    # Redis / Celery
    REDIS_URL: str = "redis://redis:6379/0"

    # WhatsApp OTP Gateway (EduSkills Foundation)
    MENTOR_OTP_API_URL: Optional[str] = None
    MENTOR_OTP_API_KEY: Optional[str] = None

    # WhatsApp Cloud API (OTP delivery)
    WHATSAPP_TOKEN: Optional[str] = None
    WHATSAPP_PHONE_NUMBER_ID: Optional[str] = None
    WHATSAPP_API_VERSION: str = "v21.0"
    WHATSAPP_OTP_TEMPLATE_NAME: Optional[str] = None
    WHATSAPP_OTP_TEMPLATE_LANG: str = "en"

    # Async Database (MySQL via asyncmy)
    ASYNC_DATABASE_URL: str

    # Read-only ERP Content Database (MySQL via asyncmy) for corporate courses
    ERP_ASYNC_DATABASE_URL: Optional[str] = None
    ERP_DB_SSL_ENABLED: bool = False

    # S3 / Certificate uploads base URL
    FDP_CERT_S3_BASE_URL: str = "https://aicteinternshipcertstore.s3.amazonaws.com"
    FDP_CERT_UPLOAD_DIR: str = "./uploads/fdp_certificates"

    # AWS S3 (profile images & general uploads — matches HR backend)
    AWS_ACCESS_KEY_ID: Optional[str] = None
    AWS_SECRET_ACCESS_KEY: Optional[str] = None
    AWS_REGION: str = "ap-south-1"
    S3_BUCKET_NAME: str = "sipcstore"

    # Database connection pool & TLS settings
    DB_SSL_ENABLED: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 300
    DB_ECHO: bool = False

    # CORS
    ALLOWED_ORIGINS: Union[str, List[str]] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @property
    def parsed_origins(self) -> List[str]:
        if isinstance(self.ALLOWED_ORIGINS, str):
            return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]
        return self.ALLOWED_ORIGINS


settings = Settings()
