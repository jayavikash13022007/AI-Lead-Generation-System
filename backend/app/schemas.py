from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import Optional, List

# ==================================================
# USER SCHEMAS
# ==================================================

class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr

class UserCreate(UserBase):
    password: str = Field(..., min_length=6)

class UserResponse(UserBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True

class Token(BaseModel):
    access_token: str
    token_type: str

class TokenData(BaseModel):
    email: Optional[str] = None

# ==================================================
# LEAD SCHEMAS
# ==================================================

class LeadBase(BaseModel):
    name: str = Field(..., min_length=1)
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    job_title: Optional[str] = None
    industry: Optional[str] = None
    company_size: Optional[str] = None
    website: Optional[str] = None
    linkedin_url: Optional[str] = None
    source: Optional[str] = None
    status: Optional[str] = "New"

class LeadCreate(LeadBase):
    pass

class LeadUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    job_title: Optional[str] = None
    industry: Optional[str] = None
    company_size: Optional[str] = None
    website: Optional[str] = None
    linkedin_url: Optional[str] = None
    source: Optional[str] = None
    status: Optional[str] = None
    score: Optional[int] = None
    priority: Optional[str] = None
    ai_reason: Optional[str] = None

class LeadResponse(LeadBase):
    id: int
    score: Optional[int] = None
    priority: Optional[str] = None
    ai_reason: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

# ==================================================
# REMINDER SCHEMAS
# ==================================================

class ReminderBase(BaseModel):
    lead_id: int
    reminder_date: datetime
    note: Optional[str] = None
    is_completed: Optional[bool] = False

class ReminderCreate(ReminderBase):
    pass

class ReminderUpdate(BaseModel):
    reminder_date: Optional[datetime] = None
    note: Optional[str] = None
    is_completed: Optional[bool] = None

class ReminderResponse(ReminderBase):
    id: int

    class Config:
        from_attributes = True

class ReminderWithLeadResponse(ReminderResponse):
    lead: LeadResponse

    class Config:
        from_attributes = True

# ==================================================
# GENERATED EMAIL SCHEMAS
# ==================================================

class GeneratedEmailBase(BaseModel):
    lead_id: int
    email_subject: str
    email_body: str

class GeneratedEmailResponse(GeneratedEmailBase):
    id: int
    generated_at: datetime

    class Config:
        from_attributes = True

# ==================================================
# DISCOVERY SCHEMAS
# ==================================================

class DiscoveryJobCreate(BaseModel):
    industry: Optional[str] = None
    location: Optional[str] = None
    job_title: Optional[str] = None
    company_size: Optional[str] = None
    keywords: Optional[str] = None
    seed_urls: List[str] = Field(default_factory=list)
    max_results: int = Field(default=25, ge=1, le=100)

class DiscoveryJobResponse(BaseModel):
    id: int
    industry: Optional[str] = None
    location: Optional[str] = None
    job_title: Optional[str] = None
    company_size: Optional[str] = None
    keywords: Optional[str] = None
    seed_urls: List[str] = Field(default_factory=list)
    max_results: int
    status: str
    error: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None

class DiscoveredLeadResponse(BaseModel):
    id: int
    job_id: int
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    job_title: Optional[str] = None
    industry: Optional[str] = None
    company_location: Optional[str] = None
    description: Optional[str] = None
    recent_activity: Optional[str] = None
    mutual_interests: Optional[str] = None
    website: Optional[str] = None
    linkedin_url: Optional[str] = None
    source_url: str
    source_type: str
    discovered_from: Optional[str] = None
    evidence: Optional[str] = None
    industry_match: Optional[str] = None
    ai_score: Optional[int] = None
    priority: Optional[str] = None
    ai_reason: Optional[str] = None
    ideal_customer_fit: Optional[str] = None
    contact_quality: Optional[str] = None
    recommended_action: Optional[str] = None
    connection_request_message: Optional[str] = None
    first_outreach_message: Optional[str] = None
    follow_up_message: Optional[str] = None
    confidence: Optional[int] = None
    imported_lead_id: Optional[int] = None
    created_at: datetime

    class Config:
        from_attributes = True

class DiscoveryJobDetailResponse(DiscoveryJobResponse):
    results: List[DiscoveredLeadResponse] = Field(default_factory=list)

class DiscoveryImportResponse(BaseModel):
    discovered_lead: DiscoveredLeadResponse
    lead: LeadResponse
