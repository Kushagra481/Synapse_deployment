"""
Synapse — Application Settings

Uses Pydantic BaseSettings for environment variable loading.
All configuration comes from the .env file or environment variables.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration object. All values are sourced from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ───────────────────────────────────────────────────────────
    APP_NAME: str = "Synapse"
    APP_VERSION: str = "0.1.0"
    APP_ENV: str = "development"
    APP_DEBUG: bool = False
    SECRET_KEY: str = Field(default="")
    AUTH_ENABLED: bool = True
    AUTH_USERNAME: str = ""
    AUTH_PASSWORD_HASH: str = ""
    AUTH_USERS_JSON: str = ""
    AUTH_TOKEN_TTL_SECONDS: int = 28800
    # Self-service signup stays off unless explicitly enabled AND an invite code
    # of at least 12 characters is configured. Accounts are stored in the database.
    AUTH_SIGNUP_ENABLED: bool = False
    AUTH_SIGNUP_CODE: str = ""
    AUTH_SIGNUP_MAX_ACCOUNTS: int = 100
    # Workspace admins (manage accounts, resets, invitations). Comma-separated;
    # empty means every environment-configured account is an admin.
    AUTH_ADMIN_USERNAMES: str = ""
    AUTH_RESET_CODE_TTL_HOURS: int = 24
    # Retention windows in days; 0 keeps data forever. Applied every
    # RETENTION_INTERVAL_HOURS while any window is set, or on demand by an admin.
    RETENTION_AUDIT_DAYS: int = 0
    RETENTION_DELETED_FACTS_DAYS: int = 0
    RETENTION_SESSION_ARTIFACT_DAYS: int = 0
    RETENTION_INDEX_JOB_DAYS: int = 0
    RETENTION_AUTH_CODE_DAYS: int = 30
    RETENTION_INTERVAL_HOURS: int = 24
    # Experimental: add symbols one call/inheritance edge from the top lexical
    # hits as a ranking signal. Off by default; see scripts/run_ablation.py.
    SEARCH_CALL_GRAPH_SIGNAL: bool = False

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    # Keep credentials out of source defaults; deployments provide this through
    # DATABASE_URL (Docker Compose also injects it from the environment).
    DATABASE_URL: str = Field(default="postgresql+asyncpg://localhost:5432/contextos")
    # Sync URL for Alembic migrations (asyncpg → psycopg2)
    @property
    def DATABASE_URL_SYNC(self) -> str:
        return self.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql+psycopg2://")

    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30

    # ── Neo4j ─────────────────────────────────────────────────────────────────
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = ""
    NEO4J_DATABASE: str = "neo4j"

    # ── Embeddings ────────────────────────────────────────────────────────────
    EMBEDDING_PROVIDER: str = "openai"   # openai | ollama | none
    OPENAI_API_KEY: str = ""
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIMENSION: int = 1536
    EMBEDDINGS_ALLOW_SOURCE_UPLOAD: bool = False
    EMBEDDING_BATCH_SIZE: int = 64
    MAX_EMBEDDINGS_PER_INDEX: int = 1000

    OLLAMA_BASE_URL: str = "http://localhost:11434"
    GRAPH_SYNC_ENABLED: bool = True

    # ── LLM ──────────────────────────────────────────────────────────────────
    LLM_PROVIDER: str = "openai"          # openai | anthropic | gemini | ollama
    LLM_MODEL: str = "gpt-4o-mini"
    ANTHROPIC_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    TYPESAFE_API_KEY: str = ""
    JEV_ALLOW_SOURCE_UPLOAD: bool = False

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://localhost:3000"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: str | List[str]) -> List[str]:
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",")]
        return v

    # ── Repository Storage ────────────────────────────────────────────────────
    REPO_CACHE_DIR: str = ".repo_cache"
    MAX_FILE_SIZE_BYTES: int = 524288  # 512 KB
    MAX_INDEXED_FILES: int = 10000
    MAX_INDEXED_TOTAL_BYTES: int = 104857600  # 100 MB per indexing run
    # Comma-separated absolute/relative roots that local indexing is allowed to read.
    REPO_ALLOWED_ROOTS: str = ".repo_cache"
    # Opt-in cloning of public HTTPS repositories (off by default).
    REMOTE_CLONE_ENABLED: bool = False
    REMOTE_CLONE_ALLOWED_HOSTS: str = "github.com,gitlab.com,bitbucket.org"
    REMOTE_CLONE_DIR: str = ".repo_cache/remote"
    REMOTE_CLONE_MAX_MB: int = 500
    REMOTE_CLONE_TIMEOUT_SECONDS: int = 300
    # Background indexing jobs that may run at once in one API process.
    INDEX_MAX_CONCURRENT_JOBS: int = 1
    MAX_RELATIONS_PER_INDEX: int = 100000
    # Session evidence: diff stats are captured when a session completes; the
    # unified patch (secret-filtered, size-capped) can be turned off.
    SESSION_CAPTURE_DIFFS: bool = True
    SESSION_CAPTURE_PATCHES: bool = True
    SESSION_DIFF_MAX_BYTES: int = 200000

    # ── Logging ───────────────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"  # json | text

    # ── Security ─────────────────────────────────────────────────────────────
    # Files/patterns to never index (security-sensitive)
    EXCLUDED_PATTERNS: List[str] = [
        ".env", ".env.*", "*.pem", "*.key", "*.cert",
        "credentials", "*secret*", "*password*", "*token*",
        ".git", "node_modules", "__pycache__", "venv", ".venv",
        "dist", "build", "target",
    ]


@lru_cache
def get_settings() -> Settings:
    """Return a cached singleton Settings instance."""
    return Settings()


settings = get_settings()


def is_test_runtime() -> bool:
    """Only enable test-only behavior while a pytest test is actively running."""
    return settings.APP_ENV == "test" and bool(os.getenv("PYTEST_CURRENT_TEST"))
