"""Proof-of-delivery retention (#16 PR 9): delivery photos are deleted from object storage after
the org's retention period (90 days by default) and their keys cleared, the rest of the proof
of delivery stays; stale delivery codes go too. Also the console's POD view (cash, note, photo
deleted)."""

import asyncio
import uuid
from datetime import timedelta

import pytest

from app import cli
from app.jobs import JOBS
from tests import test_driver_actions as actions
from tests.apienv import Env, error_code
from tests.test_driver_actions import complete, deliver, one, photo, set_cod, signed_in
from tests.test_driver_today import phone_of, planner  # noqa: F401 (fixtures they use)

pytestmark = pytest.mark.integration

driver, route, started = actions.driver, actions.route, actions.started


def purge(env: Env) -> None:
    asyncio.run(JOBS["purge_pod_photos"](env.jobs.ctx))


def delivered(env: Env, access: str, stop: uuid.UUID, *, days_ago: float = 0, **body) -> str:
    """Deliver the stop with a photo, then age it. The photo's key."""
    if "codCollectedPaise" not in body:
        set_cod(env, stop, 0)
    key = photo(env, access, stop)
    res = deliver(env, access, stop, photoKey=key, **body)
    assert res.status_code == 200, res.text
    if days_ago:
        env.db.execute(
            "UPDATE pod SET captured_at = captured_at - %s WHERE route_stop_id = %s",
            (timedelta(days=days_ago), stop),
        )
        env.db.commit()
    return key


def pod_photo(env: Env, stop: uuid.UUID):
    return one(env, "SELECT photo_key, photo_deleted_at FROM pod WHERE route_stop_id = %s", stop)


def plan_stops(env: Env, people, built) -> list[dict]:
    console = signed_in(env, lambda: env.tokens(people.dispatcher))
    plan = env.get(f"/v1/plans/{built.plan}", console).json()
    return next(r for r in plan["routesDetail"] if r["id"] == str(built.route))["stops"]


def test_photos_past_retention_are_deleted_and_the_rest_is_kept(env, people, driver, started):
    old, recent = started.stops[0], started.stops[1]
    set_cod(env, old, 49900)
    old_key = delivered(env, driver, old, days_ago=91, codCollectedPaise=49900)
    recent_key = delivered(env, driver, recent, days_ago=89)

    purge(env)

    assert pod_photo(env, old) == (None, env.clock())
    assert old_key in env.photos.deleted and old_key not in env.photos.objects
    assert pod_photo(env, recent) == (recent_key, None)
    assert recent_key in env.photos.objects
    # The rest of the proof of delivery stays.
    assert one(
        env, "SELECT outcome, cod_collected_paise, code_status FROM pod WHERE route_stop_id = %s",
        old,
    ) == ("delivered", 49900, "unverified")  # fmt: skip

    stops = plan_stops(env, people, started)
    assert [(st["hasPhoto"], st["photoDeleted"]) for st in stops[:2]] == [
        (False, True),
        (True, False),
    ]
    console = signed_in(env, lambda: env.tokens(people.dispatcher))
    res = env.get(f"/v1/stops/{old}/photo", console)
    assert res.status_code == 404 and error_code(res) == "not_found"

    purge(env)  # nothing left to do
    assert env.photos.deleted.count(old_key) == 1


def test_retention_is_per_org(env, people, driver, started) -> None:
    env.db.execute("UPDATE orgs SET pod_photo_retention_days = 30 WHERE id = %s", (people.org_id,))
    env.db.commit()
    key = delivered(env, driver, started.stops[0], days_ago=31)
    purge(env)
    assert pod_photo(env, started.stops[0]) == (None, env.clock())
    assert key in env.photos.deleted


