import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import requests

from app import models
from app.config import settings
from app.database import SessionLocal
from app.services import ai_service

logger = logging.getLogger(__name__)

USER_AGENT = "LeadSphereAI-DiscoveryBot/1.0"
REQUEST_TIMEOUT = 12
MAX_SEARCH_RESULTS_PER_QUERY = 10
MAX_PROFILE_CANDIDATES = 80
MAX_COMPANY_PAGES = 6

PRIORITY_TITLES = (
    "founder",
    "co-founder",
    "ceo",
    "cto",
    "chief executive",
    "chief technology",
    "director",
    "vp",
    "vice president",
    "head of sales",
    "head of marketing",
)

COMPANY_PATHS = ("/", "/about", "/about-us", "/company", "/contact", "/contact-us", "/team", "/leadership")
BLOCKED_HOST_SUFFIXES = (
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "google.com",
    "bing.com",
    "duckduckgo.com",
)
AVOID_PATH_TERMS = ("privacy", "terms", "legal", "support", "help", "login", "signup", "jobs", "careers", "docs")

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
HREF_RE = re.compile(r"href=[\"']([^\"']+)[\"']", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
META_DESCRIPTION_RE = re.compile(
    r"<meta[^>]+(?:name|property)=[\"'](?:description|og:description)[\"'][^>]+content=[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)


@dataclass
class LinkedInProfileCandidate:
    name: str
    title: Optional[str]
    company: Optional[str]
    industry: Optional[str]
    location: Optional[str]
    linkedin_url: str
    source_url: str
    source: str
    snippet: Optional[str]
    recent_activity: Optional[str] = None
    mutual_interests: Optional[str] = None


@dataclass
class CompanyEnrichment:
    website: Optional[str]
    description: Optional[str]
    email: Optional[str]
    phone: Optional[str]


@dataclass
class Page:
    url: str
    html: str
    text: str


class LinkedInAccessError(RuntimeError):
    pass


def log_event(tag: str, message: str, *args) -> None:
    logger.info("[%s] " + message, tag, *args)


def log_error(message: str, *args) -> None:
    logger.error("[ERROR] " + message, *args)


def run_discovery_job(job_id: int) -> None:
    db = SessionLocal()
    try:
        job = db.query(models.DiscoveryJob).filter(models.DiscoveryJob.id == job_id).first()
        if not job:
            return

        ai_service.ensure_gemini_configured()
        clear_previous_results(job, db)
        job.status = "searching"
        job.error = None
        db.commit()

        staged = discover_linkedin_leads(job, db)
        job.status = "completed"
        job.completed_at = datetime.utcnow()
        log_event("LINKEDIN_SEARCH", "final staged lead count job_id=%s count=%s", job.id, len(staged))
        if not staged:
            job.error = "LinkedIn search returned candidates, but none passed Gemini scoring. Try broader job titles, location, or keywords."
        db.commit()
    except ai_service.GeminiMissingKeyError as exc:
        fail_job(db, job_id, str(exc))
    except ai_service.GeminiQualificationError as exc:
        fail_job(db, job_id, str(exc))
    except LinkedInAccessError as exc:
        fail_job(db, job_id, str(exc))
    except Exception as exc:
        logger.exception("[ERROR] LinkedIn discovery failed job_id=%s", job_id)
        fail_job(db, job_id, str(exc))
    finally:
        db.close()


def clear_previous_results(job: models.DiscoveryJob, db) -> None:
    for result in list(job.results):
        db.delete(result)
    db.commit()


def fail_job(db, job_id: int, error: str) -> None:
    db.rollback()
    job = db.query(models.DiscoveryJob).filter(models.DiscoveryJob.id == job_id).first()
    if job:
        job.status = "failed"
        job.error = error
        job.completed_at = datetime.utcnow()
        db.commit()
    log_error("job_id=%s error=%s", job_id, error)


def discover_linkedin_leads(job: models.DiscoveryJob, db) -> List[models.DiscoveredLead]:
    search_queries = build_linkedin_queries(job)
    log_event("LINKEDIN_SEARCH", "queries=%s", search_queries)

    candidates = search_linkedin_profiles(search_queries, job.max_results)
    if not candidates:
        raise LinkedInAccessError(
            "LinkedIn data could not be accessed. Configure LINKEDIN_SEARCH_API_URL/LINKEDIN_SEARCH_API_KEY, SERPER_API_KEY, or TAVILY_API_KEY, or check search access."
        )

    candidates = prioritize_and_dedupe_profiles(candidates)
    log_event("PROFILE_DISCOVERY", "profile candidates=%s", [candidate.linkedin_url for candidate in candidates])

    staged: List[models.DiscoveredLead] = []
    seen_profile_urls: Set[str] = set()
    seen_companies: Set[str] = set()

    for candidate in candidates:
        if len(staged) >= job.max_results:
            break
        if candidate.linkedin_url in seen_profile_urls:
            continue
        seen_profile_urls.add(candidate.linkedin_url)

        job.status = "scraping"
        db.commit()
        enrichment = enrich_company(candidate, job)
        company_key = (candidate.company or enrichment.website or candidate.linkedin_url).lower()
        if company_key in seen_companies and not is_priority_title(candidate.title):
            log_event("PROFILE_DISCOVERY", "skipped duplicate lower-priority company=%s profile=%s", candidate.company, candidate.linkedin_url)
            continue
        seen_companies.add(company_key)

        lead_payload = linkedin_lead_payload(candidate, enrichment, job)

        job.status = "qualifying"
        db.commit()
        log_event("SCORING", "started profile=%s company=%s", candidate.linkedin_url, candidate.company)
        try:
            score = ai_service.score_linkedin_lead(
                industry=job.industry,
                location=job.location,
                job_title=job.job_title,
                company_size=job.company_size,
                keywords=job.keywords,
                lead_data=lead_payload,
            )
        except ai_service.GeminiQualificationError as exc:
            log_error("Gemini scoring skipped profile=%s error=%s", candidate.linkedin_url, exc)
            continue
        log_event("SCORING", "result profile=%s valid=%s score=%s priority=%s", candidate.linkedin_url, score["is_valid_lead"], score["score"], score["priority"])
        if not score["is_valid_lead"]:
            continue

        log_event("MESSAGE_GENERATION", "started profile=%s", candidate.linkedin_url)
        try:
            messages = ai_service.generate_linkedin_messages(lead_data=lead_payload, score_reason=score["reason"])
        except ai_service.GeminiQualificationError as exc:
            log_error("Gemini message generation fallback profile=%s error=%s", candidate.linkedin_url, exc)
            messages = fallback_linkedin_messages(lead_payload)
        log_event("MESSAGE_GENERATION", "completed profile=%s", candidate.linkedin_url)

        staged_lead = build_staged_lead(job.id, candidate, enrichment, score, messages)
        db.add(staged_lead)
        db.commit()
        db.refresh(staged_lead)
        staged.append(staged_lead)

    return sorted(staged, key=lambda lead: lead.ai_score or 0, reverse=True)


def build_linkedin_queries(job: models.DiscoveryJob) -> List[str]:
    industry = (job.industry or "").strip()
    location = (job.location or "").strip()
    keywords = (job.keywords or "").strip()
    keyword_terms = " ".join(term.strip() for term in re.split(r"[,|]", keywords) if term.strip())
    requested_title = (job.job_title or "").strip()
    titles = [requested_title] if requested_title else [
        "Founder",
        "CEO",
        "CTO",
        "Director",
        "VP",
        "Head of Sales",
        "Head of Marketing",
    ]

    queries = []
    for title in titles:
        queries.append(f'site:linkedin.com/in "{title}" "{industry}" "{location}" {keywords}'.strip())
        queries.append(f'site:linkedin.com/in "{title}" "{keywords}" "{location}"'.strip())
        queries.append(f'site:linkedin.com/in {title} {industry} {location} {keyword_terms}'.strip())
        queries.append(f'site:linkedin.com/in {title} {industry} {keyword_terms}'.strip())
        if location:
            city = location.split(",")[0].strip()
            queries.append(f'site:linkedin.com/in {title} {industry} {city} founder CEO CTO'.strip())
    queries.append(f'site:linkedin.com/in "{industry}" "{location}" "{keywords}" founder CEO CTO director')
    queries.append(f'site:linkedin.com/in {industry} {location} {keyword_terms} founder CEO CTO director'.strip())
    return _unique([query for query in queries if query.strip()])


def search_linkedin_profiles(queries: List[str], max_results: int) -> List[LinkedInProfileCandidate]:
    candidates: List[LinkedInProfileCandidate] = []
    limit = max(max_results * 8, 25)

    for query in queries:
        if len(candidates) >= limit:
            break
        results = []
        if settings.LINKEDIN_SEARCH_API_URL and settings.LINKEDIN_SEARCH_API_KEY:
            results.extend(search_linkedin_provider(query))
        if settings.SERPER_API_KEY:
            results.extend(search_serper(query))
        if settings.TAVILY_API_KEY:
            results.extend(search_tavily(query))
        if not results:
            results.extend(search_duckduckgo_html(query))

        for result in results:
            candidate = parse_linkedin_search_result(result, query)
            if candidate:
                candidates.append(candidate)

    return candidates


def search_linkedin_provider(query: str) -> List[Dict]:
    log_event("LINKEDIN_SEARCH", "provider search query=%s", query)
    try:
        response = requests.get(
            settings.LINKEDIN_SEARCH_API_URL,
            headers={"Authorization": f"Bearer {settings.LINKEDIN_SEARCH_API_KEY}", "User-Agent": USER_AGENT},
            params={"q": query},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            log_error("LinkedIn provider failed status=%s", response.status_code)
            return []
        payload = response.json()
        return payload.get("results") or payload.get("profiles") or []
    except requests.RequestException as exc:
        log_error("LinkedIn provider request failed error=%s", exc)
        return []


def search_serper(query: str) -> List[Dict]:
    log_event("LINKEDIN_SEARCH", "Serper query=%s", query)
    try:
        response = requests.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": settings.SERPER_API_KEY, "Content-Type": "application/json", "User-Agent": USER_AGENT},
            json={"q": query, "num": MAX_SEARCH_RESULTS_PER_QUERY},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            log_error("Serper failed status=%s", response.status_code)
            return []
        return response.json().get("organic", [])
    except requests.RequestException as exc:
        log_error("Serper request failed error=%s", exc)
        return []


def search_tavily(query: str) -> List[Dict]:
    log_event("LINKEDIN_SEARCH", "Tavily query=%s", query)
    try:
        response = requests.post(
            "https://api.tavily.com/search",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            json={"api_key": settings.TAVILY_API_KEY, "query": query, "max_results": MAX_SEARCH_RESULTS_PER_QUERY, "search_depth": "basic"},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            log_error("Tavily failed status=%s", response.status_code)
            return []
        return response.json().get("results", [])
    except requests.RequestException as exc:
        log_error("Tavily request failed error=%s", exc)
        return []


def search_duckduckgo_html(query: str) -> List[Dict]:
    log_event("LINKEDIN_SEARCH", "DuckDuckGo HTML query=%s", query)
    try:
        response = requests.get(
            "https://duckduckgo.com/html/",
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            params={"q": query},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            log_error("DuckDuckGo failed status=%s", response.status_code)
            return []
        results = []
        for href in HREF_RE.findall(response.text):
            url = unwrap_duckduckgo_url(href)
            if url and is_linkedin_profile_url(url):
                results.append({"link": url, "title": "", "snippet": ""})
        return results[:MAX_SEARCH_RESULTS_PER_QUERY]
    except requests.RequestException as exc:
        log_error("DuckDuckGo request failed error=%s", exc)
        return []


def parse_linkedin_search_result(result: Dict, query: str) -> Optional[LinkedInProfileCandidate]:
    url = normalize_url(result.get("link") or result.get("url") or result.get("linkedin_url") or result.get("profile_url") or "")
    if not url or not is_linkedin_profile_url(url):
        return None

    title = clean_text(result.get("title") or result.get("name") or "")
    snippet = clean_text(result.get("snippet") or result.get("content") or result.get("description") or "")

    name = clean_text(result.get("full_name") or result.get("name") or "")
    job_title = result.get("job_title") or result.get("title")
    company = result.get("company") or result.get("organization")
    location = result.get("location")

    if not name:
        parsed = parse_title_for_profile(title)
        name = parsed.get("name") or ""
        job_title = job_title or parsed.get("title")
        company = company or parsed.get("company")

    if not company or not job_title or not location:
        inferred = infer_from_snippet(snippet)
        company = company or inferred.get("company")
        job_title = job_title or inferred.get("title")
        location = location or inferred.get("location")

    if not name:
        log_event("PROFILE_DISCOVERY", "skipped profile=%s reason=no_name_from_search_result", url)
        return None

    return LinkedInProfileCandidate(
        name=name[:100],
        title=clean_text(job_title or "") or None,
        company=clean_text(company or "") or None,
        industry=None,
        location=clean_text(location or "") or None,
        linkedin_url=url,
        source_url=url,
        source=result.get("source") or "linkedin_search",
        snippet=snippet,
        recent_activity=clean_text(result.get("recent_activity") or "") or None,
        mutual_interests=extract_mutual_interests(snippet, query),
    )


def enrich_company(candidate: LinkedInProfileCandidate, job: models.DiscoveryJob) -> CompanyEnrichment:
    company = candidate.company
    website = None
    description = None
    email = None
    phone = None

    if company:
        website = find_company_website(company, job)
    if website:
        description, email, phone = scrape_company_public_pages(website)

    log_event("ENRICHMENT", "candidate=%s company=%s website=%s", candidate.name, company, website)
    return CompanyEnrichment(website=website, description=description, email=email, phone=phone)


def find_company_website(company: str, job: models.DiscoveryJob) -> Optional[str]:
    query = f'"{company}" official website {job.industry or ""} {job.location or ""}'.strip()
    results = []
    if settings.SERPER_API_KEY:
        results.extend(search_serper(query))
    if settings.TAVILY_API_KEY:
        results.extend(search_tavily(query))
    if not results:
        results.extend(search_duckduckgo_general(query))

    for result in results:
        url = normalize_url(result.get("link") or result.get("url") or "")
        if not url or is_blocked_host(url) or should_avoid_url(url):
            continue
        return site_root(url)
    return None


def search_duckduckgo_general(query: str) -> List[Dict]:
    try:
        response = requests.get(
            "https://duckduckgo.com/html/",
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            params={"q": query},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            return []
        results = []
        for href in HREF_RE.findall(response.text):
            url = unwrap_duckduckgo_url(href)
            if url:
                results.append({"link": url, "title": "", "snippet": ""})
        return results[:MAX_SEARCH_RESULTS_PER_QUERY]
    except requests.RequestException:
        return []


def scrape_company_public_pages(website: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    pages: List[Page] = []
    robots_cache: Dict[str, Optional[RobotFileParser]] = {}
    for path in COMPANY_PATHS:
        if len(pages) >= MAX_COMPANY_PAGES:
            break
        url = urljoin(website, path)
        if should_avoid_url(url) or not can_fetch(url, robots_cache):
            continue
        page = fetch_page(url)
        if page:
            log_event("ENRICHMENT", "visited company page=%s", page.url)
            pages.append(page)

    if not pages:
        return None, None, None

    text = "\n".join(page.text for page in pages)
    html = "\n".join(page.html for page in pages)
    description = extract_meta_description(pages) or first_sentence(text)
    email = first_valid_email(text, website)
    phone = first_phone(text)
    return description, email, phone


def linkedin_lead_payload(candidate: LinkedInProfileCandidate, enrichment: CompanyEnrichment, job: models.DiscoveryJob) -> Dict:
    return {
        "name": candidate.name,
        "title": candidate.title,
        "company": candidate.company,
        "industry": job.industry,
        "location": candidate.location or job.location,
        "linkedinUrl": candidate.linkedin_url,
        "website": enrichment.website,
        "companyDescription": enrichment.description,
        "recentActivity": candidate.recent_activity,
        "mutualInterests": candidate.mutual_interests or job.keywords,
        "companySize": job.company_size,
        "keywords": job.keywords,
        "sourceUrl": candidate.source_url,
        "publicSearchSnippet": candidate.snippet,
    }


def build_staged_lead(
    job_id: int,
    candidate: LinkedInProfileCandidate,
    enrichment: CompanyEnrichment,
    score: Dict,
    messages: Dict[str, str],
) -> models.DiscoveredLead:
    return models.DiscoveredLead(
        job_id=job_id,
        name=candidate.name,
        email=enrichment.email,
        phone=enrichment.phone,
        company=candidate.company,
        job_title=candidate.title,
        industry=candidate.industry,
        company_location=candidate.location,
        description=enrichment.description,
        recent_activity=candidate.recent_activity,
        mutual_interests=candidate.mutual_interests,
        website=enrichment.website,
        linkedin_url=candidate.linkedin_url,
        source_url=candidate.source_url,
        source_type="linkedin",
        discovered_from=candidate.source,
        evidence=candidate.snippet,
        industry_match=candidate.mutual_interests,
        ai_score=score["score"],
        priority=score["priority"],
        ai_reason=score["reason"],
        ideal_customer_fit=score["reason"],
        contact_quality="High" if is_priority_title(candidate.title) else "Medium",
        recommended_action="Send LinkedIn connection request, then first outreach after acceptance.",
        connection_request_message=messages["connection_request"],
        first_outreach_message=messages["first_outreach"],
        follow_up_message=messages["follow_up"],
        confidence=score["score"],
    )


def fallback_linkedin_messages(lead_data: Dict[str, Any]) -> Dict[str, str]:
    name = lead_data.get("name") or "there"
    company = lead_data.get("company") or "your team"
    keywords = lead_data.get("keywords") or "AI automation"
    return {
        "connection_request": f"Hi {name}, I noticed your work around {keywords}. I would value connecting and learning more about what {company} is building.",
        "first_outreach": f"Hi {name}, thanks for connecting. I saw signals that {company} is active around {keywords}. I help teams identify and prioritize high-fit B2B opportunities and thought it may be relevant to compare notes.",
        "follow_up": f"Hi {name}, circling back in case improving lead discovery or qualification is currently relevant for {company}. Happy to share a concise idea based on the public signals I found.",
    }


def prioritize_and_dedupe_profiles(candidates: List[LinkedInProfileCandidate]) -> List[LinkedInProfileCandidate]:
    seen: Set[str] = set()
    deduped = []
    for candidate in candidates:
        key = normalize_url(candidate.linkedin_url) or candidate.linkedin_url
        if key in seen:
            continue
        seen.add(key)
        deduped.append(candidate)
    return sorted(deduped, key=lambda item: title_priority_rank(item.title))


def title_priority_rank(title: Optional[str]) -> int:
    if not title:
        return 50
    lower = title.lower()
    for index, priority_title in enumerate(PRIORITY_TITLES):
        if priority_title in lower:
            return index
    return 40


def is_priority_title(title: Optional[str]) -> bool:
    return title_priority_rank(title) < 40


def parse_title_for_profile(title: str) -> Dict[str, Optional[str]]:
    cleaned = title.replace("| LinkedIn", "").replace("LinkedIn", "").strip(" -|")
    cleaned = cleaned.replace("â", " - ").replace("â", " - ")
    parts = [part.strip() for part in re.split(r"\s(?:-|–|—|\||\?+)\s", cleaned) if part.strip()]
    if not parts:
        return {}
    name = parts[0]
    title_part = None
    company = None

    if len(parts) >= 2:
        first_role_part = parts[1]
        if " at " in first_role_part.lower():
            left, right = re.split(r"\s+at\s+", first_role_part, maxsplit=1, flags=re.IGNORECASE)
            title_part = left.strip()
            company = right.strip()
        elif len(parts) == 2:
            title_part = first_role_part
        else:
            title_part = " | ".join(parts[1:-1])
            company = parts[-1]

    return {"name": name, "title": title_part, "company": company}


def infer_from_snippet(snippet: str) -> Dict[str, Optional[str]]:
    inferred: Dict[str, Optional[str]] = {}
    at_match = re.search(
        r"(?P<title>(Founder|CEO|CTO|Director|VP|Vice President|Head of Sales|Head of Marketing)[^,.|@]*)\s+(?:at|@)\s+(?P<company>[A-Z][A-Za-z0-9& .-]{2,80})",
        snippet,
        re.IGNORECASE,
    )
    if at_match:
        inferred["title"] = clean_text(at_match.group("title"))
        inferred["company"] = clean_text(at_match.group("company"))
    return inferred


def extract_mutual_interests(snippet: str, query: str) -> Optional[str]:
    terms = []
    combined = f"{snippet or ''} {query or ''}".lower()
    for term in ("ai", "automation", "software", "saas", "marketing", "sales", "technology", "startup"):
        if term in combined:
            terms.append(term)
    return ", ".join(_unique(terms)) or None


def fetch_page(url: str) -> Optional[Page]:
    try:
        response = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
        )
        if response.status_code >= 400:
            return None
        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type.lower() and "<html" not in response.text[:500].lower():
            return None
        return Page(url=response.url, html=response.text, text=html_to_text(response.text))
    except requests.RequestException as exc:
        log_event("ENRICHMENT", "fetch failed url=%s error=%s", url, exc)
        return None


def can_fetch(url: str, robots_cache: Dict[str, Optional[RobotFileParser]]) -> bool:
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    if base not in robots_cache:
        robots_cache[base] = load_robots(base)
    parser = robots_cache[base]
    return True if parser is None else parser.can_fetch(USER_AGENT, url)


def load_robots(base_url: str) -> Optional[RobotFileParser]:
    try:
        robots_url = urljoin(base_url, "/robots.txt")
        response = requests.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
        if response.status_code >= 400:
            return None
        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(response.text.splitlines())
        return parser
    except requests.RequestException:
        return None


def extract_meta_description(pages: List[Page]) -> Optional[str]:
    for page in pages:
        match = META_DESCRIPTION_RE.search(page.html)
        if match:
            return clean_text(match.group(1))[:700]
    return None


def first_valid_email(text: str, website: str) -> Optional[str]:
    website_domain = normalized_domain(website)
    for raw_email in EMAIL_RE.findall(text):
        email = raw_email.strip(".,;:()[]{}<>").lower()
        domain = email.partition("@")[2]
        if website_domain and normalized_domain(f"https://{domain}") == website_domain:
            return email
    return None


def first_phone(text: str) -> Optional[str]:
    for match in PHONE_RE.findall(text):
        clean = re.sub(r"\s+", " ", match).strip(" .,-")
        digits = re.sub(r"\D", "", clean)
        if 10 <= len(digits) <= 16:
            return clean
    return None


def is_linkedin_profile_url(url: str) -> bool:
    normalized = normalize_url(url)
    if not normalized:
        return False
    parsed = urlparse(normalized)
    host = parsed.netloc.lower()
    return (host == "linkedin.com" or host.endswith(".linkedin.com")) and parsed.path.startswith("/in/")


def is_blocked_host(url: str) -> bool:
    host = normalized_domain(url) or ""
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in BLOCKED_HOST_SUFFIXES)


def should_avoid_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    return any(term in path for term in AVOID_PATH_TERMS)


def normalize_url(value: str) -> Optional[str]:
    if not value:
        return None
    url = str(value).strip()
    if not url or url.startswith(("mailto:", "tel:", "javascript:", "#")):
        return None
    if url.startswith("//"):
        url = f"https:{url}"
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return urlunparse(parsed._replace(fragment=""))


def site_root(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def normalized_domain(url: str) -> Optional[str]:
    normalized = normalize_url(url)
    if not normalized:
        return None
    host = urlparse(normalized).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def unwrap_duckduckgo_url(href: str) -> Optional[str]:
    if href.startswith("//"):
        href = f"https:{href}"
    if href.startswith("/"):
        href = urljoin("https://duckduckgo.com", href)
    parsed = urlparse(href)
    if parsed.netloc.endswith("duckduckgo.com"):
        uddg = parse_qs(parsed.query).get("uddg")
        if uddg:
            return normalize_url(unquote(uddg[0]))
        return None
    return normalize_url(href)


def html_to_text(html: str) -> str:
    cleaned = SCRIPT_STYLE_RE.sub(" ", html)
    cleaned = TAG_RE.sub("\n", cleaned)
    cleaned = unescape(cleaned)
    lines = [line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)


def clean_text(value: Optional[str]) -> str:
    return re.sub(r"\s+", " ", unescape(TAG_RE.sub("", str(value or "")))).strip(" -|:")


def first_sentence(text: str) -> Optional[str]:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if not cleaned:
        return None
    return re.split(r"(?<=[.!?])\s+", cleaned)[0][:700]


def sanitize_seed_urls(seed_urls: Iterable[str]) -> List[str]:
    clean = []
    for seed_url in seed_urls:
        normalized = normalize_url(seed_url)
        if normalized and not is_blocked_host(normalized):
            clean.append(site_root(normalized))
    return _unique(clean)


def _unique(values: List[str]) -> List[str]:
    seen: Set[str] = set()
    unique_values = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        unique_values.append(value)
    return unique_values
