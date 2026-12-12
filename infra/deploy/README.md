# Deploying the public demo

[ADR 0004](../../docs/adr/0004-demo-hosting.md) has the decisions: Oracle Cloud Always Free
(Ampere A1, arm64), everything on one box behind Caddy, the domain in one setting (`DOMAIN`),
demo data only.

| File | What it does |
|---|---|
| `compose.yml` | The whole stack: Postgres, Redis, OSRM, SeaweedFS, `migrate` (one-shot), API, worker, simulator, console, Caddy. Only Caddy publishes ports. |
| `Caddyfile` | HTTPS for `DOMAIN` (console), `api.DOMAIN` and `s3.DOMAIN`; HSTS; body limits. |
| `.env.example` | The box's settings. Copied to `.env` (never committed) by `gen-env.sh`. |
| `gen-env.sh` | Creates `.env` and fills in every empty secret (random hex), mode 600. |
| `osrm-prepare.sh` | Downloads and prepares the road network on the box (arm64 images). |
| `deploy.sh <commit>` | Checks out a commit, pulls its images, `up -d`, waits until `/health` reports it, then checks that `https://DOMAIN/` without cookies ends on `https://DOMAIN/login` (no internal address in a redirect). The deploy workflow runs it over SSH. |
| `setup.sh` | Once, after the first deploy: creates the demo org and publishes today's plan. |
| `hugepages.sh` | Once, after the first deploy: backs Postgres's shared buffers with huge pages, which also keeps the box out of Oracle's idle reclaim (below). |
| `nightly-reset.sh` | Cron at 05:00 IST: stop the simulator, `seed-demo --reset --publish --around-the-clock` (today's staggered shifts and tomorrow's 00:00–05:00 night plan, so vans are on the road at any hour), purge the geocode cache, start it again (#122). |

Addresses, all from `DOMAIN`:

| Address | Serves |
|---|---|
| `https://DOMAIN` | the console (Try the demo on the login page) |
| `https://api.DOMAIN` | the API: the console's server, phones, the live WebSocket |
| `https://s3.DOMAIN` | photo uploads (presigned POSTs from the phones) |

## First setup

### 1. The VM (Oracle Cloud)

- Home region Mumbai (`ap-mumbai-1`), or Hyderabad (`ap-hyderabad-1`) if A1 has no capacity.
  Upgrade the account to Pay As You Go (still ₹0 within Always Free).
- Compute -> Instances -> Create: image **Canonical Ubuntu 24.04** (aarch64), shape
  **VM.Standard.A1.Flex, 4 OCPU, 24 GB** (the demo runs on 2 OCPU / 12 GB too: optimizing is
  slower, see below), boot volume 100 GB, a public IPv4 address, your SSH
  public key.
- Networking -> the VCN's default security list: add ingress TCP 80 and 443 and UDP 443 from
  `0.0.0.0/0` (22 is there already).

### 2. DNS

At the registrar, two A records to the VM's public IP: `DOMAIN` and `*.DOMAIN` (or three:
`DOMAIN`, `api.DOMAIN`, `s3.DOMAIN`). Caddy gets the certificates on first start; the records
must resolve before then.

### 3. The box

SSH in as `ubuntu`:

```sh
sudo timedatectl set-timezone Asia/Kolkata
# Ubuntu on Oracle also has its own firewall (iptables) that only lets 22 in. The new rules
# must go above its REJECT line: find that line's number N (5 on the 2026-12 image), insert at N.
sudo iptables -L INPUT --line-numbers -n
N=5
sudo iptables -I INPUT $N -p tcp -m state --state NEW --dport 80 -j ACCEPT
sudo iptables -I INPUT $N -p tcp -m state --state NEW --dport 443 -j ACCEPT
sudo iptables -I INPUT $N -p udp --dport 443 -j ACCEPT
sudo netfilter-persistent save
# Swap, in case a big optimize and the rest peak together
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile
sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
# Docker
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && exit   # log in again for the group
# The repository (the compose file and scripts; images come from GHCR)
sudo mkdir -p /opt/routewise && sudo chown ubuntu: /opt/routewise
git clone https://github.com/Prince2964/routewise.git /opt/routewise
cd /opt/routewise/infra/deploy
./gen-env.sh                 # .env with generated secrets
nano .env                    # set DOMAIN=your-domain (nothing else needs changing)
./osrm-prepare.sh            # ~20 min: downloads ~1.5 GB, prepares Delhi NCR
```

