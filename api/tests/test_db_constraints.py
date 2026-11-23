"""Behaviour of constraints, defaults and triggers. Each test runs in a rolled-back transaction."""

import psycopg
import pytest
from psycopg import errors

from tests.seed import DELHI, Seed

pytestmark = pytest.mark.integration


@pytest.fixture
def seed(db) -> Seed:
    return Seed(db)


def rejects(conn: psycopg.Connection, error: type[Exception], sql: str, *args: object) -> None:
    """Assert `sql` fails with `error`, inside a savepoint so the test can continue."""
    with pytest.raises(error), conn.transaction():
        conn.execute(sql, args)


# ------------------------------------------------------------------ defaults and triggers


def test_ids_and_timestamps_default(db, seed) -> None:
    org = seed.org()
    row = db.execute("SELECT timezone, created_at, updated_at FROM orgs WHERE id = %s", (org,))
    timezone, created, updated = row.fetchone()
    assert timezone == "Asia/Kolkata"
    assert created is not None and created == updated


def test_updated_at_trigger(db, seed) -> None:
    org = seed.org()
    db.execute("UPDATE orgs SET updated_at = '2000-01-01' WHERE id = %s", (org,))
    # The trigger overrides any value written; it is always the transaction's now().
    stamp = db.execute("SELECT updated_at::date FROM orgs WHERE id = %s", (org,)).fetchone()[0]
    assert str(stamp) != "2000-01-01"


# ------------------------------------------------------------------ same-org foreign keys


def test_rows_cannot_reference_another_orgs_rows(db, seed) -> None:
    org_a, org_b = seed.org(), seed.org()
    address_a, depot_a = seed.address(org_a), seed.depot(org_a)
    rejects(
        db,
        errors.ForeignKeyViolation,
        "INSERT INTO orders (org_id, address_id, external_ref, delivery_date) "
        "VALUES (%s, %s, 'X', '2026-11-18')",
        org_b,
        address_a,
    )
    rejects(
        db,
        errors.ForeignKeyViolation,
        "INSERT INTO vehicles (org_id, name, capacity, depot_id) VALUES (%s, 'V', 1, %s)",
        org_b,
        depot_a,
    )


