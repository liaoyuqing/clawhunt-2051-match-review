"""Runtime configuration.

Every value is read from an environment variable (prefix ``MATCH_``); the
repository never stores connection strings or credentials.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from the environment."""

    model_config = SettingsConfigDict(env_prefix="MATCH_", extra="ignore")

    app_name: str = "match-review-api"
    database_url: str = "sqlite+pysqlite:///./match_review.db"
    algorithm_version: str = "match-mvp-1"


@lru_cache
def get_settings() -> Settings:
    """Settings are read once per process."""
    return Settings()
