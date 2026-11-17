# RouteWise Roadmap

RouteWise is a multi-tenant SaaS for route optimization and fleet management, built for India
first. It serves three segments, delivered in this order:

1. **Last-mile delivery:** e-commerce, quick commerce, FMCG distribution, couriers.
2. **Trucking:** FTL/PTL line-haul, multi-day trips, regional distribution.
3. **Passenger transport:** employee transport, school buses, shuttles.

This document says what we build and in what order. Each phase maps to a GitHub milestone, and
each scope item becomes one or more GitHub issues. Read the phase and the issue before you start
work (see [CLAUDE.md](../CLAUDE.md)).

---

## Stack

| Concern | Choice |
|---|---|
| Planner / admin console | Next.js, TypeScript, Tailwind, shadcn/ui (`apps/web`) |
| Driver app (and later the passenger app) | Expo / React Native (`apps/driver`) |
| API | FastAPI, Python 3.12 (`api`) |
| Optimization | Google OR-Tools (`optimizer`) |
| Road network: routing, distance and duration matrices | OSRM, self-hosted on OpenStreetMap India extracts |
| System of record | PostgreSQL + PostGIS |
| GPS and telemetry time series | TimescaleDB, as an extension in the same Postgres |
| Cache, queues, pub/sub, rate limits | Redis |
| Payments and subscriptions | Razorpay |
| Customer and driver notifications | WhatsApp Business Platform (Cloud API) |
| OTP and transactional SMS | MSG91, using DLT-registered templates |

## Principles

- **Multi-tenant from day one.** Billing arrives in Phase 5, but every table carries a `tenant_id`
  from Phase 1. Tenants share one database, and Postgres row-level security isolates them. No
  feature ships without tenant isolation tests.
- **India-first defaults.** Money is INR and GST-aware. Times are IST but stored in UTC.
  Addresses are messy, so pincodes and landmarks are first-class fields. Phone number is the
  primary identity, with OTP login. Messages go WhatsApp first, with SMS as the fallback.
- **Built for real field conditions.** The driver app must work on low-end Android phones (2–3 GB
  RAM) over patchy 3G/4G. Writes queue offline and sync later. Screens should not need much
  typing.
- **The optimizer is a library, not a service.** Its solver code is pure Python with no I/O.
  `matrix_builder` is the one module that calls OSRM, through HTTP access the caller passes in.
  The API (or a worker) builds the matrix, calls the solver, and saves the results.
- **Data protection.** Follow the DPDP Act 2023. Keep personal and location data in India-region
  hosting. Retention limits on GPS traces can be configured per tenant.
- **Every change ships with tests.** Unit tests cover solver logic. Integration tests run the API
  against real PostGIS. Every tenant-scoped endpoint gets an RLS test.

---

## Phase 0: Spike

**Goal:** prove that the core technical bets hold on Indian data before we build product on top
of them.

**Scope**
- OSRM on an India regional extract (start with one metro, e.g. NCR or Bengaluru). Measure
  preprocessing time, memory use, and `/table` latency for 500×500 matrices.
- `matrix_builder`: distance and duration matrices from OSRM `/table`, falling back to haversine
  when OSRM is unavailable.
- OR-Tools capacitated VRP with time windows (CVRPTW): capacity, time windows, service times and
  vehicle shifts.
- Delhi NCR synthetic dataset and a benchmark against a nearest-neighbour baseline.
- CI on every PR: pytest, lint and typecheck.
- Run PostGIS and TimescaleDB in one Postgres. Switch `infra/docker-compose.yml` to an image
  that ships both, e.g. `timescale/timescaledb-ha`.
- Tenancy design: write up the RLS policy pattern and how the tenant is resolved from the auth
  token. Write an architecture decision record (ADR) for it.

**Exit criteria**
- The 200-stop / 10-vehicle Delhi NCR benchmark solves in under 30 s, with at least 15% fewer
  km than the nearest-neighbour baseline.
- OSRM's `/table` API returns a matrix for Delhi NCR from the Dockerized setup.
- CI runs on every PR; merge only when green (manual rule until a paid plan enables branch
  protection).
