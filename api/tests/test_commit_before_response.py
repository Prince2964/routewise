"""A write is committed before its response is sent (#57).

TestClient waits for the whole ASGI app to finish, so it can't show this: a real server hands
the client the response as soon as its last byte is sent, and anything the app does after that
(such as a yield dependency's exit code) happens while the client is already making its next
request. `EarlyResponses` serves the app that way, and holds the app there until the test
ends, so "after the response" is always later than the client's next read.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from tests.apienv import Env
from tests.test_orders_api import Api
from tests.test_plan_edits import edit, ok, optimized, order_ids, route, two_routes
from tests.test_plan_publish import staffed, todays
from tests.test_plans_api import plans_env, plans_org

pytestmark = pytest.mark.integration


@pytest.fixture
def env(make_env) -> Env:
    return plans_env(make_env)


@pytest.fixture
def org(env):
    return plans_org(env)


class EarlyResponses:
    """ASGI wrapper: returns once the response is sent; the app's remaining work waits for
    `finish()`."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.finished = anyio.Event()
        self.running: list[asyncio.Future] = []

    async def __call__(self, scope, receive, send) -> None:
        sent = anyio.Event()

        async def send_then_wait(message) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                sent.set()
                await self.finished.wait()

        async def run() -> None:
            try:
                await self.app(scope, receive, send_then_wait)
            finally:
                sent.set()

        self.running.append(asyncio.ensure_future(run()))
        await sent.wait()

    async def finish(self) -> None:
        self.finished.set()
        await asyncio.gather(*self.running, return_exceptions=True)


def served_early(env: Env, api: Api, steps: Callable[[httpx.AsyncClient], Awaitable[Any]]):
    """Run `steps(client)` on the app's event loop, with a client served by EarlyResponses."""

    async def main():
        server = EarlyResponses(env.client.app)
        transport = httpx.ASGITransport(server, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=api.h
        ) as client:
            try:
                return await steps(client)
            finally:
                await server.finish()

    return env.client.portal.call(main)


async def read(send: Awaitable[httpx.Response]) -> httpx.Response:
    """The next request. It must not wait for the previous write's transaction."""
    with anyio.move_on_after(5) as waited:
        return await send
    assert not waited.cancelled_caught, "the read waited for the write's uncommitted transaction"
    raise AssertionError("unreachable")


def test_an_edit_is_saved_before_its_response(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, b = two_routes(p)
    moved = order_ids(a)[0]

    async def steps(c: httpx.AsyncClient):
        body = {"version": p["version"], "orderId": moved, "toRouteId": b["id"], "toIndex": 0}
        res = await c.post(f"/v1/plans/{p['id']}/edits", json=body)
        return res, await read(c.get(f"/v1/plans/{p['id']}"))

    res, after = served_early(env, api, steps)
    assert ok(res)["version"] == p["version"] + 1
    assert ok(after)["version"] == p["version"] + 1
    assert order_ids(route(after.json(), b["id"]))[0] == moved


def test_an_undo_is_saved_before_its_response(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, b = two_routes(p)
    moved = order_ids(a)[0]
    edited = ok(edit(api, p, moved, b["id"]))

    async def steps(c: httpx.AsyncClient):
        res = await c.post(f"/v1/plans/{p['id']}/undo", json={"version": edited["version"]})
        return res, await read(c.get(f"/v1/plans/{p['id']}"))

    res, after = served_early(env, api, steps)
    assert ok(res)["version"] == edited["version"] + 1
    assert ok(after)["version"] == edited["version"] + 1
    assert order_ids(route(after.json(), a["id"])) == order_ids(a)


def test_a_publish_is_saved_before_its_response(env, org) -> None:
    people, depot, _vans, api = org
    p = staffed(env, people, api, todays(env, api, depot))

    async def steps(c: httpx.AsyncClient):
        body = {"version": p["version"], "acceptViolations": True}
        res = await c.post(f"/v1/plans/{p['id']}/publish", json=body)
        return res, await read(c.get(f"/v1/plans/{p['id']}"))

    res, after = served_early(env, api, steps)
    assert ok(res)["status"] == "published"
    assert ok(after)["status"] == "published"
    assert after.json()["version"] == res.json()["version"]


def test_a_logout_is_saved_before_its_response(env, org) -> None:
    """The pre-org DbSession (auth endpoints) too: the refresh token is revoked by then."""
    people, _depot, _vans, api = org
    tokens = env.tokens(people.dispatcher)

    async def steps(c: httpx.AsyncClient):
        body = {"refreshToken": tokens["refreshToken"]}
        res = await c.post("/v1/auth/logout", json=body)
        return res, await read(c.post("/v1/auth/refresh", json=body))

    res, refreshed = served_early(env, api, steps)
    assert res.status_code == 204
    assert refreshed.status_code == 401, refreshed.text


def test_a_failed_commit_is_an_error_not_200(env, org) -> None:
    _people, depot, _vans, api = org
    p = optimized(api, depot)
    a, b = two_routes(p)
    failed: list[bool] = []

    def fail_once(_session) -> None:
        if not failed:
            failed.append(True)
            raise RuntimeError("commit failed (test)")

    async def steps(c: httpx.AsyncClient):
        body = {"version": p["version"], "orderId": order_ids(a)[0], "toRouteId": b["id"],
                "toIndex": 0}  # fmt: skip
        event.listen(Session, "before_commit", fail_once)
        try:
            return await c.post(f"/v1/plans/{p['id']}/edits", json=body)
        finally:
            event.remove(Session, "before_commit", fail_once)

    res = served_early(env, api, steps)
    assert res.status_code == 500, res.text
    assert res.json()["error"]["code"] == "internal_error"
    assert api.get(f"/v1/plans/{p['id']}").json()["version"] == p["version"]  # nothing saved
