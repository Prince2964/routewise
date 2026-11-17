"""Settings, read from the environment and `.env` (repo root first, then `api/.env`).

Validated when the app is created: a bad value stops startup with one message that names the
fields but never echoes their values (they can hold passwords).
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DB_PASSWORD = "routewise"  # the local docker-compose password; never valid in prod


class SettingsError(RuntimeError):
    """Settings failed validation. The message lists the bad fields, not their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_env: Literal["dev", "test", "staging", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    docs_enabled: bool = True

    database_url: PostgresDsn = PostgresDsn(
        f"postgresql+psycopg://routewise:{DEFAULT_DB_PASSWORD}@localhost:5432/routewise"
    )
    redis_url: RedisDsn = RedisDsn("redis://localhost:6379/0")
    osrm_url: str = "http://localhost:5000"
    api_cors_origins: str = "http://localhost:3000"
    # Per-dependency timeout for GET /ready.
    ready_timeout_s: float = Field(default=2.0, gt=0, le=30)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("database_url", mode="before")
    @classmethod
    def _psycopg_driver(cls, v: object) -> object:
        """Hosting providers hand out postgres:// or postgresql:// URLs; we always use the
        psycopg 3 driver, which supports both sync and async SQLAlchemy engines."""
        if isinstance(v, str):
            for prefix in ("postgres://", "postgresql://"):
                if v.startswith(prefix):
                    return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    @field_validator("database_url")
    @classmethod
    def _only_psycopg(cls, v: PostgresDsn) -> PostgresDsn:
        if v.scheme != "postgresql+psycopg":
            raise ValueError("must use the psycopg driver (postgresql+psycopg://)")
        return v

    @model_validator(mode="after")
    def _prod_rules(self) -> "Settings":
        if self.app_env != "prod":
            return self
        if "*" in self.cors_origins:
            raise ValueError("api_cors_origins must not be '*' in prod")
        password = self.database_url.hosts()[0].get("password")
        if password in (None, "", DEFAULT_DB_PASSWORD):
            raise ValueError("database_url must not use the default password in prod")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]


def load_settings(**overrides: object) -> Settings:
    """Build Settings, turning a ValidationError into a SettingsError without input values."""
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'settings'}: {e['msg']}" for e in exc.errors()
        )
        raise SettingsError(f"invalid settings: {problems}") from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
