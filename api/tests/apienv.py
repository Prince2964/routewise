"""API test environment: a client on a migrated throwaway database and real Redis, plus seed
rows. Loaded as a pytest plugin (tests/conftest.py), so any test module can use `env`,
`make_env` and `people`."""

import random
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient

from app.auth import passwords
from app.auth.sms import FakeSmsSender
from app.config import load_settings
from app.jobs import InlineQueue
from app.main import create_app
from app.storage import FakePhotoStore
from tests.conftest import sync_url

PASSWORD = "correct-horse-battery"
PASSWORD_HASH = passwords.hash_password(PASSWORD)


class Clock:
    def __init__(self) -> None:
        self.t = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


@dataclass
class People:
    """Rows created for one test (unique emails and phones, so tests don't collide)."""

    org_id: uuid.UUID
    admin: str  # email
    dispatcher: str  # email
    driver_phone: str
    driver_user_id: uuid.UUID
    extra: dict = field(default_factory=dict)


def random_phone() -> str:
    return f"+9198{random.randrange(10**8):08d}"


def seed(conn: psycopg.Connection, *, driver_profile: bool = True) -> People:
    tag = uuid.uuid4().hex[:8]
    org = conn.execute(
        "INSERT INTO orgs (name, slug) VALUES (%s, %s) RETURNING id", (f"Org {tag}", f"o-{tag}")
    ).fetchone()[0]

    def user(role: str, email: str | None, phone: str | None, pw: str | None) -> uuid.UUID:
        return conn.execute(
            "INSERT INTO users (org_id, name, role, email, phone, password_hash) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (org, f"{role} {tag}", role, email, phone, pw),
        ).fetchone()[0]

    admin, dispatcher = f"admin-{tag}@example.com", f"ops-{tag}@example.com"
    user("org_admin", admin, None, PASSWORD_HASH)
    user("dispatcher", dispatcher, None, PASSWORD_HASH)
    phone = random_phone()
    driver = user("driver", None, phone, None)
    if driver_profile:
        conn.execute(
            "INSERT INTO drivers (org_id, user_id, name, phone) VALUES (%s, %s, 'Ravi', %s)",
            (org, driver, phone),
        )
    conn.commit()
    return People(org, admin, dispatcher, phone, driver)


@dataclass
class Env:
    client: TestClient
    sms: FakeSmsSender
    clock: Clock
    db: psycopg.Connection
    settings: object
    jobs: InlineQueue | None = None
    demo_sms: FakeSmsSender | None = None  # what demo-org drivers' codes go through
    photos: FakePhotoStore | None = None  # delivery photos (#16): `put` stands in for an upload

    def login(self, email: str, password: str = PASSWORD, **kw):
        return self.client.post("/v1/auth/login", json={"email": email, "password": password}, **kw)

    def tokens(self, email: str) -> dict:
        res = self.login(email)
        assert res.status_code == 200, res.text
        return res.json()

    def driver_tokens(self, phone: str) -> dict:
        assert self.client.post("/v1/auth/otp/request", json={"phone": phone}).status_code == 202
        code = self.sms.last_code(phone) or (self.demo_sms and self.demo_sms.last_code(phone))
        res = self.client.post("/v1/auth/otp/verify", json={"phone": phone, "code": code})
        assert res.status_code == 200, res.text
        return res.json()

    def refresh(self, token: str):
        return self.client.post("/v1/auth/refresh", json={"refreshToken": token})

    def get(self, path: str, access: str):
        return self.client.get(path, headers={"Authorization": f"Bearer {access}"})


@pytest.fixture
def make_env(migrated_db, live_settings) -> Iterator[Callable[..., Env]]:
    prefix = f"rwtest:{uuid.uuid4().hex}:"
    made: list[TestClient] = []
    conn = psycopg.connect(sync_url(migrated_db.owner))  # seeding bypasses RLS

    def make(job_queue: InlineQueue | None = None, **overrides) -> Env:
        settings = load_settings(
            app_env="test",
            database_url=migrated_db.app,
            migration_database_url=migrated_db.owner,
            redis_url=str(live_settings.redis_url),
            redis_key_prefix=prefix,
            jwt_secret="auth-api-test-secret-" + "z" * 32,
            **overrides,
        )
        sms, demo_sms, clock = FakeSmsSender(), FakeSmsSender(), Clock()
        jobs = job_queue or InlineQueue()  # background jobs run in-process
        jobs.ctx.setdefault("now", clock)
        photos = FakePhotoStore()
        app = create_app(
            settings, sms_sender=sms, demo_sms_sender=demo_sms, clock=clock, job_queue=jobs,
            photo_store=photos,
        )  # fmt: skip
        client = TestClient(app)
        client.__enter__()
        made.append(client)
        return Env(client, sms, clock, conn, settings, jobs, demo_sms, photos)

    yield make
    for c in made:
        c.__exit__(None, None, None)
    conn.close()
    r = redis.Redis.from_url(str(live_settings.redis_url))
    for key in r.scan_iter(f"{prefix}*"):
        r.delete(key)
    r.close()


@pytest.fixture
def env(make_env) -> Env:
    return make_env()


@pytest.fixture
def people(env) -> People:
    return seed(env.db)


def error_code(res) -> str:
    return res.json()["error"]["code"]
