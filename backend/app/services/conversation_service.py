import csv
import json
import re
from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

from app.config import BACKEND_DIR, settings
from app.services import linkedin_lead_service

CONVERSATION_COLUMNS = [
    "Lead ID",
    "Lead Name",
    "Lead Company",
    "LinkedIn URL",
    "Message Type",
    "Message",
    "Timestamp",
]
SEARCH_CONVERSATION_COLUMNS = [
    "Outbound Message",
    "Latest Customer Reply",
    "Latest Generated Response",
    "Last Conversation At",
    "Conversation Count",
    "Customer Reply",
    "Generated Response",
    "Reply Intent",
    "Next Action",
    "Last Reply At",
]
MESSAGE_TYPES = {"outbound", "customer_reply", "generated_response"}
GEMINI_URL_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
REQUEST_TIMEOUT = 15
WEBSITE_TIMEOUT = 8
MAX_WEBSITE_CHARS = 120000
AI_FALLBACK_WARNING = "AI response failed. Template response used."


class ConversationStorageError(RuntimeError):
    pass


def save_outbound(
    lead_id: Optional[str],
    linkedin_url: Optional[str],
    lead_name: Optional[str],
    lead_company: Optional[str],
    outbound_message: str,
    search_csv_path: Optional[str] = None,
) -> Dict[str, Any]:
    cleaned_lead_id, cleaned_linkedin_url = clean_identity(lead_id, linkedin_url)
    timestamp = datetime.utcnow().isoformat()
    event = build_event(
        lead_id=cleaned_lead_id,
        linkedin_url=cleaned_linkedin_url,
        lead_name=lead_name,
        lead_company=lead_company,
        message_type="outbound",
        message=outbound_message,
        timestamp=timestamp,
    )
    append_conversation_events([event])
    history = read_conversations(cleaned_linkedin_url or None, cleaned_lead_id or None)
    summary = conversation_summary(history)
    search_csv_update = None
    if search_csv_path and cleaned_linkedin_url:
        search_csv_update = update_search_csv_conversation(search_csv_path, cleaned_linkedin_url, summary)

    return {
        **event,
        "history": history,
        "conversation_history": history,
        "conversation_count": len(history),
        "search_csv_update": search_csv_update,
    }


def save_reply(
    lead_id: Optional[str],
    linkedin_url: Optional[str],
    lead_name: Optional[str],
    lead_company: Optional[str],
    job_title: Optional[str],
    company_name: str,
    service_provided: str,
    company_website_url: Optional[str],
    company_description: Optional[str],
    outbound_message: Optional[str],
    customer_reply: str,
    search_csv_path: Optional[str] = None,
) -> Dict[str, Any]:
    cleaned_lead_id, cleaned_linkedin_url = clean_identity(lead_id, linkedin_url)
    timestamp = datetime.utcnow().isoformat()
    previous_history = read_conversations(cleaned_linkedin_url or None, cleaned_lead_id or None)
    company_context, website_warning = build_company_context(
        company_name=company_name,
        service_provided=service_provided,
        company_website_url=company_website_url,
        company_description=company_description,
    )
    generated = generate_response(
        lead_name=lead_name,
        lead_company=lead_company,
        job_title=job_title,
        company_name=company_name,
        service_provided=service_provided,
        company_context=company_context,
        outbound_message=outbound_message,
        customer_reply=customer_reply,
        previous_history=previous_history,
    )

    events = []
    cleaned_outbound = clean_text(outbound_message)
    if cleaned_outbound and not latest_message(previous_history, "outbound"):
        events.append(
            build_event(
                lead_id=cleaned_lead_id,
                linkedin_url=cleaned_linkedin_url,
                lead_name=lead_name,
                lead_company=lead_company,
                message_type="outbound",
                message=cleaned_outbound,
                timestamp=timestamp,
            )
        )

    events.extend(
        [
            build_event(
                lead_id=cleaned_lead_id,
                linkedin_url=cleaned_linkedin_url,
                lead_name=lead_name,
                lead_company=lead_company,
                message_type="customer_reply",
                message=customer_reply,
                timestamp=timestamp,
            ),
            build_event(
                lead_id=cleaned_lead_id,
                linkedin_url=cleaned_linkedin_url,
                lead_name=lead_name,
                lead_company=lead_company,
                message_type="generated_response",
                message=generated["response"],
                timestamp=timestamp,
            ),
        ]
    )

    append_conversation_events(events)
    history = read_conversations(cleaned_linkedin_url or None, cleaned_lead_id or None)
    summary = conversation_summary(
        history,
        reply_intent=generated["intent"],
        next_action=generated["next_action"],
    )
    search_csv_update = None
    if search_csv_path and cleaned_linkedin_url:
        search_csv_update = update_search_csv_conversation(search_csv_path, cleaned_linkedin_url, summary)

    return {
        "lead_id": cleaned_lead_id or cleaned_linkedin_url,
        "linkedin_url": cleaned_linkedin_url,
        "lead_name": lead_name or "",
        "lead_company": lead_company or "",
        "outbound_message": summary["outbound_message"],
        "customer_reply": customer_reply,
        "generated_response": generated["response"],
        "latest_customer_reply": summary["latest_customer_reply"],
        "latest_generated_response": summary["latest_generated_response"],
        "reply_intent": generated["intent"],
        "next_action": generated["next_action"],
        "timestamp": timestamp,
        "last_conversation_at": summary["last_conversation_at"],
        "conversation_count": summary["conversation_count"],
        "conversation_history": history,
        "history": history,
        "ai_warning": generated.get("ai_warning"),
        "response_source": generated.get("source") or "template",
        "website_warning": website_warning,
        "search_csv_update": search_csv_update,
    }


