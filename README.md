# RouteWise

[![CI](https://github.com/Prince2964/routewise/actions/workflows/ci.yml/badge.svg)](https://github.com/Prince2964/routewise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Route planning and dispatch for last-mile delivery in India.** A dispatcher uploads the
day's orders, RouteWise geocodes the messy addresses and plans routes for the fleet with
Google OR-Tools on real road distances, and drivers run their routes from an offline-first
Android app with proof of delivery and live location sharing.

![Route Planner: 200 orders planned onto 9 vans across Delhi NCR](docs/screenshots/route-planner.png)

<sub>The Route Planner with the demo dataset: 200 orders across Delhi NCR planned onto 9 vans
from one depot. 33% fewer km than nearest-neighbour planning, every order served, one van
fewer. All names, phones and addresses in the demo are invented.</sub>

## What it does

**For the dispatcher (web console)**
- **Import orders** from CSV or Excel exactly as a shipping system exports them: columns are
  matched automatically ("Mobile No.", "Consignee", "Amount to Collect (Rs)"), and every bad
  cell is reported by row, like a spreadsheet.
- **Geocode Indian addresses** through the org's address book, a shared cache and a provider,
  falling back to pincode centroids. Uncertain pins are flagged for review and can be moved by
  hand.
- **Optimize** the day's plan: capacity, delivery windows, driver shifts and real road
  distances from a self-hosted OSRM. Routes come out compact (one van, one area) and the
  same input always gives the same plan.
- **Edit and publish:** move stops between routes, undo, see time-window violations, and
  publish to drivers. Published plans show each driver's progress.

**For the driver (Android app)**
- Today's route and stops, with Google Maps navigation and English / Hindi text.
- Delivered (photo, customer code, cash collected) or "couldn't deliver" with a reason.
  Everything is saved on the phone first and synced when there's signal, so a driver never
  waits on the network.
- End of day: delivery counts and the cash to hand in.
- Location sharing while a route is running (a foreground service, "while using the app"
  permission only), batched and buffered offline.

| Drivers | Vehicles |
|---|---|
| ![Drivers](docs/screenshots/drivers.png) | ![Vehicles](docs/screenshots/vehicles.png) |

## Architecture

```mermaid
flowchart LR
  subgraph Clients
    W["Web console<br/>Next.js (server-side session)"]
    D["Driver app<br/>Expo / React Native<br/>SQLite outbox"]
  end

  subgraph Backend
    A["API<br/>FastAPI"]
    K["Worker<br/>arq: optimize, import, SMS"]
    O["optimizer<br/>OR-Tools CVRPTW"]
  end

  subgraph Data
    P[("Postgres 16<br/>PostGIS + TimescaleDB<br/>row-level security")]
    R[("Redis<br/>jobs, pub/sub")]
    S[("S3<br/>delivery photos")]
    M["OSRM<br/>road distances"]
  end

  W -- "REST (httpOnly cookies, BFF)" --> A
  W -. "WebSocket (single-use ticket)" .-> A
  D -- "REST + JWT, idempotent actions" --> A
  D -- "presigned upload" --> S
  A --> P
  A --> R
  R --> K
  K --> O
  K --> M
  K --> P
  A -- "live positions" --> R
```

- **Multi-tenant from day one.** Every tenant table has `org_id`, and Postgres row-level
  security filters every query by the org in the access token. A test fails if a new table
  forgets its policy. ([ADR 0001](docs/adr/0001-tenancy.md))
- **The solver is a plain library.** `optimizer/` has no web framework and no I/O except an
  injected OSRM fetch. Every solution is re-checked independently (`check_solution`), and the
  search is deterministic: same orders, same routes.
- **Offline-first driver app.** Actions go into a SQLite outbox with a client-generated ID,
  so resends are safe; one stuck action holds up only its own stop.
- **Privacy by default.** Customer delivery codes are stored only as an HMAC and never reach
  the driver or the logs; delivery photos are deleted after a retention period; staged
  import rows are never logged.
- **The browser never holds a token.** The console is a backend-for-frontend: Next.js route
  handlers keep tokens in httpOnly cookies, and the live map gets a 30-second single-use
  WebSocket ticket. ([ADR 0003](docs/adr/0003-live-websocket-auth.md))

## Tech stack

| Area | Choice |
|---|---|
| Web console | Next.js (App Router), TypeScript, Tailwind CSS v4, shadcn/ui, MapLibre |
| Driver app | Expo SDK 58, React Native, expo-router, expo-sqlite, expo-location |
| API | FastAPI, Python 3.12, SQLAlchemy 2 (async), Alembic, Pydantic, structlog |
| Jobs | arq on Redis, process pool for multi-start solving |
| Optimization | Google OR-Tools (CVRPTW), OSRM on OpenStreetMap (Delhi NCR) |
| Data | PostgreSQL 16, PostGIS, TimescaleDB, Redis, S3 (SeaweedFS in dev) |
| Testing | pytest, Vitest, Jest + React Native Testing Library, Playwright + axe |
| Tooling | pnpm + Turborepo, Ruff, GitHub Actions, EAS Build, Docker Compose |

## Key results

**Optimizer benchmark** (200 stops, 10 vans, Delhi NCR, real OSRM road distances;
[details](optimizer/BENCHMARK.md)):

| | Total km | Vans | Unserved stops | Avg route span |
|---|---|---|---|---|
| Nearest-neighbour baseline | 954 | 10 | 2 | 19.1 km |
| RouteWise, distance only | 630 (**−34%**) | 9 | 0 | 13.3 km |
| RouteWise, compact routes (production) | 644 (**−33%**) | 9 | 0 | **8.8 km** |

The target was at least 15% fewer km than the baseline in under 30 seconds. The solver passes
it after 2 seconds, serves the two stops the baseline couldn't fit and uses one van fewer.
Compact routes cost 2.3% more km than pure distance minimization but cut the average area a
van covers by a third, which is what dispatchers actually asked for.

**Testing:** about 700 API tests (including tenant-isolation tests against a real Postgres),
about 230 driver-app tests and 220 web tests, plus Playwright end-to-end suites on desktop and
tablet with accessibility checks. All of them run in CI on every pull request.

## Status

Built so far ([roadmap](docs/ROADMAP.md)): the optimizer and benchmark, the API with auth and
row-level-security tenancy, order import and geocoding, optimization jobs, the Route Planner
with manual edits and publishing, and the driver app (today's route, proof of delivery,
failed deliveries, end of day, location sharing). Next: the live map in the console, a
WhatsApp tracking link for customers, analytics, and a staging deployment.

## Running it locally

You need Node.js 20+ with pnpm, Python 3.12 and Docker. On Windows with PowerShell 7, one
command starts everything and publishes a demo plan:

```powershell
Copy-Item .env.example .env
pnpm install
pnpm osrm:prepare        # once: downloads and prepares Delhi NCR road data (~3 min)
pnpm infra:up

cd api
python -m venv .venv; .venv/Scripts/Activate.ps1
pip install -e ../optimizer; pip install -e ".[dev]"
# once per machine: database roles, extensions and pincode data
python -m app.cli db-bootstrap --admin-url postgresql://routewise:routewise@localhost:5432/postgres
alembic upgrade head
python -m app.cli load-pincodes
Get-Content -Raw pw.txt | python -m app.cli seed-demo --password-stdin   # pw.txt: a password you choose
cd ..

pnpm dev:up              # services, migrations, worker, API, web and today's demo plan
```

Then open http://localhost:3000 and sign in as `demo-admin@demo-logistics.test`. Running the
pieces by hand on macOS or Linux, the driver app on a phone, and the tests are covered in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## How I built this

I designed RouteWise, decided what to build and in what order, reviewed every change and
tested it, including on a real Android phone. [Claude Code](https://claude.com/claude-code)
was my pair programmer: it wrote code and tests under my direction, which is why commits and
pull requests carry a Claude co-author line.

The way we worked:
- **Roadmap → issue → plan.** Each feature started as a GitHub issue. Before any code, we
  wrote the plan and its open decisions into the issue (background location or foreground
  service? how does a browser authenticate a WebSocket?), and I made the calls. Bigger
  decisions became [ADRs](docs/adr/).
- **Small PRs, green CI.** Features shipped as a series of small pull requests, each with
  tests, and merged only when CI passed.
- **Real-world testing.** I tested every driver-facing change on a phone over the LAN
  against the dev stack, and the bugs found there (a stale API serving old code, pings
  blocking route deletion) became fixes and guard rails.
- **Project memory.** [CLAUDE.md](CLAUDE.md) records the architecture and conventions, so
  every session starts from the same rules.

## License

[MIT](LICENSE). Pincode centroids are derived from [GeoNames](https://www.geonames.org/)
(CC BY 4.0); map data © OpenStreetMap contributors.
