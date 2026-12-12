"""Settings, read from the environment and `.env` (repo root first, then `api/.env`).

Validated when the app is created: a bad value stops startup with one message that names the
fields but never echoes their values (they can hold passwords).
"""

from functools import lru_cache
from typing import Literal

from pydantic import (
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.phone import normalize_phone

# Database roles (#9, see docs/adr/0001-tenancy.md). Created by `python -m app.cli db-bootstrap`.
OWNER_ROLE = "routewise_owner"  # owns the tables; migrations and admin commands
APP_ROLE = "routewise_app"  # the API; subject to row-level security
AUTH_ROLE = "routewise_auth"  # NOLOGIN; owns the pre-org auth lookup functions
# Local dev passwords (docker-compose); never valid in prod.
DEFAULT_DB_PASSWORDS = {"routewise", OWNER_ROLE, APP_ROLE}
DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me"  # never valid in prod
# The docker-compose object store's keys (infra/seaweedfs/s3.json); never valid in prod.
DEV_S3_ACCESS_KEY = "routewise"
DEV_S3_SECRET = "routewise-dev-secret"
HOUR = 3600


class SettingsError(RuntimeError):
    """Settings failed validation. The message lists the bad fields, not their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_env: Literal["dev", "test", "staging", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    docs_enabled: bool = True

    # The API connects as the app role, so row-level security applies to every query.
    database_url: PostgresDsn = PostgresDsn(
        f"postgresql+psycopg://{APP_ROLE}:{APP_ROLE}@localhost:5432/routewise"
    )
    # Migrations and `app.cli` connect as the owner role.
    migration_database_url: PostgresDsn = PostgresDsn(
        f"postgresql+psycopg://{OWNER_ROLE}:{OWNER_ROLE}@localhost:5432/routewise"
    )
    redis_url: RedisDsn = RedisDsn("redis://localhost:6379/0")
    osrm_url: str = "http://localhost:5000"
    api_cors_origins: str = "http://localhost:3000"
    # Per-dependency timeout for GET /ready.
    ready_timeout_s: float = Field(default=2.0, gt=0, le=30)
    # Prefix for every Redis key the API writes (rate limits, OTPs).
    redis_key_prefix: str = "rw:"
    # --- live map WebSocket (#17, ADR 0003) ---
    # A ticket is single-use and works for this long after the console server asks for it.
    live_ticket_ttl_s: int = Field(default=30, ge=1, le=300)
    # A live connection closes after this long; the page reconnects with a new ticket (so it
    # lasts no longer than the access token that got the ticket).
    live_session_max_s: float = Field(default=15 * 60, gt=0, le=HOUR)

    # --- auth (#8) ---
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    access_token_ttl_s: int = Field(default=15 * 60, ge=60, le=HOUR)
    refresh_token_ttl_s: int = Field(default=30 * 24 * HOUR, ge=HOUR)
    # A retired refresh token presented again within this window (a retry after a lost
    # response, common on weak mobile networks) gets a fresh pair instead of revoking the family.
    refresh_reuse_grace_s: int = Field(default=60, ge=0, le=600)
    otp_ttl_s: int = Field(default=5 * 60, ge=1, le=30 * 60)
    otp_max_attempts: int = Field(default=5, ge=1, le=20)
    # Per phone (strict): a cooldown between requests, and a cap per hour.
    otp_cooldown_s: int = Field(default=30, ge=0)
    otp_per_phone_per_hour: int = Field(default=5, ge=1)
    # Per IP (generous): carrier-grade NAT puts many phones behind one IP on Indian networks.
    otp_requests_per_ip_per_hour: int = Field(default=100, ge=1)
    otp_verifies_per_ip_per_hour: int = Field(default=300, ge=1)
    # Password login: failures per email (strict) and attempts per IP (generous).
    login_failures_per_email: int = Field(default=10, ge=1)
    login_attempts_per_ip: int = Field(default=300, ge=1)
    login_window_s: int = Field(default=15 * 60, ge=60)
    # SMS for OTPs. Only "console" (logs the code) exists until MSG91 (DLT registration pending).
    sms_sender: Literal["console"] = "console"
    # Demo login for Google Play review (#15): this phone logs in with this fixed code, and no
    # SMS is sent. Only when the phone's driver is in a demo org (orgs.is_demo, `seed-demo`);
    # any other org's driver gets the normal SMS code. Off unless both are set. In prod it also
    # needs PLAY_REVIEW_BUILD=true: a deployment that serves a Play review build.
    demo_login_phone: str | None = None
    demo_login_code: SecretStr | None = None
    play_review_build: bool = False
    # "Try the driver app" (#146): anyone can start a short visitor route in the demo org
    # (`POST /v1/auth/demo-driver`, no login). Never in prod. The caps: sessions running at once,
    # new ones per IP per hour and per day (IST), and how long one lasts.
    driver_demo_enabled: bool = False
    driver_demo_max_active: int = Field(default=20, ge=1)
    driver_demo_per_ip_per_hour: int = Field(default=3, ge=1)
    driver_demo_per_day: int = Field(default=100, ge=1)
    driver_demo_session_s: int = Field(default=2 * 3600, ge=300)
    # "Try the demo" (#119): `seed-demo` keeps a dispatcher with this email and password in the
    # demo org, and the console (which reads the same two variables) signs visitors in as it
    # from its server. Off unless both are set; outside dev and test the password must be
    # 20+ characters (generate it).
    demo_console_email: str | None = None
    demo_console_password: SecretStr | None = None

    # --- customer tracking link (#18) ---
    # Where the console is served: links texted to customers are {public_web_url}/t/{token}.
    public_web_url: str = "http://localhost:3000"
    # Opening a tracking page, per IP per minute (generous: carrier-grade NAT).
    track_views_per_ip_per_minute: int = Field(default=120, ge=1)

    # --- orders import + geocoding (#11) ---
    # "pincode": no geocoding service; every address gets its pincode's centroid (flagged for
    # review). "fake": deterministic pins near the centroid, for tests and CI (no API calls).
    # Real providers (Google, an Indian provider) arrive in #11b.
    # "google" / "mappls" / "nominatim": a real provider (#11b). The production provider is
    # chosen in docs/adr/0002 before #20. Keys are only ever read here, never sent to browsers.
    geocoder: Literal["pincode", "fake", "google", "mappls", "nominatim"] = "pincode"
    # Pins with a lower confidence are flagged "Check pin".
    geocode_min_confidence: float = Field(default=0.7, ge=0, le=1)
    # Distance-from-centroid hint (km): flags pins far from their pincode's centroid. Off by
    # default, and never applied to coarse centroids (GeoNames). The main area check is the
    # provider's returned pincode differing from the given one.
    geocode_centroid_hint_km: float | None = Field(default=None, gt=0)
    # Shared provider cache lifetime (Google allows caching coordinates for 30 days at most).
    geocode_cache_ttl_s: int = Field(default=30 * 24 * HOUR, ge=HOUR, le=30 * 24 * HOUR)
    # Requests per second to the provider, across all workers.
    geocode_rps: float = Field(default=10, gt=0, le=100)
    geocode_timeout_s: float = Field(default=10, gt=0, le=60)
    google_maps_api_key: SecretStr | None = None
    # Mappls: a REST API key (sent as access_token), or OAuth client credentials.
    mappls_rest_key: SecretStr | None = None
    mappls_client_id: SecretStr | None = None
    mappls_client_secret: SecretStr | None = None
    mappls_geocode_url: str = "https://search.mappls.com/search/address/geocode"
    mappls_token_url: str = "https://outpost.mappls.com/api/security/oauth/token"
    # Nominatim (OpenStreetMap). The public server allows 1 request/s and no bulk use: use it
    # for tests like the bake-off, or point this at a self-hosted Nominatim.
    nominatim_url: str = "https://nominatim.openstreetmap.org/search"
    nominatim_user_agent: str = "RouteWise-geocode/0.1"

    # --- optimization (#12) ---
    # A queued/running job with no heartbeat for this long is failed ("worker stopped").
    optimize_stale_s: int = Field(default=120, ge=30, le=3600)
    optimize_heartbeat_s: float = Field(default=10, gt=0, le=60)
    # Upper bound on the solver's time limit (seconds), whatever a request asks for.
    optimize_max_time_s: float = Field(default=120, gt=0, le=600)
    # Compactness (#49): legs between two stops longer than this cost extra in the solver
    # (penalty_pct % of the meters over it; 0 turns it off). Reported km are always real.
    optimize_long_leg_threshold_m: int = Field(default=3500, ge=0, le=100_000)
    optimize_long_leg_penalty_pct: int = Field(default=600, ge=0, le=10_000)
    # Starts solved in parallel (first-solution strategies; the cheapest plan wins), and the
    # worker's solver processes. 1 = a single start.
    optimize_starts: int = Field(default=3, ge=1, le=3)
    # Each start stops after this many solutions, so the same plan always gives the same routes
    # (the time limit is only a cap; 0 = time limit only).
    optimize_solution_limit: int = Field(default=500, ge=0, le=1_000_000)
    # Optimize requests per org per hour (#120): each run takes up to 30 s of solver time on
    # every start's core, so one visitor of the public demo can't keep the CPU busy. 0 = no limit.
    optimize_per_org_per_hour: int = Field(default=60, ge=0)
    # Staged rows (personal data) are deleted this long after upload if never imported.
    import_retention_s: int = Field(default=24 * HOUR, ge=60)

    # --- object storage: proof-of-delivery photos (#16) ---
    # Any S3-compatible store: SeaweedFS in docker-compose for dev and CI, S3 (Mumbai) in
    # production (#20). The API presigns uploads (the phone sends the photo straight to the
    # store) and checks the object before accepting a delivery.
    s3_endpoint_url: str | None = "http://localhost:8333"  # None = AWS S3 for the region
    # What the phone uses in presigned URLs, when it differs from s3_endpoint_url (a phone on
    # the dev hotspot can't reach localhost: http://<your LAN IP>:8333).
    s3_public_url: str | None = None
    s3_region: str = "ap-south-1"
    s3_bucket: str = "routewise-pod"
    s3_access_key_id: SecretStr = SecretStr(DEV_S3_ACCESS_KEY)
    s3_secret_access_key: SecretStr = SecretStr(DEV_S3_SECRET)
    # A presigned photo upload is good for this long, and for one JPEG of at most this size.
    photo_upload_ttl_s: int = Field(default=10 * 60, ge=60, le=HOUR)
    photo_max_bytes: int = Field(default=1024 * 1024, ge=10_000, le=10 * 1024 * 1024)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("database_url", "migration_database_url", mode="before")
    @classmethod
    def _psycopg_driver(cls, v: object) -> object:
        """Hosting providers hand out postgres:// or postgresql:// URLs; we always use the
        psycopg 3 driver, which supports both sync and async SQLAlchemy engines."""
        if isinstance(v, str):
            for prefix in ("postgres://", "postgresql://"):
                if v.startswith(prefix):
                    return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _only_psycopg(cls, v: PostgresDsn) -> PostgresDsn:
        if v.scheme != "postgresql+psycopg":
            raise ValueError("must use the psycopg driver (postgresql+psycopg://)")
        return v

    @field_validator(
        "google_maps_api_key", "mappls_rest_key", "mappls_client_id", "mappls_client_secret",
        "geocode_centroid_hint_km", "demo_login_phone", "demo_login_code", "s3_endpoint_url",
        "s3_public_url", "demo_console_email", "demo_console_password", mode="before",
    )  # fmt: skip
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("demo_login_phone")
    @classmethod
    def _demo_phone(cls, v: str | None) -> str | None:
        return None if v is None else normalize_phone(v)

    @model_validator(mode="after")
    def _demo_login(self) -> "Settings":
        if (self.demo_login_phone is None) != (self.demo_login_code is None):
            raise ValueError("demo login needs both DEMO_LOGIN_PHONE and DEMO_LOGIN_CODE")
        code = self.demo_login_code.get_secret_value() if self.demo_login_code else None
        if code is not None and not (len(code) == 6 and code.isdigit()):
            raise ValueError("demo_login_code must be 6 digits")
        return self

    @model_validator(mode="after")
    def _demo_console(self) -> "Settings":
        if (self.demo_console_email is None) != (self.demo_console_password is None):
            raise ValueError("Try the demo needs both DEMO_CONSOLE_EMAIL and DEMO_CONSOLE_PASSWORD")
        password = self.demo_console_password
        if (
            password is not None
            and self.app_env not in ("dev", "test")
            and len(password.get_secret_value()) < 20
        ):
            raise ValueError("demo_console_password must be at least 20 characters (generate it)")
        return self

    @property
    def demo_login_enabled(self) -> bool:
        return self.demo_login_phone is not None and self.demo_login_code is not None

    @model_validator(mode="after")
    def _geocoder_keys(self) -> "Settings":
        if self.geocoder == "google" and not self.google_maps_api_key:
            raise ValueError("geocoder 'google' needs GOOGLE_MAPS_API_KEY")
        if self.geocoder == "mappls" and not (
            self.mappls_rest_key or (self.mappls_client_id and self.mappls_client_secret)
        ):
            raise ValueError(
                "geocoder 'mappls' needs MAPPLS_REST_KEY or MAPPLS_CLIENT_ID + MAPPLS_CLIENT_SECRET"
            )
        if self.geocoder == "nominatim" and "nominatim.openstreetmap.org" in self.nominatim_url:
            # The public server's usage policy: at most 1 request per second.
            self.geocode_rps = min(self.geocode_rps, 1.0)
        return self

    @model_validator(mode="after")
    def _prod_rules(self) -> "Settings":
        if self.app_env != "prod":
            return self
        if "*" in self.cors_origins:
            raise ValueError("api_cors_origins must not be '*' in prod")
        for name in ("database_url", "migration_database_url"):
            password = getattr(self, name).hosts()[0].get("password")
            if password in (None, "") or password in DEFAULT_DB_PASSWORDS:
                raise ValueError(f"{name} must not use a default password in prod")
        secret = self.jwt_secret.get_secret_value()
        if secret == DEV_JWT_SECRET or len(secret) < 32:
            raise ValueError("jwt_secret must be set (at least 32 characters) in prod")
        if self.geocoder == "fake":
            raise ValueError("geocoder 'fake' is for tests; not allowed in prod")
        if self.demo_login_enabled and not self.play_review_build:
            raise ValueError("demo login is only allowed in prod with play_review_build")
        if self.driver_demo_enabled:
            raise ValueError("driver_demo_enabled is for the public demo; not allowed in prod")
        if self.s3_secret_access_key.get_secret_value() == DEV_S3_SECRET:
            raise ValueError("s3_secret_access_key must be set in prod")
        if self.sms_sender == "console":
            raise ValueError("sms_sender 'console' only logs OTPs; not allowed in prod")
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
