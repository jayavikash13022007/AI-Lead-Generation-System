import csv
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse, urlunparse

import requests

from app.config import BACKEND_DIR, settings

SERPER_URL = "https://google.serper.dev/search"
REQUEST_TIMEOUT = 20
SERPER_RETRIES = 2
LEAD_COLUMNS = [
    "Name",
    "Job Title",
    "Company",
    "Location",
    "LinkedIn Profile URL",
    "Company LinkedIn URL",
    "Website",
    "Email",
    "Lead Score",
    "Generated Message",
    "Message Created At",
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
    "Created At",
]
SEARCH_LEAD_COLUMNS = [
    "Name",
    "Job Title",
    "Company",
    "Location",
    "LinkedIn URL",
    "Email",
    "Website",
    "Score",
    "Priority",
    "Reason",
    "Generated Message",
    "Message Created At",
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

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
ROLE_RE = re.compile(
    r"\b(Founder|Co-Founder|CEO|CTO|CRO|CMO|COO|Director|VP|Vice President|Head of Sales|Head of Marketing|Head of Growth|Manager|Consultant)\b",
    re.IGNORECASE,
)
PLACEHOLDER_TERMS = {"john doe", "test user", "example company", "unknown company", "n/a", "na"}

logger = logging.getLogger(__name__)


class LeadDiscoveryConfigError(RuntimeError):
    pass


class LeadDiscoveryProviderError(RuntimeError):
    pass


class CsvSyncError(RuntimeError):
    pass


@dataclass
class SearchCriteria:
    industry: Optional[str]
    location: Optional[str]
    job_title: Optional[str]
    company_size: Optional[str]
    keywords: Optional[str]
    max_results: int


@dataclass
class CandidateLead:
    name: str
    job_title: str
    company: str
    location: Optional[str]
    linkedin_profile_url: str
    company_linkedin_url: Optional[str]
    website: Optional[str]
    email: Optional[str]
    source_evidence: str


def discover_and_qualify(criteria: SearchCriteria) -> List[Dict[str, Any]]:
    ensure_discovery_config()
    candidates = discover_candidates(criteria)
    logger.info(
        "[LINKEDIN_DISCOVERY] candidate_count=%s max_results=%s",
        len(candidates),
        criteria.max_results,
    )
    if not candidates:
        raise LeadDiscoveryProviderError("No LinkedIn candidate URLs discovered from Serper results.")

    candidates_to_score = candidates[: criteria.max_results]
    scored_leads = []

    for candidate in candidates_to_score:
        qualification = score_candidate(criteria, candidate)
        logger.info(
            "[RULE_SCORING] result profile=%s score=%s",
            candidate.linkedin_profile_url,
            qualification["score"],
        )
        scored_leads.append(candidate_to_response(candidate, qualification))

    logger.info(
        "[LINKEDIN_DISCOVERY] final_lead_count=%s",
        len(scored_leads),
    )

    return scored_leads


def ensure_discovery_config() -> None:
    if not settings.SERPER_API_KEY:
        raise LeadDiscoveryConfigError("SERPER_API_KEY is required.")


def discover_candidates(criteria: SearchCriteria) -> List[CandidateLead]:
    profile_queries = build_profile_queries(criteria)
    company_queries = build_company_queries(criteria)
    logger.info("[LINKEDIN_DISCOVERY] generated_profile_queries=%s", profile_queries)
    logger.info("[LINKEDIN_DISCOVERY] generated_company_queries=%s", company_queries)

    profile_results = []
    for query in profile_queries:
        profile_results.extend(search_serper(query))

    company_results = []
    for query in company_queries:
        company_results.extend(search_serper(query))

    logger.info(
        "[SERPER] aggregate_response_count profile_results=%s company_results=%s",
        len(profile_results),
        len(company_results),
    )
    company_links = extract_company_links(company_results)
    candidates = []
    seen_profiles = set()
    candidate_urls = [
        normalize_url(result.get("link") or result.get("url") or "")
        for result in profile_results
    ]
    candidate_urls = [url for url in candidate_urls if url]
    logger.info("[PROFILE_DISCOVERY] candidate_urls=%s", candidate_urls)

    for result in profile_results:
        candidate = parse_profile_result(result, criteria, company_links)
        if not candidate:
            continue
        profile_key = normalize_url(candidate.linkedin_profile_url)
        if not profile_key or profile_key in seen_profiles:
            logger.info(
                "[PROFILE_DISCOVERY] candidates_rejected profile=%s reason=duplicate_or_invalid_normalized_url",
                candidate.linkedin_profile_url,
            )
            continue
        seen_profiles.add(profile_key)
        candidates.append(candidate)

    logger.info(
        "[PROFILE_DISCOVERY] linkedin_urls_discovered=%s",
        [candidate.linkedin_profile_url for candidate in candidates],
    )
    if not candidates:
        if not profile_results:
            raise LeadDiscoveryProviderError("Serper returned 0 profile results for the generated LinkedIn queries.")
        if any(is_linkedin_profile_url(url) for url in candidate_urls):
            raise LeadDiscoveryProviderError(
                "Serper returned LinkedIn profile URLs, but every candidate was rejected during extraction. Check backend logs for rejection reasons."
            )
        raise LeadDiscoveryProviderError("Serper returned results, but no LinkedIn profile URLs were found.")

    return candidates


def build_profile_queries(criteria: SearchCriteria) -> List[str]:
    industry = criteria.industry or ""
    location = criteria.location or ""
    keywords = keyword_terms(criteria.keywords)
    company_size = criteria.company_size or ""
    requested_title = criteria.job_title or ""
    titles = [requested_title] if requested_title else ["Founder", "CEO", "CTO"]
    queries = []

    for title in titles:
        queries.extend(
            [
                f"site:linkedin.com/in {title} {industry} {location} {keywords}",
                f"site:linkedin.com/in {title} {keywords} {location}",
                f"site:linkedin.com/in {title} {industry} {keywords} {company_size}",
            ]
        )

    if industry or keywords:
        queries.append(f"site:linkedin.com/in founder CEO CTO {industry} {keywords} {location}")

    return unique_clean(queries)


def build_company_queries(criteria: SearchCriteria) -> List[str]:
    industry = criteria.industry or ""
    location = criteria.location or ""
    keywords = keyword_terms(criteria.keywords)
    company_size = criteria.company_size or ""
    return unique_clean(
        [
            f"site:linkedin.com/company {industry} {location} {company_size}",
            f"site:linkedin.com/company {keywords} {location} {company_size}",
            f"{industry} {keywords} {location} {company_size} official website",
        ]
    )


def keyword_terms(value: Optional[str]) -> str:
    return " ".join(term.strip() for term in re.split(r"[,|]", value or "") if term.strip())


def search_serper(query: str) -> List[Dict[str, Any]]:
    logger.info("[SERPER] request query=%s", query)
    session = requests.Session()
    session.trust_env = False
    response = None
    last_exception = None
    for attempt in range(SERPER_RETRIES + 1):
        try:
            response = session.post(
                SERPER_URL,
                headers={"X-API-KEY": settings.SERPER_API_KEY, "Content-Type": "application/json"},
                json={"q": query, "num": 10},
                timeout=REQUEST_TIMEOUT,
            )
            break
        except requests.RequestException as exc:
            last_exception = exc
            logger.warning(
                "[SERPER] request_failed query=%s attempt=%s error=%s",
                query,
                attempt + 1,
                exc,
            )

    if response is None:
        raise LeadDiscoveryProviderError(
            f"Serper request failed after {SERPER_RETRIES + 1} attempts: {last_exception}"
        ) from last_exception

    if response.status_code >= 400:
        error_body = clean_text(response.text)[:500]
        detail = f": {error_body}" if error_body else ""
        raise LeadDiscoveryProviderError(f"Serper request failed: HTTP {response.status_code}{detail}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise LeadDiscoveryProviderError(f"Serper returned invalid JSON: {exc}") from exc

    results = payload.get("organic", []) or []
    logger.info("[SERPER] response_count query=%s count=%s", query, len(results))
    return results


def parse_profile_result(result: Dict[str, Any], criteria: SearchCriteria, company_links: Dict[str, str]) -> Optional[CandidateLead]:
    url = normalize_url(result.get("link") or result.get("url") or "")
    if not is_linkedin_profile_url(url):
        return reject_candidate(url or result.get("link") or result.get("url"), "not_linkedin_profile_url", result)

    title_text = clean_text(result.get("title") or "")
    snippet = clean_text(result.get("snippet") or "")
    parsed = parse_linkedin_title(title_text)
    snippet_data = infer_from_snippet(snippet)

    name = parsed.get("name") or clean_text(result.get("name") or "")
    job_title = parsed.get("job_title") or snippet_data.get("job_title")
    company = parsed.get("company") or snippet_data.get("company")
    location = snippet_data.get("location") or infer_location(snippet, criteria.location)
    website = snippet_data.get("website")
    email = first_email(snippet)
    evidence = snippet or title_text

    if not is_valid_required_value(name) or not is_valid_required_value(job_title) or not is_valid_required_value(company):
        return reject_candidate(
            url,
            "missing_required_name_job_title_or_company",
            result,
        )
    if not ROLE_RE.search(job_title):
        return reject_candidate(url, f"job_title_not_decision_maker:{job_title}", result)

    company_linkedin_url = company_links.get(normalize_company_key(company))
    if not website:
        website = infer_website(result, company)

    return CandidateLead(
        name=name[:120],
        job_title=job_title[:160],
        company=company[:160],
        location=location,
        linkedin_profile_url=url,
        company_linkedin_url=company_linkedin_url,
        website=website,
        email=email,
        source_evidence=evidence[:1200],
    )


def parse_linkedin_title(title: str) -> Dict[str, Optional[str]]:
    cleaned = title.replace("| LinkedIn", "").replace("LinkedIn", "")
    cleaned = cleaned.replace("\u2013", " - ").replace("\u2014", " - ")
    cleaned = cleaned.replace("â", " - ").replace("â", " - ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|")
    parts = [part.strip() for part in re.split(r"\s(?:-|–|—|\|)\s", cleaned) if part.strip()]

    if not parts:
        return {}

    name = parts[0]
    job_title = None
    company = None
    remainder = " | ".join(parts[1:]) if len(parts) > 1 else ""

    at_match = re.search(r"(?P<title>.+?)\s+(?:at|@)\s+(?P<company>[^|,]+)", remainder, re.IGNORECASE)
    if at_match:
        job_title = clean_text(at_match.group("title"))
        company = clean_text(at_match.group("company"))
    elif len(parts) >= 3:
        job_title = " | ".join(parts[1:-1])
        company = parts[-1] if looks_like_company_name(parts[-1]) else None
    elif len(parts) == 2:
        job_title = parts[1]

    return {"name": clean_text(name), "job_title": clean_text(job_title), "company": clean_text(company)}


def infer_from_snippet(snippet: str) -> Dict[str, Optional[str]]:
    data: Dict[str, Optional[str]] = {}
    at_match = re.search(
        r"(?P<title>(Founder|Co-Founder|CEO|CTO|Director|VP|Vice President|Head of Sales|Head of Marketing|Head of Growth|Consultant)[^,.|@]*)\s+(?:at|@)\s+(?P<company>[A-Z][A-Za-z0-9& .'-]{2,80})",
        snippet,
        re.IGNORECASE,
    )
    if at_match:
        data["job_title"] = clean_text(at_match.group("title"))
        data["company"] = clean_text(at_match.group("company"))

    location_match = re.search(r"\b([A-Z][A-Za-z .'-]+,\s*(?:India|United States|USA|UK|Canada|Australia|Singapore))\b", snippet)
    if location_match:
        data["location"] = clean_text(location_match.group(1))

    website_match = re.search(r"\b(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z]{2,})(?:/[^\s]*)?", snippet, re.IGNORECASE)
    if website_match and "linkedin.com" not in website_match.group(0).lower():
        data["website"] = normalize_url(website_match.group(0))

    return data


def infer_location(snippet: str, requested_location: Optional[str]) -> Optional[str]:
    if requested_location and requested_location.lower() in snippet.lower():
        return requested_location
    if requested_location:
        city = requested_location.split(",")[0].strip()
        if city and city.lower() in snippet.lower():
            return requested_location
    return None


def infer_website(result: Dict[str, Any], company: str) -> Optional[str]:
    for value in (result.get("displayedLink"), result.get("link"), result.get("snippet")):
        text = str(value or "")
        if "linkedin.com" in text.lower():
            continue
        match = re.search(r"\b(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z]{2,})(?:/[^\s]*)?", text, re.IGNORECASE)
        if match and normalize_company_key(company).split()[0] in match.group(0).lower():
            return normalize_url(match.group(0))
    return None


def extract_company_links(results: Iterable[Dict[str, Any]]) -> Dict[str, str]:
    links: Dict[str, str] = {}
    for result in results:
        url = normalize_url(result.get("link") or "")
        if not is_linkedin_company_url(url):
            continue
        title = clean_text(result.get("title") or "")
        company = title.replace("| LinkedIn", "").replace("LinkedIn", "").strip(" -|")
        key = normalize_company_key(company)
        if key:
            links[key] = url
    return links


def score_candidate(criteria: SearchCriteria, candidate: CandidateLead) -> Dict[str, Any]:
    text = scoring_text(candidate)
    score_parts = {
        "title": score_title_match(criteria, candidate, text),
        "keywords": score_keyword_match(criteria, text),
        "location": score_location_match(criteria, candidate, text),
        "company": score_company_evidence(candidate),
        "profile": score_profile_quality(candidate),
    }
    score = min(100, sum(score_parts.values()))
    return {"score": score}


def scoring_text(candidate: CandidateLead) -> str:
    return " ".join(
        value
        for value in [
            candidate.name,
            candidate.job_title,
            candidate.company,
            candidate.location,
            candidate.website,
            candidate.source_evidence,
        ]
        if value
    ).lower()


def score_title_match(criteria: SearchCriteria, candidate: CandidateLead, text: str) -> int:
    requested_title = clean_text(criteria.job_title).lower()
    job_title = clean_text(candidate.job_title).lower()
    if requested_title and requested_title in job_title:
        return 30
    if requested_title and requested_title in text:
        return 24
    if re.search(r"\b(founder|co-founder|ceo|cto|chief|director|vp|head of|owner|partner)\b", job_title):
        return 24
    if ROLE_RE.search(job_title):
        return 18
    return 8


def score_keyword_match(criteria: SearchCriteria, text: str) -> int:
    score = 0
    industry = clean_text(criteria.industry).lower()
    if industry and industry in text:
        score += 10

    keywords = keyword_list(criteria.keywords)
    if keywords:
        matches = sum(1 for keyword in keywords if keyword in text)
        score += min(15, matches * 5)
    elif industry:
        score += 5

    return score


def score_location_match(criteria: SearchCriteria, candidate: CandidateLead, text: str) -> int:
    requested_location = clean_text(criteria.location).lower()
    if not requested_location:
        return 8

    candidate_location = clean_text(candidate.location).lower()
    requested_city = requested_location.split(",")[0].strip()
    if candidate_location and requested_location in candidate_location:
        return 15
    if requested_city and requested_city in text:
        return 12
    if candidate_location:
        return 4
    return 0


def score_company_evidence(candidate: CandidateLead) -> int:
    score = 0
    if is_valid_required_value(candidate.company):
        score += 9
    if candidate.company_linkedin_url:
        score += 3
    if candidate.website:
        score += 5
    if candidate.email:
        score += 3
    return min(20, score)


def score_profile_quality(candidate: CandidateLead) -> int:
    score = 0
    if is_linkedin_profile_url(candidate.linkedin_profile_url):
        score += 5
    if len(candidate.source_evidence or "") >= 80:
        score += 5
    elif candidate.source_evidence:
        score += 3
    return score


def keyword_list(value: Optional[str]) -> List[str]:
    return [term.strip().lower() for term in re.split(r"[,|]", value or "") if term.strip()]


def candidate_to_response(candidate: CandidateLead, qualification: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": candidate.name,
        "job_title": candidate.job_title,
        "company": candidate.company,
        "location": candidate.location,
        "linkedin_profile_url": candidate.linkedin_profile_url,
        "company_linkedin_url": candidate.company_linkedin_url,
        "website": candidate.website,
        "email": candidate.email,
        "ai_score": qualification["score"],
        "created_at": datetime.utcnow().isoformat(),
    }


def sync_to_csv(leads: List[Dict[str, Any]]) -> Dict[str, Any]:
    try:
        csv_path = prepare_csv_export_path(csv_export_path())
        existing_urls = read_existing_csv_profile_urls(csv_path)
        rows = []

        for lead in leads:
            profile_url = str(lead.get("linkedin_profile_url") or "").strip()
            if not profile_url or profile_url in existing_urls:
                continue
            rows.append(lead_to_csv_row(lead))
            existing_urls.add(profile_url)

        file_has_content = csv_path.exists() and csv_path.stat().st_size > 0
        if rows or not file_has_content:
            with csv_path.open("a", newline="", encoding="utf-8") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=LEAD_COLUMNS)
                if not file_has_content:
                    writer.writeheader()
                writer.writerows(rows)

        return {"synced_count": len(rows), "csv_path": str(csv_path)}
    except OSError as exc:
        raise CsvSyncError(f"CSV sync failed: {exc}") from exc


def create_search_csv(leads: List[Dict[str, Any]], timestamp: Optional[str]) -> Dict[str, Any]:
    csv_path = unique_search_csv_path(timestamp)

    try:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=SEARCH_LEAD_COLUMNS)
            writer.writeheader()
            for lead in leads:
                writer.writerow(lead_to_search_csv_row(lead))
    except OSError as exc:
        raise CsvSyncError(f"Search CSV creation failed: {exc}") from exc

    return {"csv_path": str(csv_path), "filename": csv_path.name, "lead_count": len(leads)}


