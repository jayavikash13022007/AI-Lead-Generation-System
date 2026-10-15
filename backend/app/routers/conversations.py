from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.services import conversation_service

router = APIRouter(
    prefix="/api/conversations",
    tags=["Conversations"],
)


class SaveReplyRequest(BaseModel):
    lead_id: Optional[str] = None
    linkedin_url: Optional[str] = None
    lead_name: Optional[str] = None
    lead_company: Optional[str] = None
    job_title: Optional[str] = None
    company_name: str
    service_provided: str
    company_website_url: Optional[str] = None
    company_description: Optional[str] = None
    outbound_message: Optional[str] = None
    customer_reply: str
    search_csv_path: Optional[str] = None


class SaveOutboundRequest(BaseModel):
    lead_id: Optional[str] = None
    linkedin_url: Optional[str] = None
    lead_name: Optional[str] = None
    lead_company: Optional[str] = None
    outbound_message: str
    search_csv_path: Optional[str] = None


class SaveOutboundResponse(BaseModel):
    lead_id: str
    linkedin_url: str
    lead_name: str
    lead_company: str
    type: str
    message: str
    timestamp: str
    history: List[Dict[str, Any]]
    conversation_history: List[Dict[str, Any]]
    conversation_count: int
    search_csv_update: Optional[Dict[str, Any]] = None


class SaveReplyResponse(BaseModel):
    lead_id: str
    linkedin_url: str
    lead_name: str
    lead_company: str
    outbound_message: str
    customer_reply: str
    generated_response: str
    latest_customer_reply: str
    latest_generated_response: str
    reply_intent: str
    next_action: str
    timestamp: str
    last_conversation_at: str
    conversation_count: int
    conversation_history: List[Dict[str, Any]]
    history: List[Dict[str, Any]]
    ai_warning: Optional[str] = None
    response_source: Optional[str] = None
    website_warning: Optional[str] = None
    search_csv_update: Optional[Dict[str, Any]] = None


class ConversationListResponse(BaseModel):
    conversations: List[Dict[str, Any]]


class ClearConversationsResponse(BaseModel):
    deleted: bool
    message: str


@router.get("", response_model=ConversationListResponse)
def get_conversations(linkedin_url: Optional[str] = Query(default=None), lead_id: Optional[str] = Query(default=None)):
    return {"conversations": conversation_service.read_conversations(linkedin_url, lead_id)}


@router.post("/outbound", response_model=SaveOutboundResponse)
def save_outbound(request: SaveOutboundRequest):
    if not (request.linkedin_url or "").strip() and not (request.lead_id or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="LinkedIn URL or lead id is required.")
    if not request.outbound_message.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Outbound message is required.")

    try:
        return conversation_service.save_outbound(
            lead_id=request.lead_id,
            linkedin_url=request.linkedin_url,
            lead_name=request.lead_name,
            lead_company=request.lead_company,
            outbound_message=request.outbound_message,
            search_csv_path=request.search_csv_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except conversation_service.ConversationStorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.post("/reply", response_model=SaveReplyResponse)
def save_reply(request: SaveReplyRequest):
    if not (request.linkedin_url or "").strip() and not (request.lead_id or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="LinkedIn URL or lead id is required.")
    if not request.customer_reply.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Customer reply is required.")

    try:
        return conversation_service.save_reply(
            lead_id=request.lead_id,
            linkedin_url=request.linkedin_url,
            lead_name=request.lead_name,
            lead_company=request.lead_company,
            job_title=request.job_title,
            company_name=request.company_name,
            service_provided=request.service_provided,
            company_website_url=request.company_website_url,
            company_description=request.company_description,
            outbound_message=request.outbound_message,
            customer_reply=request.customer_reply,
            search_csv_path=request.search_csv_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except conversation_service.ConversationStorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.delete("", response_model=ClearConversationsResponse)
def clear_conversations():
    try:
        return conversation_service.clear_conversations()
    except conversation_service.ConversationStorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
