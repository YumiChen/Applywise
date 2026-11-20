"""Application configuration.

All settings come from environment variables (Kubernetes ConfigMaps for non-sensitive values,
Kubernetes Secrets for credentials). Nothing sensitive has a usable default.
"""

import os
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # APP_ENV_FILE="" disables the file (the test suite does this).
        env_file=os.environ.get("APP_ENV_FILE", ".env") or None,
        env_file_encoding="utf-8",
        extra="ignore",
        # Empty values (e.g. `LLM_MODEL=` or compose `${LLM_MODEL:-}`) mean "unset".
        env_ignore_empty=True,
    )

    # --- General ---------------------------------------------------------------------------
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    # Public URL users reach the frontend at; used to build magic links.
    public_app_url: str = "http://localhost:3000"

    # --- Database --------------------------------------------------------------------------
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "applywise"
    postgres_user: str = "applywise"
    postgres_password: SecretStr = SecretStr("")
    # Optional full override (e.g. managed Postgres). Must use the asyncpg driver.
    database_url: SecretStr | None = None
    db_pool_size: int = 10
    db_max_overflow: int = 10

    # --- Redis / Celery --------------------------------------------------------------------
    redis_url: str = "redis://localhost:6379/0"

    # --- Security --------------------------------------------------------------------------
    # Used for HMAC-hashing tokens and emails. Must be long and random in production.
    app_secret: SecretStr = SecretStr("")
    magic_link_ttl_minutes: int = 15
    session_absolute_ttl_hours: int = 24 * 14
    session_idle_ttl_hours: int = 24 * 2
    cookie_secure: bool = True
    # Rate limits for magic-link requests (fixed windows).
    magic_link_limit_per_email: int = 5
    magic_link_limit_per_email_window_s: int = 3600
    magic_link_limit_per_ip: int = 20
    magic_link_limit_per_ip_window_s: int = 3600
    verify_limit_per_ip: int = 30
    verify_limit_per_ip_window_s: int = 900
    # Number of reverse proxies in front of the backend whose X-Forwarded-For we trust.
    trusted_proxy_hops: int = 1
    # Optional allowlist for private self-hosted instances. Empty = open self-registration.
    allowed_email_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    allowed_emails: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Email -----------------------------------------------------------------------------
    # "smtp" sends real mail; "console" logs the link (development only — refused in production).
    email_backend: Literal["smtp", "console"] = "smtp"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_use_tls: bool = False
    email_from: str = "ApplyWise <no-reply@localhost>"

    # --- LLM (any provider; see docs/llm-configuration.md) ----------------------------------
    # Default provider for model names without a "provider:" prefix.
    # Built in: openai, anthropic, google_genai. Any OpenAI-compatible API (Ollama, OpenRouter,
    # Groq, Together, vLLM, LiteLLM, ...) works via provider "openai" + LLM_BASE_URL.
    llm_provider: str = "openai"
    # Default chat model for every task. Unset = AI features disabled (manual entry still works).
    llm_model: str | None = None
    # Optional per-task overrides; each may be "model" or "provider:model".
    llm_model_resume_extraction: str | None = None
    # Decision model that scores job fit from the full job description (top matches per run).
    llm_model_match_scoring: str | None = None
    llm_model_resume_tailoring: str | None = None
    llm_model_question_answering: str | None = None
    llm_model_cover_letter: str | None = None
    # Reading a pasted job link whose page has no structured job data.
    llm_model_job_extraction: str | None = None
    # Embedding model for semantic matching (used from milestone 3), "model" or "provider:model".
    embedding_model: str | None = None
    # Base URL for OpenAI-compatible endpoints (applies to provider "openai" only).
    llm_base_url: str | None = None
    # Provider-specific keys take precedence; LLM_API_KEY is the fallback for any provider.
    llm_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    llm_temperature: float = 0.0
    llm_timeout_s: int = 120
    llm_max_retries: int = 2
    # Upper bound on resume text sent to the model (characters).
    llm_max_input_chars: int = 60_000

    # --- File storage ----------------------------------------------------------------------
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./data/uploads"
    s3_bucket: str | None = None
    s3_prefix: str = "applywise/"
    s3_endpoint_url: str | None = None  # e.g. MinIO / R2; unset for AWS
    s3_region: str | None = None
    s3_access_key_id: SecretStr | None = None  # unset = default AWS credential chain (IRSA etc.)
    s3_secret_access_key: SecretStr | None = None
    max_upload_mb: int = 10

    # --- Encryption of sensitive personal data ---------------------------------------------
    # Comma-separated Fernet keys; the first encrypts, all decrypt (allows rotation).
    # Generate: python -c "from cryptography.fernet import Fernet;
    #                      print(Fernet.generate_key().decode())"
    data_encryption_keys: SecretStr | None = None

    # --- Job catalog ingestion (Hugging Face feder-cr/jobs) --------------------------------
    hf_jobs_repo: str = "feder-cr/jobs"
    # Optional token (Secret) for higher Hugging Face rate limits; the dataset is public.
    hf_token: SecretStr | None = None
    # Scheduled imports scan dataset chunks newer than the last import, at most this far back.
    ingest_max_lookback_hours: int = 48
    # When a user saves new preferences, recent listings are scanned for them immediately.
    ingest_backfill_hours: int = 48
    # Safety cap on dataset chunks (~50k rows / ~25 MB each) read per import run.
    ingest_max_chunks_per_run: int = 24
    # Listings older than this are marked "stale" and no longer matched.
    job_stale_after_days: int = 30

    # --- Matching --------------------------------------------------------------------------
    # Most jobs scored per user per run: the newest listings that fit the user's titles and
    # location (irrelevant listings never count against it).
    match_max_candidates: int = 3000
    # Matches per run scored by the decision model (LLM_MODEL_MATCH_SCORING), best first.
    # 0 disables AI scoring. Each is one LLM call with the job description and resume.
    match_ai_scores_per_run: int = 25
    # Minimum minutes between user-triggered "find jobs now" runs.
    discovery_manual_cooldown_minutes: int = 10

    # --- Browser automation (Browser Use Cloud) ---------------------------------------------
    # Unset key = browser automation disabled (users apply on the employer's site themselves).
    browser_use_api_key: SecretStr | None = None
    browser_use_base_url: str = "https://api.browser-use.com/api/v4"
    # Agent model from Browser Use's supported list (e.g. bu-4.0, claude-sonnet-5-5, gpt-6-luna).
    # Unset = the Browser Use project's default.
    browser_use_model: str | None = None
    # How long the cloud browser stays open after the agent stops (for the user to take over).
    browser_use_keep_alive_seconds: int = Field(default=1800, ge=120, le=14400)
    # Cap on the agent's model (LLM) cost per run, in USD, enforced by Browser Use. Browser time
    # ($/hour, including keep-alive idle time) and proxy traffic ($/GB) are billed on top.
    browser_use_max_cost_usd: float = Field(default=2.0, gt=0, le=25)
    # Country of the browser's residential proxy, e.g. "ca" or "us". Unset = Browser Use's
    # default ("us"); "none" = no proxy (cheaper, but more sites block the browser).
    browser_use_proxy_country: str | None = Field(default=None, pattern=r"^(?i:[a-z]{2}|none)$")
    browser_use_timeout_s: int = 20
    # Seconds between status checks while the agent works.
    browser_poll_interval_s: int = Field(default=3, ge=1, le=60)
    # An agent run longer than this is stopped.
    browser_run_timeout_minutes: int = Field(default=20, ge=1, le=240)
    # A browser session is closed after this long, whatever its state.
    browser_session_max_minutes: int = Field(default=120, ge=5, le=240)

    @property
    def browser_automation_enabled(self) -> bool:
        key = self.browser_use_api_key
        return key is not None and bool(key.get_secret_value().strip())

    @field_validator("allowed_email_domains", "allowed_emails", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            return [item.strip().lower() for item in v.split(",") if item.strip()]
        return v

    @model_validator(mode="after")
    def _validate_production(self) -> "Settings":
        if self.app_env == "production":
            if len(self.app_secret.get_secret_value()) < 32:
                raise ValueError("APP_SECRET must be at least 32 characters in production")
            if self.email_backend == "console":
                raise ValueError("EMAIL_BACKEND=console is not allowed in production")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
            if not self.data_encryption_keys:
                raise ValueError("DATA_ENCRYPTION_KEYS must be set in production")
        elif not self.app_secret.get_secret_value():
            raise ValueError("APP_SECRET must be set")
        if self.storage_backend == "s3" and not self.s3_bucket:
            raise ValueError("S3_BUCKET is required when STORAGE_BACKEND=s3")
        return self

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)

    def email_is_allowed(self, email: str) -> bool:
        if not self.allowed_email_domains and not self.allowed_emails:
            return True
        email = email.lower()
        if email in self.allowed_emails:
            return True
        return email.rsplit("@", 1)[-1] in self.allowed_email_domains


@lru_cache
def get_settings() -> Settings:
    return Settings()
