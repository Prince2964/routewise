"""Settings: defaults, env, URL normalisation, prod rules, and errors that don't leak secrets."""

import pytest

from app import config
from app.config import SettingsError, load_settings
from app.main import create_app


def test_defaults_match_local_docker_compose(monkeypatch) -> None:
    for var in ("DATABASE_URL", "MIGRATION_DATABASE_URL", "REDIS_URL", "APP_ENV"):
        monkeypatch.delenv(var, raising=False)
    s = load_settings(_env_file=None)
    assert s.app_env == "dev"
    # The API is the app role (RLS applies); migrations are the owner role.
    assert str(s.database_url).startswith(f"postgresql+psycopg://{config.APP_ROLE}:")
    assert str(s.migration_database_url).startswith(f"postgresql+psycopg://{config.OWNER_ROLE}:")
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


PROD_DB = "postgresql+psycopg://routewise_app:a-real-password@db.internal:5432/rw"
PROD_OWNER_DB = "postgresql+psycopg://routewise_owner:another-password@db.internal:5432/rw"


def test_prod_rejects_wildcard_cors() -> None:
    with pytest.raises(SettingsError, match="api_cors_origins"):
        load_settings(
            app_env="prod",
            database_url=PROD_DB,
            migration_database_url=PROD_OWNER_DB,
            api_cors_origins="*",
        )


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


PROD_SECRET = "x" * 40


@pytest.mark.parametrize("secret", [None, "too-short", config.DEV_JWT_SECRET])
def test_prod_needs_a_real_jwt_secret(secret) -> None:
    kwargs = {"jwt_secret": secret} if secret else {}
    with pytest.raises(SettingsError, match="jwt_secret"):
        load_settings(
            app_env="prod",
            database_url=PROD_DB,
            migration_database_url=PROD_OWNER_DB,
            api_cors_origins="https://app.example",
            **kwargs,
        )


def test_prod_refuses_the_dev_object_storage_keys() -> None:
    with pytest.raises(SettingsError, match="s3_secret_access_key"):
        load_settings(
            app_env="prod",
            database_url=PROD_DB,
            migration_database_url=PROD_OWNER_DB,
            api_cors_origins="https://app.example",
            jwt_secret=PROD_SECRET,
        )


def test_prod_refuses_the_console_sms_sender() -> None:
    """Until MSG91 exists there is no SMS sender valid in prod; staging can use console."""
    with pytest.raises(SettingsError, match="sms_sender"):
        load_settings(
            app_env="prod",
            database_url=PROD_DB,
            migration_database_url=PROD_OWNER_DB,
            api_cors_origins="https://app.example",
            jwt_secret=PROD_SECRET,
            s3_secret_access_key="a-real-key-from-the-secret-store",
        )
    s = load_settings(app_env="staging", jwt_secret=PROD_SECRET)
    assert s.sms_sender == "console"


def test_jwt_secret_is_never_printed() -> None:
    s = load_settings(jwt_secret=PROD_SECRET)
    assert PROD_SECRET not in repr(s) and PROD_SECRET not in str(s.model_dump())


