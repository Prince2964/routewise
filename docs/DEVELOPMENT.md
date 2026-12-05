# Developing RouteWise

How to run, seed and work on RouteWise locally. For what the project is, see the
[README](../README.md); for conventions, see [CLAUDE.md](../CLAUDE.md).

## Layout

| Path | What | Stack |
|---|---|---|
| `apps/web` | Planner / dispatcher console | Next.js, TypeScript, Tailwind CSS v4, shadcn/ui |
| `apps/driver` | Driver mobile app | Expo (React Native), expo-router |
| `api` | HTTP API and background worker | FastAPI, Python 3.12, SQLAlchemy + GeoAlchemy2, arq |
| `optimizer` | Route optimization library | Python 3.12, Google OR-Tools |
| `packages/shared` | Shared TypeScript domain types | TypeScript |
| `infra` | Local backing services and dev scripts | Docker Compose: PostGIS + TimescaleDB, Redis, OSRM, SeaweedFS |

The JS/TS workspaces (`apps/*`, `packages/*`) are managed by pnpm and Turborepo.
The Python projects (`api`, `optimizer`) are standalone and each has its own virtualenv.

## Prerequisites

- Node.js 20+ and pnpm (`corepack enable`)
- Python 3.12
- Docker Desktop

## Getting started

```sh
cp .env.example .env
pnpm install

# Backing services. OSRM needs Delhi NCR map data first (~3 min, see infra/osrm/README.md)
pnpm osrm:prepare
pnpm infra:up

# Web + driver apps
pnpm dev
```

API:

```sh
cd api
python -m venv .venv
.venv/Scripts/activate        # Windows; use `source .venv/bin/activate` on macOS/Linux
pip install -e ../optimizer   # the solver library the API uses (not on PyPI)
pip install -e ".[dev]"
# Once per machine (and after `pnpm infra:up` on a fresh volume): roles, database, extensions
python -m app.cli db-bootstrap --admin-url postgresql://routewise:routewise@localhost:5432/postgres
alembic upgrade head          # create / update the schema (as routewise_owner)
python -m app.cli load-pincodes   # pincode centroids (data/pincodes.csv.gz, see "Data sources")
python -m app.cli create-org --name "Demo" --slug demo --admin-name Asha --admin-email asha@demo.test
python -m app.cli create-user --org demo --role driver --name Ravi --phone 9000000001
python -m app --reload       # http://localhost:8000/docs
python -m app.worker         # background jobs (orders imports), in a second terminal
pytest
```

Optimizer:

```sh
cd optimizer
python -m venv .venv
.venv/Scripts/activate
pip install -e ".[dev]"
pytest
```

## Running a demo

A ready-to-plan org: "Demo Logistics" with the Okhla depot, 10 vans, 10 drivers and the 200
orders of the Delhi NCR benchmark (pins come from the dataset, so nothing is geocoded), all
for today. Names and phone numbers are invented.

```sh
pnpm infra:up                 # Postgres, Redis, OSRM, S3 (run `pnpm osrm:prepare` once first)
cd api
alembic upgrade head
python -m app.cli storage-bootstrap             # the delivery-photo bucket (once)
python -m app.cli seed-demo --password-stdin    # type the admin password, then Enter
python -m app                 # API, http://localhost:8000
python -m app.worker          # optimizer jobs, in a second terminal
cd .. && pnpm dev             # web, http://localhost:3000, in a third terminal
```

Sign in as `demo-admin@demo-logistics.test`, open **Route Planner** and press **Optimize**.

