from typing import Optional

import requests
from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings

router = APIRouter(
    prefix="/api/messages",
    tags=["LinkedIn Messages"],
)

GEMINI_URL_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MESSAGE_TIMEOUT = 10
MAX_MESSAGE_LENGTH = 600


class LinkedInMessageRequest(BaseModel):
    lead_name: Optional[str] = None
    lead_company: Optional[str] = None
    company_name: str
    service_provided: str


class LinkedInMessageResponse(BaseModel):
    message: str
    polished_with_gemini: bool


@router.post("/linkedin", response_model=LinkedInMessageResponse)
def generate_linkedin_message(request: LinkedInMessageRequest):
    message = professional_template(
        lead_name=request.lead_name,
        lead_company=request.lead_company,
        company_name=request.company_name,
        service_provided=request.service_provided,
    )
    return {"message": message, "polished_with_gemini": False}


def professional_template(
    lead_name: Optional[str],
    lead_company: Optional[str],
    company_name: str,
    service_provided: str,
) -> str:
    greeting = f"Hi {clean_part(lead_name)}," if clean_part(lead_name) else "Hi there,"
    company_phrase = (
        f"I came across your profile and noticed your work at {clean_part(lead_company)}."
        if clean_part(lead_company)
        else "I came across your profile and wanted to connect."
    )
    service = clean_part(service_provided)
    sender = clean_part(company_name)
    return (
        f"{greeting}\n\n"
        f"{company_phrase}\n\n"
        f"We at {sender} provide {service}, and I believe there may be opportunities where our solutions could support organizations like yours.\n\n"
        "I would be glad to connect and explore whether there is any potential fit between our offerings and your business needs.\n\n"
        "Looking forward to connecting.\n\n"
        f"Best regards,\n{sender}"
    )


def polish_with_gemini(message: str, company_name: str) -> Optional[str]:
    if not settings.GEMINI_API_KEY:
        return None

    prompt = (
        "Rewrite this LinkedIn outreach message so it sounds professional, formal, natural, and not spammy. "
        "Keep it under 600 characters. Do not add emojis. Do not make it aggressive. Return only the message.\n\n"
        f"{message}"
    )
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.post(
            GEMINI_URL_TEMPLATE.format(model=settings.GEMINI_MODEL),
            params={"key": settings.GEMINI_API_KEY},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=MESSAGE_TIMEOUT,
        )
        if response.status_code >= 400:
            return None
        payload = response.json()
        text = (
            payload.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None

    polished = complete_signoff(clean_part(text), clean_part(company_name))
    if not polished or len(polished) > MAX_MESSAGE_LENGTH:
        return None
    return polished


def clean_part(value: Optional[str]) -> str:
    return " ".join(str(value or "").split())


def truncate(value: str, max_length: int) -> str:
    if len(value) <= max_length:
        return value
    return value[: max_length - 3].rstrip() + "..."


def complete_signoff(message: str, company_name: str) -> str:
    if not message:
        return message
    if message.rstrip().lower().endswith("best regards,") and company_name:
        return f"{message.rstrip()} {company_name}"
    if "best regards" in message.lower() and company_name.lower() not in message.lower():
        return f"{message.rstrip()} {company_name}"
    return message
