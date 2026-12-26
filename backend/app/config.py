"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

_NON_LIBPQ_QUERY_PARAMS = frozenset({"supa", "pgbouncer", "connection_limit", "pool_timeout"})


def normalize_postgres_url(raw_url: str) -> str:
    """Normalize Postgres scheme to psycopg3 and strip non-libpq pooler params like 'supa'."""
    url = raw_url.strip()
    if not url or url.startswith("sqlite"):
        return url
    parsed = urlsplit(url)
    scheme = "postgresql+psycopg" if parsed.scheme in ("postgres", "postgresql") else parsed.scheme
    filtered_qs = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k not in _NON_LIBPQ_QUERY_PARAMS
    ]
    return urlunsplit((scheme, parsed.netloc, parsed.path, urlencode(filtered_qs), parsed.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "InvoiceAI"
    app_secret_key: str = "dev-only-insecure-secret-change-in-production-32bytes"
    app_base_url: str = "http://localhost:5173"
    default_timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"

    # Database (supports explicit DATABASE_URL or Vercel Marketplace POSTGRES_URL)
    database_url: str = "sqlite:///./invoiceai_dev.db"
    direct_database_url: str | None = None
    postgres_url: str = ""
    postgres_url_non_pooling: str = ""

    # Supabase optional cloud auth + private storage
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_audience: str = "authenticated"
    supabase_storage_bucket: str = "invoiceai-private"

    # Storage: local (dev/test only) | supabase | vercel_blob
    storage_backend: str = "local"
    local_storage_dir: str = ".local_storage"
    blob_read_write_token: str = ""

    # Upload & processing guardrails
    max_direct_upload_bytes: int = 4_194_304  # 4 MB (< Vercel 4.5 MB limit)
    max_signed_upload_bytes: int = 15_728_640  # 15 MB via signed direct upload
    max_batch_files: int = 20
    max_pdf_pages: int = 25
    max_spreadsheet_rows: int = 5000
    max_zip_uncompressed_bytes: int = 31_457_280  # 30 MB decompression bomb cap

    # Auth lifetimes
    access_token_ttl_minutes: int = 480
    sample_session_ttl_hours: int = 24

    # Optional opt-in LLM helper (never required)
    enable_optional_llm_explanations: bool = False
    openai_api_key: str = ""

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def effective_database_url(self) -> str:
        url = self.database_url.strip()
        if url == "sqlite:///./invoiceai_dev.db" and self.postgres_url.strip():
            url = self.postgres_url.strip()
        return normalize_postgres_url(url)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
