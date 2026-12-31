"""eDB configuration management.

Uses Pydantic Settings to load configuration from environment variables and .env files.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import secrets

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger("edb.config")


# The values EDB_EBOT_PROVIDER accepts (eDB#382).
EBOT_PROVIDERS = ("rule_based", "openai")

# RFC 7518 (3.2): an HMAC key must be at least as long as the hash, 256 bits here.
_HS256_KEY_BYTES = 32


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
    create_admin: bool = Field(
        default=False,
        description=(
            "Create an admin at startup from admin_username and admin_password, "
            "if the database has no active admin"
        ),
    )
    admin_username: str = Field(
        default="", description="Username of the admin create_admin creates"
    )
    # SecretStr, so the password is masked in repr() and in validation errors.
    admin_password: SecretStr = Field(
        default=SecretStr(""), description="Password of the admin create_admin creates"
    )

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

    @field_validator("db_path")
    @classmethod
    def _expand_home(cls, value: str) -> str:
        # Only a shell expands "~", not .env: a directory named "~" was created.
        return os.path.expanduser(value)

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
        elif len(self.jwt_secret.encode("utf-8")) < _HS256_KEY_BYTES and self.jwt_secret != "unused":
            # Not refused, so an existing deployment keeps starting. "unused" is
            # what `edb serve` passes to look up its address.
            logger.warning(
                "EDB_JWT_SECRET is shorter than %d bytes, the least RFC 7518 allows for HS256: "
                "a short secret can be guessed from one token. Set a long random value.",
                _HS256_KEY_BYTES,
            )
        if not self.encryption_key:
            self.encryption_key = _generate_random_secret("EDB_ENCRYPTION_KEY")
        return self

    @field_validator("admin_username")
    @classmethod
    def _admin_username_stripped(cls, value: str) -> str:
        # A stray space, from an env value or a .env line, is not part of the
        # name: "  a  " would otherwise pass the length rule as a 5-character name.
        return value.strip()

    def check_admin_settings(self) -> None:
        """Raise ValueError, naming the setting, if create_admin cannot create its admin.

        Called when the admin is about to be created, not when the settings load:
        with an active admin already in the database nothing is created, and a
        deployment that still sets EDB_CREATE_ADMIN=true without the credentials
        keeps starting (eDB#383).
        """
        # Imported here: the auth package is not needed to load the settings.
        from edb.auth.models import USERNAME_MAX_LENGTH, USERNAME_MIN_LENGTH
        from edb.auth.users import validate_password_strength

        if not self.admin_username:
            raise ValueError("EDB_CREATE_ADMIN=true needs EDB_ADMIN_USERNAME")
        if not USERNAME_MIN_LENGTH <= len(self.admin_username) <= USERNAME_MAX_LENGTH:
            raise ValueError(
                f"EDB_ADMIN_USERNAME must be {USERNAME_MIN_LENGTH} to "
                f"{USERNAME_MAX_LENGTH} characters"
            )
        password = self.admin_password.get_secret_value()
        if not password:
            raise ValueError("EDB_CREATE_ADMIN=true needs EDB_ADMIN_PASSWORD")
        try:
            validate_password_strength(password)
        except ValueError as e:
            raise ValueError(f"EDB_ADMIN_PASSWORD: {e}") from None

    model_config = {
        # A validation error otherwise quotes the raw settings it was given,
        # which include EDB_ADMIN_PASSWORD and the other secrets (eDB#383).
        "hide_input_in_errors": True,
        "env_prefix": "EDB_",
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
    }
