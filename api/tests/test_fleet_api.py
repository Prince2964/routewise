"""Vehicles, drivers, depots and user activation (#10), end to end against Postgres + Redis."""

import random
import uuid
from dataclasses import dataclass

import pytest

from tests.apienv import PASSWORD_HASH, Env, People, error_code, seed
from tests.seed import Seed

pytestmark = pytest.mark.integration


@dataclass
class Api:
    """Calls as one signed-in user."""

    env: Env
    access: str

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {self.access}"}

    def get(self, path: str, **params):
        return self.env.client.get(path, params=params, headers=self._h())

    def post(self, path: str, body: dict):
        return self.env.client.post(path, json=body, headers=self._h())

    def patch(self, path: str, body: dict):
        return self.env.client.patch(path, json=body, headers=self._h())

    def delete(self, path: str):
        return self.env.client.delete(path, headers=self._h())


@dataclass
class Org:
    people: People
    admin: Api
    dispatcher: Api
    driver: Api
    depot: uuid.UUID


def make_org(env: Env) -> Org:
    people = seed(env.db)
    depot = Seed(env.db).depot(people.org_id)
    env.db.commit()
    return Org(
        people,
        Api(env, env.tokens(people.admin)["accessToken"]),
        Api(env, env.tokens(people.dispatcher)["accessToken"]),
        Api(env, env.driver_tokens(people.driver_phone)["accessToken"]),
        depot,
    )


@pytest.fixture
def org(env) -> Org:
    return make_org(env)


def phone() -> str:
    return f"98{random.randrange(10**8):08d}"  # typed without +91


def reg() -> str:
    return f"dl {random.randrange(1, 13)}l{random.choice('ABCDEFGH')} {random.randrange(1, 9999)}"


def detail_field(res) -> str:
    return res.json()["error"]["details"][0]["loc"][-1]


def new_vehicle(api: Api, **body):
    return api.post("/v1/vehicles", {"registrationNumber": reg(), "capacity": 200, **body})


def new_driver(api: Api, **body):
    return api.post("/v1/drivers", {"name": "Ravi Kumar", "phone": phone(), **body})


# ------------------------------------------------------------------ vehicles


def test_vehicle_crud(org) -> None:
    res = org.dispatcher.post(
        "/v1/vehicles",
        {
            "registrationNumber": " dl 1la 1120 ",
            "vehicleType": " Tata  Ace Gold ",
            "capacity": 180,
            "capacityKg": 750,
            "depotId": str(org.depot),
            "shiftStartS": 8 * 3600,
            "shiftEndS": 20 * 3600,
        },
    )
    assert res.status_code == 201, res.text
    v = res.json()
    assert v["registrationNumber"] == "DL-1LA-1120"
    assert v["registrationUnusual"] is False
    assert v["vehicleType"] == "Tata Ace Gold"
    assert (v["capacity"], v["capacityKg"]) == (180, 750)
    assert v["depot"]["id"] == str(org.depot)
    assert v["isActive"] is True and v["defaultDriver"] is None

    got = org.dispatcher.get(f"/v1/vehicles/{v['id']}")
    assert got.status_code == 200 and got.json() == v

    res = org.dispatcher.patch(f"/v1/vehicles/{v['id']}", {"capacityKg": None, "isActive": False})
    assert res.status_code == 200, res.text
    assert res.json()["capacityKg"] is None and res.json()["isActive"] is False
    assert res.json()["capacity"] == 180  # untouched

    assert org.admin.delete(f"/v1/vehicles/{v['id']}").status_code == 204
    assert org.admin.get(f"/v1/vehicles/{v['id']}").status_code == 404


def test_unusual_registration_is_accepted_and_flagged(org) -> None:
    res = new_vehicle(org.admin, registrationNumber="temp 4521 dl")
    assert res.status_code == 201, res.text
    assert res.json()["registrationNumber"] == "TEMP-4521-DL"
    assert res.json()["registrationUnusual"] is True


