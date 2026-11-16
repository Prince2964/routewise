# OSRM

The `osrm` service in `infra/docker-compose.yml` serves driving distances and durations from
OpenStreetMap data that has been prepared ahead of time in `infra/osrm/data/`. That folder is
git-ignored, so each machine prepares its own copy once.

- **Local dev:** Geofabrik's India **northern-zone** extract. See the coverage gap below.
- **Server (later):** full India. Change the region in `.env` (see below).

> **Coverage gap: northern-zone is not all of Delhi NCR.** It includes Delhi and Haryana
> (Gurugram, Faridabad), but stops at the Uttar Pradesh border. Points in **Noida, Greater
> Noida and Ghaziabad** get moved several kilometres to the nearest road inside the extract
> (Noida 4.0 km, Greater Noida 5.2 km, Ghaziabad 9.3 km), and their routes are wrong or
> missing. `matrix_builder` reports this per point as `snap_distance_m`.

We use the MLD pipeline (extract → partition → customize) with the car profile, and run OSRM
v6.0.0 in Docker.

## Prepare the data

Needs Docker Desktop running and a repo-root `.env` (`cp .env.example .env`).

```powershell
pnpm osrm:prepare            # or: ./infra/osrm/prepare.ps1
pnpm infra:up
```

[`prepare.ps1`](prepare.ps1):
1. Downloads `OSRM_PBF_URL` to `data/<OSRM_REGION>.osm.pbf`. If interrupted, re-run it and the
   download resumes. The file is checked against Geofabrik's `.md5`, and the download is skipped
   if the file is already there.
2. Runs `osrm-extract -p /opt/car.lua`, then `osrm-partition`, then `osrm-customize` with
   `OSRM_IMAGE`.
3. Saves each step's log as `data/<region>.<step>.log`, and a summary of time, peak RAM and disk
   use as `data/<region>.prepare.json`.

Options: `-Region`, `-PbfUrl` and `-Image` override `.env`. `-Force` deletes that region's files
and starts from scratch.

### Switching region

Set these in `.env`, then re-run the script and `pnpm infra:up`:

```dotenv
OSRM_REGION=india
OSRM_PBF_URL=https://download.geofabrik.de/asia/india-latest.osm.pbf
```

Full India needs a lot more RAM than northern-zone (see below), so prepare it on the server,
not on a 16 GB laptop.

## Check that it works

```sh
# Distance + duration matrix, Connaught Place <-> Gurugram
curl "http://localhost:5000/table/v1/driving/77.2090,28.6139;77.0266,28.4595?annotations=distance,duration"

# Route between the same points
curl "http://localhost:5000/route/v1/driving/77.2090,28.6139;77.0266,28.4595?overview=false"
```

`/table` returns **only durations** unless you add `annotations=distance,duration`.

Integration tests: `cd optimizer && pytest -m osrm`. They are skipped automatically when OSRM
isn't reachable, which is the case in CI. Set `OSRM_URL` to test a different server.

## Measurements

Measured on 2026-11-17 on a 12-thread laptop with 16 GB RAM. Docker Desktop (WSL2) was limited
to 7.4 GB. Extract: Geofabrik `northern-zone-latest.osm.pbf` dated 2026-11-16. Image:
`ghcr.io/project-osrm/osrm-backend:v6.0.0`.

**Preparation**

| Step | Time | Peak RAM |
|---|---|---|
| Download (215 MB) | ~1 min | none |
| `osrm-extract` | 217 s | **7.0 GB** |
| `osrm-partition` | 102 s | 3.1 GB |
| `osrm-customize` | 27 s | 3.3 GB |
| **Total (excluding download)** | **346 s (~6 min)** | **7.0 GB** |

**Disk:** 215 MB `.osm.pbf` plus 3.6 GB of `.osrm*` files.

**Serving** (`osrm-routed --algorithm mld --max-table-size 1000`)

| | |
|---|---|
| Startup until the first request is answered | ~20 s |
| Memory, running | 2.6 GB |
| CP ↔ Gurugram `/table` | 28.5 km / 32 min (reverse direction: 28.3 km / 32.5 min) |
| 200×200 `/table` with distance + duration (random Delhi NCR points) | cold 2.5 s, warm median **2.2 s**, 0 / 40,000 unroutable |
| 200 points through `matrix_builder` (4 blocks of 100×100, 4 in parallel) | median **1.05 s** (16 blocks of 50×50: 1.75 s) |

**Takeaways for sizing**
- `osrm-extract` almost used up the 7.4 GB Docker limit. Close heavy apps before you prepare
  data, or raise the WSL2 memory limit in `%UserProfile%\.wslconfig`.
- Full India will need much more RAM to prepare. Prepare it on the server, or on a large
  machine, and copy the `.osrm*` files across.
- With MLD, a 200×200 matrix takes about 2 s, and that time counts against the optimizer's
  30 s budget. If matrix latency becomes a bottleneck, CH (`osrm-contract` plus
  `--algorithm ch`) builds tables much faster. The trade-off is slower preparation and no
  live traffic updates.
- `--max-table-size 1000` is set in Compose because OSRM's default of 100 points rejects
  larger matrices.
