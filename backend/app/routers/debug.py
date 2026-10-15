from typing import Dict, List

import requests
from fastapi import APIRouter

from app.config import settings
from app.services import linkedin_lead_service
from app.services.linkedin_lead_service import REQUEST_TIMEOUT, SERPER_URL

router = APIRouter(
    prefix="/api",
    tags=["Diagnostics"],
)


@router.get("/health")
def health() -> Dict[str, object]:
    return {
        "backend": True,
        "serperConfigured": bool(settings.SERPER_API_KEY),
        "scoringMode": "rules",
        "csvConfigured": True,
        "csvPath": str(linkedin_lead_service.csv_export_path()),
        "configurationErrors": configuration_errors(),
        "status": "online",
    }


@router.get("/debug/status")
def debug_status() -> Dict[str, bool]:
    return {
        "backend": True,
        "serper": bool(settings.SERPER_API_KEY),
        "scoring": True,
        "csv": True,
    }


@router.get("/debug/test-serper")
def test_serper() -> Dict[str, object]:
    if not settings.SERPER_API_KEY:
        return {"success": False, "error": "SERPER_API_KEY missing"}

    session = requests.Session()
    session.trust_env = False
    try:
        response = session.post(
            SERPER_URL,
            headers={"X-API-KEY": settings.SERPER_API_KEY, "Content-Type": "application/json"},
            json={"q": "site:linkedin.com/in Founder SaaS", "num": 10},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code >= 400:
            error_body = response.text.strip()[:500]
            detail = f": {error_body}" if error_body else ""
            return {"success": False, "error": f"Serper request failed: HTTP {response.status_code}{detail}"}
        payload = response.json()
    except requests.RequestException as exc:
        return {"success": False, "error": f"Serper request failed: {exc}"}
    except ValueError as exc:
        return {"success": False, "error": f"Serper returned invalid JSON: {exc}"}

    return {"success": True, "results": len(payload.get("organic", []) or [])}


@router.get("/debug/test-gemini")
def test_gemini() -> Dict[str, object]:
    return {
        "success": True,
        "disabled": True,
        "message": "Gemini is disabled for this flow. LinkedIn leads are scored with local rule-based scoring.",
    }


@router.get("/debug/test-csv")
def test_csv() -> Dict[str, object]:
    csv_path = linkedin_lead_service.csv_export_path()
    try:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("a", newline="", encoding="utf-8"):
            pass
    except OSError as exc:
        return {"success": False, "error": f"CSV export path is not writeable: {exc}"}

    return {"success": True, "csvPath": str(csv_path)}


def configuration_errors() -> List[str]:
    errors = []
    if not settings.SERPER_API_KEY:
        errors.append("SERPER_API_KEY missing")
    return errors