@pytest.mark.parametrize("bad", ["", "   ", "DL/1LA/1120", "ABCDEFG"])
def test_invalid_registration_is_rejected(org, bad) -> None:
    res = new_vehicle(org.admin, registrationNumber=bad)
    assert res.status_code == 422
    assert detail_field(res) == "registrationNumber"


def test_registration_is_unique_per_org_after_normalizing(env, org) -> None:
    assert new_vehicle(org.admin, registrationNumber="MH12AB1234").status_code == 201
    dup = new_vehicle(org.admin, registrationNumber="mh-12-ab-1234")
    assert dup.status_code == 409 and detail_field(dup) == "registrationNumber"
    other = make_org(env)
    assert new_vehicle(other.admin, registrationNumber="MH12AB1234").status_code == 201


def test_vehicle_validation(org) -> None:
    bad_shift = new_vehicle(org.admin, shiftStartS=20 * 3600, shiftEndS=8 * 3600)
    assert bad_shift.status_code == 422 and detail_field(bad_shift) == "shiftEndS"
    assert new_vehicle(org.admin, capacity=-1).status_code == 422
    v = new_vehicle(org.admin).json()
    res = org.admin.patch(f"/v1/vehicles/{v['id']}", {"capacity": None})
    assert res.status_code == 422 and detail_field(res) == "capacity"
    res = org.admin.patch(f"/v1/vehicles/{v['id']}", {"shiftEndS": 3600})  # before 08:00 start
    assert res.status_code == 422


def test_vehicle_search_and_filters(org) -> None:
    a = new_vehicle(
        org.admin, registrationNumber="DL1LA1120", vehicleType="Tata Ace Gold",
        depotId=str(org.depot),
    ).json()  # fmt: skip
    b = new_vehicle(org.admin, registrationNumber="HR26AB9999", vehicleType="Mahindra Supro").json()
    c = new_vehicle(org.admin, registrationNumber="UP16C4521", isActive=False).json()
    driver = new_driver(org.admin, name="Karan Mehta", defaultVehicleId=b["id"]).json()
    assert driver["defaultVehicle"]["id"] == b["id"]

    def ids(**params) -> set[str]:
        res = org.dispatcher.get("/v1/vehicles", **params)
        assert res.status_code == 200, res.text
        return {v["id"] for v in res.json()}

    assert ids() >= {a["id"], b["id"], c["id"]}
    assert ids(q="1la 1120") == {a["id"]}  # separators don't matter
    assert ids(q="karan") == {b["id"]}  # by default driver
    assert ids(type="Mahindra Supro") == {b["id"]}
    assert c["id"] in ids(active="false") and a["id"] not in ids(active="false")
    assert ids(depot=str(org.depot)) == {a["id"]}
    listed = {v["id"]: v for v in org.dispatcher.get("/v1/vehicles").json()}
    assert listed[b["id"]]["defaultDriver"] == {"id": driver["id"], "name": "Karan Mehta"}


def test_default_driver_link_is_one_to_one_and_moves(org) -> None:
    v1, v2 = new_vehicle(org.admin).json(), new_vehicle(org.admin).json()
    d1 = new_driver(org.admin, name="Karan", defaultVehicleId=v1["id"]).json()
    d2 = new_driver(org.admin, name="Rahul").json()

    # Vehicle form: make Rahul v1's default driver; Karan loses it.
    res = org.admin.patch(f"/v1/vehicles/{v1['id']}", {"defaultDriverId": d2["id"]})
    assert res.json()["defaultDriver"]["id"] == d2["id"]
    assert org.admin.get(f"/v1/drivers/{d1['id']}").json()["defaultVehicle"] is None

    # Driver form: give Rahul v2; v1 no longer has a default driver.
    org.admin.patch(f"/v1/drivers/{d2['id']}", {"defaultVehicleId": v2["id"]})
    assert org.admin.get(f"/v1/vehicles/{v1['id']}").json()["defaultDriver"] is None
    assert org.admin.get(f"/v1/vehicles/{v2['id']}").json()["defaultDriver"]["id"] == d2["id"]

    # Driver form: give Karan v2, taking it from Rahul.
    org.admin.patch(f"/v1/drivers/{d1['id']}", {"defaultVehicleId": v2["id"]})
    assert org.admin.get(f"/v1/drivers/{d2['id']}").json()["defaultVehicle"] is None

    # Clearing.
    res = org.admin.patch(f"/v1/vehicles/{v2['id']}", {"defaultDriverId": None})
    assert res.json()["defaultDriver"] is None