def test_deleting_a_plan_unlinks_orders_and_removes_its_routes(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    plan = seed.plan(org, depot)
    order = seed.order(org, seed.address(org), plan_id=plan)
    route = seed.route(org, plan, seed.vehicle(org, depot))
    seed.stop(org, route, order, 1)

    db.execute("DELETE FROM plans WHERE id = %s", (plan,))
    # SET NULL (plan_id) clears only plan_id; org_id stays.
    assert db.execute("SELECT org_id, plan_id FROM orders WHERE id = %s", (order,)).fetchone() == (
        org,
        None,
    )
    assert db.execute("SELECT count(*) FROM routes WHERE plan_id = %s", (plan,)).fetchone() == (0,)
    stops = db.execute("SELECT count(*) FROM route_stops WHERE route_id = %s", (route,))
    assert stops.fetchone() == (0,)


def test_deleting_a_depot_unassigns_vehicles(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    vehicle = seed.vehicle(org, depot)
    db.execute("DELETE FROM depots WHERE id = %s", (depot,))
    row = db.execute("SELECT org_id, depot_id FROM vehicles WHERE id = %s", (vehicle,)).fetchone()
    assert row == (org, None)


# ------------------------------------------------------------------ orders


@pytest.mark.parametrize(
    "start, end",
    [(3600, None), (None, 3600), (7200, 3600), (-1, 3600), (3600, 86_401)],
)
def test_invalid_time_windows_are_rejected(db, seed, start, end) -> None:
    org = seed.org()
    with pytest.raises(errors.CheckViolation), db.transaction():
        seed.order(org, seed.address(org), time_window_start_s=start, time_window_end_s=end)


def test_valid_time_window_and_cod_defaults(db, seed) -> None:
    org = seed.org()
    order = seed.order(org, seed.address(org), time_window_start_s=32400, time_window_end_s=39600)
    row = db.execute("SELECT cod_amount_paise, status FROM orders WHERE id = %s", (order,))
    assert row.fetchone() == (0, "pending")


def test_cod_amount_cannot_be_negative(db, seed) -> None:
    org = seed.org()
    with pytest.raises(errors.CheckViolation), db.transaction():
        seed.order(org, seed.address(org), cod_amount_paise=-1)


def test_cod_amount_is_bigint_paise(db, seed) -> None:
    org = seed.org()
    crore = 10_000_000 * 100  # ₹1 crore in paise, beyond int4
    order = seed.order(org, seed.address(org), cod_amount_paise=crore * 3)
    row = db.execute("SELECT cod_amount_paise FROM orders WHERE id = %s", (order,)).fetchone()
    assert row == (crore * 3,)


def test_order_status_is_checked(db, seed) -> None:
    org = seed.org()
    with pytest.raises(errors.CheckViolation), db.transaction():
        seed.order(org, seed.address(org), status="lost")


def test_external_ref_is_unique_per_org(db, seed) -> None:
    org_a, org_b = seed.org(), seed.org()
    seed.order(org_a, seed.address(org_a), external_ref="ORD-1")
    seed.order(org_b, seed.address(org_b), external_ref="ORD-1")  # other org: fine
    with pytest.raises(errors.UniqueViolation), db.transaction():
        seed.order(org_a, seed.address(org_a), external_ref="ORD-1")


# ------------------------------------------------------------------ route stops and POD


def test_stops_can_swap_sequence_inside_a_transaction(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    route = seed.route(org, seed.plan(org, depot), seed.vehicle(org, depot))
    address = seed.address(org)
    a = seed.stop(org, route, seed.order(org, address), 1)
    b = seed.stop(org, route, seed.order(org, address), 2)

    db.execute("UPDATE route_stops SET sequence = 2 WHERE id = %s", (a,))
    db.execute("UPDATE route_stops SET sequence = 1 WHERE id = %s", (b,))
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")  # checks the deferred unique constraint now

    db.execute("SET CONSTRAINTS ALL DEFERRED")
    db.execute("UPDATE route_stops SET sequence = 1 WHERE id = %s", (a,))  # duplicate
    rejects(db, errors.UniqueViolation, "SET CONSTRAINTS ALL IMMEDIATE")


def test_a_stop_with_proof_of_delivery_cannot_be_deleted(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    route = seed.route(org, seed.plan(org, depot), seed.vehicle(org, depot))
    stop = seed.stop(org, route, seed.order(org, seed.address(org)), 1)
    db.execute(
        "INSERT INTO pod (org_id, route_stop_id, outcome, captured_at, cod_collected_paise, "
        "code_status) VALUES (%s, %s, 'delivered', now(), 49900, 'verified')",
        (org, stop),
    )
    rejects(db, errors.ForeignKeyViolation, "DELETE FROM route_stops WHERE id = %s", stop)


def test_failed_pod_needs_a_reason_and_cod_cannot_be_negative(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    route = seed.route(org, seed.plan(org, depot), seed.vehicle(org, depot))
    stop = seed.stop(org, route, seed.order(org, seed.address(org)), 1)
    sql = (
        "INSERT INTO pod (org_id, route_stop_id, outcome, failure_reason, cod_collected_paise, "
        "captured_at, code_status) VALUES (%s, %s, %s, %s, %s, now(), %s)"
    )
    rejects(db, errors.CheckViolation, sql, org, stop, "failed", None, None, None)
    rejects(db, errors.CheckViolation, sql, org, stop, "delivered", None, -100, "verified")
    db.execute(sql, (org, stop, "failed", "customer_not_available", None, None))


def test_only_a_delivery_has_a_code_status(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    route = seed.route(org, seed.plan(org, depot), seed.vehicle(org, depot))
    stop = seed.stop(org, route, seed.order(org, seed.address(org)), 1)
    sql = (
        "INSERT INTO pod (org_id, route_stop_id, outcome, failure_reason, captured_at, "
        "code_status) VALUES (%s, %s, %s, %s, now(), %s)"
    )
    rejects(db, errors.CheckViolation, sql, org, stop, "delivered", None, None)
    rejects(db, errors.CheckViolation, sql, org, stop, "delivered", None, "maybe")
    rejects(db, errors.CheckViolation, sql, org, stop, "failed", "refused", "verified")
    db.execute(sql, (org, stop, "delivered", None, "unverified"))


def test_a_delivery_code_is_only_ever_a_hash(db, seed) -> None:
    org = seed.org()
    depot = seed.depot(org)
    route = seed.route(org, seed.plan(org, depot), seed.vehicle(org, depot))
    stop = seed.stop(org, route, seed.order(org, seed.address(org)), 1)
    sql = "INSERT INTO delivery_codes (org_id, route_stop_id, code_hash) VALUES (%s, %s, %s)"
    rejects(db, errors.CheckViolation, sql, org, stop, b"1234")  # not a 32-byte HMAC
    db.execute(sql, (org, stop, b"x" * 32))
    db.execute("DELETE FROM route_stops WHERE id = %s", (stop,))  # goes with its stop
    assert (
        db.execute(
            "SELECT count(*) FROM delivery_codes WHERE route_stop_id = %s", (stop,)
        ).fetchone()[0]
        == 0
    )


# ------------------------------------------------------------------ users


def test_user_contact_rules(db, seed) -> None:
    org = seed.org()
    sql = "INSERT INTO users (org_id, name, role, email, phone) VALUES (%s, 'U', %s, %s, %s)"
    rejects(db, errors.CheckViolation, sql, org, "dispatcher", None, None)  # neither
    rejects(db, errors.CheckViolation, sql, org, "dispatcher", "Ops@Example.com", None)
    rejects(db, errors.CheckViolation, sql, org, "driver", None, "9876543210")  # not E.164
    rejects(db, errors.CheckViolation, sql, org, "superuser", "a@example.com", None)
    db.execute(sql, (org, "dispatcher", "ops@example.com", None))
    db.execute(sql, (org, "driver", None, "+919876543210"))
    # Unique among active users, across orgs (#10).
    other = seed.org()
    rejects(db, errors.UniqueViolation, sql, other, "driver", None, "+919876543210")
    rejects(db, errors.UniqueViolation, sql, other, "dispatcher", "ops@example.com", None)


def test_inactive_users_free_their_email_and_phone(db, seed) -> None:
    a, b = seed.org(), seed.org()
    sql = (
        "INSERT INTO users (org_id, name, role, email, phone, is_active) "
        "VALUES (%s, 'U', %s, %s, %s, %s) RETURNING id"
    )
    phone, email = "+919812345678", "moved@example.com"
    old_driver = db.execute(sql, (a, "driver", None, phone, False)).fetchone()[0]
    db.execute(sql, (a, "dispatcher", email, None, False))
    db.execute(sql, (b, "driver", None, phone, True))  # same phone, other org: fine
    db.execute(sql, (b, "dispatcher", email, None, True))
    db.execute(sql, (a, "driver", None, phone, False))  # any number of inactive copies
    # Reactivating the old row while the phone is active in org B fails.
    rejects(
        db, errors.UniqueViolation, "UPDATE users SET is_active = true WHERE id = %s", old_driver
    )


def test_driver_phone_and_default_vehicle_rules(db, seed) -> None:
    org = seed.org()
    vehicle = seed.vehicle(org)
    sql = (
        "INSERT INTO drivers (org_id, name, phone, default_vehicle_id, is_active) "
        "VALUES (%s, 'D', %s, %s, %s)"
    )
    db.execute(sql, (org, "+919811111111", vehicle, True))
    rejects(db, errors.UniqueViolation, sql, org, "+919811111111", None, True)
    db.execute(sql, (org, "+919811111111", None, False))  # inactive duplicate is fine
    db.execute(sql, (seed.org(), "+919811111111", None, True))  # other org is fine
    rejects(db, errors.UniqueViolation, sql, org, "+919822222222", vehicle, True)


# ------------------------------------------------------------------ gps pings


def test_gps_pings(db, seed) -> None:
    org = seed.org()
    driver, vehicle = seed.driver(org), seed.vehicle(org)
    sql = (
        "INSERT INTO gps_pings (org_id, device_id, time, driver_id, vehicle_id, location) "
        "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
    )
    at = "2026-11-18T09:00:00+05:30"
    db.execute(sql, (org, "app-install-1", at, driver, None, DELHI))
    db.execute(sql, (org, "app-install-1", at, driver, None, DELHI))  # replayed: ignored
    db.execute(sql, (org, "imei-356938035643809", at, None, vehicle, DELHI))  # hardware GPS
    count = db.execute("SELECT count(*) FROM gps_pings WHERE org_id = %s", (org,)).fetchone()
    assert count == (2,)
    rejects(db, errors.CheckViolation, sql, org, "app-install-2", at, None, None, DELHI)
    rejects(db, errors.NotNullViolation, sql, org, None, at, driver, None, DELHI)