- ADRs for tenancy and hosting region: moved to Phase 1 (#9 and #20).
- *Stretch goal:* 500 stops / 20 vehicles under the same time and distance targets.

## Phase 1: MVP, last-mile delivery

**Goal:** one pilot customer plans and runs a day of deliveries end to end in RouteWise.

**Scope**
- Auth: JWT. Console users log in with email and password; drivers log in with phone number +
  OTP (MSG91). Roles: **Org Admin**, **Dispatcher**, **Driver**.
- Multi-tenancy: `org_id` on every tenant table, enforced by Postgres RLS.
- Console design system and app shell: theme tokens (colours, including status and route
  colours, and typography) designed in Stitch and built with shadcn/ui, plus the login page and
  the app shell (icon dock, header, map and content layouts) that every console page is built
  inside.
- Tenant onboarding: org, depots, vehicles (capacity, type) and drivers.
- Orders: CSV upload, with a map view for fixing pins.
- Geocoding: Google Geocoding API, with a geocode cache so the same address is never paid for
  twice. It sits behind a `Geocoder` interface so the provider can be swapped later (e.g. for a
  cheaper or self-hosted geocoder) without touching callers.
- Route planning: optimization runs as an async job on a Redis worker. Review the plan on a
  MapLibre map, adjust by drag-and-drop, then publish it to drivers.
- Driver app: today's route, stop list, navigation hand-off to Google Maps, and
  delivered / failed status. Proof of delivery uses a photo, signature and/or the customer's OTP.
  Updates queue offline.
- Live tracking: phone GPS → API → Redis → WebSocket, shown on a live map in the console. Pings
  are stored in a Timescale hypertable.
- Customer WhatsApp tracking link with live ETA, with SMS fallback through MSG91.
- Analytics: km planned vs actual, on-time %, and km saved vs the nearest-neighbour baseline.
- Staging deployed in India (Railway or AWS Mumbai).

**Exit criteria**
- A pilot tenant runs at least 2 weeks of daily operations on RouteWise.
- Planning a day of up to 500 orders takes under 10 minutes, from upload to published routes.
- Isolation tests show no data crosses between tenants.
- Position lag from the device to the console is ≤ 15 s at p95 on 4G.

## Phase 2: Live operations

**Goal:** dispatchers react to the day while it is happening, not just watch it.

Live tracking and the WhatsApp tracking link ship in Phase 1. Phase 2 builds on them.

**Scope**
- ETA recalculation from live position, plus alerts: running late, long idle, off-route, missed
  time window.
- Re-optimizing mid-day: add urgent orders, reassign stops between vehicles, cover a vehicle
  breakdown.
- More customer notifications on WhatsApp: delivery-window confirmation, reschedule requests,
  and a delivered receipt.
- Exceptions workflow: reattempt scheduling, returns to depot.

**Exit criteria**
- Dispatchers act on alerts daily, and mid-day re-optimization is used on real days.
- At least 80% of customers get WhatsApp updates.

## Phase 3: Trucking

**Goal:** support line-haul and regional trucking, where trips last hours to days.

**Scope**
- Multi-day trips, trips with several pickups and drops, and loading/unloading windows.
- Routing that knows about trucks: a custom OSRM profile, city entry restriction windows (no-entry
  hours), and preferred highways.
- Weight- and volume-based capacity, with vehicle types (e.g. 14 ft, 19 ft, 32 ft container).
- Compliance: track vehicle documents (RC, insurance, PUC, fitness, permits) with expiry alerts.
  Capture e-way bill numbers on trips.
- Trip costing: fuel, tolls (FASTag rates), driver allowance, and trip profit and loss.
- Driver hours and rest tracking.

**Exit criteria**
- A pilot trucking tenant plans and tracks multi-day trips, and trip cost estimates come within
  10% of actuals.

## Phase 4: Passenger transport

**Goal:** employee transport and school buses, where safety and punctuality decide everything.

**Scope**
- Rosters: recurring shifts, pickup/drop points, and generated cab or bus routes.
- Passenger app or WhatsApp flow: roster changes, live cab tracking, boarding with an OTP.
- Safety rules: escort required for night shifts, women not dropped first or last where policy
  says so, an SOS button, and trip sharing with guardians.
- School buses: stop-level alerts to parents and attendance by stop.
- Vendor fleets, for clients who run transport through several cab vendors.

**Exit criteria**
- A pilot corporate or school tenant runs daily rosters, with on-time pickup ≥ 95%.

## Phase 5: SaaS billing

**Goal:** tenants sign up, pay and manage their own plan without our help.

**Scope**
- Plans and metering. The likely pricing unit is per vehicle per month; usage-based add-ons
  (optimization runs, WhatsApp messages) are an open question.
- Razorpay Subscriptions: trials, upgrades and downgrades, dunning, and UPI Autopay mandates.
- GST-compliant invoices (GSTIN capture, CGST/SGST/IGST split) and credit notes.
- Self-serve onboarding, plan limits enforced in the API, and a usage dashboard.
- Internal admin: tenant search, impersonation with an audit log, and plan overrides.

**Exit criteria**
- A new tenant can sign up, start a trial and convert to paid with no manual steps.
- Invoices are verified as GST-compliant by an accountant.

## Phase 6: AI

**Goal:** use the operational data we've accumulated to plan better and save planners time.

**Scope**
- ETA prediction learned from historical GPS traces (Timescale), replacing static OSRM durations
  where it is more accurate.
- Service-time prediction per stop and customer.
- Cleaning up Indian addresses: normalize free-text addresses and suggest pin corrections from
  past deliveries.
- Demand forecasting, for fleet sizing and shift planning.
- A natural-language assistant in the console using an LLM: "Why is route 7 late?", "Move all
  Whitefield stops to tomorrow". It acts only through the existing API, with the user's
  permissions, and asks for confirmation before any write.

**Exit criteria**
- Predicted ETAs beat OSRM baseline ETAs on mean absolute error, measured on held-out tenant data.
- The assistant's actions are audited and reversible.

---

## Cross-cutting work (all phases)

- **Observability:** structured logs, traces, and solver run metrics (time, objective, how far
  the solution is from the best known).
- **Security:** RLS on every tenant table, secrets kept out of the repo, audit logs on admin
  actions.
- **Performance budgets:** the driver app's cold start on a low-end device, and how long the
  optimizer takes at each problem size.
- **Docs:** an ADR for each significant decision under `docs/adr/`, and this roadmap updated
  whenever a phase's scope changes.
