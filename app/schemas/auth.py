from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, EmailStr, StrictBool, field_validator

from app.models.enums import GenderEnum


class EmailOnlyRequest(BaseModel):
    email: EmailStr
    name: str
    email_verification_consent: StrictBool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Name cannot be empty or just spaces")
        return v.strip()


class OTPVerifyRequest(BaseModel):
    email: EmailStr
    otp: str


class PhoneOnlyRequest(BaseModel):
    phone_number: str
    channel: Optional[str] = "whatsapp"


class PhoneOTPVerifyRequest(BaseModel):
    phone_number: str
    otp: str


class RegisterRequest(BaseModel):
    # Verification tokens from /verify-email/verify and /verify-phone/verify (WhatsApp)
    signup_verification_token: str
    phone_verification_token: str

    # Required consents (same logic as HR Community)
    privacy_notice_version: Optional[str] = None
    privacy_notice_language: str = "en"
    membership_version: Optional[str] = None
    membership_language: str = "en"
    membership_accepted: StrictBool = False
    essential_consent: StrictBool = False
    adult_declaration: StrictBool = False
    public_profile: StrictBool = False
    public_photo: StrictBool = False
    promotional_image: StrictBool = False
    marketing_email: StrictBool = False
    marketing_whatsapp: StrictBool = False
    marketing_sms: StrictBool = False

    # Core educator details
    email: EmailStr
    name: str
    date_of_birth: Optional[date] = None
    gender: Optional[GenderEnum] = None
    state_id: int

    # Profile details
    phone_number: Optional[str] = None
    whatsapp_number: str
    working_address: Optional[str] = None
    city: Optional[str] = None
    experience_tier: Optional[str] = None
    linkedin_profile: str
    personal_email: Optional[EmailStr] = None
    why_you_want_to_join: Optional[str] = None
    where_did_you_hear_about_us: Optional[str] = None
    profile_image: Optional[str] = None

    # Institution details (promoted to `institutions` + `user_institutions` on approval)
    institution_name: str
    institution_domain: Optional[str] = None
    institution_website: Optional[str] = None
    institution_type: Optional[str] = None
    designation: Optional[str] = None
    department: Optional[str] = None
    employment_type: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None

    # Optional referral
    referral_code: Optional[str] = None

    @field_validator("date_of_birth")
    @classmethod
    def validate_adult_dob(cls, value: Optional[date]) -> Optional[date]:
        if value:
            today = date.today()
            age = today.year - value.year - ((today.month, today.day) < (value.month, value.day))
            if age < 18 or value.year < 1900:
                raise ValueError("Membership is for adults aged 18 or older; provide a valid birth date")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Name cannot be empty or just spaces")
        return v.strip()

    @field_validator("institution_name")
    @classmethod
    def validate_institution_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Institution name cannot be empty or just spaces")
        return v.strip()

    @field_validator("linkedin_profile")
    @classmethod
    def validate_linkedin_profile(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("LinkedIn profile URL is required")
        trimmed = v.strip()
        clean = trimmed.lower()
        if "linkedin.com" not in clean and not clean.startswith("in/"):
            raise ValueError("Please provide a valid LinkedIn profile URL (e.g., https://www.linkedin.com/in/yourname)")
        return trimmed

    @field_validator("designation", "department", "employment_type", "institution_type", mode="before")
    @classmethod
    def strip_optional_strings(cls, v):
        if isinstance(v, str):
            trimmed = v.strip()
            return trimmed if trimmed else None
        return v


class RegisterResponse(BaseModel):
    success: bool
    message: str
    application_status: str
    request_id: int
    submitted_at: datetime


class GoogleOAuthVerifyRequest(BaseModel):
    credential: str
    email_verification_consent: StrictBool = False


class GoogleAuthCodeRequest(BaseModel):
    code: str
    email_verification_consent: StrictBool = False


class LoginRequest(BaseModel):
    email: Optional[str] = None
    phone: Optional[str] = None
    identifier: Optional[str] = None


class LoginOTPVerify(BaseModel):
    email: Optional[str] = None
    phone: Optional[str] = None
    identifier: Optional[str] = None
    otp: str


class LoginResponse(BaseModel):
    success: bool
    message: str
    is_new_user: Optional[bool] = None
    signup_verification_token: Optional[str] = None
    access_token: Optional[str] = None
    user: Optional[dict] = None
