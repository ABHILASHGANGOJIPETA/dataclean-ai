"""Load project settings without exposing credential values."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FIELDS = {
    "gemini_key": "GEMINI_API_KEY",
    "groq_key": "GROQ_API_KEY",
    "astra_endpoint": "ASTRA_DB_API_ENDPOINT",
    "astra_token": "ASTRA_DB_APPLICATION_TOKEN",
    "astra_keyspace": "ASTRA_DB_KEYSPACE",
    "astra_collection": "ASTRA_DB_COLLECTION",
    "timeout_seconds": "REQUEST_TIMEOUT_SECONDS",
}


class ConfigurationError(Exception):
    """A setting could not be validated."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    gemini_key: SecretStr | None = None
    groq_key: SecretStr | None = None
    astra_endpoint: str | None = Field(default=None, repr=False)
    astra_token: SecretStr | None = None
    astra_keyspace: str = Field(default="default_keyspace", pattern=r"^[A-Za-z0-9_]+$")
    astra_collection: str = Field(default="cleaning_agent_records", pattern=r"^[A-Za-z0-9_]+$")
    timeout_seconds: float = Field(default=12, ge=1, le=30)

    @field_validator("astra_endpoint")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("Expected an HTTPS database endpoint")
        return value.rstrip("/")


def load_settings(env_file: Path = PROJECT_ROOT / ".env") -> Settings:
    """Prefer process variables over the workspace .env file."""
    file_values = dotenv_values(env_file, encoding="utf-8-sig", interpolate=False)
    values = {}
    for field, variable in ENV_FIELDS.items():
        value = os.environ.get(variable, file_values.get(variable))
        if value and value.strip():
            values[field] = value.strip()
    try:
        return Settings.model_validate(values)
    except ValidationError as exc:
        names = ", ".join(ENV_FIELDS[item["loc"][0]] for item in exc.errors())
        raise ConfigurationError(f"Invalid configuration fields: {names}") from None
