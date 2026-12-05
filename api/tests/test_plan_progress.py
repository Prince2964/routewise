"""GET /v1/plans/{id}/progress (#17): the drivers' progress only, with an ETag, so the Route
Planner polls this instead of reloading the whole plan every minute."""

import uuid

import pytest

from tests.apienv import Env, seed

# The fixtures (driver, route, started) come from test_driver_actions.
# ruff: noqa: F811
from tests.test_driver_actions import complete, driver, route, signed_in, started  # noqa: F401
from tests.test_driver_end_route import end

pytestmark = pytest.mark.integration


def get(env: Env, access: str, plan: uuid.UUID, etag: str | None = None):
    headers = {"Authorization": f"Bearer {access}"}
    if etag:
        headers["If-None-Match"] = etag
    return env.client.get(f"/v1/plans/{plan}/progress", headers=headers)


@pytest.fixture
def dispatcher(env, people) -> str:
    return signed_in(env, lambda: env.tokens(people.dispatcher))


def test_progress_matches_the_plan_and_carries_no_customer_details(
    env, driver, started, dispatcher
) -> None:
    assert complete(env, driver, started.stops[0], failureReason="refused").status_code == 200
    res = get(env, dispatcher, started.plan)
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "private, no-cache"
    body = res.json()
    detail = env.client.get(
        f"/v1/plans/{started.plan}", headers={"Authorization": f"Bearer {dispatcher}"}
    ).json()
    assert (body["planId"], body["version"], body["status"]) == (
        str(started.plan),
        detail["version"],
        "published",
    )
    assert body["started"] is True
    (r,) = body["routes"]
    (d,) = detail["routesDetail"]
    assert (r["id"], r["status"], r["done"], r["notAttempted"]) == (d["id"], "in_progress", 1, 0)
    assert r["startedAt"] == d["startedAt"]
    assert r["completedAt"] is None and d["completedAt"] is None
    fields = ["id", "status", "arrivedAt", "completedAt", "failureReason", "syncedLate", "hasPhoto",
              "codeStatus", "photoDeleted", "codCollectedPaise", "note"]  # fmt: skip
    assert [{k: s[k] for k in fields} for s in r["stops"]] == [
        {k: s[k] for k in fields} for s in d["stops"]
    ]
    for text in ("customerName", "Customer 1", "Saket", "path", "location"):
        assert text not in res.text


def test_unchanged_progress_is_a_304_and_a_change_gives_a_new_etag(
    env, driver, started, dispatcher
) -> None:
    first = get(env, dispatcher, started.plan)
    etag = first.headers["etag"]
    again = get(env, dispatcher, started.plan, etag)
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag

    assert complete(env, driver, started.stops[1], failureReason="refused").status_code == 200
    changed = get(env, dispatcher, started.plan, etag)
    assert changed.status_code == 200 and changed.headers["etag"] != etag
    assert changed.json()["routes"][0]["done"] == 1

    assert end(env, driver, started.route).status_code == 200
    ended = get(env, dispatcher, started.plan, changed.headers["etag"]).json()
    assert (ended["routes"][0]["status"], ended["routes"][0]["notAttempted"]) == ("completed", 2)
    assert ended["routes"][0]["completedAt"] is not None  # #86: vans on the road over the day


def test_console_roles_of_this_org_only(env, driver, started, dispatcher) -> None:
    assert get(env, driver, started.plan).status_code == 403
    other = signed_in(env, lambda: env.tokens(seed(env.db).admin))
    assert get(env, other, started.plan).status_code == 404
    assert get(env, dispatcher, uuid.uuid4()).status_code == 404
