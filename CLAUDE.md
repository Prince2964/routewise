# CLAUDE.md

Guidance for Claude Code when working in this repo.

## Before and during every task

- Always read [docs/ROADMAP.md](docs/ROADMAP.md) and the GitHub issue before starting work.
- Respect GitHub 'blocked by' links when choosing the next issue.
- Always write and run tests.
- **After every merge that changes the API, the worker or migrations** (`api/`, `optimizer/`,
  `api/migrations/`): pull `main`, run `pnpm dev:up` yourself, and check that
  `http://localhost:8000/health` reports the merged commit **before** giving the user test
  steps. An API left running across a merge served old code in three phone tests (#16 codes,
  a stuck update, #60 cash). In dev, the driver app also warns when `/health`'s
  `commitTime` is older than the latest commit that changed `api/` or `optimizer/`
  (`src/devApiCheck.ts`); app-only commits never warn.

## Structure

- pnpm + Turborepo monorepo. JS workspaces are `apps/*` and `packages/*` only.
- `apps/web`: Next.js App Router, TypeScript, Tailwind v4 (CSS-first config in
  `app/globals.css`, there is no `tailwind.config`), shadcn/ui (`components.json`, path alias `@/*`).
  - **Design:** tokens, layouts and screens are in [design/README.md](design/README.md). Colours
    are defined in `packages/shared/src/design.ts` and mirrored as CSS variables in `globals.css`
    (`lib/design-tokens.test.ts` keeps them in sync and checks contrast). Use the token classes
    (`text-brand`, `bg-status-failed-bg`, `routeStyle(n)`), never raw hex in components.
  - **Auth (backend-for-frontend):** the browser never calls the API or sees a token. Route
    handlers in `app/api/auth/` log in, log out and refresh, and keep tokens in httpOnly cookies
    (`lib/auth/`). Server code calls the API with `api()` from `lib/api.ts` (server-only, reads
    `API_URL`). Pages under `app/(app)/` get the user and org from `requireSession()`
    (`lib/session.ts`). `proxy.ts` sends requests without an access cookie through
    `/api/auth/refresh` (GET only). Browser POSTs to our own handlers use `postJson`
    (`lib/client-api.ts`), which adds the CSRF header.
    Route handlers redirect with `redirectTo(path)` (`lib/redirect.ts`, a relative Location),
    never `new URL(path, request.url)`: in the image `request.url` is `http://0.0.0.0:3000`.
  - **Reads and writes:** server components read with `apiGet()` (`lib/session.ts`). Forms write
    through Server Actions (an `actions.ts` next to the page) that call `callApi()`
    (`lib/server-action.ts`) and return an `ActionResult` with per-field errors from the API's
    `details`. Forms run actions through `runAction()` (`lib/run-action.ts`): when the session
    expired mid-form, it refreshes it (`POST /api/auth/refresh`) and retries once.
  - **List pages** (Vehicles, Drivers): filters, the selected row (`?id=`), `?new=1` and the
    depot (`?depot=`, set by the top-right select and carried by the dock) live in the URL. The
    edit card sits beside the table and becomes a sheet below 1024px (`components/fleet/`).
  - **Customer tracking page (#18):** `app/t/[token]/` (public: outside `(app)`, `proxy.ts`
    skips `/t/` entirely, no cookies), `components/track/`, text in `lib/track.ts`. It polls
    `app/api/track/[token]` every 30 s until the delivery is final. `referrer: no-referrer` and
    `noindex` keep the token out of tile requests and search engines.
  - **Demo banner (#120):** `DemoBanner` (`components/shell/demo-badge.tsx`) is a sticky strip
    above every console page when `me.org.isDemo` (public, reset nightly, no real data), in the
    page's flow (`app/(app)/layout.tsx`): `--demo-strip` (its height) moves the dock and the
    layouts' full-height boxes down. Page headers keep clear of the top-right cluster with
    `pr-[var(--cluster-space)]`: its measured width (`ClusterSpace`, defaults in `globals.css`),
    never a fixed guess. `e2e/mock/demo-banner.spec.ts` checks neither covers a control.
  - **Layouts:** `app/(app)/(map)/` for map screens, `app/(app)/(content)/` for the rest.
  - **Live Ops alerts (#87):** rules in `lib/alerts.ts` (pure, recomputed every 15 s and on
    each position, so alerts clear on their own): no signal (> 5 min, route in progress), long
    idle (> 15 min within 100 m, from the position's `stillSince`, not within 150 m of a stop or
    the depot), missed window (open stop past its window end, IST). `components/live/alerts-panel.tsx`:
    the panel (always at >= 1280px) and the tablet pill; click selects the van, × dismisses
    (until the next episode: ids carry the start time). Component tests run axe (`axe-core`).
  - **KPI ribbon (#86):** `lib/kpis.ts` (pure) from the plan + its progress poll (no request of
    its own): delivered / stops, failed, on time (Analytics' rule: `arrivedAt` or `completedAt`
    by window end + the org's grace), vans out, cash collected; cumulative sparklines in
    15-minute buckets from 06:00 IST. `components/live/kpi-ribbon.tsx` (a `<dl>`; tiles as wide as
    their text, never cut or wrapped; beside the title only when it measurably fits there
    (`useFitsBeside`), its own row otherwise; `e2e/mock/kpi-ribbon.spec.ts`). Stops carry `arrivedAt`, routes
    `completedAt` (plan detail and progress).
  - **Analytics (#19):** `app/(app)/(content)/analytics/`, maths and CSV in `lib/analytics.ts`,
    charts in `components/analytics/` (hand-drawn SVG: one axis, gaps for missing days, hover and
    arrow-key tooltip, an sr-only table). Chart colours are `CHART` tokens (`stroke-chart-1/2`).
    `?range=7|30|90&driver=&vehicle=` in the URL; CSV via `app/api/analytics/export`. Pass only
    data (no functions) from server to client chart components.
  - **Maps:** load MapLibre with `loadMapLibre()` (`lib/maplibre.ts`; it points MapLibre at the
    worker file the bundler emits). Size the map container with `size-full` (MapLibre's CSS
    makes it `position: relative`). Add data layers below the style's first symbol layer so
    labels stay on top. Tests block tiles (`page.route("**/tiles.openfreemap.org/**", ...)`).
  - **Route Planner (#13):** `components/planner/`, display maths in `lib/planner.ts`. The
    date, plan and selected route are in the URL (`?date=&plan=&route=`; `?route=` changes
    with `history.replaceState`, so selecting doesn't refetch). Panels over the map carry
    `data-map-avoid="left|right|top|bottom"` so the map fits routes beside them.
    Published plans show driver progress (#71: route status and "n of m done", each stop's
    outcome, Unpublish blocked once `plan.started`). Every 60 s while the tab is visible
    (`use-progress-refresh.ts`) they poll only `GET /v1/plans/{id}/progress` (#17, through
    `app/api/plans/[planId]/progress`, ETag/304; `pollProgress`) and lay it over the plan
    (`withProgress`); another `version` or status reloads the page. Browser-only globals (`document`) go inside effects:
    the page also renders on the server.
- `apps/driver`: Expo SDK 58 with expo-router (file routes in `apps/driver/app/`); see
  [apps/driver/README.md](apps/driver/README.md). Env vars the app reads must be prefixed
  `EXPO_PUBLIC_` (in `apps/driver/.env`, not the root one). Keep the SDK on what Expo Go in the
  Play Store supports.
  - **Development build (#17):** background location doesn't run in Expo Go. `eas.json`'s
    `development` profile builds "RouteWise Driver (dev)" (`APP_VARIANT=development`,
    package `com.routewise.driver.dev`); `pnpm --filter @routewise/driver dev:client` serves
    it, `dev` stays Expo Go. Tell the user when a change needs a new build (native modules,
    plugins, permissions); JS changes don't. Steps: `apps/driver/README.md`.
  - **Strings:** every string is in `src/i18n/en.json` and `hi.json` (a test checks every
    English key has Hindi). API errors are shown by `code` (`src/screens/errors.ts`), never the
    server's message.
  - **API:** `src/api/client.ts` (`useAuth().api`). Tokens live only in expo-secure-store; on
    a 401 it refreshes once (single-flight: refresh tokens rotate) and signs out if refused.
  - **Today's route (#15):** `src/today/` (`TodayProvider` / `useToday()` fetches
    `/v1/driver/today` with If-None-Match and works out "withdrawn"; `model.ts` is the pure
    display maths). It refreshes on start, on pull, and on return to the app at most every
    10 s, one request at a time; what its effects depend on must never change per render.
    The last answer is kept in expo-sqlite (`cache.ts`, one row per driver), deleted when the
    day ends and at sign-out. Screens: `src/screens/TodayScreen.tsx`, `StopScreen.tsx`; routes `app/index.tsx`,
    `app/stop/[id].tsx`. No map in the app: Navigate opens Google Maps (`mapsUrl`).
  - **Outbox (#16):** `src/outbox/`. Driver actions (Start route, Couldn't deliver) are saved in
    SQLite first, shown via `useRouteView()` (the route with unsent actions applied), and sent
    with a client UUID, in order per stop (a stop's updates after its route's Start); one that
    can't go yet holds up only its own stop or route, never other stops or another route.
    Network/5xx/429 retry with backoff; after 3 failures other than no signal it's "stuck"
    (reason + Try again). Other refusals "need attention" (reason, Try again, remove). Sign-out is blocked while anything is
    unsent. Location (`src/location.ts`) waits at most 3 s and never blocks an action.
    Delivered (`DeliveredScreen`): the photo (`src/photos.ts`: camera, ~1280px JPEG under 1 MB,
    kept in the app's document directory, never the cache) is on the action (`photo`), and
    `deliver.ts` uploads it (presigned POST) before completing; `photo_missing` re-uploads. The
    photo is deleted when the action leaves the outbox (server accepted, or discarded). The
    console opens it via `/api/pod-photo/{stopId}` (a 5-minute link from `GET /v1/stops/{id}/photo`).
  - **End of day (#60):** `EndOfDayScreen` (`app/summary.tsx`, `daySummary()` in `model.ts`):
    counts, cash to hand in, amounts that differ. End route is an outbox action
    (`complete_route`, waits for everything earlier on its route) and is only offered while
    nothing is unsent; stops left are confirmed first. Once the server has it,
    `TodayProvider.routeEnded()` deletes the saved route and strips customer details on
    screen; `cache.save` never stores an ended route with them.
  - **Location sharing (#17):** `src/tracking/` (see apps/driver/README.md). On exactly while
    `useRouteView()`'s route is `in_progress` (`TrackingProvider`); a location foreground
    service with "While using the app" permission only (`isAndroidBackgroundLocationEnabled`
    stays false). It can only be started or changed with the app on screen, and JS timers don't
    run in the background, so the location task (`task.ts`, imported first in `app/_layout.tsx`)
    saves pings (`buffer.ts`, SQLite) and sends them itself, at most every 10 s. Rates are in
    `policy.ts`. Resends are safe (the server ignores a (device, time) it has).
  - **POD retention (#16):** `app/driver/retention.py`. Photos are deleted
    `orgs.pod_photo_retention_days` (90) after the delivery: the object first, then
    `pod.photo_key` is cleared and `photo_deleted_at` set (the rest of the POD stays). Delivery
    codes older than 2 days go too. The worker runs it daily at 03:00 IST (arq cron); on demand:
    `python -m app.cli purge-pod-photos [--as-of ...]`; per org: `set-photo-retention`. Orgs come
    from `pod_cleanup_orgs()` (SECURITY DEFINER, IDs only); the rest runs under RLS.
  - **GPS retention (#88):** `api/app/gps_retention.py`. `gps_pings` older than
    `orgs.gps_retention_days` (90, 1 to 3650) are deleted daily at 03:00 IST (arq cron, next to
    the photo purge); orgs from `gps_cleanup_orgs()` (SECURITY DEFINER), deletes under RLS. CLI:
    `purge-gps [--as-of ...]`, `set-gps-retention`. Org admins change both retention periods on
    the console's Settings page (`GET/PATCH /v1/org/settings`).
  - **Tests:** jest-expo + React Native Testing Library 14, whose `render`, `fireEvent` and
    `act` are async (always `await` them). Screen tests use `src/today/testing.tsx` (real
    providers over a fake API). `pnpm --filter @routewise/driver test`; runs in CI.
- `packages/shared`: raw TypeScript, no build step. Consumed via `workspace:*`. Next compiles it
  through `transpilePackages`.
- `api`: FastAPI on Python 3.12, built by `create_app()` in `app/main.py`.
  - **Settings:** in `app/config.py` (pydantic-settings, reads `.env`), validated at startup.
  - **Routes:** feature routers go in `app/api/v1/` and are added to `ROUTERS` there; they are served
    under `/v1`. `/health` and `/ready` stay unversioned.
  - **Errors:** raise `app.errors.AppError` (or `HTTPException`). Every error returns
    `{"error": {code, message, requestId, details?}}`, the same as `ApiError` in `packages/shared`.
  - **Logging:** `app.log.get_logger(__name__)` (structlog). Lines are JSON and carry the request ID.
  - **Database:** endpoints take `DbSession` from `app.deps`: one async session in one transaction
    per request, committed on success (before the response is sent: declare session
    dependencies with `transaction()`) and rolled back on error. Tenant scoping (#9) goes in
    `get_session`.
  - **Auth:** endpoints take `CurrentUser` or `Depends(require_role(...))` from `app.auth.deps`.
    Access tokens are 15-minute JWTs checked without a DB lookup. Every auth DB query (they run
    before the org is known) lives in `app/auth/repository.py`. SMS goes through `SmsSender`
    (`app/auth/sms.py`, one method per DLT template); dev uses the console sender, tests use
    `FakeSmsSender`. Phones are normalized with `app.phone.normalize_phone` (E.164, +91 default).
    Per-IP limits use `client_ip()`: uvicorn's proxy headers take `X-Forwarded-For` only from
    `FORWARDED_ALLOW_IPS` (#118); the console forwards the entry its proxy added (the last,
    `clientIpFrom` in `lib/api.ts`), never one a client wrote.
  - **Users:** no signup yet; create orgs, users and depots with `python -m app.cli` (see its
    `--help`). Email and phone are unique among **active** users across orgs, and login only
    matches active users. Whenever a user is deactivated (or a driver's phone changes), call
    `revoke_all_for_user`. A driver is a `drivers` row plus a `users` row (role `driver`) that
    `/v1/drivers` keeps in sync.
  - **Field errors:** raise `app.errors.field_error("camelField", "message")` (409 by default)
    so forms can show the message under the field.
  - **Tenancy (RLS):** read [docs/adr/0001-tenancy.md](docs/adr/0001-tenancy.md). The API
    connects as `routewise_app`, so Postgres row-level security filters every query by
    `app.current_org_id`. Endpoints take `TenantSession` (org from the token, set per
    transaction). A query with no org set sees no rows. New tenant tables need
    `ENABLE`/`FORCE ROW LEVEL SECURITY` and the `tenant_isolation` policy in their migration
    (`tests/test_rls.py` fails otherwise) and a row in `build_tenant` there.
  - **Background jobs:** `app/jobs.py` (arq on Redis). Enqueue with
    `request.app.state.jobs.enqueue(name, **kwargs)` *after* the data the job needs is committed;
    every job takes its `org_id` and sets it on each transaction (RLS). The worker is
    `python -m app.worker` (a Compose service and a CI container). Tests use `InlineQueue`, which
    runs jobs in-process.
  - **Orders import (#11):** `app/orders/` (`files` reads CSV/XLSX, `mapping` matches columns,
    `parsing` turns cells into paise / seconds / dates, `validate` gives row-numbered issues,
    `importer` stages, validates and runs the import job). Row numbers count the header as row 1,
    like a spreadsheet. Staged rows hold personal data: never log them; they're deleted after the
    import or when they expire. Orders share addresses through the org's address book
    (`addresses.address_key`), so a known address is never geocoded again.
  - **Geocoding:** `app/geocode`. The `Geocoder` interface has these implementations:
    `FakeGeocoder` (tests, CI), and `providers.py` (Google, Mappls, Nominatim).
    `GEOCODER=pincode|fake|google|mappls|nominatim`; the production choice is in
    [docs/adr/0002](docs/adr/0002-geocoding-provider.md).
    - **Order of lookups:** the org's address book, then the shared `geocode_cache` (hashes
      only; the app role may only SELECT and INSERT it; never expose it), then the provider.
    - **`assess.py`:** turns a result into a status and review reason. The main area check is
      the returned pincode differing from the given one. The distance-from-centroid hint is
      off by default and never applies to GeoNames centroids.
    - **Unavailable provider:** when it fails (bad key, quota), the job falls back to pincode
      centroids and says so.
    - **Manual pins:** `PATCH /v1/addresses/{id}/pin` stays in the org's address book only.
    - **Tests:** never call a real provider. Use recorded responses (`httpx.MockTransport`) or
      the fake. The bake-off (`python -m app.cli geocode-bakeoff`) is the only thing that
      calls real APIs.
  - **Pincodes:** global reference table `pincodes` (read-only for the app role). Load with
    `python -m app.cli load-pincodes` (data from GeoNames, CC BY 4.0, in `api/data/`); rebuild or
    switch sources with `aggregate-pincodes` (`app/pincodes.py`). Tests load the synthetic
    `tests/fixtures/pincodes_test.csv`.
  - **Plans and optimization (#12):** `app/plans/build.py` (pure: orders and vehicles -> solver
    problem -> routes, unserved reasons, warnings) and `app/plans/runner.py` (the
    `optimize_plan` worker job: load -> matrix -> solve in a separate process -> `check_solution`
    -> save in one transaction). Jobs live in the `jobs` table (`GET /v1/jobs/{id}`), are
    heartbeated while they run, and one active job per plan is enforced by
    `uq_jobs_plan_id_active`. `fail_stale_jobs()` (SECURITY DEFINER) fails jobs with no
    heartbeat for 2 minutes; it runs on worker startup and before each optimize request.
    - **Solver settings (#49):** the job solves `OPTIMIZE_STARTS` starts in the worker's
      process pool (one process per start) and keeps the cheapest. Each van costs the org's
      `cost_per_vehicle_day_paise` in km (`build.van_cost_m`). The defaults equal the bench's
      `PRODUCTION` (a test checks them); change both and rerun the bench. Above 300 stops the
      solution limit is 7/5 of it (`vrptw.solution_limit_for`, #30) and plans over 100 stops
      get 30 s; the 500-stop set (`delhi_ncr_500`) has a CI acceptance test.
    - **Hourly limit (#120):** `optimize_per_org_per_hour` (Redis, 429 with the wait in the
      message, which the planner shows as it is).
    - **Manual edits (#14):** `app/plans/edits.py`. One operation (`POST /v1/plans/{id}/edits`)
      moves an order to a (route, index) or off its route. Every change locks the plan row,
      checks the `version` the client sent (stale: 409 `plan_changed`), bumps it and records a
      `plan_events` row (IDs only, never personal data). Changed routes are recalculated from
      OSRM `/route` legs with `routewise_optimizer.schedule` (the solver's timing rules);
      violations are reported, never refused. Undo reverses your own latest edit since the last
      optimize, from `plan_events`.
    - **Publish (#14):** `app/plans/publish.py`. Blocked for past dates (org timezone), routes
      with stops but no driver, a driver on two routes, and inactive drivers; violations need
      `acceptViolations`. Publishing drops empty routes, makes routed orders `assigned` and
      releases unserved ones (pending, no plan). A route is in a driver's app (#15) when its
      plan is `published`, dated today, and `routes.driver_id` is that driver; its driver can
      change until it starts. Unpublish only while no route has started. Re-optimize with
      `keepEdits` leaves locked routes and "removed" orders alone.
    - **Route lines and km saved (#13):** after solving, the job runs the nearest-neighbour
      baseline (`routewise_optimizer.baseline`) on the same problem and fetches each route's road
      path (`matrix_builder.build_route_path`, OSRM `/route`; straight lines if that fails, with
      a high warning). Paths are stored in `routes.path` (LineString) and sent as encoded
      polylines (precision 6, `app/plans/polyline.py`). `savings` (% and ₹ via the org's
      `cost_per_km_paise`, extra stops served, vans saved) is `None` only when the plan served
      fewer stops than the baseline.
  - **Analytics (#19):** `app/analytics.py` + `GET /v1/analytics?start=&end=` (console). Routes of
    published plans by plan date; actual km from `gps_pings` legs (>= 50 m, <= 50 m/s, accuracy
    <= 100 m) compared with the planned km of the *tracked* routes; on time = arrived by window
    end + `late_grace_minutes`; km saved reuses the planner's `savings()` (per plan, so `null`
    when filtering by driver or vehicle), like for like: only plans that served exactly the
    baseline's stop count add km; plans that served more add `extraStops` instead.
  - **Driver app API (#15):** `app/api/v1/driver.py`, under `/v1/driver/` (driver role).
    `GET /v1/driver/today` follows the contract in Publish above and sends an ETag (the app
    sends `If-None-Match`; unchanged gives 304). Never put the customer's delivery code (#16)
    in a driver response or a log. **Demo login** (Play review, docs/DEVELOPMENT.md): `DEMO_LOGIN_PHONE` +
    `DEMO_LOGIN_CODE` sign in only a driver of an `orgs.is_demo` org (set by `seed-demo`); prod
    also needs `PLAY_REVIEW_BUILD=true`. A demo org's OTPs never go through the real SMS
    sender: they always use `app.state.demo_sms_sender` (the console sender), in every
    environment.
  - **Driver actions (#16):** `app/driver/actions.py`, called by
    `POST /v1/driver/routes/{id}/start` and `POST /v1/driver/stops/{id}/complete`. They come
    from the app's outbox: every action has a `clientActionId` (unique per org,
    `driver_actions`), and a resend returns the stored answer. Times come from the phone,
    clamped (not in the future, not before the route's day / start); over an hour between
    happening and reaching the server sets `synced_late`. Late updates are never refused. The
    first outcome for a stop wins (409 `stop_already_completed`). Start locks the plan row
    (like driver changes and unpublish). Failure reasons: `FAILURE_REASONS`; "other" needs a
    note. `driver_actions` holds IDs and statuses only.
  - **End of route (#60):** `POST /v1/driver/routes/{id}/complete` (`actions.complete_route`,
    idempotent the same way). Stops not visited become `not_attempted` and their orders
    `carried_over` (never `pending`: plans pick up pending orders on their own; a dispatcher
    replans carried-over ones), the route's delivery codes are deleted, and the console shows
    `notAttempted` per route. An outcome that syncs after the end is still recorded.
    `/v1/driver/today` keeps returning an ended route without the customers' details (name,
    phone, address, landmark, pincode, location, notes).
  - **Replanning (#80):** `app/orders/replan.py`. The Orders tab `needs_replanning` lists
    `carried_over` orders of any date (each with `carriedOverFrom`: the route that left it);
    `?fromRoute=` filters to one route's (the planner's "n not attempted" links there).
    `POST /v1/orders/replan` (date >= today, org time zone: `pending`, no plan, that day's plan
    picks them up) and `POST /v1/orders/cancel` take carried-over or failed orders, all or
    nothing (409 `orders_changed`), and write `order_events` (who, when; IDs only).
  - **Customer code (#16):** `app/driver/codes.py`. Starting a route queues `send_delivery_codes`
    (after the commit): a 4-digit code per stop with a customer phone, texted with
    `SmsSender.send_delivery_code`. `delivery_codes` stores only an HMAC; the code is never in a
    driver response, the database or a log (except the console sender). `check-code` allows 3
    wrong tries; `customer-code` resends a new code (3 texts, 60 s apart). `complete` never
    refuses over the code: `pod.code_status` is `verified`, `unverified` or `not_sent`, and the
    row is deleted once the stop has an outcome.
  - **Customer tracking link (#18):** `app/tracking_link.py`, public `GET /v1/track/{token}`
    (`app/api/v1/track.py`, no login, per-IP limit). Starting a route queues
    `send_tracking_links` (next to the codes); completing a stop queues `notify_next_stop`.
    Texts go through `SmsSender.send_tracking_link` (console until DLT/WhatsApp approval). The
    token is derived from the stop (HMAC), never stored: `tracking_links` keeps its SHA-256 and
    the page finds it via `tracking_link_find()` (SECURITY DEFINER). Links expire 24 h after they're
    made (route start, never past the end of the day after the plan's day), and an hour after
    the stop's outcome. The page never shows another customer's details; the van only
    while the stop is next. `simulate-trip` prints a few demo links.
  - **Delivery photos (#16):** `app/storage.py` (`PhotoStore`: `S3PhotoStore`, tests use
    `FakePhotoStore` via `env.photos`). The phone gets a presigned POST
    (`POST /v1/driver/stops/{id}/photo-upload`: one key `pod/{org}/{stop}/{random}.jpg`, JPEG,
    at most 1 MB, 10 minutes) and uploads straight to the store; "delivered" names the key, and
    the API checks the object (missing, too big or not a JPEG: 409 `photo_missing`; store down:
    503). Cash collected that differs from `orders.cod_amount_paise` is recorded, not refused.
    Dev and CI use SeaweedFS (Compose `s3`; MinIO has no images any more); create the bucket
    with `python -m app.cli storage-bootstrap`. Presigned URLs use `S3_PUBLIC_URL` (the phone
    can't reach localhost).
  - **Tracking (#17):** `POST /v1/tracking/pings` (driver role, `app/api/v1/tracking.py`,
    logic in `app/tracking.py`): batches of at most 500 go into `gps_pings` with `ON CONFLICT
    (device_id, time) DO NOTHING`, so resends are safe; times over 2 min ahead or 48 h old are
    ignored; `routeId` is kept only if it's the driver's route and it has started (so pings never
    block deleting a route). After the commit the newest ping
    is published to Redis channel `{prefix}live:{org_id}` and kept per driver in
    `{prefix}live:last:{org_id}`, never replacing a newer position (a Lua script). Each position carries `stillSince` (#87: since when every ping of the last 2 h
    has been within 100 m of it, `tracking.still_since`). Redis down
    loses the live update, never the pings.
  - **Live map WebSocket (#17):** read [docs/adr/0003-live-websocket-auth.md](docs/adr/0003-live-websocket-auth.md).
    `app/live.py` + `app/api/v1/live.py`: `POST /v1/live/tickets` (console) gives a single-use
    ticket (Redis keeps its SHA-256 for 30 s, `GETDEL` redeems it); `WS /v1/live?ticket=` checks
    `Origin` against `API_CORS_ORIGINS`, takes the org from the ticket, sends a snapshot then
    each position from the org's channel, and closes after `LIVE_SESSION_MAX_S` (4000). Close
    codes: 4401 bad ticket, 1011 Redis failing. The console gets tickets from
    `app/api/live/ticket/route.ts` (CSRF-checked), which adds the `ws(s)://` URL
    (`API_PUBLIC_URL` or `API_URL`, `lib/live-url.ts`). Use anyio (task groups, shielded
    cleanup) in the stream, not bare asyncio tasks: Starlette cancels the handler on close.
  - **Demo org:** `python -m app.cli seed-demo` (`app/demo.py`) creates or refreshes "Demo
    Logistics" with the benchmark's 200 orders for today; see docs/DEVELOPMENT.md, "Running a demo".
    `--reset` (#122, the public demo's nightly run, `infra/deploy/nightly-reset.sh`) first
    deletes every row of the demo org in every table with an `org_id` (`reset_demo_org`, so new
    tables are covered), except its admin and Try the demo users (signed out), puts its
    settings back to their defaults, then deletes `pod/{org}/` in the store
    (`PhotoStore.delete_prefix`) and its live positions; it refuses a non-demo org.
    `--publish` also runs the optimize job in-process and publishes, so drivers have routes
    (Suresh Yadav, `demo.FEATURED_DRIVER_PHONE`, always gets one). `--around-the-clock` (#20,
    the public demo's reset and `setup.sh`): the 10 day vans get staggered shifts 05:05-24:00
    and 4 night vans (`night_registration`) a plan for the next date's 00:00-04:50, the orders
    split by `clock_slots` (pure: one slice of the map per van, `DAY_SLICES` keeps overlapping
    vans far apart or the optimizer folds one into another; 1-hour windows spread over the
    shift), so Live Ops always has vans on the road. Without it the night vans are inactive.
    **Try the demo (#119):** with `DEMO_CONSOLE_EMAIL`/`DEMO_CONSOLE_PASSWORD` set, `seed-demo`
    keeps a `dispatcher` with them in the demo org (role, active and password put back on every
    run), and the console's login page shows a button that posts to `app/api/auth/demo` (signs
    in on the server; the password never reaches the browser). Dispatchers can't change
    settings or users: keep new admin-only features `org_admin`.
    **Live and practice plans (#20):** `plans.demo_kind` (`app/plans/demo_access.py`).
    `seed-demo --publish` makes `live` plans (the simulator's): view only for anyone but the
    org admin (403 `demo_view_only` on optimize, edits, undo, driver, publish, unpublish,
    delete; `viewOnly` in plan summaries; the planner shows a note linking to the practice
    plan). Every seed run (the nightly reset) makes a `practice` plan ("Practice plan", draft,
    its own `PRACTICE-` copy of the day's stops, the day vans); a plan a visitor creates is
    one too. Practice plans never reach `/v1/driver/today` or driver actions, the simulator,
    `republish_left`, Live Ops (which links to it) or Analytics: new queries over published
    plans must skip them too (`Plan.demo_kind.is_distinct_from("practice")`).
    **Try the driver app (#146):** `app/driver/visitor.py`, `POST /v1/auth/demo-driver` (no
    login; `GET` says whether it's offered). Only with `DRIVER_DEMO_ENABLED` (refused in prod)
    and the demo org (`demo_driver_org()`, SECURITY DEFINER). Each session makes a visitor
    driver, a van and a 6-stop route (invented customers with no phone, 2 with COD) in the
    day's one `visitor` plan at the "Visitors" depot; caps in Redis (at once, per IP per hour,
    per day). Visitor stops are the one place a delivery code reaches a driver: `demoCode`
    (derived by `visitor_code`, never stored), labelled as a demo in the app. A demo org's
    drivers never store GPS: `/v1/tracking/pings` ignores their pings and POD locations are
    dropped; a visitor's "delivered" without a photo gets the sample photo. Simulator,
    Analytics and the seed skip visitor plans like practice ones
    (`demo_access.operational(Plan.demo_kind)`); new queries over the demo's operations must too.
    `simulate-trip` (`app/simulate.py`, dev and staging only: the CLI refuses otherwise, and
    it only touches the demo org) drives a demo route with fake pings through `tracking.ingest`
    and `tracking.publish`, for live-map demos without a phone. `simulate-demo` (#121, the
    public demo's Compose service) drives every route by the plan's clock (the featured
    driver's only if no phone started it 30 min after its planned start, and only while every
    ping on it is the simulator's: `FEATURED_TAKEOVER_S`, `_ours`) (#133, `day_plan` -> `Knot`s, `follow`): started as of `planned_start_s`, at each stop
    from `planned_arrival_s` to `planned_departure_s`, outcomes recorded with those times (by
    the window's end, so no missed-window alerts) through `actions.complete_stop` (`outcome_of`:
    ~8% failed, fixed per stop; deliveries upload `app/assets/demo-pod.jpg` via
    `PhotoStore.upload` with the cash due), ended at `planned_end_s`. Started late (a deploy, a
    restart) it catches up: due stops first, then the van where the plan has it. A demo plan of today
    or tomorrow a visitor unpublished and left for 30 min (`REPUBLISH_AFTER_S`) is published again
    by the system (`republish_left`, no user), unless it can't be.
  - **Running it:** `python -m app` (it also works on Windows, where psycopg's async mode needs a
    selector event loop). The API depends on `../optimizer`: `pip install -e ../optimizer` before
    `pip install -e ".[dev]"`. `api/Dockerfile` builds the image (API and worker) from the repo
    root: `docker build -f api/Dockerfile .` (`api/Dockerfile.dockerignore` keeps the context
    small).
- `optimizer`: Python library around OR-Tools (`routewise_optimizer`), with no web framework; the API
  calls it. Solver modules (`vrptw.py`, `checks.py`) do no I/O. `matrix_builder.py` is the only
  module that makes network calls (to OSRM), through an injected `fetch` callable so tests can
  fake it. See "Solver" below.
- `infra/docker-compose.yml`: Postgres 16 with PostGIS and TimescaleDB (`timescale/timescaledb-ha`,
  pinned to the same tag as the `python (api)` CI job; change both together), Redis, OSRM,
  SeaweedFS (`s3`, S3-compatible photo storage; same tag as CI). OSRM
  data lives in `infra/osrm/data` (git-ignored).
- `infra/deploy/` (#124, ADR 0004): the public demo on one box. `compose.yml` (everything,
  only Caddy publishes ports; Caddy 172.30.0.10 and web 172.30.0.11 are the
  `FORWARDED_ALLOW_IPS`), `Caddyfile`, the box's `.env.example` (`DOMAIN` is the one address
  setting) and POSIX `sh` scripts (LF via `.gitattributes`, shellchecked in CI). Runbook:
  `infra/deploy/README.md`. `apps/web/Dockerfile` builds the console with
  `NEXT_OUTPUT=standalone`. `.github/workflows/deploy.yml` (manual or a `demo-*` tag) pushes
  multi-arch images to GHCR and runs `deploy.sh <commit>` over SSH (secrets in the `demo`
  environment). Image tags change in `compose.yml`, CI and the README together.

## Commands

- `pnpm dev` / `pnpm build` / `pnpm typecheck` run through Turborepo
- `pnpm --filter @routewise/web <script>` targets one workspace
- `pnpm infra:up` / `pnpm infra:down` start and stop the Docker services
- `pnpm dev:up` / `pnpm dev:down` (`infra/dev/`, PowerShell 7): the whole dev stack, fresh: stops
  this repo's running API/worker/web first, then infra, migrations, worker, API on 0.0.0.0, web
  (logs in `.dev/logs/`), checks they run this checkout's commit, and `seed-demo --publish
  --if-no-plan`. `/health` and the startup lines carry `commit` (`app/build_info.py`;
  `GIT_COMMIT` in images).
- In `api/` or `optimizer/`: `pip install -e ".[dev]"`, then `pytest` and `ruff check .`
- In `optimizer/`: `python -m routewise_optimizer.bench` runs the Delhi NCR benchmark (solver vs
  nearest neighbour) on the committed dataset and saved OSRM matrix. Results go in
  `optimizer/BENCHMARK.md`. Tests marked `bench` run it in CI (about 15 s); skip them locally with
  `pytest -m "not bench"`.
- `pnpm osrm:prepare` downloads and prepares the OSRM map data for the Delhi NCR region (see
  `infra/osrm/README.md`). Tests marked `osrm` need it running and are skipped otherwise,
  including in CI.
- In `api/`: `python -m app.cli db-bootstrap --admin-url <superuser URL>` creates the database
  roles, the database, extensions and grants (idempotent). `alembic upgrade head` migrates the
  database in `MIGRATION_DATABASE_URL` (the owner role). After changing
  `app/db/models.py`, run `alembic revision --autogenerate -m "..."` and review the result;
  `tests/test_db_schema.py` fails if the models and the migrations disagree.
- In `api/`: tests marked `integration` need Postgres and Redis (`pnpm infra:up`). They are
  skipped when those are down, but CI sets `REQUIRE_INTEGRATION=1` so they always run there.
- `Invoke-Pester infra` tests the PowerShell infra scripts (Pester 5+); these run in CI.
- In `api/`: `tests/fixtures/orders_delhi_ncr.csv` / `.xlsx` are the synthetic sample orders
  (regenerate with `python tests/fixtures/make_orders_fixture.py`; its docstring lists the
  deliberate errors by row).
- In `apps/web`: `pnpm test` runs Vitest (unit, components, route handlers, proxy).
  `pnpm build && pnpm test:e2e` runs Playwright against `next start` and a mock API
  (`e2e/mock-api.mjs`), desktop and tablet, with axe checks. `playwright test -c
  playwright.real.config.ts` runs the one real-API test; it needs a running API and
  `E2E_EMAIL` / `E2E_PASSWORD` / `E2E_ORG_NAME` for a seeded org admin. CI runs all three.

## Solver (`optimizer/routewise_optimizer`)

- **Units: whole meters and whole seconds, as `int`, everywhere.** OR-Tools needs integers. Floats
  become integers in exactly one place: `units.to_meters` / `units.to_seconds` (nearest integer,
  halves round up). `matrix_builder` uses them. `vrptw` never converts and raises `TypeError` on
  non-integers. Don't call Python's `round()` on distances or times: it rounds halves to even, so
  results drift from `units`.
- **Clock times are seconds since midnight** (time windows, shifts, `arrival_s`), the same as
  `timeWindow` in `packages/shared`.
- **`vrptw.solve(VrpProblem) -> VrpSolution`** (CVRPTW):
  - **Capacity:** the total demand on a route can't exceed the vehicle's capacity.
  - **Time:** stop time windows and vehicle shifts are both hard limits. Travel time from i to
    j is the service time at i plus the duration from i to j. Vehicles may wait for a window to
    open.
  - **Depots:** each vehicle can have its own start and end depot.
  - **Every matrix row must be a stop or a depot.**
- **`arrival_s` is when service starts.** Any waiting happens before it. Reported times are
  tight: each stop is served as early as possible, vehicles leave as late as that allows, and
  return as early as possible.
- **Dropping stops:** any stop can be dropped at its `drop_penalty`. The default, 10,000 km
  worth, means "only if it can't fit". `required=True` stops are never dropped. If one can't be
  served, `status == "infeasible"`; the solver doesn't raise.
- **The cost is distance-based.** Total meters, plus `fixed_cost` per used vehicle if that's
  set, plus the long-leg penalty (#49, compactness: stop-to-stop legs over
  `long_leg_threshold_m` cost `long_leg_penalty_pct`% extra on the excess, via `arc_costs`).
  The penalty is cost only: reported km and `check_solution` use real meters. Time is a
  constraint, not a cost. Time-based costs and route balancing will come later through
  profiles; don't add them ad hoc to `vrptw.py`.
- **Same input, same plan.** `SolveOptions.solution_limit` ends the search (the time limit is
  only a cap; `VrpSolution.hit_time_limit` says when the cap was hit, and then a rerun may
  differ). Multi-start: `start_variants` (fixed `STARTS`) + `best_of` (lowest objective, ties
  to the earlier start), or `solve_multi` in one call. Never add randomness or clock-dependent
  choices to the search.
- **Validate solutions with `checks.check_solution(problem, solution)`.** It recomputes every
  route independently. Tests and the benchmark should run every solution through it.

## Conventions

- Domain types are defined twice: `packages/shared/src/index.ts` (TS) and `api/app/schemas.py`
  (Pydantic). Change both together. JSON uses camelCase on the wire.
- Coordinates are WGS84 and ordered `{ lat, lng }` in app code. OSRM and PostGIS use lng,lat order,
  so convert at the boundary.
- **Money is integer paise** (`bigint` in Postgres, `int` in Python, `number` typed as `Paise` in
  `packages/shared`), never floats or rupees. Name columns and fields `*_paise` / `*Paise`.
  Convert to rupees only for display.
- **Database:** models live in `api/app/db/models.py`, and every schema change is an Alembic
  migration in `api/migrations/`. Migrations never import app models (copy any constants they
  need). Every tenant table has `org_id NOT NULL`. References between tenant rows use
  `same_org_fk` (`(org_id, x_id)` -> `(org_id, id)`), so a row can't point at another org's row.
  Statuses are `text` + `CHECK`, not Postgres enums. Locations are `geography(Point, 4326)` with a
  GiST index. Clock times are seconds since midnight; distances are meters.
- Never commit `.env`. Add new variables to `.env.example` with a safe default.
- Add shadcn components with the CLI (`pnpm dlx shadcn@latest add <name>` in `apps/web`) instead of
  writing them by hand.
