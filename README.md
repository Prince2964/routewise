# RouteWise

[![CI](https://github.com/Prince2964/routewise/actions/workflows/ci.yml/badge.svg)](https://github.com/Prince2964/routewise/actions/workflows/ci.yml)

Route planning and dispatch: a web console for planners, a mobile app for drivers,
an HTTP API, and a vehicle-routing optimizer built on Google OR-Tools.

## Layout

| Path | What | Stack |
|---|---|---|
| `apps/web` | Planner / dispatcher console | Next.js, TypeScript, Tailwind CSS v4, shadcn/ui |
| `apps/driver` | Driver mobile app | Expo (React Native), expo-router |
| `api` | HTTP API | FastAPI, Python 3.12, SQLAlchemy + GeoAlchemy2 |
| `optimizer` | Route optimization library | Python 3.12, Google OR-Tools |
| `packages/shared` | Shared TypeScript domain types | TypeScript |
| `infra` | Local backing services | Docker Compose: PostGIS, Redis, OSRM |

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
python -m app.cli create-org --name "Demo" --slug demo --admin-name Asha --admin-email asha@demo.in
python -m app.cli create-user --org demo --role driver --name Ravi --phone 9876543210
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
