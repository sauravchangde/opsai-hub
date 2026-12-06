"""App configuration, read from environment variables."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    # PostgreSQL in Docker/production; a local SQLite file when DATABASE_URL is unset.
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{BASE_DIR / 'opsai.db'}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Check connections before use and replace them every 5 minutes: managed PostgreSQL
    # (e.g. Azure) closes idle connections, and a closed one would otherwise fail a request.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 300}

    WEIGHTS_FILE = os.environ.get("WEIGHTS_FILE", str(BASE_DIR / "config" / "weights.json"))

    # "azure" calls Azure OpenAI; "offline" uses the rule-based stand-in (no credentials needed).
    LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "offline")
    AZURE_OPENAI_ENDPOINT = os.environ.get("AZURE_OPENAI_ENDPOINT")
    AZURE_OPENAI_API_KEY = os.environ.get("AZURE_OPENAI_API_KEY")
    AZURE_OPENAI_DEPLOYMENT = os.environ.get("AZURE_OPENAI_DEPLOYMENT")

    # Public deployment safety. With DEMO_PASSWORD set, every page needs the password.
    DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD") or None
    # Most model calls allowed per UTC day (0 = no limit). Not applied to the offline stand-in.
    LLM_DAILY_CALL_LIMIT = int(os.environ.get("LLM_DAILY_CALL_LIMIT", "100"))
    # Load the sample data on start-up when the database is empty (for a fresh cloud deploy).
    SEED_DEMO_DATA = os.environ.get("SEED_DEMO_DATA") == "1"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE") == "1"
    SESSION_COOKIE_SAMESITE = "Lax"


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    LLM_PROVIDER = "offline"
    DEMO_PASSWORD = None
    LLM_DAILY_CALL_LIMIT = 100
    SEED_DEMO_DATA = False
