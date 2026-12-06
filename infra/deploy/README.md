# Deploying the public demo

ADR 0004 has the decisions (Oracle Cloud Always Free, everything on one box behind Caddy).
The runbook comes with #124.

## arm64 (#123)

Oracle's Always Free VM is an Ampere A1, so every image must run on **linux/arm64**. Checked
on 2026-12-06 (`docker buildx imagetools inspect`), and in CI on a native arm64 runner
(`images (arm64)` in `.github/workflows/ci.yml`):

| Image | Tag | arm64 |
|---|---|---|
| Postgres + PostGIS + TimescaleDB | `timescale/timescaledb-ha:pg16.15-ts2.32.0-r599.1` | yes |
| Redis | `redis:7-alpine` | yes |
| OSRM | `ghcr.io/project-osrm/osrm-backend:v6.0.0` | yes (no own build needed) |
| SeaweedFS | `chrislusf/seaweedfs:3.97` | yes |
| Caddy | `caddy:2.10-alpine` | yes |
| API and worker (ours) | `api/Dockerfile` on `python:3.12-slim` | yes: OR-Tools, psycopg and the rest install from aarch64 wheels |
| Console (ours) | `apps/web/Dockerfile` on `node:22-alpine` (#124) | base image yes |

CI builds the API image natively on arm64, solves a small routing problem with OR-Tools in it,
migrates a database and checks `/health` and `/ready`; the third-party images are started at
the tags above. Changing a tag: change it here, in CI and in `compose.yml` together.

OSRM's prepared files (`.osrm*`) are built on the box itself (`osrm:prepare` with the arm64
image), never copied from an x86 machine.