SSH: keys only, no root login (Oracle's Ubuntu image already has both).

### 4. The deploy secrets

On your computer, a key pair used only for deploys:

```sh
ssh-keygen -t ed25519 -N "" -C routewise-deploy -f routewise-deploy
ssh-keyscan -t ed25519 <VM IP>          # the line for DEPLOY_KNOWN_HOSTS
```

Append `routewise-deploy.pub` to `~/.ssh/authorized_keys` on the box. On GitHub: Settings ->
Environments -> New environment `demo` -> add secrets:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | the VM's public IP |
| `DEPLOY_USER` | `ubuntu` |
| `DEPLOY_SSH_KEY` | the private key (`routewise-deploy`, the whole file) |
| `DEPLOY_KNOWN_HOSTS` | the `ssh-keyscan` line |

### 5. Deploy, then seed

1. Actions -> **Deploy** -> Run workflow (branch `main`). It builds both images for amd64 and
   arm64 (~10 min), pushes `ghcr.io/prince2964/routewise-{api,web}:<commit>`, logs the box in
   to GHCR with the run's token and runs `deploy.sh <commit>`.
2. On the box: `/opt/routewise/infra/deploy/setup.sh` (creates the demo org, publishes today),
   then `/opt/routewise/infra/deploy/hugepages.sh` (see Oracle's idle rule below).
3. The nightly reset, `crontab -e`:

   ```
   0 5 * * * /opt/routewise/infra/deploy/nightly-reset.sh >> "$HOME/routewise-reset.log" 2>&1
   ```

4. An uptime check (e.g. UptimeRobot, free) on `https://api.DOMAIN/ready`.

Check: `https://DOMAIN` -> Try the demo -> Live Ops shows vans moving (the simulator), and
`https://api.DOMAIN/health` shows the commit.

## A 2 OCPU / 12 GB VM

The first box (2026-12-07) got 2 OCPU / 12 GB, not 4 / 24. Memory is no concern: the whole
stack uses about 1.1 GB (OSRM 440 MB; ~4.6 GB with the huge pages below), and `osrm-prepare.sh` peaks at about 0.6 GB. CPU is:
the solver runs `OPTIMIZE_STARTS` processes at once, and the 200-stop benchmark on that box
took 44.8 s with 3 starts (over the 30 s cap, so `hitTimeLimit`) but 19.9 s with 2, with the
same routes (643.9 km, 9 vans, 0 unserved). So on 2 OCPU, add `OPTIMIZE_STARTS=2` to `.env`
and `docker compose up -d`. Measure again with:

```sh
docker compose run --rm --no-deps -T api python -m routewise_optimizer.bench --starts 2 \
  --solution-limit 500 --van-cost-km 225 --long-leg-threshold-m 3500 --long-leg-penalty-pct 600 \
  --time-limit 120
```

(`--production` sets 3 starts whatever `--starts` says.)

## Oracle's idle rule

Oracle may reclaim an Always Free instance that is idle: over 7 days, CPU (95th percentile),
network and, on A1, memory all under 20% (checked 2026-12-07 in Oracle's "Always Free
Resources" page). The demo's CPU and network are far below that, and its memory was about 5%
by Oracle's metric (`MemoryUtilization`, namespace `oci_computeagent`). `hugepages.sh` puts
Postgres's shared buffers (a quarter of the box's memory, sized by the image) on huge pages,
which the kernel reserves up front: about 3 GB on a 12 GB box, so memory use stays near 40%
whatever the demo does. The setting is in `/etc/sysctl.d/60-routewise-hugepages.conf`; run the
script again if `shared_buffers` changes (it reads `shared_memory_size_in_huge_pages`).

## Everyday

All from `/opt/routewise/infra/deploy` (`docker compose` reads `.env` and `compose.yml` here):

- **Deploy:** Actions -> Deploy -> Run workflow, or push a tag `demo-*`. Without the `DEPLOY_*`
  secrets it only pushes images.
- **Logs:** `docker compose logs -f api worker simulator` (OTPs, delivery codes and tracking
  links appear here: the demo's SMS sender is the console).
- **Reset now:** `./nightly-reset.sh`.
- **Change the domain:** set `DOMAIN` in `.env`, update DNS, `docker compose up -d`.
- **Rotate a secret:** empty it in `.env`, `./gen-env.sh`. The database passwords are set when
  the database is created; rotating those means `ALTER ROLE` too (or a fresh `pgdata` volume
  and `./setup.sh`: the demo has nothing worth keeping).
- **Driver app on the demo:** a build with `EXPO_PUBLIC_API_URL=https://api.DOMAIN`. For the
  Play review login set `DEMO_LOGIN_PHONE` in `.env` (e.g. `+919000021001`), `./gen-env.sh`
  (generates `DEMO_LOGIN_CODE`), `docker compose up -d`.
- **Try the driver app (#146):** the login screen offers it while `DRIVER_DEMO_ENABLED=true`
  (the default here; the API refuses it with `APP_ENV=prod`). Each tap makes a visitor driver,
  a van `VISIT-n` and 6 invented stops in the day's "Visitors" plan (its own depot on Live
  Ops). Caps: 20 sessions at once (then "try again in a few minutes"), 3 per IP per hour, 100
  a day. The simulator ends a session after 2 hours (route completed, tokens revoked) and
  places the van at its last stop; no GPS from a demo driver is stored, and the nightly reset
  deletes the rest. To turn it off: `DRIVER_DEMO_ENABLED=false` in `.env`,
  `docker compose up -d`. Sessions in the last day (all, still on):
  `docker compose exec postgres psql -U routewise -d routewise -c "SELECT count(*), count(*) FILTER (WHERE is_active) FROM users WHERE phone LIKE '+9190009%' AND created_at > now() - interval '1 day'"`.

## Moving to the fallback (x86 VM, student credits)

Same steps on Ubuntu 24.04 x86: the images are multi-arch. `osrm-prepare.sh` again (prepared
files are made on the box), `./gen-env.sh` (new secrets), deploy, `./setup.sh`, DNS to the new
IP.

## A local run of the box stack

With Docker Desktop and the dev OSRM data (`pnpm osrm:prepare`):

```sh
cd infra/deploy && ./gen-env.sh
# in .env: DOMAIN=localhost TLS_ISSUER=internal IMAGE_REGISTRY=local IMAGE_TAG=dev OSRM_DATA_DIR=../osrm/data
docker compose build && docker compose up -d && ./setup.sh
```

Then `https://localhost` (Caddy's own CA: accept the warning). `/health` says `commit:
unknown` (no `GIT_COMMIT` in a local build). It has its own volumes and publishes only 80 and
443, so it can run next to the dev stack. Remove it with `docker compose down -v`.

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
| Console (ours) | `apps/web/Dockerfile` on `node:22-alpine` | yes |

CI builds both of our images natively on arm64, solves a small routing problem with OR-Tools,
migrates a database, checks the API's `/health` and `/ready` and the console's `/login`, and
validates the deploy files (shellcheck, `docker compose config`, `caddy validate`). The
third-party images are started at the tags above. Changing a tag: change it here, in CI and in
`compose.yml` together.

OSRM's prepared files (`.osrm*`) are built on the box itself (`osrm-prepare.sh` with the arm64
image), never copied from an x86 machine.
