# ADR 0004: Hosting the public demo (India region)

- **Status:** proposed (plan only; nothing is deployed yet)
- **Date:** 2026-12-06
- **Issue:** #20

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
| Console (Next.js) | Server-rendered; talks to the API server-side only (BFF). | on Vercel |
| API (FastAPI) | `api/Dockerfile`. Public: console server, phones, the live WebSocket. | ~300 MB |
| Worker (arq) | Same image. Optimize runs `OPTIMIZE_STARTS=3` solver processes in parallel, up to 30 s each (#30). | ~300 MB + ~300 MB per start |
| Postgres 16 + PostGIS + TimescaleDB | `timescale/timescaledb-ha` (same tag as CI). Private. | 1–2 GB |
| Redis | Rate limits, live positions, job queue. Private. | < 100 MB |
| OSRM (Delhi NCR) | `pnpm osrm:prepare`; MLD data. Private. | ~1.5 GB |
| SeaweedFS (S3) | Delivery photos; phones upload with presigned POSTs, so the S3 port is public. | ~200 MB |

That is about **4 GB in use, 8 GB to be comfortable**. The solver is the only CPU-heavy part:
on 2 vCPUs the three starts share two cores and stop at the 30 s cap with worse routes. **4
vCPUs** keep the benchmark's numbers.

Users are in India, so the box should be too: Mumbai, Hyderabad, Bangalore or Delhi.
Singapore adds about 60–80 ms per request.

## Decision

### Where: Oracle Cloud Always Free (Mumbai or Hyderabad), with a VPS as the fallback

| | **Oracle Always Free** (recommended) | **Small VPS in India** (fallback) |
|---|---|---|
| Machine | Ampere A1 (**arm64**): up to 4 OCPU / 24 GB, 200 GB disk, 10 TB/month out | 4 vCPU / 8 GB x86, e.g. DigitalOcean Bangalore, Vultr Mumbai/Delhi/Bangalore, AWS Lightsail Mumbai |
| Cost | ₹0 | about $40–48/month (₹3,400–4,100); check at purchase |
| Images | Need arm64 builds of everything (below) | Same x86 images as CI |
| Risks | A1 capacity in Indian regions is often "out of capacity" when creating the VM. Idle Always Free VMs can be reclaimed: upgrade the account to Pay As You Go (still ₹0 within the free limits) to stop that. No SLA. | Monthly cost; less memory |

**Why Oracle:** 4 cores and 24 GB for free beats any VPS we'd pay for at demo stage. The whole
stack runs in Docker Compose either way, so moving to a VPS later takes `docker compose up` and
a re-seed. Demo data needs no restore. **Fall back to the VPS** if no A1 capacity can be had
within a day, or if an arm64 blocker turns up:
- `timescale/timescaledb-ha`, `redis`, `chrislusf/seaweedfs` and Caddy publish arm64 images.
- OR-Tools has aarch64 wheels, so `api/Dockerfile` builds with `--platform linux/arm64`.
- **Check first:** the `ghcr.io/project-osrm/osrm-backend` image for arm64. If it's missing,
  build OSRM from its Dockerfile.

**Not chosen:**
- Railway, Render or Fly: no Indian region, or the managed Postgres has no
  TimescaleDB/PostGIS, and OSRM's memory gets expensive there.
- AWS Mumbai with RDS: right for production later, about ₹8–10k/month for this stack. Too much
  for a demo.

### Console: Vercel, region `bom1` (Mumbai)

Next.js on Vercel with `API_URL=https://api.<domain>` and `API_PUBLIC_URL=wss://api.<domain>`
(the live WebSocket goes straight to the API; ADR 0003).
- **Vercel Hobby is for non-commercial use only.** A product demo for prospects is
  commercial, so plan on **Pro, $20/month**.
- **The ₹0 alternative:** run `next start` on the same box behind Caddy. It works, at the
  cost of a few hundred MB of memory and our own deploys.

### Layout on the box

```
console.<domain> ─ Vercel (Next) ──server-side──┐
browser ── wss://api.<domain>/v1/live ──────────┤
phone ──── https://api.<domain> ────────────────┤   Caddy :443 (Let's Encrypt, HSTS)
phone ──── https://s3.<domain> (photo upload) ──┤     api.  -> api:8000
                                                │     s3.   -> seaweedfs:8333 (S3 API only)
                                                └─ private Docker network:
                                                   postgres, redis, osrm, worker
```

- **Firewall:** only 22, 80 and 443 open.
  - SSH uses keys only, with no root login.
  - Oracle's security list and the host firewall both apply.
  - Postgres, Redis, OSRM and SeaweedFS's master/filer ports are never published.
- **Files:** `infra/deploy/compose.yml` (new; the dev compose plus `api`/`worker` images,
  Caddy and a one-shot `migrate` service) and `infra/deploy/Caddyfile`.
- **Deploy:** a GitHub Actions workflow on a tag does the following:
  1. Builds the image with `GIT_COMMIT` and pushes it to GHCR.
  2. Over SSH, runs `docker compose pull && docker compose run --rm migrate && docker compose up -d`.
  3. Checks that `/health` reports the tag's commit.

  Vercel deploys the console from `main`.
- **On the box:**
  - OSRM data: run `pnpm osrm:prepare` once, or copy `infra/osrm/data` up.
  - One-off setup: `db-bootstrap`, then `storage-bootstrap`.
  - Monitoring: a free uptime check on `/ready`.
  - Logs: Docker's `json-file` driver with rotation (`max-size`).

### A safe public demo

1. **Environment: `APP_ENV=staging`.**
   - `prod` refuses the console SMS sender, and the demo must never send real texts.
   - `SMS_SENDER=console`: OTPs, delivery codes and tracking links go to the logs only. A
     demo org always uses the console sender anyway (#15).
   - `GEOCODER=pincode`: no paid calls and no keys on the box.
   - `DOCS_ENABLED=false`.
2. **Demo data only.**
   - The only org is the one `seed-demo` creates, so every name, phone and address is
     synthetic.
   - The login page shows a banner: "Public demo. Reset every night. Don't enter real
     customer data."
   - Driver app: the demo login (`DEMO_LOGIN_PHONE`/`DEMO_LOGIN_CODE`, demo org only).
3. **Nightly reset at 05:00 IST** (host cron):
   1. Stop the simulator.
   2. Reset the demo org: drop visitors' changes (extra drivers, imports, settings, edits),
      then `seed-demo --publish`.
   3. Delete the org's photos from the bucket.
   4. Start the simulator again.
4. **The map always moves.** A `simulator` Compose service (restart: always) drives four or so
   demo routes through `tracking.ingest`, like `simulate-trip`. It never touches the featured
   driver's route, which stays free for a real phone.
5. **Rate limits.**
   - The API already limits OTP requests and verifies per phone and per IP, login failures per
     email and attempts per IP, and tracking-page views per IP (120/min).
   - **Gap:** the console calls the API from Vercel's servers, so the API sees Vercel's IPs
     and every visitor shares one per-IP bucket. One person could use up the login limit for
     everyone.
   - **Fix:** the Next server passes the visitor's IP (Vercel's `x-real-ip`, which Vercel
     overwrites so clients can't fake it) in `X-RouteWise-Client-IP`, together with a
     shared secret. The API trusts that header only when the secret matches (constant-time
     compare). Otherwise it uses the connection's address, which behind Caddy needs uvicorn's
     `--proxy-headers --forwarded-allow-ips=<caddy>`.
   - **Edge limits:** Caddy limits request size (`request_body max_size 10MB`, enough for
     imports) and requests per IP with the `caddy-ratelimit` module.
   - **Solver time:**
     - Already in place: one active job per plan, and the worker runs at most `max_jobs=4`.
     - To add: a per-org limit on optimize requests (e.g. 30 per hour) so one visitor can't
       keep the CPU busy.
6. **Secrets.**
   - Generate each one with `openssl rand -base64 48`: `JWT_SECRET` (prod and staging
     refuse the dev value), the Postgres superuser/owner/app passwords, the S3 keys, the
     console proxy secret and `DEMO_LOGIN_CODE`.
   - They live only in `/opt/routewise/.env` (mode 600) and Vercel's encrypted
     environment. Never in git, an image or a log.
   - New secrets for each environment; nothing is reused from dev.
7. **HTTPS everywhere.**
   - Certificates: Caddy gets them for `api.` and `s3.`, Vercel for the console.
   - `S3_PUBLIC_URL=https://s3.<domain>`, so presigned uploads are HTTPS too.
   - HSTS is on.
   - `API_CORS_ORIGINS=https://console.<domain>` is also the WebSocket's allowed `Origin`.
   - `PUBLIC_WEB_URL=https://console.<domain>` is the base for tracking links.
8. **Maps:** OpenFreeMap tiles are fine for a demo. Settle the production tile source before
   the pilot (the #11 note on this issue).
9. **Housekeeping already in the worker:** the photo purge (#16) and the GPS purge (#88) run
   at 03:00 IST. Add a daily `purge-geocode-cache` (the #11b note).

### Cost per month

| | Oracle + Vercel Pro | Oracle, console on the box | VPS (4 vCPU/8 GB) + Vercel Pro |
|---|---|---|---|
| Servers | ₹0 | ₹0 | ~₹3,400–4,100 |
| Vercel | ~₹1,700 ($20) | ₹0 | ~₹1,700 |
| Domain | ~₹70 (₹800/year) | ~₹70 | ~₹70 |
| Uptime check, TLS | ₹0 | ₹0 | ₹0 |
| **Total** | **~₹1,800** | **~₹70** | **~₹5,200–5,900** |

All prices are approximate (late 2026, $1 ≈ ₹85); check them at purchase.

## Consequences

**Work before the first deploy** (one issue each, all small):
1. A trusted client IP from the console (the shared-secret header) and uvicorn's proxy
   headers. Tests cover a spoofed header without the secret.
2. The simulator on `staging` for the demo org only, driving several routes, as a Compose
   service. `simulate-trip` stays dev-only for one route.
3. A full demo reset that drops visitors' changes and the org's photos, and a cron entry for it.
4. A demo banner on the login page, and a per-org optimize limit.
5. `infra/deploy/` (compose, Caddyfile, `.env.example` for the server) and the deploy
   workflow.
6. If Oracle: check that every image runs on arm64 (OSRM first).

**Accepted risks:**
- Oracle can reclaim or end Always Free resources, and there's no SLA. For a demo that resets
  every night, losing the box costs about an hour of setup on a new one.
- One box means no redundancy.

**Before the pilot (production), not covered here:**
- MSG91 with DLT templates.
- The geocoder (#42, ADR 0002).
- Managed or backed-up Postgres with point-in-time recovery.
- The tile source.
- Separate staging and production.
- Driver app builds pointed at the production API.

**Decisions for the owner:**
1. Oracle Always Free or a paid VPS.
2. Vercel Pro, or the console on the box.
3. Publish the demo console's credentials on the login page, or give them out on request.
4. The domain.
