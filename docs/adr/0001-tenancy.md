# ADR 0001: Tenancy with Postgres row-level security

- **Status:** accepted
- **Date:** 2026-11-17
- **Issue:** #9 (moved from Phase 0)

## Context

RouteWise is multi-tenant from day one. Each customer company is an **org**. The data includes
customers' names, phone numbers, addresses, delivery proofs and live GPS traces. That data is
personal under the DPDP Act, and one fleet must never see another's. A missing
`WHERE org_id = ...` in one query must not be enough to leak it.

We need isolation that:

- holds even when application code has a bug,
- costs little to operate for a small team,
- works with PostGIS and TimescaleDB, both in the same Postgres.

## Decision

### One database, one schema, `org_id` on every tenant row, enforced by RLS

Every tenant table has `org_id uuid NOT NULL`, and the only table without one is `orgs`.
Foreign keys between tenant rows include the org (`(org_id, x_id) -> (org_id, id)`), so a row
can't even point at another org's row (#7). Postgres row-level security (RLS) does the
isolation:

```sql
CREATE FUNCTION app_current_org_id() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT NULLIF(current_setting('app.current_org_id', true), '')::uuid $$;

ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <t> FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON <t>
  USING      (org_id = (SELECT app_current_org_id()))
  WITH CHECK (org_id = (SELECT app_current_org_id()));
```

- **One policy covers every command:**
  - `USING` filters which rows you can SELECT, UPDATE and DELETE.
  - `WITH CHECK` rejects INSERTs into another org, and UPDATEs that move a row to another org.
- **No org set means no rows.** An unset or empty setting makes `app_current_org_id()` return
  NULL. `org_id = NULL` is never true, so you get zero rows and no writes, never "everything".
  A malformed value raises an error instead of matching nothing quietly.
- **The setting is read once per query.** The `(SELECT ...)` wrapper makes Postgres evaluate
  the function once per query instead of once per row.
- **`orgs`** uses `id` instead of `org_id`. The app can read and update only its own org.
  Creating and deleting orgs are admin actions (`python -m app.cli`).

These were rejected:

- **A schema per tenant or a database per tenant:** migrations, connection pools and
  cross-tenant operations (billing, support) all multiply with the number of tenants, and
  TimescaleDB jobs and hypertables would be duplicated per tenant.
- **App-side filtering only:** a single forgotten filter leaks data.

### How the org is chosen for each request

- **From the token, never the request.** The org comes from the access token's `org` claim,
  which is set at login from the user's row. It is never read from a body, query or header.
- **Set at the start of the transaction.** `TenantSession` (`app/auth/deps.py`) opens the
  request's transaction and runs
  `SELECT set_config('app.current_org_id', '<org>', true)` as its first statement.
- **Local to that transaction.** `true` makes the setting local to the transaction
  (`SET LOCAL`). It ends at commit or rollback, so it can't leak to the next request that gets
  the same pooled connection.
- **No org means no rows.** The plain `DbSession` sets no org. If an endpoint uses it by
  mistake, it sees no tenant rows, so the mistake fails safe.
- **Background workers** (#12) follow the same rule. A job carries its `org_id`, and the
  worker calls `set_org` at the start of each transaction.

### Database roles

| Role | Login | Attributes | Used by |
|---|---|---|---|
| `routewise_owner` | yes | owns all tables; `BYPASSRLS` | Alembic migrations, `app.cli` admin commands |
| `routewise_app` | yes | `NOSUPERUSER NOBYPASSRLS`, owns nothing; `SELECT/INSERT/UPDATE/DELETE` on tenant tables, `SELECT/UPDATE` on `orgs` | the API (`DATABASE_URL`) |
| `routewise_auth` | no | `BYPASSRLS`; column-level `SELECT` on `users` and `refresh_tokens`, and column-level `SELECT`/`UPDATE` on `jobs` and `plans` for the stale-job sweep only | owns the lookup functions and the sweep below |

- **Why the API can't be the owner.** Superusers, roles with `BYPASSRLS`, and table owners all
  skip RLS. Owners are only covered when `FORCE` is set, unless they also have `BYPASSRLS`.
  So the API must never connect as any of them.
- **FORCE is still set on every table.** It keeps a role that owns tables but lacks
  `BYPASSRLS` subject to RLS.
- **`/ready` checks the role.** It fails in prod if the API's role is a superuser, has
  `BYPASSRLS`, or owns a table.
- **Bootstrap.** Roles exist across the whole Postgres server, and creating them, granting
  `BYPASSRLS` and creating extensions all need an admin. So they live in
  `python -m app.cli db-bootstrap`, which is idempotent and runs once per environment with an
  admin URL, not in migrations. Role passwords come from `DATABASE_URL` and
  `MIGRATION_DATABASE_URL`.

### Lookups before the org is known

Login by email, OTP verification by phone, and refresh or logout by token hash all run before
there is an org. RLS would hide the row they need, so three `SECURITY DEFINER` functions, owned
by `routewise_auth`, answer one question: *which row, in which org?*

```text
auth_find_user_by_email(email)           -> TABLE(id uuid, org_id uuid)
auth_find_active_driver_by_phone(phone)  -> TABLE(id uuid, org_id uuid)
auth_find_refresh_token(token_hash)      -> TABLE(id uuid, org_id uuid)
```

- **Kept narrow.** They return ids only, never password hashes or tokens. Each pins its
  `search_path` and contains no dynamic SQL. `EXECUTE` is revoked from `PUBLIC` and granted
  only to `routewise_app`.
- **The auth role can read only what the lookups need.** It holds column-level `SELECT` on the
  few columns they match on.
- **Everything after the lookup runs under normal RLS.** `app/auth/repository.py` calls a
  lookup, sets that org for the transaction, and then does the rest normally: loading the user,
  checking the password, locking and rotating the refresh token.

### The stale-job sweep (the one cross-org write)

Optimization jobs (#12) are heartbeated by the worker. A job left `running` by a worker that
died would block its plan forever, and a worker starting up doesn't know which orgs have such
jobs. So one more `SECURITY DEFINER` function, also owned by `routewise_auth`, is the only place
where the app writes across orgs:

```text
fail_stale_jobs(stale_s, fail_queued) -> integer   -- jobs failed
```

- **What it does, and nothing else.** It sets jobs to `failed` ("worker stopped") and their
  plans from `optimizing` to `failed`:
  - `running` jobs with no job heartbeat for `stale_s` seconds;
  - `queued` jobs older than `stale_s`, only when `fail_queued` is true. The app passes true
    only when no worker has written its Redis heartbeat for `stale_s`, so jobs waiting behind a
    busy worker are never failed.
- **Narrow privileges.** `routewise_auth` holds column-level `SELECT (id, plan_id, status,
  heartbeat_at, started_at, created_at)` and `UPDATE (status, error, finished_at, updated_at)` on
  `jobs`, and `SELECT (id, status)` / `UPDATE (status, error, updated_at)` on `plans`. It can't
  read plan contents, orders or anything else.
- **Same rules as the lookups.** Pinned `search_path`, no dynamic SQL, no arguments that reach
  other tables, returns a count only; `EXECUTE` revoked from `PUBLIC` and granted only to
  `routewise_app`.
- **Who calls it.** The worker on startup, and the API before checking whether a plan already
  has an active job (`POST /v1/plans/{id}/optimize`).

### Users who belong to more than one org

**MVP:** each `users` row belongs to exactly one org. Email and phone are unique among
**active** users across all orgs (partial unique indexes `uq_users_email_active` and
`uq_users_phone_active`, migration 0004, #10). Inactive rows don't count.

- **Moving between fleets:** drivers often change fleets. Once org A deactivates a driver, org B
  can add the same phone number as a new user in B. A's old row stays, inactive, with its
  history.
- **Reactivating** a user whose email or phone is now active in another org fails with 409.
- **Login only matches active users**, for both email and OTP. A deactivated account answers
  like a wrong login. Because of the indexes, a lookup can never match two rows.
- **Still not supported:** being active in two orgs at once. A driver who works for two fleets
  at the same time needs two numbers; memberships (below) remove that limit.

**Later:** a `memberships (user_id, org_id, role)` table replaces `users.org_id` and
`users.role`.

- **Login:** if a user has more than one membership, login returns the list and the client
  picks one, or the console URL implies the org. The access token carries the chosen org and
  role, as it does today.
- **Switching org** means getting a new token pair for the other membership. There is no
  multi-org token.
- **RLS doesn't change.** It keys on the token's org. `users` becomes a global table, and its
  visibility is decided through `memberships`.

### TimescaleDB chunks

`gps_pings` is a hypertable, so its rows are stored in chunk tables in `_timescaledb_internal`.

- **The gap:** chunks don't get the hypertable's RLS policies, but they do copy its grants. A
  role that can read `gps_pings` could read every org's pings by querying a chunk directly.
- **First fix tried: revoke `USAGE` on `_timescaledb_internal` from `PUBLIC`.** It blocked
  direct chunk reads, but it broke **every** query by every non-owner role in a new connection,
  even `SELECT count(*) FROM users`, because TimescaleDB reads that schema while planning any
  query. Our first probe ran `SET ROLE` inside a session that had already loaded TimescaleDB as
  the superuser, which hid the problem. We dropped this fix.
- **What we do instead:** `revoke_app_chunk_privileges()` (migration 0003, owned by the owner)
  revokes `routewise_app`'s privileges on every chunk. Queries through the hypertable don't
  need chunk privileges, and all of these were tested as the app role in a new connection:
  reads, inserts into an existing chunk, updates, and inserts that create a new chunk. The
  function runs during the migration and every minute as a TimescaleDB job, to cover chunks
  created later.
- **What remains:** a new chunk (one a day for `gps_pings`) is directly readable by the app
  role for up to a minute, until the job runs. Exploiting that needs arbitrary SQL that names
  an internal chunk table, which the app never does.

## Consequences

- **Isolation is the database's job, and it's tested.** `api/tests/test_rls.py` checks, for
  every tenant table, as `routewise_app`, that org A can't read, update, delete or insert
  org B's rows. It also checks that no org set means no rows, and that every table with
  `org_id` has RLS forced with a policy. A new table can't pass CI without one.
- **Two database URLs.** The API connects as `routewise_app` (`DATABASE_URL`). Migrations and
  admin commands connect as `routewise_owner` (`MIGRATION_DATABASE_URL`). Cross-org work, such
  as admin tools, billing and support, runs as the owner and on purpose.
- **Writing endpoints.** New endpoints take `TenantSession`. Explicit `org_id` filters are
  still welcome as a second layer, and RLS makes a missing one harmless.
- **Hosting (#20).**
  - **AWS RDS is ruled out:** it doesn't support TimescaleDB. The host must run Postgres with
    TimescaleDB and PostGIS: Timescale Cloud (Mumbai), self-managed Postgres on EC2 or
    Lightsail (Mumbai) with our image, or Railway running our image.
  - **The admin role may not be a full superuser.** `db-bootstrap` has to work with whatever
    admin role the host provides. It needs to be able to create roles with `BYPASSRLS` and
    create the extensions. If it can't, the workaround goes in the hosting ADR. For example,
    the owner might keep table ownership and rely on `FORCE` instead of `BYPASSRLS`, with
    admin commands setting the org explicitly.
- **Performance.** Each policy adds `org_id = <constant>` to the query. Every tenant table
  already has an index that starts with `org_id`, from #7.