def generate_response(
    lead_name: Optional[str],
    lead_company: Optional[str],
    job_title: Optional[str],
    company_name: str,
    service_provided: str,
    company_context: Dict[str, Any],
    outbound_message: Optional[str],
    customer_reply: str,
    previous_history: List[Dict[str, Any]],
) -> Dict[str, str]:
    intent = detect_reply_intent(customer_reply, previous_history)
    gemini_response = generate_with_gemini(
        lead_name=lead_name,
        lead_company=lead_company,
        job_title=job_title,
        company_name=company_name,
        service_provided=service_provided,
        company_context=company_context,
        outbound_message=outbound_message,
        customer_reply=customer_reply,
        previous_history=previous_history,
        detected_intent=intent,
    )
    if gemini_response:
        return gemini_response

    fallback = contextual_response(
        intent=intent,
        lead_name=lead_name,
        lead_company=lead_company,
        job_title=job_title,
        company_name=company_name,
        service_provided=service_provided,
        company_context=company_context,
        customer_reply=customer_reply,
        previous_history=previous_history,
    )
    fallback["ai_warning"] = AI_FALLBACK_WARNING
    fallback["source"] = "template"
    return fallback


def generate_with_gemini(
    lead_name: Optional[str],
    lead_company: Optional[str],
    job_title: Optional[str],
    company_name: str,
    service_provided: str,
    company_context: Dict[str, Any],
    outbound_message: Optional[str],
    customer_reply: str,
    previous_history: List[Dict[str, Any]],
    detected_intent: str,
) -> Optional[Dict[str, str]]:
    if not settings.GEMINI_API_KEY:
        return None

    prompt = {
        "instruction": (
            "You generate natural, professional LinkedIn follow-up replies for a B2B outreach conversation. "
            "Use the full conversation history and continue the conversation naturally. "
            "Avoid repetitive openers like 'Thank you for your response' unless it is genuinely needed. "
            "If the customer asks for an overview, provide the overview directly. "
            "If the customer asks pricing, explain that pricing depends on scope and ask for requirements. "
            "If the customer shows interest, move the conversation forward with a useful next step. "
            "Do not auto-send anything. Return only valid JSON with keys: response, intent, next_action. "
            "Intent must be one of: interested, asks_for_overview, asks_for_details, asks_for_pricing, "
            "asks_for_meeting, not_interested, neutral, objection."
        ),
        "lead_name": lead_name,
        "lead_company": lead_company,
        "job_title": job_title,
        "company_name": company_name,
        "service_provided": service_provided,
        "company_description": company_context.get("company_description", ""),
        "company_website_context": {
            "url": company_context.get("company_website_url", ""),
            "title": company_context.get("website_title", ""),
            "summary": company_context.get("website_summary", ""),
            "keywords": company_context.get("keywords", []),
        },
        "company_overview": company_context.get("overview", ""),
        "possible_use_cases": company_context.get("use_cases", ""),
        "original_outbound_message": outbound_message,
        "latest_customer_reply": customer_reply,
        "detected_intent_hint": detected_intent,
        "full_conversation_history": previous_history,
    }

    session = requests.Session()
    session.trust_env = False
    try:
        response = session.post(
            GEMINI_URL_TEMPLATE.format(model=settings.GEMINI_MODEL),
            params={"key": settings.GEMINI_API_KEY},
            json={"contents": [{"parts": [{"text": json.dumps(prompt)}]}]},
            timeout=REQUEST_TIMEOUT,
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

    parsed = parse_gemini_json(text)
    if not parsed:
        return None

    intent = normalize_intent(parsed.get("intent"))
    generated_response = clean_text(parsed.get("response"))
    next_action = clean_text(parsed.get("next_action"))
    if not generated_response:
        return None
    return {
        "response": generated_response,
        "intent": intent,
        "next_action": next_action or default_next_action(intent),
        "source": "gemini",
    }


def build_company_context(
    company_name: str,
    service_provided: str,
    company_website_url: Optional[str],
    company_description: Optional[str],
) -> tuple[Dict[str, Any], Optional[str]]:
    warning = None
    website_context: Dict[str, Any] = {}
    cleaned_description = clean_text(company_description)

    if clean_text(company_website_url):
        try:
            website_context = fetch_company_website_context(clean_text(company_website_url))
        except (requests.RequestException, ValueError, OSError):
            warning = "Could not read company website. Using provided company details instead."

    combined_context = " ".join(
        part
        for part in [
            cleaned_description,
            website_context.get("summary", ""),
            service_provided,
        ]
        if part
    )
    keywords = extract_company_keywords(combined_context)
    overview = company_overview(
        company_name=company_name,
        service_provided=service_provided,
        description=cleaned_description,
        website_summary=website_context.get("summary", ""),
        keywords=keywords,
    )

    return (
        {
            "company_name": company_name,
            "service_provided": service_provided,
            "company_website_url": company_website_url or "",
            "company_description": cleaned_description,
            "website_summary": website_context.get("summary", ""),
            "website_title": website_context.get("title", ""),
            "keywords": keywords,
            "overview": overview,
            "use_cases": infer_use_cases(combined_context),
        },
        warning,
    )


def fetch_company_website_context(url: str) -> Dict[str, Any]:
    normalized_url = normalize_public_homepage_url(url)
    session = requests.Session()
    session.trust_env = False
    response = session.get(
        normalized_url,
        timeout=WEBSITE_TIMEOUT,
        headers={
            "User-Agent": "LeadSphere/1.0 (+local outreach context reader)",
            "Accept": "text/html,application/xhtml+xml",
        },
        allow_redirects=True,
    )
    response.raise_for_status()
    content_type = response.headers.get("content-type", "").lower()
    if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
        raise ValueError("Company website did not return HTML.")

    html = response.text[:MAX_WEBSITE_CHARS]
    title = extract_html_title(html)
    meta_description = extract_meta_description(html)
    visible_text = html_to_visible_text(html)
    summary_source = " ".join(part for part in [meta_description, visible_text] if part)
    return {
        "title": title,
        "summary": summarize_text(summary_source, 900),
        "keywords": extract_company_keywords(summary_source),
    }


def normalize_public_homepage_url(raw_url: str) -> str:
    candidate = clean_text(raw_url)
    if not candidate:
        raise ValueError("Company website URL is empty.")
    if not re.match(r"^https?://", candidate, re.IGNORECASE):
        candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host:
        raise ValueError("Company website URL must be public HTTP or HTTPS.")
    if host in {"localhost", "127.0.0.1", "0.0.0.0"} or host.startswith(("10.", "192.168.", "169.254.")):
        raise ValueError("Company website URL must be public.")
    if re.match(r"^172\.(1[6-9]|2\d|3[0-1])\.", host):
        raise ValueError("Company website URL must be public.")

    return f"{parsed.scheme}://{parsed.netloc}/"


def html_to_visible_text(html: str) -> str:
    without_scripts = re.sub(r"<(script|style|noscript).*?</\1>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    without_tags = re.sub(r"<[^>]+>", " ", without_scripts)
    return clean_text(unescape(without_tags))


def extract_html_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
    return clean_text(unescape(match.group(1))) if match else ""


def extract_meta_description(html: str) -> str:
    patterns = [
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
        if match:
            return clean_text(unescape(match.group(1)))
    return ""


def summarize_text(text: str, max_length: int = 500) -> str:
    cleaned = clean_text(text)
    if len(cleaned) <= max_length:
        return cleaned
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    summary = ""
    for sentence in sentences:
        if len(summary) + len(sentence) + 1 > max_length:
            break
        summary = f"{summary} {sentence}".strip()
    return summary or cleaned[:max_length].rsplit(" ", 1)[0]


def extract_company_keywords(text: str) -> List[str]:
    lower_text = text.lower()
    keyword_map = [
        ("ai", "AI"),
        ("artificial intelligence", "AI"),
        ("automation", "automation"),
        ("workflow", "workflow automation"),
        ("lead generation", "lead generation"),
        ("outreach", "outreach"),
        ("crm", "CRM"),
        ("sales", "sales"),
        ("customer", "customer communication"),
        ("reporting", "reporting"),
        ("analytics", "analytics"),
        ("operations", "operations"),
        ("productivity", "productivity"),
        ("software", "software"),
        ("application", "applications"),
        ("app", "applications"),
    ]
    keywords = []
    for needle, label in keyword_map:
        if needle in lower_text and label not in keywords:
            keywords.append(label)
    return keywords[:8]


def infer_use_cases(text: str) -> str:
    keywords = extract_company_keywords(text)
    if any(keyword in keywords for keyword in ["lead generation", "outreach", "CRM", "sales"]):
        return "lead management, customer communication, outreach follow-up, and sales reporting"
    if any(keyword in keywords for keyword in ["AI", "automation", "workflow automation", "productivity"]):
        return "workflow automation, customer communication, internal productivity, and reporting"
    if any(keyword in keywords for keyword in ["analytics", "reporting", "operations"]):
        return "operational reporting, process visibility, customer workflows, and internal automation"
    return "lead management, customer communication, internal automation, and reporting"


def company_overview(
    company_name: str,
    service_provided: str,
    description: str,
    website_summary: str,
    keywords: List[str],
) -> str:
    context_source = description or website_summary
    if context_source:
        summary = summarize_text(context_source, 320)
        return f"{company_name} focuses on {summary}"

    keyword_phrase = ", ".join(keywords[:4]) if keywords else "practical business workflows"
    return f"{company_name} provides {service_provided}, with a focus on helping teams improve {keyword_phrase}"


def detect_reply_intent(customer_reply: str, previous_history: List[Dict[str, Any]]) -> str:
    text = clean_text(customer_reply).lower()
    prior_text = " ".join(clean_text(item.get("message")).lower() for item in previous_history)

    if any(term in text for term in ["not interested", "no thanks", "no thank you", "not looking", "stop messaging"]):
        return "not_interested"
    if any(term in text for term in ["price", "pricing", "cost", "charge", "budget", "plan"]):
        return "asks_for_pricing"
    if any(term in text for term in ["call", "meeting", "meet", "demo", "schedule", "calendar"]):
        return "asks_for_meeting"
    if any(term in text for term in ["too busy", "already have", "using another", "not now", "later", "concern", "issue"]):
        return "objection"
    if any(term in text for term in ["overview", "details", "tell me more", "what do you do", "what does", "how can you help", "use case", "use cases", "share more"]):
        return "asks_for_overview"
    if any(term in text for term in ["send me", "share it", "yes please", "yeah sure", "sure", "go ahead", "please send"]):
        return "asks_for_overview"
    if any(term in text for term in ["interested", "sounds good", "looks good", "yes", "okay", "ok"]):
        if "overview" in prior_text or "short overview" in prior_text:
            return "asks_for_overview"
        return "interested"
    return "neutral"


def contextual_response(
    intent: str,
    lead_name: Optional[str],
    lead_company: Optional[str],
    job_title: Optional[str],
    company_name: str,
    service_provided: str,
    company_context: Dict[str, Any],
    customer_reply: str,
    previous_history: List[Dict[str, Any]],
) -> Dict[str, str]:
    name = clean_text(lead_name) or "there"
    target_company = clean_text(lead_company) or "your team"
    overview = company_context.get("overview") or company_overview(company_name, service_provided, "", "", [])
    use_cases = company_context.get("use_cases") or infer_use_cases(service_provided)
    overview_was_sent = history_has_generated_overview(previous_history)

    if intent in {"asks_for_overview", "asks_for_details"}:
        if overview_was_sent:
            response = (
                f"Sure, {name}. Building on the overview I shared, a practical next step would be to look at one or two use cases "
                f"that fit {target_company}, such as {use_cases}. If you share the main workflow your team wants to improve, "
                "I can suggest a more relevant example."
            )
        else:
            response = (
                f"Sure. {overview}. For a company like {target_company}, this could be useful in areas such as {use_cases}. "
                "If helpful, I can share a few specific use cases relevant to your team."
            )
        return {
            "response": response,
            "intent": "asks_for_overview",
            "next_action": "Send the overview and offer relevant use cases.",
        }

    if intent == "interested":
        if overview_was_sent:
            response = (
                f"Glad to hear that, {name}. Since I already shared the overview, the next useful step would be to understand "
                f"where {target_company} may have the most manual work today. Is lead management, customer communication, "
                "internal workflow automation, or reporting the bigger priority?"
            )
        else:
            response = (
                f"Glad to hear that, {name}. Based on what we provide, we usually help teams explore practical applications around "
                f"{use_cases}. Would you like me to share a short overview or a few example use cases?"
            )
        return {
            "response": response,
            "intent": "interested",
            "next_action": "Move the conversation toward overview, use cases, or qualification.",
        }

    if intent == "asks_for_pricing":
        return {
            "response": (
                f"Pricing depends on the scope, {name}. The best estimate would depend on what you want to automate, the systems involved, "
                "and how custom the workflow needs to be. Could you share the main requirement or use case you have in mind?"
            ),
            "intent": "asks_for_pricing",
            "next_action": "Ask for scope before discussing pricing.",
        }

    if intent == "asks_for_meeting":
        return {
            "response": (
                f"Happy to, {name}. A short 15-minute call would be enough to understand your priorities and see whether there is a practical fit. "
                "What day or time usually works best for you?"
            ),
            "intent": "asks_for_meeting",
            "next_action": "Suggest a short call and ask for availability.",
        }

    if intent == "not_interested":
        return {
            "response": f"No problem, {name}. I appreciate you letting me know. Wishing you and {target_company} all the best.",
            "intent": "not_interested",
            "next_action": "Close the conversation politely.",
        }

    if intent == "objection":
        return {
            "response": (
                f"That makes sense, {name}. I do not want to push if the timing is not right. If useful, I can keep it brief and share one practical "
                f"example of how {company_name} helps with {service_provided}, and you can decide whether it is relevant."
            ),
            "intent": "objection",
            "next_action": "Acknowledge the concern and offer one concise example.",
        }

    return {
        "response": (
            f"Understood, {name}. To make this relevant, what is one workflow at {target_company} that currently takes too much manual effort "
            "or could benefit from better automation?"
        ),
        "intent": "neutral",
        "next_action": "Ask one useful qualification question.",
    }


def history_has_generated_overview(history: List[Dict[str, Any]]) -> bool:
    for item in history:
        if item.get("type") != "generated_response":
            continue
        message = clean_text(item.get("message")).lower()
        if any(term in message for term in ["short overview", "focuses on", "this could be useful", "use cases"]):
            return True
    return False


def append_conversation_events(events: List[Dict[str, Any]]) -> None:
    cleaned_events = [event for event in events if clean_text(event.get("message")) and normalize_message_type(event.get("type"))]
    if not cleaned_events:
        return

    csv_path = conversations_csv_path()
    try:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_conversation_schema(csv_path)
        file_has_content = csv_path.exists() and csv_path.stat().st_size > 0
        with csv_path.open("a", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=CONVERSATION_COLUMNS)
            if not file_has_content:
                writer.writeheader()
            for event in cleaned_events:
                writer.writerow(conversation_event_to_csv_row(event))
    except OSError as exc:
        raise ConversationStorageError(f"Conversation save failed: {exc}") from exc


def read_conversations(linkedin_url: Optional[str] = None, lead_id: Optional[str] = None) -> List[Dict[str, Any]]:
    csv_path = conversations_csv_path()
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return []

    ensure_conversation_schema(csv_path)

    with csv_path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        rows = [event for row in reader for event in csv_row_to_conversation_events(row)]

    cleaned_linkedin_url = clean_text(linkedin_url)
    cleaned_lead_id = clean_text(lead_id)
    if cleaned_linkedin_url:
        return [row for row in rows if row["linkedin_url"] == cleaned_linkedin_url]
    if cleaned_lead_id:
        return [row for row in rows if row["lead_id"] == cleaned_lead_id]
    return rows


def clear_conversations() -> Dict[str, Any]:
    csv_path = conversations_csv_path()
    if not csv_path.exists():
        return {"deleted": False, "message": "No conversations found."}

    try:
        csv_path.unlink()
    except OSError as exc:
        raise ConversationStorageError(f"Conversation clear failed: {exc}") from exc

    return {"deleted": True, "message": "All conversations deleted."}


def update_search_csv_conversation(
    csv_file_path: str,
    linkedin_url: str,
    record: Dict[str, Any],
) -> Dict[str, Any]:
    csv_path = linkedin_lead_service.safe_export_file_path(csv_file_path)
    if not csv_path.exists():
        return {"updated": False, "missing": True, "csv_path": str(csv_path)}

    with csv_path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        existing_fieldnames = reader.fieldnames or []
        rows = list(reader)

    fieldnames = list(existing_fieldnames)
    for column in SEARCH_CONVERSATION_COLUMNS:
        if column not in fieldnames:
            fieldnames.append(column)

    updated = False
    for row in rows:
        row_url = row.get("LinkedIn URL") or row.get("LinkedIn Profile URL") or ""
        if row_url.strip() == linkedin_url.strip():
            row.update(conversation_summary_to_search_row(record))
            updated = True

    if updated:
        with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({column: row.get(column, "") for column in fieldnames})

    return {"updated": updated, "missing": False, "csv_path": str(csv_path)}


def conversations_csv_path() -> Path:
    return BACKEND_DIR / "exports" / "conversations.csv"


def ensure_conversation_schema(csv_path: Path) -> None:
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return

    with csv_path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        fieldnames = reader.fieldnames or []
        if fieldnames == CONVERSATION_COLUMNS:
            return
        rows = list(reader)

    converted_events = [event for row in rows for event in csv_row_to_conversation_events(row)]
    with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CONVERSATION_COLUMNS)
        writer.writeheader()
        for event in converted_events:
            writer.writerow(conversation_event_to_csv_row(event))


def build_event(
    lead_id: str,
    linkedin_url: str,
    lead_name: Optional[str],
    lead_company: Optional[str],
    message_type: str,
    message: Optional[str],
    timestamp: str,
) -> Dict[str, Any]:
    return {
        "lead_id": lead_id or linkedin_url,
        "lead_name": lead_name or "",
        "lead_company": lead_company or "",
        "linkedin_url": linkedin_url,
        "type": normalize_message_type(message_type),
        "message": clean_text(message),
        "timestamp": timestamp,
    }


def conversation_event_to_csv_row(event: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "Lead ID": event.get("lead_id") or event.get("linkedin_url") or "",
        "Lead Name": event.get("lead_name") or "",
        "Lead Company": event.get("lead_company") or "",
        "LinkedIn URL": event.get("linkedin_url") or "",
        "Message Type": normalize_message_type(event.get("type")),
        "Message": event.get("message") or "",
        "Timestamp": event.get("timestamp") or "",
    }


def csv_row_to_conversation_events(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    lead_id = row.get("Lead ID") or row.get("LinkedIn URL") or ""
    lead_name = row.get("Lead Name") or ""
    lead_company = row.get("Lead Company") or ""
    linkedin_url = row.get("LinkedIn URL") or ""
    timestamp = row.get("Timestamp") or ""

    message_type = normalize_message_type(row.get("Message Type"))
    message = clean_text(row.get("Message"))
    if message_type and message:
        return [
            {
                "lead_id": lead_id,
                "lead_name": lead_name,
                "lead_company": lead_company,
                "linkedin_url": linkedin_url,
                "type": message_type,
                "message": message,
                "timestamp": timestamp,
            }
        ]

    legacy_events = []
    legacy_map = [
        ("outbound", row.get("Outbound Message")),
        ("customer_reply", row.get("Customer Reply")),
        ("generated_response", row.get("Generated Response")),
    ]
    for legacy_type, legacy_message in legacy_map:
        cleaned_message = clean_text(legacy_message)
        if not cleaned_message:
            continue
        legacy_events.append(
            {
                "lead_id": lead_id,
                "lead_name": lead_name,
                "lead_company": lead_company,
                "linkedin_url": linkedin_url,
                "type": legacy_type,
                "message": cleaned_message,
                "timestamp": timestamp,
            }
        )
    return legacy_events


def conversation_summary(
    history: List[Dict[str, Any]],
    reply_intent: Optional[str] = None,
    next_action: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "outbound_message": latest_message(history, "outbound"),
        "latest_customer_reply": latest_message(history, "customer_reply"),
        "latest_generated_response": latest_message(history, "generated_response"),
        "last_conversation_at": history[-1]["timestamp"] if history else "",
        "conversation_count": len(history),
        "reply_intent": reply_intent or "",
        "next_action": next_action or "",
    }


def conversation_summary_to_search_row(summary: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "Outbound Message": summary.get("outbound_message") or "",
        "Latest Customer Reply": summary.get("latest_customer_reply") or "",
        "Latest Generated Response": summary.get("latest_generated_response") or "",
        "Last Conversation At": summary.get("last_conversation_at") or "",
        "Conversation Count": summary.get("conversation_count") or 0,
        "Customer Reply": summary.get("latest_customer_reply") or "",
        "Generated Response": summary.get("latest_generated_response") or "",
        "Reply Intent": summary.get("reply_intent") or "",
        "Next Action": summary.get("next_action") or "",
        "Last Reply At": summary.get("last_conversation_at") or "",
    }


def parse_gemini_json(text: str) -> Optional[Dict[str, Any]]:
    cleaned = clean_text(text)
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()

    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        cleaned = match.group(0)

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def normalize_intent(value: Optional[str]) -> str:
    aliases = {
        "interested": "interested",
        "asks_for_overview": "asks_for_overview",
        "asks for overview": "asks_for_overview",
        "asked for overview": "asks_for_overview",
        "asks_for_details": "asks_for_details",
        "asks for details": "asks_for_details",
        "asked for details": "asks_for_details",
        "asked for pricing": "asks_for_pricing",
        "asks_for_pricing": "asks_for_pricing",
        "asks for pricing": "asks_for_pricing",
        "asks_for_meeting": "asks_for_meeting",
        "asks for meeting": "asks_for_meeting",
        "not_interested": "not_interested",
        "not interested": "not_interested",
        "objection": "objection",
        "neutral": "neutral",
        "Interested": "interested",
        "Not Interested": "not_interested",
        "Asked for Details": "asks_for_details",
        "Asked for Pricing": "asks_for_pricing",
        "Objection": "objection",
        "Neutral": "neutral",
    }
    cleaned = clean_text(value)
    return aliases.get(cleaned, aliases.get(cleaned.lower(), "neutral"))


def default_next_action(intent: str) -> str:
    return {
        "interested": "Offer a short next step and continue the conversation.",
        "asks_for_overview": "Send a concise overview and offer relevant use cases.",
        "asks_for_details": "Send a concise overview and ask what matters most to them.",
        "asks_for_pricing": "Clarify requirements before sharing pricing.",
        "asks_for_meeting": "Suggest a short call and ask for availability.",
        "objection": "Acknowledge the concern and respond calmly.",
        "not_interested": "Respect the response and stop outreach.",
        "neutral": "Continue politely and offer useful context.",
        "Interested": "Offer a short next step and continue the conversation.",
        "Asked for Details": "Send a concise overview and ask what matters most to them.",
        "Asked for Pricing": "Clarify requirements before sharing pricing.",
        "Objection": "Acknowledge the concern and respond calmly.",
        "Not Interested": "Respect the response and stop outreach.",
        "Neutral": "Continue politely and offer useful context.",
    }.get(intent, "Continue politely and offer useful context.")


def clean_identity(lead_id: Optional[str], linkedin_url: Optional[str]) -> tuple[str, str]:
    cleaned_lead_id = clean_text(lead_id)
    cleaned_linkedin_url = clean_text(linkedin_url)
    if not cleaned_lead_id and not cleaned_linkedin_url:
        raise ValueError("LinkedIn URL or lead id is required.")
    return cleaned_lead_id or cleaned_linkedin_url, cleaned_linkedin_url


def normalize_message_type(value: Optional[str]) -> str:
    cleaned = clean_text(value)
    return cleaned if cleaned in MESSAGE_TYPES else ""


def latest_message(history: List[Dict[str, Any]], message_type: str) -> str:
    normalized_type = normalize_message_type(message_type)
    for item in reversed(history):
        if item.get("type") == normalized_type and clean_text(item.get("message")):
            return clean_text(item.get("message"))
    return ""


def clean_text(value: Optional[str]) -> str:
    return " ".join(str(value or "").split())
