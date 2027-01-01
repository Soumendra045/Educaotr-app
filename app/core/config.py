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
    EDGE_TTS_RATE: str = "+0%"  # Base edge-tts rate (final pace controlled by TTS_SPEED below)
    TTS_SPEED: float = 1.08  # Pitch-preserving FFmpeg atempo multiplier for BOTH Maya & edge-tts (e.g. 1.0, 1.08, 1.12)
    # Optional Maya2-Native TTS server (e.g. Google Colab FastAPI + Cloudflare Tunnel)
    TTS_PROVIDER: str = "edge"  # "maya" (auto-uses MAYA_TTS_URL, falls back to edge) or "edge"
    MAYA_TTS_URL: Optional[str] = None
    MAYA_TTS_VOICE: str = "Kayal"
    MAYA_TTS_LANG: str = "en"
    MAYA_TTS_TIMEOUT_SECONDS: float = 90.0
    MAYA_FALLBACK_TO_EDGE: bool = False  # False = never silently switch to edge-tts when TTS_PROVIDER=maya
    VIDEO_WIDTH: int = 1280
    VIDEO_HEIGHT: int = 720
    VIDEO_FPS: int = 24
    VIDEO_AUDIO_SAMPLE_RATE: int = 48000
    AUTO_QUEUE_LESSON_VIDEOS: bool = True
    VIDEO_ENGINE_MODE: str = "hybrid"  # "hybrid" (templates + 2-3 bespoke story scenes), "template", or "bespoke"
    ENABLE_AUDIO_BED: bool = False  # Continuous ambient music bed (off by default to keep voice crisp)
    ENABLE_BRAND_AUDIO_STINGS: bool = True  # Crisp intro/outro brand stings + light transition whooshes (no drone)
    ENABLE_BRAND_BUMPERS: bool = True  # Reusable ~2s EduSkills animated intro + ~3s outro
    BRAND_INTRO_SECONDS: float = 2.0
    BRAND_OUTRO_SECONDS: float = 3.0
    ENABLE_VIDEO_QA: bool = True  # Run automated ffprobe/ffmpeg blank-frame & silence QA before upload

    # Video Storage Backend: "s3" (default) or "gdrive"
    VIDEO_STORAGE_BACKEND: str = "s3"
    GOOGLE_DRIVE_FOLDER_ID: Optional[str] = None
    GOOGLE_DRIVE_CREDENTIALS_PATH: Optional[str] = None
    GOOGLE_DRIVE_URL_MODE: str = "preview"  # "preview" (iframe) or "direct" (uc?export=download)

    # Course Generation / Final Assessment Bank
    FINAL_EXAM_QUESTION_COUNT: int = 50  # Random unique questions served per learner from the bank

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
