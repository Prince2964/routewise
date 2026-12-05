"""GPS history retention (#88): each org's pings older than its `gps_retention_days` (90 by
default) are deleted, other orgs' are not, the cleanup finds orgs by ID only and deletes under
RLS. Org admins see and change the setting; dispatchers only see it."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app import cli
from app.jobs import JOBS
from tests.apienv import Env, People, error_code, seed
from tests.test_driver_actions import one, signed_in
from tests.test_driver_today import driver_of

pytestmark = pytest.mark.integration

NOW = datetime(2027, 3, 1, 3, 0, tzinfo=UTC)


def add_pings(env: Env, people: People, *days_ago: float) -> str:
    device = f"dev-{uuid.uuid4().hex[:10]}"
    for d in days_ago:
        env.db.execute(
            "INSERT INTO gps_pings (org_id, device_id, time, driver_id, location) "
            "VALUES (%s, %s, %s, %s, 'SRID=4326;POINT(77.2 28.6)')",
            (people.org_id, device, NOW - timedelta(days=d), driver_of(env, people)),
        )
    env.db.commit()
    return device


def ages(env: Env, device: str) -> list[float]:
    rows = env.db.execute(
        "SELECT time FROM gps_pings WHERE device_id = %s ORDER BY time DESC", (device,)
    ).fetchall()
    env.db.commit()
    return [round((NOW - t).total_seconds() / 86400, 1) for (t,) in rows]


def purge(env: Env) -> None:
    env.jobs.ctx["now"] = lambda: NOW
    asyncio.run(JOBS["purge_gps"](env.jobs.ctx))


def test_pings_past_each_org_s_retention_are_deleted(env, people) -> None:
    other = seed(env.db)
    env.db.execute("UPDATE orgs SET gps_retention_days = 30 WHERE id = %s", (people.org_id,))
    env.db.commit()
    mine = add_pings(env, people, 1, 29.9, 30.1, 95)
    theirs = add_pings(env, other, 1, 30.1, 89.9, 90.1)  # the default: 90 days

    purge(env)
    assert ages(env, mine) == [1, 29.9]
    assert ages(env, theirs) == [1, 30.1, 89.9]

    purge(env)  # nothing more to do
    assert ages(env, mine) == [1, 29.9]


def test_the_cleanup_finds_orgs_by_id_only(env, people, migrated_db) -> None:
    add_pings(env, people, 120)
    url = migrated_db.app.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(url) as app_role:  # as the API and worker connect (RLS applies)
        assert app_role.execute("SELECT count(*) FROM gps_pings").fetchone() == (0,)  # no org
        rows = app_role.execute(
            "SELECT * FROM gps_cleanup_orgs(%s) WHERE org_id = %s", (NOW, people.org_id)
        ).fetchall()
        assert rows == [(people.org_id,)]  # IDs, nothing else
        # Even with an org set, a delete reaches only that org's rows.
        other = seed(env.db)
        theirs = add_pings(env, other, 120)
        with app_role.transaction():
            app_role.execute("SELECT set_config('app.current_org_id', %s, true)",
                             (str(people.org_id),))  # fmt: skip
            app_role.execute("DELETE FROM gps_pings WHERE time < %s", (NOW,))
    assert ages(env, theirs) == [120]


def console(env: Env, email: str) -> str:
    return signed_in(env, lambda: env.tokens(email))


def test_admins_change_retention_and_dispatchers_only_see_it(env, people) -> None:
    admin, ops = console(env, people.admin), console(env, people.dispatcher)
    res = env.get("/v1/org/settings", ops)
    assert res.status_code == 200
    assert res.json() == {"gpsRetentionDays": 90, "podPhotoRetentionDays": 90}

    def patch(token: str, body: dict):
        return env.client.patch("/v1/org/settings", json=body,
                                headers={"Authorization": f"Bearer {token}"})  # fmt: skip

    assert patch(ops, {"gpsRetentionDays": 30}).status_code == 403
    res = patch(admin, {"gpsRetentionDays": 30})
    assert res.status_code == 200, res.text
    assert res.json() == {"gpsRetentionDays": 30, "podPhotoRetentionDays": 90}
    assert one(env, "SELECT gps_retention_days FROM orgs WHERE id = %s", people.org_id) == (30,)
    for bad in (0, 3651, "x"):
        res = patch(admin, {"gpsRetentionDays": bad})
        assert res.status_code == 422 and error_code(res) == "validation_error", res.text
    driver = env.driver_tokens(people.driver_phone)["accessToken"]
    assert env.get("/v1/org/settings", driver).status_code == 403


def test_cli(env, people, migrated_db, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", migrated_db.app)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", migrated_db.owner)
    slug = one(env, "SELECT slug FROM orgs WHERE id = %s", people.org_id)[0]
    assert cli.main(["set-gps-retention", "--org", slug, "--days", "7"]) == 0
    assert "GPS history kept 7 days" in capsys.readouterr().out
    device = add_pings(env, people, 1, 8)
    assert cli.main(["purge-gps", "--as-of", NOW.isoformat()]) == 0
    assert "GPS pings" in capsys.readouterr().out
    assert ages(env, device) == [1]
    assert cli.main(["set-gps-retention", "--org", slug, "--days", "0"]) == 1
    assert cli.main(["purge-gps", "--as-of", "2027-03-01T00:00"]) == 1  # needs a zone


def test_the_worker_purges_gps_every_night_at_3_ist() -> None:
    from app.worker import WorkerSettings

    job = next(j for j in WorkerSettings.cron_jobs if j.name == "cron:purge_gps")
    assert (job.hour, job.minute) == ({21}, {30})  # 03:00 IST
