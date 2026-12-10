"""eDB configuration management.

Uses Pydantic Settings to load configuration from environment variables and .env files.
"""

from __future__ import annotations

import importlib.util
import logging
import secrets

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger("edb.config")


# The values EDB_EBOT_PROVIDER accepts (eDB#382).
EBOT_PROVIDERS = ("rule_based", "openai")


def _openai_installed() -> bool:
    """Return whether the ``openai`` package (the ``ebot`` extra) can be imported."""
    return importlib.util.find_spec("openai") is not None


def _generate_random_secret(name: str) -> str:
    """Generate a cryptographically secure random secret and log a CRITICAL warning."""
    secret = secrets.token_urlsafe(48)
    logger.critical(
        "⚠️  No %s configured! A random secret was generated for this session. "
        "Set the %s environment variable for production use. "
        "Tokens/data from previous sessions will be INVALID.",
        name,
        name,
    )
    return secret


class EDBConfig(BaseSettings):
    """eDB configuration loaded from environment variables."""

    db_path: str = Field(default="edb_data.db", description="Path to the SQLite database file")
    api_host: str = Field(default="127.0.0.1", description="API server host")
    api_port: int = Field(default=8000, description="API server port")
    api_reload: bool = Field(default=False, description="Enable auto-reload for development")

    jwt_secret: str = Field(
        default="",
        description="Secret key for JWT token signing (REQUIRED for production)",
    )
    jwt_access_expire_minutes: int = Field(
        default=60, description="Access token expiration in minutes"
    )
    jwt_refresh_expire_days: int = Field(default=7, description="Refresh token expiration in days")

    encryption_key: str = Field(
        default="",
        description="Encryption key for data at rest (REQUIRED for production)",
    )

    audit_key: str = Field(
        default="",
        description=(
            "Secret key for the audit log's keyed hash. Without it, entries are hashed "
            "without a secret and a writer with database access can recompute them"
        ),
    )

    log_level: str = Field(default="INFO", description="Logging level")
    audit_enabled: bool = Field(default=True, description="Enable audit logging")
    create_admin: bool = Field(default=False, description="Auto-create admin user on first run")

    cors_origins: str = Field(
        default="http://localhost:3000",
        description="Comma-separated list of allowed CORS origins",
    )

    rate_limit_enabled: bool = Field(default=True, description="Enable API rate limiting")
    rate_limit_requests: int = Field(default=100, description="Max requests per window")
    rate_limit_window_seconds: int = Field(default=60, description="Rate limit window in seconds")

    ebot_enabled: bool = Field(default=True, description="Enable ebot AI query interface")
    ebot_provider: str = Field(
        default="rule_based", description="ebot provider: rule_based or openai"
    )
    ebot_openai_api_key: str = Field(default="", description="OpenAI API key for ebot LLM mode")
    ebot_openai_model: str = Field(default="gpt-3.5-turbo", description="OpenAI model for ebot")

    @field_validator("audit_key")
    @classmethod
    def _audit_key_long_enough(cls, value: str) -> str:
        # A short key can be guessed by trying keys against a stored entry's hash.
        if value and len(value) < 32:
            raise ValueError("audit_key (EDB_AUDIT_KEY) must be at least 32 characters")
        return value

    @field_validator("ebot_provider")
    @classmethod
    def _known_ebot_provider(cls, value: str) -> str:
        # Refused once, at startup: an unknown provider failed every eBot request.
        if value not in EBOT_PROVIDERS:
            raise ValueError(
                f"ebot_provider (EDB_EBOT_PROVIDER) must be one of {', '.join(EBOT_PROVIDERS)}"
            )
        return value

    @model_validator(mode="after")
    def _openai_settings_usable(self) -> EDBConfig:
        # Each of these made every eBot request fail; refuse them once, at startup.
        # With eBot turned off they cannot fail a request, so a stale provider
        # setting does not stop the service from starting.
        if not self.ebot_enabled or self.ebot_provider != "openai":
            return self
        if not self.ebot_openai_api_key.strip():
            raise ValueError("EDB_EBOT_PROVIDER=openai needs EDB_EBOT_OPENAI_API_KEY")
        if not self.ebot_openai_model.strip():
            raise ValueError("EDB_EBOT_OPENAI_MODEL must not be empty")
        if not _openai_installed():
            raise ValueError(
                "EDB_EBOT_PROVIDER=openai needs the openai package: pip install edb[ebot]"
            )
        return self

    @model_validator(mode="after")
    def _ensure_secrets(self) -> EDBConfig:
        if not self.jwt_secret:
            self.jwt_secret = _generate_random_secret("EDB_JWT_SECRET")
        if not self.encryption_key:
            self.encryption_key = _generate_random_secret("EDB_ENCRYPTION_KEY")
        return self

    model_config = {
        "env_prefix": "EDB_",
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
    }