**All of it in one command** (Windows or PowerShell 7): `pnpm dev:up` stops any API, worker or
web process of this repo that is still running (also ones started by hand: an old one keeps
serving old code), starts Docker and the services, migrates, starts the worker, the API (on
0.0.0.0, for a phone on the LAN) and the web app with logs in `.dev/logs/`, checks that the API
and the worker run this checkout's commit, and publishes today's demo plan unless today
already has one (`seed-demo --publish --if-no-plan`, so a route you're testing survives). It
warns when `EXPO_PUBLIC_API_URL` or `S3_PUBLIC_URL` don't point at this machine's LAN address.
Then start Expo for the phone with `pnpm --filter @routewise/driver dev`. `pnpm dev:down` stops it
all (`-KeepInfra` leaves Docker running); the data stays. The logs in `.dev/` (git-ignored)
contain OTPs and delivery codes from the console SMS sender: don't share them.

Which code is running: `GET /health` and the API's `startup` and worker's `worker startup` log
lines carry `commit` (`78f5d21`, `-dirty` with uncommitted changes; images get it from the
`GIT_COMMIT` build arg).

For the driver app, `python -m app.cli seed-demo --publish` also optimizes and publishes
today's plan, the way a dispatcher would (no worker needed; about 30 s with OSRM). Every van's
default driver gets its route, and Suresh Yadav (`9000021002`) always has one. It replaces all
earlier demo plans, published ones too, so all 200 orders come back for today. See
[apps/driver/README.md](../apps/driver/README.md) to try it on a phone.

- Run `seed-demo` again at any time (for example the next morning) to refresh it: the same
  depot, vans and drivers, and a fresh set of orders for today. The previous set of demo
  orders (from any day) and their unpublished plans are deleted; published plans and their
  orders stay. `--date 2026-11-20` seeds another day, and
  `--password-stdin` resets the password.
- "₹ saved" uses the org's running cost per km (default ₹8). Change it with
  `python -m app.cli set-cost-per-km --org demo-logistics --rupees 9.5`.
- Without OSRM the plan still works, with straight-line distances and a warning.

### A van on the live map without a phone

`python -m app.cli simulate-trip` (in `api/`, dev only: it refuses unless `APP_ENV=dev`)
drives one of today's published demo routes as if its driver had started it. It starts the
route if needed, then sends a ping every 10 s moving along the route's road path through its
stops at 25 km/h, through the same code as the app's pings. Open **Live Ops** to watch the
van. By default it picks the route with the most stops in Gurugram, never Suresh Yadav's (that's
the real test phone).

- `--speedup 10`: ten times the distance per ping, to see a whole route in a few minutes.
- `--driver "Sunil Rawat"`: another demo driver's route.
- `--max-pings 30`, or Ctrl+C: stop. The route stays in progress. `seed-demo --publish` gives
  a fresh plan.

It sends no texts to customers (Start route from the app would queue delivery codes).

### Demo login for Google Play review

Play reviewers can't receive our SMS, so the driver app has a demo login: one phone number
that signs in with a fixed code, with no SMS sent. It only works for a driver in a demo org
(`orgs.is_demo`, which only `seed-demo` sets, so only invented data), and it's off unless both
variables are set:

```sh
DEMO_LOGIN_PHONE=+919000021001   # Ravi Kumar, the demo org's first driver
DEMO_LOGIN_CODE=<6 digits>       # pick one per review; never commit it
PLAY_REVIEW_BUILD=true           # prod only: the API refuses demo login without it
```

The same phone in any other org gets a normal SMS code, and the fixed code doesn't work there.
The demo org never sends real SMS: its other drivers' codes always go to the API log (the
console sender), even when a real SMS provider is configured.
The code is never logged. Publish a plan for the demo org first so the reviewer sees a route.
Turn it off after the review by clearing both variables.

**Play Console, App access, reviewer notes:**

> The app is for delivery drivers, who sign in with their phone number and a one-time code.
> Use phone number 9000021001 and code `<the code>`; no SMS is sent to this number. All
> customers, addresses and phone numbers in this demo account are invented.

## Ports

| Service | Port |
|---|---|
| Web | 3000 |
| API | 8000 |
| Expo dev server | 8081 |
| PostGIS | 5432 |
| Redis | 6379 |
| OSRM | 5000 |

## Data sources

**Pincode centroids** (`api/data/pincodes.csv.gz`), used for the pincode fallback pin when an
address can't be geocoded: derived from the [GeoNames](https://www.geonames.org/) postal code
data for India ([download.geonames.org/export/zip](https://download.geonames.org/export/zip/)),
licensed under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).
We aggregated it to one centroid per pincode (the median of its places' coordinates) with the
most common district and state. GeoNames provides the data "as is", without any warranty of
accuracy. Some centroids are several kilometres off, which is why fallback pins are always
marked approximate. To rebuild it, or to switch to another source such as the India Post
directory, see `api/app/pincodes.py` (`python -m app.cli aggregate-pincodes --help`).

## Adding shadcn/ui components

```sh
cd apps/web
pnpm dlx shadcn@latest add card dialog table
```
