from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class DashboardUserSummary(BaseModel):
    user_id: int
    name: str
    email: str
    initials: str
    membership_id: Optional[str] = None
    referral_code: str
    referral_link: str


class ActionItem(BaseModel):
    id: str
    title: str
    description: str
    cta_label: str
    cta_url: str


class LearningSpotlight(BaseModel):
    badge: str
    title: str
    description: str
    cta_label: str
    cta_url: str


class ReferralEarnCard(BaseModel):
    category: str = "Referrals"
    points_badge: str = "+100 pts"
    points_per_referral: int = 100
    title: str = "Bring a peer into the community"
    description: str = "You earn points when their membership is approved."
    cta_label: str = "Copy referral link"
    referral_code: str
    referral_link: str
    approved_referrals_count: int


class PointsSummary(BaseModel):
    total_points: int
    helper_message: str
    how_it_works_url: str = "/points"


class ActivityItem(BaseModel):
    title: str
    message: str
    timestamp: Optional[datetime] = None
    action_label: Optional[str] = None
    action_url: Optional[str] = None


class MemberDashboardResponse(BaseModel):
    user: DashboardUserSummary
    needs_action: List[ActionItem]
    spotlight: LearningSpotlight
    earn_points: List[ReferralEarnCard]
    points_summary: PointsSummary
    recent_activity: List[ActivityItem]
    unread_notifications_count: int


class PointTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action_type: str
    points: int
    reference_type: Optional[str] = None
    reference_id: Optional[int] = None
    description: str
    created_at: datetime


class PointRule(BaseModel):
    action_type: str
    label: str
    points: int
    description: str


class MemberPointsResponse(BaseModel):
    total_points: int
    rules: List[PointRule]
    transactions: List[PointTransactionResponse]


class ReferralItem(BaseModel):
    request_id: int
    name: str
    masked_email: str
    status: str
    points_awarded: int
    created_at: datetime
    reviewed_at: Optional[datetime] = None


class MemberReferralsResponse(BaseModel):
    referral_code: str
    referral_link: str
    total_referred: int
    pending_count: int
    approved_count: int
    rejected_count: int
    total_points_earned: int
    referrals: List[ReferralItem]


class NotificationItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    message: str
    type: str
    action_url: Optional[str] = None
    is_read: bool
    read_at: Optional[datetime] = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    unread_count: int
    items: List[NotificationItem]


class NotificationReadResponse(BaseModel):
    message: str
    unread_count: int


class ProfilePrivacySettings(BaseModel):
    show_phone_number: bool = False
    show_whatsapp_number: bool = False
    show_linkedin_profile: bool = False
    show_working_address: bool = False
    show_location: bool = False
    show_experience: bool = False


class ProfileOverview(BaseModel):
    user_id: int
    name: str
    initials: str
    profile_image: Optional[str] = None
    profile_frame: Optional[str] = None
    official_email: str
    is_email_verified: bool
    current_designation: Optional[str] = None
    joined_on: Optional[datetime] = None


class ProfilePersonalDetails(BaseModel):
    full_name: str
    personal_email: Optional[str] = None
    phone_number: Optional[str] = None
    whatsapp_number: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    gender: Optional[str] = None
    state_id: Optional[int] = None
    state_name: Optional[str] = None
    city: Optional[str] = None
    linkedin_profile: Optional[str] = None
    linkedin_verification_status: Optional[str] = None
    profile_frame: Optional[str] = None
    profile_image: Optional[str] = None
    working_address: Optional[str] = None
    privacy: ProfilePrivacySettings


class ProfileProfessionalDetails(BaseModel):
    institution_name: Optional[str] = None
    institution_domain: Optional[str] = None
    institution_website: Optional[str] = None
    institution_type: Optional[str] = None
    designation: Optional[str] = None
    department: Optional[str] = None
    employment_type: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    experience_tier: Optional[str] = None


class ProfileCommunityDetails(BaseModel):
    membership_id: Optional[str] = None
    referral_code: str
    referral_link: str
    total_points: int
    approved_referrals_count: int
    why_you_want_to_join: Optional[str] = None
    where_did_you_hear_about_us: Optional[str] = None


class MemberProfileResponse(BaseModel):
    overview: ProfileOverview
    personal: ProfilePersonalDetails
    professional: ProfileProfessionalDetails
    community: ProfileCommunityDetails


class MemberProfileUpdateRequest(BaseModel):
    # Personal
    full_name: Optional[str] = None
    personal_email: Optional[str] = None
    phone_number: Optional[str] = None
    whatsapp_number: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    gender: Optional[str] = None
    state_id: Optional[int] = None
    city: Optional[str] = None
    linkedin_profile: Optional[str] = None
    profile_frame: Optional[str] = None
    profile_image: Optional[str] = None
    working_address: Optional[str] = None

    # Privacy flags
    show_phone_number: Optional[bool] = None
    show_whatsapp_number: Optional[bool] = None
    show_linkedin_profile: Optional[bool] = None
    show_working_address: Optional[bool] = None
    show_location: Optional[bool] = None
    show_experience: Optional[bool] = None

    # Professional
    institution_name: Optional[str] = None
    institution_domain: Optional[str] = None
    institution_website: Optional[str] = None
    institution_type: Optional[str] = None
    designation: Optional[str] = None
    department: Optional[str] = None
    employment_type: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    experience_tier: Optional[str] = None

    # Community
    why_you_want_to_join: Optional[str] = None
    where_did_you_hear_about_us: Optional[str] = None


class ProfileEmailOtpRequest(BaseModel):
    new_email: str


class ProfileEmailOtpVerifyRequest(BaseModel):
    new_email: str
    otp: str


class ProfileEmailChangeResponse(BaseModel):
    message: str
    email: str