def test_vehicle_in_use_cannot_be_deleted(env, org) -> None:
    v = new_vehicle(org.admin).json()
    s = Seed(env.db)
    s.route(org.people.org_id, s.plan(org.people.org_id, org.depot), uuid.UUID(v["id"]))
    env.db.commit()
    res = org.admin.delete(f"/v1/vehicles/{v['id']}")
    assert res.status_code == 409 and error_code(res) == "in_use"


# ------------------------------------------------------------------ drivers


def test_driver_crud_creates_a_login(env, org) -> None:
    res = org.dispatcher.post(
        "/v1/drivers",
        {"name": "  Ravi   Kumar ", "phone": "+91 90000-00002", "licenceNumber": "dl-0420 1100"},
    )
    if res.status_code == 409:  # the fixed phone is taken by a parallel run; use a random one
        res = new_driver(org.dispatcher, name="Ravi Kumar", licenceNumber="dl-0420 1100")
    assert res.status_code == 201, res.text
    d = res.json()
    assert d["name"] == "Ravi Kumar"
    assert d["phone"].startswith("+91")
    assert d["licenceNumber"] == "DL-0420 1100"
    assert d["userId"] and d["isActive"] is True
    # The driver can log in with OTP straight away.
    tokens = env.driver_tokens(d["phone"])
    assert tokens["user"]["id"] == d["userId"]

    res = org.dispatcher.patch(f"/v1/drivers/{d['id']}", {"name": "Ravi K."})
    assert res.json()["name"] == "Ravi K."
    role = env.db.execute("SELECT name, role FROM users WHERE id = %s", (d["userId"],)).fetchone()
    assert role == ("Ravi K.", "driver")


def test_driver_validation_and_phone_conflicts(org) -> None:
    bad = new_driver(org.admin, phone="12345")
    assert bad.status_code == 422 and detail_field(bad) == "phone"
    assert "not a valid" in bad.json()["error"]["details"][0]["message"]
    assert new_driver(org.admin, name="  ").status_code == 422

    p = phone()
    assert new_driver(org.admin, phone=p).status_code == 201
    dup = new_driver(org.admin, phone=f"+91{p}")
    assert dup.status_code == 409 and detail_field(dup) == "phone"


def test_deactivating_a_driver_signs_them_out(env, org) -> None:
    d = new_driver(org.admin).json()
    tokens = env.driver_tokens(d["phone"])
    res = org.dispatcher.patch(f"/v1/drivers/{d['id']}", {"isActive": False})
    assert res.status_code == 200 and res.json()["isActive"] is False
    assert env.refresh(tokens["refreshToken"]).status_code == 401
    # And no new OTP login (no code is sent to an inactive driver).
    env.client.post("/v1/auth/otp/request", json={"phone": d["phone"]})
    assert (
        env.sms.last_code(d["phone"]) is None
        or env.client.post(
            "/v1/auth/otp/verify", json={"phone": d["phone"], "code": env.sms.last_code(d["phone"])}
        ).status_code
        == 401
    )


def test_changing_a_drivers_phone_signs_them_out(env, org) -> None:
    d = new_driver(org.admin).json()
    tokens = env.driver_tokens(d["phone"])
    res = org.admin.patch(f"/v1/drivers/{d['id']}", {"phone": phone()})
    assert res.status_code == 200
    assert env.refresh(tokens["refreshToken"]).status_code == 401
    # The new number works.
    assert env.driver_tokens(res.json()["phone"])["user"]["id"] == d["userId"]


