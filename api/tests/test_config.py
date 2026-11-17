"""Settings: defaults, env, URL normalisation, prod rules, and errors that don't leak secrets."""

import pytest

from app import config
from app.config import SettingsError, load_settings
from app.main import create_app


def test_defaults_match_local_docker_compose() -> None:
    s = load_settings(_env_file=None)
    assert s.app_env == "dev"
    assert str(s.database_url).startswith("postgresql+psycopg://routewise:")
    assert str(s.redis_url) == "redis://localhost:6379/0"
    assert s.cors_origins == ["http://localhost:3000"]


def test_reads_environment(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("API_CORS_ORIGINS", "https://a.example, https://b.example ,")
    s = load_settings()
    assert (s.app_env, s.log_level) == ("staging", "DEBUG")
    assert s.cors_origins == ["https://a.example", "https://b.example"]


@pytest.mark.parametrize("prefix", ["postgres://", "postgresql://"])
def test_plain_postgres_urls_get_the_psycopg_driver(prefix) -> None:
    s = load_settings(database_url=f"{prefix}u:p@db.example:5432/rw")
    assert str(s.database_url) == "postgresql+psycopg://u:p@db.example:5432/rw"


def test_other_drivers_are_rejected() -> None:
    with pytest.raises(SettingsError, match="database_url: .*psycopg"):
        load_settings(database_url="postgresql+asyncpg://u:p@localhost/rw")


def test_error_names_fields_but_never_values() -> None:
    with pytest.raises(SettingsError) as exc:
        load_settings(database_url="mysql://user:s3cret-pass@host/db", log_level="LOUD")
    msg = str(exc.value)
    assert "database_url" in msg and "log_level" in msg
    assert "s3cret-pass" not in msg and "LOUD" not in msg


def test_ready_timeout_must_be_positive() -> None:
    with pytest.raises(SettingsError, match="ready_timeout_s"):
        load_settings(ready_timeout_s=0)


PROD_DB = "postgresql+psycopg://rw:a-real-password@db.internal:5432/rw"


def test_prod_rejects_wildcard_cors() -> None:
    with pytest.raises(SettingsError, match="api_cors_origins"):
        load_settings(app_env="prod", database_url=PROD_DB, api_cors_origins="*")


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://routewise:routewise@db:5432/rw",
        "postgresql+psycopg://routewise@db:5432/rw",
    ],
)
def test_prod_rejects_default_or_missing_db_password(url) -> None:
    with pytest.raises(SettingsError, match="default password"):
        load_settings(app_env="prod", database_url=url, api_cors_origins="https://app.example")


def test_valid_prod_settings() -> None:
    s = load_settings(app_env="prod", database_url=PROD_DB, api_cors_origins="https://app.example")
    assert s.app_env == "prod"


def test_bad_environment_stops_create_app(monkeypatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(SettingsError, match="log_level"):
            create_app()
    finally:
        config.get_settings.cache_clear()
