import json
import logging
from typing import Any, Dict, Optional

import google.generativeai as genai

from app.config import settings

logger = logging.getLogger(__name__)

GEMINI_MISSING_KEY_MESSAGE = "Gemini API key is missing. AI lead qualification cannot continue."
GEMINI_FAILURE_MESSAGE = "AI qualification failed. Please check Gemini API configuration."
VALID_PRIORITIES = {"Hot", "Warm", "Cold"}
VALID_CONTACT_QUALITIES = {"High", "Medium", "Low"}


class GeminiMissingKeyError(RuntimeError):
    pass


class GeminiQualificationError(RuntimeError):
    pass


if settings.GEMINI_API_KEY:
    genai.configure(api_key=settings.GEMINI_API_KEY)


def ensure_gemini_configured() -> None:
    if not settings.GEMINI_API_KEY:
        raise GeminiMissingKeyError(GEMINI_MISSING_KEY_MESSAGE)


def gemini_model():
    return genai.GenerativeModel(settings.GEMINI_MODEL)


def qualify_discovered_lead(
    *,
    industry: Optional[str],
    location: Optional[str],
    keywords: Optional[str],
    lead_data: Dict[str, Any],
) -> Dict[str, Any]:
    ensure_gemini_configured()

    logger.info("Gemini request started for company=%s website=%s", lead_data.get("company"), lead_data.get("website"))

    prompt = f"""
You are a strict B2B lead qualification analyst for LeadSphere AI, a sales lead discovery and CRM qualification product.

User search input:
- Industry: {industry or "Not provided"}
- Location: {location or "Not provided"}
- Keywords: {keywords or "Not provided"}

Extracted public company/contact data:
{json.dumps(lead_data, ensure_ascii=False, indent=2)}

Judge whether this is a real, relevant potential B2B customer lead. Use only the provided evidence.

Reject the lead if:
- it is not relevant to the requested industry, location, or keywords
- it appears to be a generic support, complaint, legal, privacy, abuse, security, or unrelated contact
- it lacks a real company website
- the evidence is too weak to justify outreach
- the company could not realistically buy the service/product

Score the lead based on:
- industry match
- location match
- keyword match
- company website quality
- contact quality
- email availability
- phone availability
- AI, automation, software, or SaaS relevance when those are requested
- realistic business fit for LeadSphere AI

Important:
- Missing personal email or phone should reduce contact quality, but it must not force score 0 if the company is a strong B2B fit.
- Company-level leads are valid when website, description, source, and evidence strongly match the ICP.
- Never invent missing fields.

Return ONLY one valid JSON object with this exact shape:
{{
  "is_valid_lead": true,
  "score": 0,
  "priority": "Hot",
  "reason": "short reason",
  "ideal_customer_fit": "short explanation",
  "contact_quality": "High | Medium | Low",
  "recommended_action": "next sales action"
}}

Rules:
- "score" must be an integer from 0 to 100.
- "priority" must be "Hot", "Warm", or "Cold".
- "contact_quality" must be "High", "Medium", or "Low".
- If the lead is not qualified, set "is_valid_lead" to false and explain why.
- Do not invent names, emails, phone numbers, locations, or websites.
- Do not include markdown, backticks, comments, or any text outside the JSON object.
"""

    try:
        model = gemini_model()
        response = model.generate_content(prompt)
        result = parse_json_response(response.text)
        qualification = validate_qualification(result)
        logger.info(
            "Gemini qualification result company=%s valid=%s score=%s priority=%s contact_quality=%s",
            lead_data.get("company"),
            qualification["is_valid_lead"],
            qualification["score"],
            qualification["priority"],
            qualification["contact_quality"],
        )
        return qualification
    except GeminiQualificationError:
        raise
    except Exception as exc:
        logger.error("Gemini qualification error: %s", exc)
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc


def analyze_and_score_lead(
    company: Optional[str],
    job_title: Optional[str],
    industry: Optional[str],
    company_size: Optional[str],
    *,
    location: Optional[str] = None,
    keywords: Optional[str] = None,
    website: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    linkedin_url: Optional[str] = None,
    evidence: Optional[str] = None,
    source_url: Optional[str] = None,
) -> Dict[str, Any]:
    qualification = qualify_discovered_lead(
        industry=industry,
        location=location,
        keywords=keywords,
        lead_data={
            "company": company,
            "job_title": job_title,
            "industry": industry,
            "company_size": company_size,
            "website": website,
            "email": email,
            "phone": phone,
            "linkedin_url": linkedin_url,
            "evidence": evidence,
            "source_url": source_url or website,
        },
    )

    if not qualification["is_valid_lead"]:
        raise GeminiQualificationError(qualification["reason"] or GEMINI_FAILURE_MESSAGE)

    return {
        "score": qualification["score"],
        "priority": qualification["priority"],
        "reason": qualification["reason"],
        "ideal_customer_fit": qualification["ideal_customer_fit"],
        "contact_quality": qualification["contact_quality"],
        "recommended_action": qualification["recommended_action"],
    }


