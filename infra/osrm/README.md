# OSRM data

The `osrm` service in `infra/docker-compose.yml` serves preprocessed OpenStreetMap
data from `infra/osrm/data/`. That folder is git-ignored, so build the data once
per machine.

1. Download a regional extract from https://download.geofabrik.de, for example
   `india/northern-zone-latest.osm.pbf`, and save it as `infra/osrm/data/region.osm.pbf`.
2. Preprocess it (run from the repo root, takes a few minutes per region):

   ```sh
   IMG=ghcr.io/project-osrm/osrm-backend:v5.27.1
   docker run --rm -t -v "$PWD/infra/osrm/data:/data" $IMG osrm-extract -p /opt/car.lua /data/region.osm.pbf
   docker run --rm -t -v "$PWD/infra/osrm/data:/data" $IMG osrm-partition /data/region.osrm
   docker run --rm -t -v "$PWD/infra/osrm/data:/data" $IMG osrm-customize /data/region.osrm
   ```

3. Start it: `pnpm infra:up`. To check it's running:
   `curl "http://localhost:5000/route/v1/driving/77.209,28.6139;77.2167,28.6448"`

To use a different file name, set `OSRM_REGION` in `.env` to the base name.