def test_a_driver_can_move_between_fleets(env, org) -> None:
    p = phone()
    in_a = new_driver(org.admin, phone=p).json()
    other = make_org(env)
    # Active in A: B can't add the same phone.
    blocked = new_driver(other.admin, phone=p)
    assert blocked.status_code == 409 and detail_field(blocked) == "phone"

    # Deactivated in A: B can.
    org.admin.patch(f"/v1/drivers/{in_a['id']}", {"isActive": False})
    in_b = new_driver(other.admin, phone=p)
    assert in_b.status_code == 201, in_b.text
    assert env.driver_tokens(in_b.json()["phone"])["user"]["orgId"] == str(other.people.org_id)

    # Reactivating in A while active in B: 409.
    res = org.admin.patch(f"/v1/drivers/{in_a['id']}", {"isActive": True})
    assert res.status_code == 409 and detail_field(res) == "phone"
    res = org.admin.patch(f"/v1/users/{in_a['userId']}", {"isActive": True})
    assert res.status_code == 409


def test_driver_search_and_depot_filter(org) -> None:
    v = new_vehicle(org.admin, depotId=str(org.depot)).json()
    p = phone()
    a = new_driver(org.admin, name="Imran Khan", phone=p, defaultVehicleId=v["id"]).json()
    b = new_driver(org.admin, name="Pooja Verma", isActive=False).json()

    def ids(**params) -> set[str]:
        return {d["id"] for d in org.dispatcher.get("/v1/drivers", **params).json()}

    assert ids(q="imran") == {a["id"]}
    assert ids(q=p[-6:]) == {a["id"]}
    assert ids(active="false") >= {b["id"]} and a["id"] not in ids(active="false")
    assert ids(depot=str(org.depot)) == {a["id"]}
    got = org.dispatcher.get(f"/v1/drivers/{a['id']}").json()
    assert got["depot"]["id"] == str(org.depot)


def test_deleting_a_driver_removes_the_login(env, org) -> None:
    d = new_driver(org.admin).json()
    assert org.dispatcher.delete(f"/v1/drivers/{d['id']}").status_code == 403
    assert org.admin.delete(f"/v1/drivers/{d['id']}").status_code == 204
    gone = env.db.execute("SELECT count(*) FROM users WHERE id = %s", (d["userId"],)).fetchone()
    assert gone == (0,)


def test_driver_in_use_cannot_be_deleted(env, org) -> None:
    d = new_driver(org.admin).json()
    s = Seed(env.db)
    s.ping(org.people.org_id, f"dev-{uuid.uuid4().hex[:6]}", "2026-11-18T09:00:00+05:30",
           driver=uuid.UUID(d["id"]))  # fmt: skip
    env.db.commit()
    res = org.admin.delete(f"/v1/drivers/{d['id']}")
    assert res.status_code == 409 and error_code(res) == "in_use"


# ------------------------------------------------------------------ roles and tenancy


def test_drivers_cannot_use_fleet_endpoints(org) -> None:
    v = new_vehicle(org.admin).json()
    calls = [
        org.driver.get("/v1/vehicles"),
        org.driver.post("/v1/vehicles", {"registrationNumber": reg(), "capacity": 1}),
        org.driver.patch(f"/v1/vehicles/{v['id']}", {"capacity": 1}),
        org.driver.delete(f"/v1/vehicles/{v['id']}"),
        org.driver.get("/v1/drivers"),
        org.driver.post("/v1/drivers", {"name": "X", "phone": phone()}),
        org.driver.get("/v1/depots"),
        org.driver.patch(f"/v1/users/{org.people.driver_user_id}", {"isActive": False}),
    ]
    assert [c.status_code for c in calls] == [403] * len(calls)


def test_only_admins_delete_and_add_depots(org) -> None:
    v = new_vehicle(org.dispatcher).json()
    assert org.dispatcher.delete(f"/v1/vehicles/{v['id']}").status_code == 403
    depot = {"name": "Noida Hub", "pincode": "201301", "location": {"lat": 28.57, "lng": 77.32}}
    assert org.dispatcher.post("/v1/depots", depot).status_code == 403
    res = org.admin.post("/v1/depots", depot)
    assert res.status_code == 201, res.text
    assert res.json()["location"] == {"lat": 28.57, "lng": 77.32}
    names = [d["name"] for d in org.dispatcher.get("/v1/depots").json()]
    assert "Noida Hub" in names


