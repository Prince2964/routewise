"""Row factories for database tests. Use with an owner connection (bypasses RLS)."""

import os
import uuid

import psycopg

DELHI = "SRID=4326;POINT(77.2090 28.6139)"


class Seed:
    """Insert helpers. Each returns the new row's id."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def one(self, sql: str, *args: object) -> uuid.UUID:
        return self.conn.execute(sql, args).fetchone()[0]

    def org(self) -> uuid.UUID:
        slug = f"org-{uuid.uuid4().hex[:8]}"
        return self.one("INSERT INTO orgs (name, slug) VALUES ('Org', %s) RETURNING id", slug)

    def depot(self, org: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO depots (org_id, name, location) VALUES (%s, 'Okhla', %s) RETURNING id",
            org,
            DELHI,
        )

    def vehicle(self, org: uuid.UUID, depot: uuid.UUID | None = None) -> uuid.UUID:
        return self.one(
            "INSERT INTO vehicles (org_id, name, capacity, depot_id) "
            "VALUES (%s, 'Van', 200, %s) RETURNING id",
            org,
            depot,
        )

    def driver(self, org: uuid.UUID) -> uuid.UUID:
        return self.one("INSERT INTO drivers (org_id, name) VALUES (%s, 'Ravi') RETURNING id", org)

    def address(self, org: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO addresses (org_id, raw_text, pincode, location) "
            "VALUES (%s, 'A-12, Saket', '110017', %s) RETURNING id",
            org,
            DELHI,
        )

    def order(self, org: uuid.UUID, address: uuid.UUID, **cols: object) -> uuid.UUID:
        cols = {
            "external_ref": f"ORD-{uuid.uuid4().hex[:6]}",
            "delivery_date": "2026-11-18",
            **cols,
        }
        names = ", ".join(cols)
        marks = ", ".join(["%s"] * len(cols))
        return self.one(
            f"INSERT INTO orders (org_id, address_id, {names}) VALUES (%s, %s, {marks}) "
            "RETURNING id",
            org,
            address,
            *cols.values(),
        )

    def plan(self, org: uuid.UUID, depot: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO plans (org_id, depot_id, plan_date) VALUES (%s, %s, '2026-11-18') "
            "RETURNING id",
            org,
            depot,
        )

    def route(self, org: uuid.UUID, plan: uuid.UUID, vehicle: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO routes (org_id, plan_id, vehicle_id) VALUES (%s, %s, %s) RETURNING id",
            org,
            plan,
            vehicle,
        )

    def stop(self, org: uuid.UUID, route: uuid.UUID, order: uuid.UUID, seq: int) -> uuid.UUID:
        return self.one(
            "INSERT INTO route_stops (org_id, route_id, order_id, sequence) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            org,
            route,
            order,
            seq,
        )

    def user(self, org: uuid.UUID, role: str = "dispatcher") -> uuid.UUID:
        tag = uuid.uuid4().hex[:10]
        email, phone = (None, f"+9197{int(tag[:8], 16) % 10**8:08d}") if role == "driver" else (
            f"{tag}@example.com", None)  # fmt: skip
        return self.one(
            "INSERT INTO users (org_id, name, role, email, phone) "
            "VALUES (%s, 'U', %s, %s, %s) RETURNING id",
            org, role, email, phone,
        )  # fmt: skip

    def pod(self, org: uuid.UUID, stop: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO pod (org_id, route_stop_id, outcome, captured_at, code_status) "
            "VALUES (%s, %s, 'delivered', now(), 'not_sent') RETURNING id",
            org, stop,
        )  # fmt: skip

    def refresh_token(self, org: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO refresh_tokens (org_id, user_id, family_id, token_hash, expires_at) "
            "VALUES (%s, %s, gen_random_uuid(), %s, now() + interval '1 day') RETURNING id",
            org, user, os.urandom(32),
        )  # fmt: skip

    def ping(
        self, org: uuid.UUID, device: str, at: str, driver: uuid.UUID | None = None,
        vehicle: uuid.UUID | None = None,
    ) -> None:  # fmt: skip
        self.conn.execute(
            "INSERT INTO gps_pings (org_id, device_id, time, driver_id, vehicle_id, location) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (org, device, at, driver, vehicle, DELHI),
        )

    def import_job(self, org: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO import_jobs (org_id, filename, file_kind, expires_at) "
            "VALUES (%s, 'orders.csv', 'csv', now() + interval '1 day') RETURNING id",
            org,
        )

    def import_row(self, org: uuid.UUID, job: uuid.UUID) -> uuid.UUID:
        self.conn.execute(
            "INSERT INTO import_rows (org_id, job_id, row_number, cells) "
            "VALUES (%s, %s, 2, '[\"A-12, Saket\"]')",
            (org, job),
        )
        return job

    def import_mapping(self, org: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO import_mappings (org_id, fingerprint, mapping) "
            "VALUES (%s, %s, '{\"address\": 0}') RETURNING id",
            org,
            uuid.uuid4().hex,
        )

    def geocode_usage(self, org: uuid.UUID) -> str:
        provider = f"p-{uuid.uuid4().hex[:8]}"
        self.conn.execute(
            "INSERT INTO geocode_usage (org_id, day, provider, calls) VALUES (%s, %s, %s, 1)",
            (org, "2026-11-19", provider),
        )
        return provider

    def job(self, org: uuid.UUID, plan: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO jobs (org_id, kind, plan_id, status) "
            "VALUES (%s, 'optimize_plan', %s, 'done') RETURNING id",
            org, plan,
        )  # fmt: skip

    def delivery_code(self, org: uuid.UUID, stop: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO delivery_codes (org_id, route_stop_id, code_hash) "
            "VALUES (%s, %s, %s) RETURNING id",
            org, stop, os.urandom(32),
        )  # fmt: skip

    def tracking_link(self, org: uuid.UUID, stop: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO tracking_links (org_id, route_stop_id, token_hash, expires_at) "
            "VALUES (%s, %s, %s, now() + interval '1 day') RETURNING id",
            org, stop, os.urandom(32),
        )  # fmt: skip

    def driver_action(self, org: uuid.UUID, route: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO driver_actions (org_id, client_action_id, kind, route_id, happened_at, "
            "status_code, response) VALUES (%s, gen_random_uuid(), 'start_route', %s, now(), "
            "200, '{}') RETURNING id",
            org, route,
        )  # fmt: skip

    def order_event(self, org: uuid.UUID, order: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO order_events (org_id, order_id, kind, from_status, from_date) "
            "VALUES (%s, %s, 'cancelled', 'carried_over', current_date) RETURNING id",
            org, order,
        )  # fmt: skip

    def plan_event(self, org: uuid.UUID, plan: uuid.UUID) -> uuid.UUID:
        return self.one(
            "INSERT INTO plan_events (org_id, plan_id, kind, version) "
            "VALUES (%s, %s, 'optimize', 2) RETURNING id",
            org, plan,
        )  # fmt: skip

    def plan_unserved(self, org: uuid.UUID, plan: uuid.UUID, order: uuid.UUID) -> uuid.UUID:
        self.conn.execute(
            "INSERT INTO plan_unserved (org_id, plan_id, order_id, reason) "
            "VALUES (%s, %s, %s, 'no_room')",
            (org, plan, order),
        )
        return plan
