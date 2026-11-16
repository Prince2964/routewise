# OSRM

The `osrm` service in `infra/docker-compose.yml` serves driving distances and durations from
OpenStreetMap data that has been prepared ahead of time in `infra/osrm/data/`. That folder is
git-ignored, so each machine prepares its own copy once.

- **Local dev: `delhi-ncr`.** A bounding box cut from Geofabrik's India **northern zone**
  (Delhi, Haryana) and **central zone** (Uttar Pradesh: Noida, Greater Noida, Ghaziabad), then
  merged into one file.
- **Server (later): full India.** See [Switching region](#switching-region).

We run OSRM v6.0.0 in Docker, using the MLD pipeline (extract → partition → customize) with the
car profile. osmium does the cut and merge, from a small local image built from
[`osmium.Dockerfile`](osmium.Dockerfile). Nothing needs installing on the host.

## Prepare the data

Needs Docker Desktop running and a repo-root `.env` (`cp .env.example .env`).

```powershell
pnpm osrm:prepare            # or: ./infra/osrm/prepare.ps1
pnpm infra:up
```

[`prepare.ps1`](prepare.ps1) reads these settings from `.env` (falling back to `.env.example`):

| Variable | Default (local dev) | Meaning |
|---|---|---|
| `OSRM_REGION` | `delhi-ncr` | Base name of the output files in `data/` |
| `OSRM_PBF_URLS` | northern-zone + central-zone URLs | One or more source extracts, separated by commas. The older single-URL name `OSRM_PBF_URL` still works |
| `OSRM_BBOX` | `76.75,28.15,77.65,28.95` | Optional cut, as `west,south,east,north` in degrees. **Required with several sources**, because overlapping extracts are only merged after cutting |
| `OSRM_IMAGE` | `ghcr.io/project-osrm/osrm-backend:v6.0.0` | OSRM image |

Steps:
1. **Download** each source to `data/sources/`. Downloads resume if interrupted, are checked
   against Geofabrik's `.md5`, and are cached for later runs.
2. **Cut and merge.** If a box is set, `osmium extract --strategy complete_ways` cuts each source
   to the box (roads crossing the edge are kept whole), then `osmium merge` combines the cuts
   into `data/<region>.osm.pbf`. With no box, the single source is used as-is.
3. Run **`osrm-extract -p /opt/car.lua`**, then **`osrm-partition`**, then **`osrm-customize`**.
4. Save each step's log as `data/<region>.<step>.log`, and a summary of time, peak RAM and disk
   use as `data/<region>.prepare.json`.

Options:
- `-Region`, `-PbfUrls`, `-Bbox` and `-Image` override `.env`. `-Bbox ''` turns the cut off.
- `-Force` re-downloads the sources and rebuilds.
- `-DryRun` prints the settings it resolved and the commands it would run, without running
  anything.

### Widening the box (e.g. Sonipat, Meerut)

The default box covers:
- Delhi
- Gurugram and Manesar
- Faridabad and Ballabgarh
- Noida, Greater Noida and Jewar airport
- Ghaziabad and Loni
- Bahadurgarh and Kundli

To include more of NCR, enlarge `OSRM_BBOX` in `.env`, then re-run `pnpm osrm:prepare` and
`pnpm infra:up`. The cached sources are reused, so nothing is downloaded again. For example:

| Add | `OSRM_BBOX` |
|---|---|
| Sonipat (north) | `76.75,28.15,77.65,29.10` |
| Meerut (north-east) | `76.75,28.15,77.85,29.10` |
| Sonipat + Meerut + Panipat + Rewari | `76.45,28.10,77.85,29.45` |

Sonipat, Panipat and Rewari are in Haryana (northern zone), and Meerut is in UP (central zone), so
these boxes need no new sources. For a place in another state, first check which Geofabrik zone
covers it and add that zone to `OSRM_PBF_URLS`. Then add the place to `test_osrm_coverage.py`,
which fails if a point lands far from any road. The OSRM files grow roughly with the road
network inside the box.

### Switching region

Full India, with no cut. Set this in `.env`, then re-run the script and `pnpm infra:up`:

```dotenv
OSRM_REGION=india
OSRM_PBF_URLS=https://download.geofabrik.de/asia/india-latest.osm.pbf
OSRM_BBOX=
```

Keep `OSRM_BBOX=` with an empty value. Leaving the line out means the Delhi NCR box from
`.env.example` applies. Full India needs far more RAM than a 16 GB laptop has (see the
northern-zone numbers below), so prepare it on the server.

## Check that it works

```sh
# Distance + duration matrix, Connaught Place <-> Gurugram
curl "http://localhost:5000/table/v1/driving/77.2090,28.6139;77.0266,28.4595?annotations=distance,duration"

# Connaught Place <-> Noida Sector 18
curl "http://localhost:5000/table/v1/driving/77.2090,28.6139;77.3260,28.5700?annotations=distance,duration"
```

`/table` returns **only durations** unless you add `annotations=distance,duration`.

Tests:
- `cd optimizer && pytest -m osrm` runs the tests that need a live OSRM. They are skipped when
  OSRM isn't reachable, which includes CI. `test_osrm_coverage.py` checks that Connaught Place,
  Gurugram, Faridabad, Noida, Greater Noida and Ghaziabad each land within 500 m of a road. It
  **fails** on the northern-zone setup, which stops at the UP border.
- `Invoke-Pester infra/osrm/tests` tests `prepare.ps1`'s settings logic using `-DryRun`. These
  run in CI.

## Measurements

Measured 2026-11-17 on a 12-thread laptop with 16 GB RAM. Docker Desktop (WSL2) was limited to
7.4 GB. Geofabrik extracts dated 2026-11-16. Image: `ghcr.io/project-osrm/osrm-backend:v6.0.0`.

### `delhi-ncr` (current default)

| Step | Time | Peak RAM |
|---|---|---|
| Download central-zone (336 MB; northern-zone was already cached) | 76 s | none |
| `osmium extract` northern-zone → box | 11 s | **3.7 GB** |
| `osmium extract` central-zone → box | 13 s | 3.5 GB |
| `osmium merge` | 2 s | 0.1 GB |
| `osrm-extract` | 30 s | 1.3 GB |
| `osrm-partition` | 12 s | 0.5 GB |
| `osrm-customize` | 5 s | 0.7 GB |
| **Total (excluding download)** | **73 s** | **3.7 GB** |

**Disk:** 551 MB of cached sources, plus a 45 MB `delhi-ncr.osm.pbf` and 600 MB of `.osrm*`
files.

| Serving | |
|---|---|
| Startup until the first request is answered | ~5 s |
| Memory, running | 0.4 GB |
| Connaught Place ↔ Noida Sector 18 | 18.7 km / 22.7 min (reverse direction: 17.6 km / 22.3 min) |
| Connaught Place ↔ Gurugram | 28.5 km / 32 min |
| Distance from each test place to the nearest road (CP, Gurugram, Faridabad, Noida, Greater Noida, Ghaziabad) | 20 / 5 / 1 / 4 / 1 / 19 m |
| 200 random NCR points through `matrix_builder` | 0.59 s in 100×100 blocks; 1.32 s as a single request |

### `northern-zone` (previous default, for comparison)

| | |
|---|---|
| Prep (extract / partition / customize) | 217 s / 102 s / 27 s (346 s total) |
| Peak RAM | **7.0 GB** (`osrm-extract`), almost all of the 7.4 GB Docker gets |
| Disk | 215 MB pbf plus 3.6 GB of `.osrm*` files |
| Memory, running | 2.6 GB |
| 200×200 `/table` | 2.2 s as a single request; 1.05 s through `matrix_builder` |
| Coverage | **Stops at the UP border.** Noida, Greater Noida and Ghaziabad were moved 1.8 to 9.3 km onto Delhi roads |

### Takeaways for sizing
- Cutting to a box is a big win. Compared with northern-zone alone, `delhi-ncr` covers more of
  NCR, prepares about 5× faster, needs half the peak RAM and about a sixth of the disk, and
  answers matrix requests about 2× faster. The peak now comes from the osmium cut, which
  appears to scale with the size of the source extract more than with the box.
- Full India needs much more RAM to prepare. Prepare it on the server, or on a large machine,
  and copy the `.osrm*` files across.
- `--max-table-size 1000` is set in Compose because OSRM's default of 100 points rejects
  larger matrices.
- If matrix latency becomes a bottleneck, CH (`osrm-contract` plus `--algorithm ch`) builds
  tables faster. The trade-off is slower preparation and no live traffic updates.
