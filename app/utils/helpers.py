import re
import secrets


def generate_otp(length: int = 6) -> str:
    """Generate a cryptographically secure numeric OTP."""
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def normalize_email(email: str) -> str:
    return email.strip().lower()


def extract_domain_from_email(email: str) -> str | None:
    parts = normalize_email(email).split("@")
    return parts[1] if len(parts) == 2 and parts[1] else None


def normalize_phone_number(phone: str | None) -> str:
    """Normalize an Indian phone number to its 10-digit local form."""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def is_valid_phone_number(phone: str | None) -> bool:
    """Return True if normalized phone number is a valid 10-digit Indian mobile number."""
    norm = normalize_phone_number(phone)
    return bool(re.fullmatch(r"[6-9]\d{9}", norm))


def normalize_linkedin_url(url: str | None) -> str:
    """Normalize a LinkedIn profile URL for duplicate comparison."""
    if not url:
        return ""
    cleaned = url.strip().lower()
    cleaned = cleaned.split("?", 1)[0].split("#", 1)[0]
    cleaned = re.sub(r"^https?://", "", cleaned)
    cleaned = re.sub(r"^(www|[a-z]{2})\.linkedin\.com/", "linkedin.com/", cleaned)
    cleaned = cleaned.rstrip("/")
    if cleaned.startswith("in/"):
        cleaned = f"linkedin.com/{cleaned}"
    return cleaned