def delete_csv_file(csv_file_path: str) -> Dict[str, Any]:
    csv_path = safe_export_file_path(csv_file_path)
    if not csv_path.exists():
        return {"deleted": False, "missing": True, "csv_path": str(csv_path)}

    try:
        for attempt in range(5):
            try:
                csv_path.unlink()
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2)
    except OSError as exc:
        raise CsvSyncError(f"CSV delete failed: {exc}") from exc

    return {"deleted": True, "missing": False, "csv_path": str(csv_path)}


def delete_csv_files(csv_file_paths: List[str]) -> Dict[str, Any]:
    deleted_count = 0
    missing_count = 0
    errors = []

    for csv_file_path in csv_file_paths:
        try:
            result = delete_csv_file(csv_file_path)
        except (CsvSyncError, ValueError) as exc:
            errors.append(str(exc))
            continue
        if result["deleted"]:
            deleted_count += 1
        if result["missing"]:
            missing_count += 1

    return {"deleted_count": deleted_count, "missing_count": missing_count, "errors": errors}


def search_csv_download_path(csv_file_path: str) -> Path:
    csv_path = safe_export_file_path(csv_file_path)
    if not csv_path.exists():
        raise FileNotFoundError("CSV file not found.")
    return csv_path


def prepare_csv_export_path(csv_path: Path) -> Path:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        ensure_csv_schema(csv_path)
        return csv_path
    except PermissionError:
        fallback_path = csv_path.with_name(f"{csv_path.stem}_updated{csv_path.suffix}")
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_csv_schema(fallback_path)
        return fallback_path


