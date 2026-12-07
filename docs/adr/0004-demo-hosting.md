# ADR 0004: Hosting the public demo (India region)

- **Status:** accepted
- **Date:** 2026-12-06
- **Issue:** #20 (work: #118–#124)

## Context

Phase 1's features are in (#19, #18, #88, #80, #87, #86, #81, #30). The next step is a
**public demo**: a console anyone we send the link to can open, with vans moving on the live
map, and the driver app pointed at the same API. It holds **demo data only**. Production for a
pilot tenant comes later. It needs the real SMS provider (DLT templates), the geocoder
decision (#42, ADR 0002) and backups. This ADR covers the demo and is written so the same setup
can grow into staging.

What has to run:

| Part | Notes | Memory (approx.) |
|---|---|---|
| Console (Next.js) | Server-rendered; talks to the API server-side only (BFF). | ~250 MB |
| API (FastAPI) | `api/Dockerfile`. Public: console server, phones, the live WebSocket. | ~300 MB |
| Worker (arq) | Same image. Optimize runs `OPTIMIZE_STARTS=3` solver processes in parallel, up to 30 s each (#30). | ~300 MB + ~300 MB per start |
| Postgres 16 + PostGIS + TimescaleDB | `timescale/timescaledb-ha` (same tag as CI). Private. | 1–2 GB |
| Redis | Rate limits, live positions, job queue. Private. | < 100 MB |
| OSRM (Delhi NCR) | `pnpm osrm:prepare`; MLD data. Private. | ~1.5 GB |
| SeaweedFS (S3) | Delivery photos; phones upload with presigned POSTs, so the S3 API is public. | ~200 MB |

That is about **4.5 GB in use, 8 GB to be comfortable**. The solver is the only CPU-heavy part:
on 2 vCPUs the three starts share two cores and stop at the 30 s cap with worse routes. **4
vCPUs** keep the benchmark's numbers. Users are in India, so the box should be too.

## Decision

### Where: Oracle Cloud Always Free, Mumbai (else Hyderabad)

One Ampere A1 VM (**arm64**, 4 OCPU / 24 GB, 200 GB disk, 10 TB/month out), ₹0.
- **Region:** Mumbai (`ap-mumbai-1`). If A1 has no capacity there, choose Hyderabad
  (`ap-hyderabad-1`) as the home region. The home region is fixed when the account is created,
  so choose it at sign-up.
- **Upgrade to Pay As You Go** (still ₹0 within the Always Free limits). Oracle doesn't reclaim
  idle VMs on PAYG accounts, and A1 capacity is easier to get.
- **Every image has to run on arm64** (#123).

**Fallback:** a small VM paid with **student credits** (GitHub Student Developer Pack, e.g.
DigitalOcean or Azure for Students), in the closest region to India the provider has. It's
the same Compose stack on x86, so moving takes `docker compose up` and a re-seed. We use it only
if no A1 capacity can be had in either region, or an arm64 blocker can't be fixed.

**Not chosen:**
- A paid Indian VPS: about ₹3,400–4,100/month for 4 vCPU / 8 GB.
- Railway, Render or Fly: no Indian region, or no TimescaleDB/PostGIS.
- AWS Mumbai with RDS: right for production later, about ₹8–10k/month.

### Console: on the same box, behind Caddy

`next build` in standalone mode, in its own image (`apps/web/Dockerfile`), not Vercel.
- **Why:** ₹0, the console is next to the API (server-side calls don't leave the box), and
  one less platform.
- **What we give up:** Vercel's CDN and preview deploys. The demo doesn't need them.

### Domain: one setting

The domain isn't bought yet. Everything derives from **`DOMAIN`** in the server's `.env`:

| Address | Serves |
|---|---|
| `https://DOMAIN` | the console |
| `https://api.DOMAIN` | the API, phones and the live WebSocket (`API_PUBLIC_URL`) |
| `https://s3.DOMAIN` | presigned photo uploads (`S3_PUBLIC_URL`) |

The API's CORS and WebSocket origin (`https://DOMAIN`) and the tracking-link base
(`PUBLIC_WEB_URL`) also come from it. DNS needs three A records, or `DOMAIN` plus `*.DOMAIN`,
pointing at the VM.

### Layout on the box

```
browser ─ https://DOMAIN ───────────────┐
browser ─ wss://api.DOMAIN/v1/live ─────┤   Caddy :80/:443 (Let's Encrypt, HSTS)
phone ─── https://api.DOMAIN ───────────┤     DOMAIN     -> web:3000
phone ─── https://s3.DOMAIN (upload) ───┘     api.DOMAIN -> api:8000
                                              s3.DOMAIN  -> seaweedfs:8333 (S3 API only)
private Docker network: web -> api (server-side), postgres, redis, osrm, worker, simulator
```

- **Firewall:** only 22, 80 and 443 open.
  - SSH uses keys only, with no root login.
  - Oracle's security list and the VM's own firewall both apply.
  - Only Caddy publishes ports.
- **Files:** `infra/deploy/` (Compose, Caddyfile, the server's `.env.example`, scripts,
  runbook) and `apps/web/Dockerfile` (#124).
- **Deploy:** a GitHub Actions workflow does the following:
  1. Builds the images for amd64 and arm64 with `GIT_COMMIT` and pushes them to GHCR.
  2. Over SSH, runs `docker compose pull`, the one-shot `migrate` service, then `up -d`.
  3. Checks that `/health` reports the commit.
- **On the box:**
  - OSRM data: run `pnpm osrm:prepare` once.
  - Monitoring: a free uptime check on `/ready`.
  - Logs: Docker's `json-file` driver with rotation.

### A safe public demo

1. **Environment: `APP_ENV=staging`.**
   - `prod` refuses the console SMS sender, and the demo must never send real texts.
   - `SMS_SENDER=console`: OTPs, delivery codes and tracking links go to the logs only.
   - `GEOCODER=pincode`: no paid calls and no keys.
   - `DOCS_ENABLED=false`.
2. **Demo data only.**
   - The only org is the one `seed-demo` creates, so every name, phone and address is
     synthetic.
   - The console shows a banner in a demo org: public, reset nightly, no real data (#120).
   - Driver app: the demo login (`DEMO_LOGIN_PHONE`/`DEMO_LOGIN_CODE`, demo org only).
3. **Try the demo** (#119). The login page has a button that signs in as a separate **demo
   dispatcher** account of the demo org.
   - Its password is generated at setup, kept in the server's `.env`, and used only by the
     console's server. It never reaches the browser.
   - It's a `dispatcher`: it can plan, edit, publish and watch, but it can't change the org's
     settings or retention, see or deactivate users, invite users or delete the company.
     Those are `org_admin` only.
   - The demo admin keeps its own generated password, which isn't published.
4. **Nightly reset at 05:00 IST** (#122, host cron):
   1. Stop the simulator.
   2. Run `seed-demo --reset --publish`. It drops everything visitors did, deletes the org's
      photos, signs the demo accounts out, and reseeds and publishes today.
   3. Start the simulator again.
5. **The map always moves** (#121). A `simulator` service drives the demo routes by the
   plan's times (#133) and records outcomes at the stops through the app's own code, so the
   KPI ribbon has something to show and the day looks like the plan. The featured driver's
   route stays free for a real phone: the simulator takes it over only if nothing started it
   30 minutes after its planned start (so it raises no missed-window alerts by evening), and
   never one a phone started. It runs in dev and staging,
   demo org only.
6. **Rate limits.**
   - The API already limits OTP requests and verifies per phone and per IP, login failures per
     email and attempts per IP, and tracking-page views per IP.
   - **Client IP behind the proxies** (#118): Caddy overwrites any `X-Forwarded-For` a client
     sends, and the console forwards the address Caddy added.
   - Caddy and the web container have fixed addresses on the Docker network, and uvicorn
     trusts `X-Forwarded-For` from those two only (`FORWARDED_ALLOW_IPS`). The API isn't
     reachable any other way, so no shared secret is needed.
   - **Solver time** (#120): a per-org limit on optimize requests per hour, on top of one active
     job per plan and the worker's `max_jobs=4`.
   - **Edge:** Caddy limits request bodies to 10 MB, enough for imports.
7. **Secrets.**
   - Generate each one with `openssl rand -base64 48`: `JWT_SECRET`, the Postgres
     superuser/owner/app passwords, the S3 keys, the demo admin and dispatcher passwords and
     `DEMO_LOGIN_CODE`.
   - They live only in the server's `.env` (mode 600). Never in git, an image or a log.
   - New secrets for each environment; nothing is reused from dev.
8. **HTTPS everywhere:** Caddy gets the certificates for all three names, and HSTS is on.
9. **Maps:** OpenFreeMap tiles are fine for a demo. Settle the production tile source before
   the pilot (the #11 note on #20).
10. **Housekeeping:**
    - Already in the worker: the photo and GPS purges at 03:00 IST.
    - Add: a daily `purge-geocode-cache` in the nightly script.

### Cost per month

| | Oracle (chosen) | Fallback (student credits) |
|---|---|---|
| Server | ₹0 | ₹0 while credits last |
| Console | ₹0 (same box) | ₹0 |
| Domain | ~₹70 (~₹800/year) | ~₹70 |
| Uptime check, TLS | ₹0 | ₹0 |
| **Total** | **~₹70** | **~₹70** |

## Consequences

**Work before the first deploy:**
- #118: trusted client IP behind Caddy.
- #119: the Try the demo button and demo dispatcher.
- #120: the demo banner and optimize limit.
- #121: the simulator on staging.
- #122: the nightly reset.
- #123: arm64 images.
- #124: `infra/deploy/` and the deploy workflow.

**Needs the owner:** the Oracle account (a card is required for verification, and it's
charged nothing on Always Free/PAYG within the limits), and the domain.

**Accepted risks:**
- Oracle can reclaim or end Always Free resources, and there's no SLA. For a demo that resets
  every night, losing the box costs about an hour of setup on a new one.
- One box means no redundancy.
- The console and API share 4 cores. An optimize run slows page loads for up to 30 s.

**Before the pilot (production), not covered here:**
- MSG91 with DLT templates.
- The geocoder (#42, ADR 0002).
- Managed or backed-up Postgres with point-in-time recovery.
- The tile source.
- Separate staging and production.
- Driver app builds pointed at the production API.
