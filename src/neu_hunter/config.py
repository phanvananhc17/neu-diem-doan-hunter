"""Application settings (env) and source definitions (YAML)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from neu_hunter.models import PriorityLevel


class FacebookPageTarget(BaseModel):
    name: str
    url: str
    priority: PriorityLevel = "normal"


class ApifyPagesConfig(BaseModel):
    enabled: bool = True
    actor_id: str = "apify/facebook-posts-scraper"
    results_limit_per_page: int = Field(default=8, ge=1, le=100)
    only_posts_newer_than: str = "2 days"
    pages: list[FacebookPageTarget] = Field(default_factory=list)


class ApifySearchConfig(BaseModel):
    enabled: bool = True
    actor_id: str = "apify/facebook-search-scraper"
    input_mode: Literal["apify_official", "query_list"] = "apify_official"
    search_type: str = "posts"
    results_limit: int = Field(default=30, ge=1, le=200)
    locations: list[str] = Field(default_factory=lambda: ["Hanoi"])
    keywords: list[str] = Field(default_factory=list)
    extra_input: dict = Field(default_factory=dict)


class ApifyConfig(BaseModel):
    enabled: bool = True
    timeout_seconds: int = Field(default=240, ge=30, le=900)
    poll_interval_seconds: int = Field(default=5, ge=2, le=30)
    pages_scraper: ApifyPagesConfig = Field(default_factory=ApifyPagesConfig)
    search_scraper: ApifySearchConfig = Field(default_factory=ApifySearchConfig)


class WebSiteTarget(BaseModel):
    name: str
    url: str
    feed_url: str | None = None
    mode: Literal["auto", "rss", "html"] = "auto"
    priority: PriorityLevel = "normal"
    verify_ssl: bool | None = None


class WebSourcesConfig(BaseModel):
    enabled: bool = True
    max_workers: int = Field(default=8, ge=1, le=20)
    request_timeout_seconds: int = Field(default=20, ge=5, le=60)
    max_items_per_site: int = Field(default=10, ge=1, le=50)
    max_detail_fetches_per_run: int = Field(default=60, ge=1, le=300)
    verify_ssl: bool = True
    sites: list[WebSiteTarget] = Field(default_factory=list)


class PrefilterConfig(BaseModel):
    enabled: bool = True
    positive_keywords: list[str] = Field(default_factory=list)
    negative_title_prefixes: list[str] = Field(default_factory=list)


class SourcesConfig(BaseModel):
    apify: ApifyConfig = Field(default_factory=ApifyConfig)
    web_sources: WebSourcesConfig = Field(default_factory=WebSourcesConfig)
    prefilter: PrefilterConfig = Field(default_factory=PrefilterConfig)


class AppSettings(BaseSettings):
    """Environment-backed runtime settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    apify_api_token: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gmail_user: str = ""
    gmail_app_password: str = ""
    gmail_recipients: str = ""

    # Built-in GitHub Actions zero-secret fallbacks (automatically populated in Actions)
    github_token: str = ""
    github_repository: str = ""
    github_repository_owner: str = ""
    github_models_model: str = "openai/gpt-4o-mini"
    enable_github_issue_fallback: bool = True

    # Auto-registration student profile (stored encrypted in GitHub Secret STUDENT_PROFILE_JSON)
    student_profile_json: str = ""
    auto_register_enabled: bool = True

    min_confidence: float = Field(default=0.65, ge=0.0, le=1.0)
    include_likely_events: bool = True
    max_item_age_days: int = Field(default=14, ge=1, le=365)
    state_retention_days: int = Field(default=90, ge=7, le=365)
    config_path: str = "config/sources.yaml"
    state_path: str = "data/seen_events.json"
    log_level: str = "INFO"

    def has_gmail_credentials(self) -> bool:
        return bool(self.gmail_user.strip() and self.gmail_app_password.strip())

    def recipient_list(self) -> list[str]:
        """Parse comma-separated Gmail recipients, falling back to gmail_user."""
        raw = self.gmail_recipients.strip()
        if raw:
            emails = [addr.strip() for addr in raw.split(",") if addr.strip()]
            if emails:
                return emails
        return [self.gmail_user.strip()] if self.gmail_user.strip() else []


def load_sources_config(path: str | Path) -> SourcesConfig:
    """Load and validate YAML source configuration."""
    config_file = Path(path)
    if not config_file.exists():
        raise FileNotFoundError(f"Không tìm thấy file cấu hình nguồn: {config_file}")
    with config_file.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return SourcesConfig.model_validate(data)
