# CLAUDE.md

Guidance for Claude Code when working in this repo.

## Before and during every task

- Always read [docs/ROADMAP.md](docs/ROADMAP.md) and the GitHub issue before starting work.
- Always write and run tests.

## Structure

- pnpm + Turborepo monorepo. JS workspaces are `apps/*` and `packages/*` only.
- `apps/web`: Next.js App Router, TypeScript, Tailwind v4 (CSS-first config in
  `app/globals.css`, there is no `tailwind.config`), shadcn/ui (`components.json`, path alias `@/*`).
- `apps/driver`: Expo with expo-router (file routes in `apps/driver/app/`). Env vars the app
  reads must be prefixed `EXPO_PUBLIC_`.
- `packages/shared`: raw TypeScript, no build step. Consumed via `workspace:*`. Next compiles it
  through `transpilePackages`.
- `api`: FastAPI on Python 3.12. Settings live in `app/config.py` (pydantic-settings, reads `.env`).
- `optimizer`: Python library around OR-Tools (`routewise_optimizer`), with no web framework; the API
  calls it. Solver modules (e.g. `cvrp.py`) do no I/O. `matrix_builder.py` is the only module that
  makes network calls (to OSRM), through an injected `fetch` callable so tests can fake it. Distances and durations are integers (meters / seconds), because
  OR-Tools needs integer arc costs.
- `infra/docker-compose.yml`: PostGIS, Redis, OSRM. OSRM data lives in `infra/osrm/data` (git-ignored).

## Commands

- `pnpm dev` / `pnpm build` / `pnpm typecheck` run through Turborepo
- `pnpm --filter @routewise/web <script>` targets one workspace
- `pnpm infra:up` / `pnpm infra:down` start and stop the Docker services
- In `api/` or `optimizer/`: `pip install -e ".[dev]"`, then `pytest` and `ruff check .`
- `pnpm osrm:prepare` downloads and prepares the OSRM map data for the Delhi NCR region (see
  `infra/osrm/README.md`). Tests marked `osrm` need it running and are skipped otherwise,
  including in CI.
- `Invoke-Pester infra` tests the PowerShell infra scripts (Pester 5+); these run in CI.

## Conventions

- Domain types are defined twice: `packages/shared/src/index.ts` (TS) and `api/app/schemas.py`
  (Pydantic). Change both together. JSON uses camelCase on the wire.
- Coordinates are WGS84 and ordered `{ lat, lng }` in app code. OSRM and PostGIS use lng,lat order,
  so convert at the boundary.
- Never commit `.env`. Add new variables to `.env.example` with a safe default.
- Add shadcn components with the CLI (`pnpm dlx shadcn@latest add <name>` in `apps/web`) instead of
  writing them by hand.