def test_a_photo_the_store_keeps_is_retried_next_time(env, driver, started) -> None:
    a, b = started.stops[0], started.stops[1]
    stuck = delivered(env, driver, a, days_ago=100)
    gone = delivered(env, driver, b, days_ago=100)
    env.photos.undeletable.add(stuck)
    purge(env)
    assert pod_photo(env, a) == (stuck, None)  # key kept: never an orphaned object
    assert pod_photo(env, b)[0] is None

    env.photos.undeletable.clear()
    env.photos.down = True
    purge(env)  # the store is down: nothing changes
    assert pod_photo(env, a) == (stuck, None)

    env.photos.down = False
    purge(env)
    assert pod_photo(env, a) == (None, env.clock())
    assert gone in env.photos.deleted


def test_stale_delivery_codes_are_deleted(env, driver, started) -> None:
    stale, fresh = started.stops[0], started.stops[1]
    env.db.execute(
        "UPDATE delivery_codes SET created_at = created_at - interval '3 days' "
        "WHERE route_stop_id = %s",
        (stale,),
    )
    env.db.commit()
    purge(env)
    count = "SELECT count(*) FROM delivery_codes WHERE route_stop_id = %s"
    assert one(env, count, stale) == (0,)
    assert one(env, count, fresh) == (1,)


def test_the_cleanup_finds_orgs_by_id_only(env, people, driver, started, migrated_db) -> None:
    import psycopg

    delivered(env, driver, started.stops[0], days_ago=95)
    url = migrated_db.app.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(url) as app_role:  # as the API and worker connect (RLS applies)
        assert app_role.execute("SELECT count(*) FROM pod").fetchone() == (0,)  # no org set
        rows = app_role.execute(
            "SELECT * FROM pod_cleanup_orgs(now(), 172800) WHERE org_id = %s", (people.org_id,)
        ).fetchall()
    assert rows == [(people.org_id,)]  # the app role may call it; it returns IDs, nothing else


def test_the_console_sees_cash_and_notes(env, people, driver, started) -> None:
    a, b = started.stops[0], started.stops[1]
    set_cod(env, a, 49900)
    delivered(env, driver, a, codCollectedPaise=45000)
    res = complete(env, driver, b, failureReason="other", note="Gate locked, guard absent")
    assert res.status_code == 200
    stops = plan_stops(env, people, started)
    assert {k: stops[0][k] for k in ("codAmountPaise", "codCollectedPaise", "note")} == {
        "codAmountPaise": 49900, "codCollectedPaise": 45000, "note": None,
    }  # fmt: skip
    assert stops[1]["note"] == "Gate locked, guard absent"
    assert stops[2]["codCollectedPaise"] is None and stops[2]["photoDeleted"] is False


def test_set_photo_retention(env, people, migrated_db, monkeypatch, capsys) -> None:
    # The CLI connects with MIGRATION_DATABASE_URL: point it at the test DB.
    monkeypatch.setenv("DATABASE_URL", migrated_db.app)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", migrated_db.owner)
    slug = one(env, "SELECT slug FROM orgs WHERE id = %s", people.org_id)[0]
    assert cli.main(["set-photo-retention", "--org", slug, "--days", "30"]) == 0
    assert "kept 30 days" in capsys.readouterr().out
    assert one(env, "SELECT pod_photo_retention_days FROM orgs WHERE id = %s", people.org_id) == (
        30,
    )
    assert cli.main(["set-photo-retention", "--org", slug, "--days", "0"]) == 1
    assert cli.main(["set-photo-retention", "--org", "no-such-org", "--days", "30"]) == 1
    assert cli.main(["purge-pod-photos", "--as-of", "2027-03-01T00:00"]) == 1  # needs a zone


def test_the_worker_cleans_up_every_night_at_3_ist() -> None:
    from datetime import UTC

    from app.worker import WorkerSettings

    job = next(j for j in WorkerSettings.cron_jobs if j.name == "cron:purge_pod_photos")
    assert (job.hour, job.minute) == ({21}, {30}) and WorkerSettings.timezone is UTC  # 03:00 IST