def test_bad_environment_stops_create_app(monkeypatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(SettingsError, match="log_level"):
            create_app()
    finally:
        config.get_settings.cache_clear()


def test_prod_rejects_a_default_owner_password() -> None:
    with pytest.raises(SettingsError, match="migration_database_url"):
        load_settings(
            app_env="prod",
            database_url=PROD_DB,
            migration_database_url="postgresql+psycopg://routewise_owner:routewise_owner@db/rw",
            api_cors_origins="https://app.example",
        )


def test_solver_defaults_match_the_benchmark(monkeypatch) -> None:
    """The bench's `--production` (and BENCHMARK.md, #49) measures these settings."""
    from routewise_optimizer.bench.__main__ import PRODUCTION

    from app.db.models import Org
    from app.plans.build import van_cost_m

    for var in ("OPTIMIZE_STARTS", "OPTIMIZE_SOLUTION_LIMIT", "OPTIMIZE_LONG_LEG_THRESHOLD_M",
                "OPTIMIZE_LONG_LEG_PENALTY_PCT"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)
    s = load_settings(_env_file=None)
    assert {
        "starts": s.optimize_starts,
        "solution_limit": s.optimize_solution_limit,
        "long_leg_threshold_m": s.optimize_long_leg_threshold_m,
        "long_leg_penalty_pct": s.optimize_long_leg_penalty_pct,
    } == {k: v for k, v in PRODUCTION.items() if k != "van_cost_km"}
    # A new org's van-day and km costs (column defaults) give the bench's van cost.
    cols = Org.__table__.c
    per_day = int(cols.cost_per_vehicle_day_paise.server_default.arg.text)
    per_km = int(cols.cost_per_km_paise.server_default.arg.text)
    assert van_cost_m(per_day, per_km) == PRODUCTION["van_cost_km"] * 1000


def test_demo_login_is_off_by_default(monkeypatch) -> None:
    for var in ("DEMO_LOGIN_PHONE", "DEMO_LOGIN_CODE", "PLAY_REVIEW_BUILD"):
        monkeypatch.delenv(var, raising=False)
    s = load_settings(_env_file=None)
    assert not s.demo_login_enabled and not s.play_review_build


def test_demo_login_needs_a_phone_and_a_6_digit_code() -> None:
    s = load_settings(demo_login_phone="90000 00001", demo_login_code="246810")
    assert s.demo_login_enabled and s.demo_login_phone == "+919000000001"
    assert load_settings(demo_login_phone=" ", demo_login_code="").demo_login_enabled is False
    with pytest.raises(SettingsError, match="both"):
        load_settings(demo_login_phone="+919000000001")
    with pytest.raises(SettingsError, match="both"):
        load_settings(demo_login_code="246810")
    for bad in ("12345", "1234567", "12345a"):
        with pytest.raises(SettingsError, match="6 digits") as err:
            load_settings(demo_login_phone="+919000000001", demo_login_code=bad)
        assert bad not in str(err.value)  # never echoes the code
    with pytest.raises(SettingsError, match="demo_login_phone"):
        load_settings(demo_login_phone="12", demo_login_code="246810")


def test_prod_allows_demo_login_only_for_a_play_review_build() -> None:
    prod = {
        "app_env": "prod",
        "database_url": PROD_DB,
        "migration_database_url": PROD_OWNER_DB,
        "api_cors_origins": "https://app.example",
        "jwt_secret": PROD_SECRET,
        "demo_login_phone": "+919000000001",
        "demo_login_code": "246810",
    }
    with pytest.raises(SettingsError, match="play_review_build"):
        load_settings(**prod)
    # With the flag the demo rule passes (the next prod rule, the SMS sender, still applies).
    with pytest.raises(SettingsError, match="sms_sender"):
        load_settings(**prod, play_review_build=True, s3_secret_access_key="a-real-key")
    assert load_settings(app_env="staging", demo_login_phone="+919000000001",
                         demo_login_code="246810").demo_login_enabled  # fmt: skip


def test_try_the_demo_needs_both_and_a_generated_password_outside_dev() -> None:
    """#119: the Try the demo account's email and password come as a pair; anywhere a visitor
    can reach, the password must be long (it's generated, never chosen)."""
    with pytest.raises(SettingsError, match="DEMO_CONSOLE_EMAIL"):
        load_settings(_env_file=None, demo_console_email="try@demo.test")
    assert (
        load_settings(
            _env_file=None, demo_console_email=" ", demo_console_password=""
        ).demo_console_email
        is None
    )
    short = {"demo_console_email": "try@demo.test", "demo_console_password": "short-password"}
    assert load_settings(_env_file=None, app_env="dev", **short).demo_console_password is not None
    with pytest.raises(SettingsError, match="demo_console_password"):
        load_settings(_env_file=None, app_env="staging", **short)
    ok = load_settings(
        _env_file=None, app_env="staging", demo_console_email="try@demo.test",
        demo_console_password="x" * 20,
    )  # fmt: skip
    assert ok.demo_console_email == "try@demo.test"
