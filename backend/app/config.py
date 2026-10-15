import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent

load_dotenv(PROJECT_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env", override=True)

for proxy_key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(proxy_key, None)

def env_str(key: str, default: str = "") -> str:
    return (os.getenv(key, default) or "").strip().strip('"').strip("'")


def env_int(key: str, default: str) -> int:
    return int(env_str(key, default))


def env_list(key: str, default: str = "") -> list[str]:
    raw_value = env_str(key, default)
    return [item.strip() for item in raw_value.split(",") if item.strip()]


class Settings:
    DATABASE_URL: str = env_str("DATABASE_URL", "sqlite:///./leadsphere_nojournal.db")
    SECRET_KEY: str = env_str("SECRET_KEY", "supersecretjwtkeyforaicrmsystem1234567890!")
    ALGORITHM: str = env_str("ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = env_int("ACCESS_TOKEN_EXPIRE_MINUTES", "1440")
    GEMINI_API_KEY: str = env_str("GEMINI_API_KEY")
    GEMINI_MODEL: str = env_str("GEMINI_MODEL", "gemini-2.5-flash")
    SERPER_API_KEY: str = env_str("SERPER_API_KEY")
    TAVILY_API_KEY: str = env_str("TAVILY_API_KEY")
    HUNTER_API_KEY: str = env_str("HUNTER_API_KEY")
    APOLLO_API_KEY: str = env_str("APOLLO_API_KEY")
    CLEARBIT_API_KEY: str = env_str("CLEARBIT_API_KEY")
    LINKEDIN_SEARCH_API_URL: str = env_str("LINKEDIN_SEARCH_API_URL")
    LINKEDIN_SEARCH_API_KEY: str = env_str("LINKEDIN_SEARCH_API_KEY")
    BING_SEARCH_API_KEY: str = env_str("BING_SEARCH_API_KEY")
    GOOGLE_SEARCH_API_KEY: str = env_str("GOOGLE_SEARCH_API_KEY")
    GOOGLE_CSE_ID: str = env_str("GOOGLE_CSE_ID")
    CSV_EXPORT_FILE: str = env_str("CSV_EXPORT_FILE", "exports/linkedin_leads.csv")
    PORT: int = env_int("PORT", "8001")
    FRONTEND_ORIGINS: list[str] = env_list(
        "FRONTEND_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
    )

settings = Settings()
