from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import GenderEnum, RequestStatus


class RegistrationRequestItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    request_id: int | None = None
    user_id: int | None = None
    blacklist_id: int | None = None

    name: str | None = None
    email: str
    phone_number: str | None = None
    institution_name: str | None = None
    designation: str | None = None
    state_id: int | None = None
    state_name: str | None = None
    status: str
    submission_source: str | None = None
    reason_for_rejection: str | None = None
    created_at: datetime | None = None
    reviewed_at: datetime | None = None


class RegistrationRequestSearchRequest(BaseModel):
    status: str | None = "all"
    search: str | None = None
    state_id: int | None = Field(default=None, gt=0)
    source: str | None = None
    approved_from: date | None = None
    approved_to: date | None = None
    sort_by: str = "created_at"
    sort_order: str = "desc"
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=10, ge=1, le=100)


class RegistrationRequestListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    limit: int
    total_pages: int
    has_next: bool
    has_previous: bool
    requests: list[RegistrationRequestItem]


class ApproveRegistrationResponse(BaseModel):
    success: bool = True
    message: str
    request_id: int
    user_id: int
    email: str
    membership_id: str
    status: RequestStatus
    approved_at: datetime
    approved_by_user_id: int


class RejectRegistrationRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class RejectRegistrationResponse(BaseModel):
    success: bool = True
    message: str
    request_id: int
    email: str
    status: RequestStatus
    reason_for_rejection: str | None = None
    reviewed_at: datetime
    reviewed_by_user_id: int


class BlacklistCreateRequest(BaseModel):
    user_id: int | None = None
    request_id: int | None = None
    reason: str | None = None


class BlacklistActionResponse(BaseModel):
    success: bool = True
    message: str
    blacklist_id: int
    user_id: int | None = None
    email: str
    phone_number: str | None = None
    reason: str | None = None
    blacklisted_at: datetime


class UnblacklistResponse(BaseModel):
    success: bool = True
    message: str
    blacklist_id: int
    email: str


class CertificatePreviewDetailsResponse(BaseModel):
    request_id: int
    name: str
    email: str
    institution_name: str | None = None
    designation: str | None = None
    expected_membership_id: str
    issued_date: str


class ActivityLogSearchRequest(BaseModel):
    search: str | None = None
    module: str | None = None
    action_type: str | None = None
    severity: str | None = None
    actor_user_id: int | None = Field(default=None, gt=0)
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class ActivityLogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    log_id: int
    # Who
    actor_user_id: int | None = None
    actor_type: str
    actor_name: str | None = None
    actor_email: str | None = None
    actor_phone: str | None = None
    actor_roles: list[str] | None = None
    # What
    module: str
    action_type: str
    severity: str
    status: str
    # On whom
    target_type: str | None = None
    target_id: int | None = None
    target_user_id: int | None = None
    target_label: str | None = None
    requested_fields: list[str] | None = None
    reason: str | None = None
    details: dict[str, Any] | None = None
    # Device & Network
    ip_address: str | None = None
    client_reported_public_ip: str | None = None
    mac_address: str | None = None
    device_id: str | None = None
    device_type: str | None = None
    os_name: str | None = None
    browser_name: str | None = None
    device_name: str | None = None
    user_agent: str | None = None
    # Request
    http_method: str | None = None
    endpoint_path: str | None = None
    request_id: str | None = None
    created_at: datetime


class ActivityLogListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    limit: int
    total_pages: int
    has_next: bool
    has_previous: bool
    logs: list[ActivityLogItem]


class RevealPIIRequest(BaseModel):
    target_type: str  # "user" | "registration_request" | "blacklist"
    target_id: int = Field(..., gt=0)
    fields: list[str] = Field(..., min_length=1)  # subset of ["email", "phone_number"]
    reason: str = Field(..., min_length=3, max_length=500)


class RevealPIIResponse(BaseModel):
    success: bool = True
    target_type: str
    target_id: int
    data: dict[str, str | None]


class SoftDeleteResponse(BaseModel):
    success: bool = True
    message: str
    target_type: str
    target_id: int
    deleted_at: datetime
    deleted_by_user_id: int
    deletion_reason: str | None = None


class EducatorDetailResponse(BaseModel):
    success: bool = True
    # Basic Information
    target_type: str
    user_id: int | None = None
    request_id: int | None = None
    blacklist_id: int | None = None
    name: str | None = None
    designation: str | None = None
    status: str
    is_email_verified: bool | None = None
    created_at: datetime | None = None
    approved_at: datetime | None = None
    reviewed_at: datetime | None = None
    reason_for_rejection: str | None = None
    state_id: int | None = None
    state_name: str | None = None
    city: str | None = None
    experience_tier: str | None = None
    # Contact Information (masked by default; use /activity-logs/reveal-pii to reveal)
    email: str
    phone_number: str | None = None
    # Institution Information
    institution_name: str | None = None
    # Professional Information
    linkedin_profile: str | None = None
    where_did_you_hear_about_us: str | None = None
    # Application Details
    why_you_want_to_join: str | None = None


class DashboardStats(BaseModel):
    total_members: int
    pending_requests: int
    rejected_requests: int
    blacklisted_count: int
    total_institutions: int


class RecentRequestItem(BaseModel):
    request_id: int
    name: str
    email: str
    institution_name: str | None = None
    state_name: str | None = None
    status: str
    created_at: datetime


class RecentActivityItem(BaseModel):
    log_id: int
    actor_name: str | None = None
    action_type: str
    target_label: str | None = None
    severity: str
    created_at: datetime


class DashboardResponse(BaseModel):
    success: bool = True
    stats: DashboardStats
    recent_requests: list[RecentRequestItem]
    recent_activity: list[RecentActivityItem]


class StateItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    state_name: str
    state_code: str


class StateListResponse(BaseModel):
    success: bool = True
    total: int
    states: list[StateItem]
