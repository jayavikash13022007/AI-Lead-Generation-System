from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.services import linkedin_lead_service

router = APIRouter(
    prefix="/api/linkedin-discovery",
    tags=["LinkedIn Lead Discovery"],
)


class LinkedInDiscoveryRequest(BaseModel):
    industry: Optional[str] = None
    location: Optional[str] = None
    job_title: Optional[str] = None
    company_size: Optional[str] = None
    keywords: Optional[str] = None
    max_results: int = Field(default=25, ge=1, le=100)


class QualifiedLead(BaseModel):
    name: str
    job_title: str
    company: str
    location: Optional[str] = None
    linkedin_profile_url: str
    company_linkedin_url: Optional[str] = None
    website: Optional[str] = None
    email: Optional[str] = None
    ai_score: int
    generated_message: Optional[str] = None
    message_created_at: Optional[str] = None
    outbound_message: Optional[str] = None
    latest_customer_reply: Optional[str] = None
    latest_generated_response: Optional[str] = None
    last_conversation_at: Optional[str] = None
    conversation_count: Optional[int] = None
    conversation_history: Optional[List[Dict[str, Any]]] = None
    customer_reply: Optional[str] = None
    generated_response: Optional[str] = None
    reply_intent: Optional[str] = None
    next_action: Optional[str] = None
    last_reply_at: Optional[str] = None
    created_at: str


class LinkedInDiscoveryResponse(BaseModel):
    leads: List[QualifiedLead]


@router.post("", response_model=LinkedInDiscoveryResponse)
@router.post("/", response_model=LinkedInDiscoveryResponse, include_in_schema=False)
@router.post("/search", response_model=LinkedInDiscoveryResponse, include_in_schema=False)
def discover_linkedin_leads(request: LinkedInDiscoveryRequest):
    criteria = linkedin_lead_service.SearchCriteria(
        industry=request.industry,
        location=request.location,
        job_title=request.job_title,
        company_size=request.company_size,
        keywords=request.keywords,
        max_results=request.max_results,
    )

    try:
        leads = linkedin_lead_service.discover_and_qualify(criteria)
    except linkedin_lead_service.LeadDiscoveryConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except linkedin_lead_service.LeadDiscoveryProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    return {"leads": leads}