def generate_cold_email(lead_name: str, company: str, job_title: str, industry: str, ai_reason: str) -> dict:
    ensure_gemini_configured()

    prompt = f"""
You are an elite B2B sales copywriter. Write a short, professional cold outreach email.

Prospect:
- Name: {lead_name}
- Company: {company or "their company"}
- Job Title: {job_title or "Prospect"}
- Industry: {industry or "their field"}
- Lead qualification context: {ai_reason}

Offer:
LeadSphere AI helps B2B sales teams discover, qualify, and prioritize public web leads.

Return ONLY a valid JSON object:
{{
  "subject": "Compelling subject",
  "body": "Professional email body with line breaks represented as \\n"
}}
"""

    try:
        model = gemini_model()
        response = model.generate_content(prompt)
        result = parse_json_response(response.text)
        subject = result.get("subject")
        body = result.get("body")
        if not subject or not body:
            raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)
        return {"subject": str(subject), "body": str(body)}
    except GeminiQualificationError:
        raise
    except Exception as exc:
        logger.error("Gemini email generation error: %s", exc)
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc


def score_linkedin_lead(
    *,
    industry: Optional[str],
    location: Optional[str],
    job_title: Optional[str],
    company_size: Optional[str],
    keywords: Optional[str],
    lead_data: Dict[str, Any],
) -> Dict[str, Any]:
    ensure_gemini_configured()

    prompt = f"""
You are a strict B2B LinkedIn lead scoring analyst for AI automation services.

Search criteria:
- Industry: {industry or "Not provided"}
- Location: {location or "Not provided"}
- Job Title: {job_title or "Not provided"}
- Company Size: {company_size or "Not provided"}
- Keywords: {keywords or "Not provided"}

Discovered LinkedIn lead:
{json.dumps(lead_data, ensure_ascii=False, indent=2)}

Score this lead from 0 to 100 based on:
- industry relevance
- job seniority
- company fit
- company size
- technology relevance
- AI/automation relevance
- decision-making authority

Prioritize Founder, CEO, CTO, Director, VP, Head of Sales, and Head of Marketing roles.

Return ONLY valid JSON:
{{
  "is_valid_lead": true,
  "score": 0,
  "priority": "Hot",
  "reason": "short reason"
}}

Rules:
- priority must be Hot, Warm, or Cold.
- Do not invent data.
- Missing recent activity is acceptable if the profile/company evidence is otherwise strong.
- If this is not a plausible B2B prospect, set is_valid_lead=false and explain why.
- No markdown or text outside JSON.
"""

    try:
        model = gemini_model()
        response = model.generate_content(prompt)
        result = parse_json_response(response.text)
        required = {"is_valid_lead", "score", "priority", "reason"}
        if not required.issubset(result.keys()):
            raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)
        score = max(0, min(int(result["score"]), 100))
        priority = str(result["priority"]).strip()
        if priority not in VALID_PRIORITIES:
            raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)
        return {
            "is_valid_lead": bool(result["is_valid_lead"]),
            "score": score,
            "priority": priority,
            "reason": str(result["reason"]).strip(),
        }
    except GeminiQualificationError:
        raise
    except Exception as exc:
        logger.error("Gemini LinkedIn scoring error: %s", exc)
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc


def generate_linkedin_messages(*, lead_data: Dict[str, Any], score_reason: str) -> Dict[str, str]:
    ensure_gemini_configured()

    prompt = f"""
Write personalized LinkedIn outreach messages for this B2B lead.

Lead:
{json.dumps(lead_data, ensure_ascii=False, indent=2)}

AI scoring reason:
{score_reason}

Return ONLY valid JSON:
{{
  "connection_request": "under 300 characters",
  "first_outreach": "message",
  "follow_up": "message"
}}

Rules:
- connection_request must be under 300 characters.
- Be specific to the person, company, industry, or relevant keywords when available.
- Do not claim false familiarity or invent facts.
- No markdown or text outside JSON.
"""

    try:
        model = gemini_model()
        response = model.generate_content(prompt)
        result = parse_json_response(response.text)
        required = {"connection_request", "first_outreach", "follow_up"}
        if not required.issubset(result.keys()):
            raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)
        connection = str(result["connection_request"]).strip()
        if len(connection) > 300:
            connection = connection[:297].rstrip() + "..."
        return {
            "connection_request": connection,
            "first_outreach": str(result["first_outreach"]).strip(),
            "follow_up": str(result["follow_up"]).strip(),
        }
    except GeminiQualificationError:
        raise
    except Exception as exc:
        logger.error("Gemini LinkedIn message generation error: %s", exc)
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc


def parse_json_response(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc

    if not isinstance(parsed, dict):
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)
    return parsed


def validate_qualification(result: Dict[str, Any]) -> Dict[str, Any]:
    required_fields = {
        "is_valid_lead",
        "score",
        "priority",
        "reason",
        "ideal_customer_fit",
        "contact_quality",
        "recommended_action",
    }
    if not required_fields.issubset(result.keys()):
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)

    try:
        score = int(result["score"])
    except (TypeError, ValueError) as exc:
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE) from exc

    priority = str(result["priority"]).strip()
    contact_quality = str(result["contact_quality"]).strip()
    if priority not in VALID_PRIORITIES or contact_quality not in VALID_CONTACT_QUALITIES:
        raise GeminiQualificationError(GEMINI_FAILURE_MESSAGE)

    return {
        "is_valid_lead": bool(result["is_valid_lead"]),
        "score": max(0, min(score, 100)),
        "priority": priority,
        "reason": str(result["reason"]).strip(),
        "ideal_customer_fit": str(result["ideal_customer_fit"]).strip(),
        "contact_quality": contact_quality,
        "recommended_action": str(result["recommended_action"]).strip(),
    }