def ensure_csv_schema(csv_path: Path) -> None:
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return

    with csv_path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames == LEAD_COLUMNS:
            return
        existing_rows = list(reader)

    with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=LEAD_COLUMNS)
        writer.writeheader()
        for row in existing_rows:
            writer.writerow({column: row.get(column, "") for column in LEAD_COLUMNS})


def read_existing_csv_profile_urls(csv_path: Path) -> set[str]:
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return set()

    with csv_path.open("r", newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        return {
            str(row.get("LinkedIn Profile URL") or "").strip()
            for row in reader
            if str(row.get("LinkedIn Profile URL") or "").strip()
        }


def lead_to_csv_row(lead: Dict[str, Any]) -> Dict[str, Any]:
    latest_customer_reply = lead.get("latest_customer_reply") or lead.get("customer_reply") or ""
    latest_generated_response = lead.get("latest_generated_response") or lead.get("generated_response") or ""
    last_conversation_at = lead.get("last_conversation_at") or lead.get("last_reply_at") or ""
    return {
        "Name": lead.get("name") or "",
        "Job Title": lead.get("job_title") or "",
        "Company": lead.get("company") or "",
        "Location": lead.get("location") or "",
        "LinkedIn Profile URL": lead.get("linkedin_profile_url") or "",
        "Company LinkedIn URL": lead.get("company_linkedin_url") or "",
        "Website": lead.get("website") or "",
        "Email": lead.get("email") or "",
        "Lead Score": "" if lead.get("ai_score") is None else lead.get("ai_score"),
        "Generated Message": lead.get("generated_message") or "",
        "Message Created At": lead.get("message_created_at") or "",
        "Outbound Message": outbound_message(lead),
        "Latest Customer Reply": latest_customer_reply,
        "Latest Generated Response": latest_generated_response,
        "Last Conversation At": last_conversation_at,
        "Conversation Count": lead.get("conversation_count") or "",
        "Customer Reply": latest_customer_reply,
        "Generated Response": latest_generated_response,
        "Reply Intent": lead.get("reply_intent") or "",
        "Next Action": lead.get("next_action") or "",
        "Last Reply At": last_conversation_at,
        "Created At": lead.get("created_at") or datetime.utcnow().isoformat(),
    }


def lead_to_search_csv_row(lead: Dict[str, Any]) -> Dict[str, Any]:
    score = lead.get("ai_score")
    latest_customer_reply = lead.get("latest_customer_reply") or lead.get("customer_reply") or ""
    latest_generated_response = lead.get("latest_generated_response") or lead.get("generated_response") or ""
    last_conversation_at = lead.get("last_conversation_at") or lead.get("last_reply_at") or ""
    return {
        "Name": lead.get("name") or "",
        "Job Title": lead.get("job_title") or "",
        "Company": lead.get("company") or "",
        "Location": lead.get("location") or "",
        "LinkedIn URL": lead.get("linkedin_profile_url") or "",
        "Email": lead.get("email") or "",
        "Website": lead.get("website") or "",
        "Score": "" if score is None else score,
        "Priority": lead_priority(score),
        "Reason": lead_reason(score),
        "Generated Message": lead.get("generated_message") or "",
        "Message Created At": lead.get("message_created_at") or "",
        "Outbound Message": outbound_message(lead),
        "Latest Customer Reply": latest_customer_reply,
        "Latest Generated Response": latest_generated_response,
        "Last Conversation At": last_conversation_at,
        "Conversation Count": lead.get("conversation_count") or "",
        "Customer Reply": latest_customer_reply,
        "Generated Response": latest_generated_response,
        "Reply Intent": lead.get("reply_intent") or "",
        "Next Action": lead.get("next_action") or "",
        "Last Reply At": last_conversation_at,
    }


def outbound_message(lead: Dict[str, Any]) -> str:
    return lead.get("outbound_message") or lead.get("generated_message") or ""


def lead_priority(score: Any) -> str:
    try:
        numeric_score = int(score)
    except (TypeError, ValueError):
        return ""
    if numeric_score >= 75:
        return "Hot"
    if numeric_score >= 50:
        return "Warm"
    return "Cold"


def lead_reason(score: Any) -> str:
    priority = lead_priority(score)
    if priority == "Hot":
        return "Strong match based on title, keywords, location, company evidence, and profile quality."
    if priority == "Warm":
        return "Moderate match based on available title, keyword, company, and profile signals."
    if priority == "Cold":
        return "Lower match based on currently available public profile signals."
    return ""


def unique_search_csv_path(timestamp: Optional[str]) -> Path:
    filename_base = f"search_{safe_timestamp_for_filename(timestamp)}"
    csv_path = search_csv_dir() / f"{filename_base}.csv"
    if not csv_path.exists():
        return csv_path

    counter = 2
    while True:
        next_path = search_csv_dir() / f"{filename_base}_{counter}.csv"
        if not next_path.exists():
            return next_path
        counter += 1


def safe_timestamp_for_filename(timestamp: Optional[str]) -> str:
    raw_value = timestamp or datetime.utcnow().isoformat()
    cleaned = re.sub(r"[^0-9]+", "_", raw_value).strip("_")
    return cleaned or datetime.utcnow().strftime("%Y_%m_%d_%H_%M_%S")


def search_csv_dir() -> Path:
    return BACKEND_DIR / "exports" / "searches"


def safe_export_file_path(csv_file_path: str) -> Path:
    if not csv_file_path:
        raise ValueError("CSV file path is required.")

    candidate = Path(csv_file_path)
    if not candidate.is_absolute():
        candidate = BACKEND_DIR / candidate

    exports_root = (BACKEND_DIR / "exports").resolve()
    resolved = candidate.resolve()
    try:
        resolved.relative_to(exports_root)
    except ValueError as exc:
        raise ValueError("CSV path must stay inside backend exports.") from exc

    if resolved.suffix.lower() != ".csv":
        raise ValueError("CSV path must point to a .csv file.")

    return resolved


def csv_export_path() -> Path:
    path = Path(settings.CSV_EXPORT_FILE)
    if path.is_absolute():
        return path
    return BACKEND_DIR / path


def is_linkedin_profile_url(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    return (host == "linkedin.com" or host.endswith(".linkedin.com")) and parsed.path.startswith("/in/")


def is_linkedin_company_url(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    return (host == "linkedin.com" or host.endswith(".linkedin.com")) and parsed.path.startswith("/company/")


def normalize_url(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    url = str(value).strip()
    if not url or url.startswith(("mailto:", "tel:", "javascript:")):
        return None
    if url.startswith("//"):
        url = f"https:{url}"
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return urlunparse(parsed._replace(fragment=""))


def clean_text(value: Optional[str]) -> str:
    text = unescape(TAG_RE.sub("", str(value or "")))
    return re.sub(r"\s+", " ", text).strip(" -|:")


def first_email(text: str) -> Optional[str]:
    match = EMAIL_RE.search(text or "")
    return match.group(0).lower() if match else None


def normalize_company_key(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def looks_like_company_name(value: Optional[str]) -> bool:
    normalized = normalize_company_key(value)
    if not normalized:
        return False

    strong_company_terms = {
        "analytics",
        "agency",
        "capital",
        "cloud",
        "co",
        "consulting",
        "digital",
        "group",
        "inc",
        "labs",
        "llc",
        "llp",
        "ltd",
        "media",
        "ops",
        "pvt",
        "services",
        "software",
        "solutions",
        "studio",
        "systems",
        "tech",
        "technologies",
        "ventures",
        "works",
    }
    company_terms = {
        "ai",
        "automation",
        "saas",
        *strong_company_terms,
    }
    non_company_terms = {
        "aws",
        "ceo",
        "consultant",
        "cto",
        "developer",
        "development",
        "engineering",
        "engineer",
        "enthusiast",
        "entrepreneur",
        "founder",
        "growth",
        "langchain",
        "marketing",
        "mentor",
        "node",
        "product",
        "sales",
        "speaker",
        "student",
    }
    tokens = set(normalized.split())
    if (tokens & non_company_terms) and not (tokens & strong_company_terms):
        return False
    if tokens & company_terms:
        return True
    if tokens & non_company_terms:
        return False
    if "," in str(value) and not (tokens & company_terms):
        return False
    return len(normalized) >= 3


def is_valid_required_value(value: Optional[str]) -> bool:
    normalized = clean_text(value).lower()
    if not normalized or normalized in PLACEHOLDER_TERMS:
        return False
    return True


def reject_candidate(url: Optional[str], reason: str, result: Dict[str, Any]) -> None:
    logger.info(
        "[PROFILE_DISCOVERY] candidates_rejected profile=%s reason=%s title=%s",
        url or "-",
        reason,
        clean_text(result.get("title") or "")[:160],
    )
    return None


def unique_clean(values: Iterable[str]) -> List[str]:
    seen = set()
    output = []
    for value in values:
        cleaned = re.sub(r"\s+", " ", value or "").strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        output.append(cleaned)
    return output