def test_other_orgs_rows_are_invisible(env, org) -> None:
    v = new_vehicle(org.admin, depotId=str(org.depot)).json()
    d = new_driver(org.admin).json()
    other = make_org(env)
    for path in (f"/v1/vehicles/{v['id']}", f"/v1/drivers/{d['id']}"):
        assert other.admin.get(path).status_code == 404
        assert other.admin.patch(path, {"isActive": False}).status_code == 404
        assert other.admin.delete(path).status_code == 404
    assert v["id"] not in {x["id"] for x in other.admin.get("/v1/vehicles").json()}
    assert d["id"] not in {x["id"] for x in other.admin.get("/v1/drivers").json()}
    # Another org's depot or vehicle can't be referenced either.
    res = new_vehicle(other.admin, depotId=str(org.depot))
    assert res.status_code == 422 and detail_field(res) == "depotId"
    res = new_driver(other.admin, defaultVehicleId=v["id"])
    assert res.status_code == 422 and detail_field(res) == "defaultVehicleId"
    assert other.admin.patch(f"/v1/users/{d['userId']}", {"isActive": False}).status_code == 404


# ------------------------------------------------------------------ users


def test_deactivating_a_console_user_revokes_their_sessions(env, org) -> None:
    tokens = env.tokens(org.people.dispatcher)
    users = {u["email"]: u for u in org.admin.get("/v1/users").json()}
    target = users[org.people.dispatcher]
    res = org.admin.patch(f"/v1/users/{target['id']}", {"isActive": False})
    assert res.status_code == 200 and res.json()["isActive"] is False
    assert env.refresh(tokens["refreshToken"]).status_code == 401
    assert env.login(org.people.dispatcher).status_code == 401
    assert org.admin.patch(f"/v1/users/{target['id']}", {"isActive": True}).status_code == 200
    assert env.login(org.people.dispatcher).status_code == 200


def test_deactivating_a_driver_user_deactivates_the_driver(env, org) -> None:
    res = org.admin.patch(f"/v1/users/{org.people.driver_user_id}", {"isActive": False})
    assert res.status_code == 200
    active = env.db.execute(
        "SELECT is_active FROM drivers WHERE user_id = %s", (org.people.driver_user_id,)
    ).fetchone()
    assert active == (False,)


def test_admins_cannot_lock_the_org_out(org) -> None:
    me = {u["role"]: u for u in org.admin.get("/v1/users").json()}["org_admin"]
    res = org.admin.patch(f"/v1/users/{me['id']}", {"isActive": False})
    assert res.status_code == 409
    assert org.dispatcher.patch(f"/v1/users/{me['id']}", {"isActive": False}).status_code == 403


def test_last_active_admin_cannot_be_deactivated(env, org) -> None:
    # Admin B deactivates admin A. A's access token still works for up to 15 min, but A
    # can't use it to deactivate B, the last active admin.
    email_b = f"admin-b-{uuid.uuid4().hex[:8]}@example.com"
    env.db.execute(
        "INSERT INTO users (org_id, name, role, email, password_hash) "
        "VALUES (%s, 'Admin B', 'org_admin', %s, %s)",
        (org.people.org_id, email_b, PASSWORD_HASH),
    )
    env.db.commit()
    admin_b = Api(env, env.tokens(email_b)["accessToken"])
    ids = {u["email"]: u["id"] for u in org.admin.get("/v1/users").json()}
    assert (
        admin_b.patch(f"/v1/users/{ids[org.people.admin]}", {"isActive": False}).status_code == 200
    )
    res = org.admin.patch(f"/v1/users/{ids[email_b]}", {"isActive": False})
    assert res.status_code == 409
    assert "at least one active admin" in res.json()["error"]["message"]
