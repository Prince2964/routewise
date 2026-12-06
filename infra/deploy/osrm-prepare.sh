#!/bin/sh
# Prepare OSRM's road network on the box (#124): the same steps as infra/osrm/prepare.ps1
# (dev), with the box's own (arm64) images. Download the extracts, cut each to OSRM_BBOX and
# merge them, then osrm-extract (car) -> partition -> customize. Once, and again to refresh the
# map or change the region. Delhi NCR needs about 4 GB of memory and 2 GB of disk.
set -eu
cd "$(dirname "$0")"
val() { sed -n "s/^$1=//p" .env | tail -n 1; }
region=$(val OSRM_REGION); urls=$(val OSRM_PBF_URLS); bbox=$(val OSRM_BBOX)
data=$(val OSRM_DATA_DIR); data=${data:-./osrm-data}
osrm=ghcr.io/project-osrm/osrm-backend:v6.0.0
osmium=routewise/osmium:1.15
if [ -z "$region" ] || [ -z "$urls" ]; then echo "set OSRM_REGION and OSRM_PBF_URLS in .env"; exit 1; fi

mkdir -p "$data/sources" "$data/work"
data=$(cd "$data" && pwd)
docker build -q -t "$osmium" -f ../osrm/osmium.Dockerfile ../osrm >/dev/null
run() { image=$1; shift; echo "> $*"; docker run --rm -v "$data:/data" "$image" "$@"; }

parts=""
n=0
for url in $(echo "$urls" | tr ',' ' '); do
  file=$(basename "$url")
  echo "> download $file"
  curl -fL --retry 3 -z "$data/sources/$file" -o "$data/sources/$file" "$url"
  if [ -n "$bbox" ]; then
    run "$osmium" osmium extract --bbox "$bbox" --strategy complete_ways --set-bounds --overwrite \
      -o "/data/work/$region.part$n.osm.pbf" "/data/sources/$file"
    parts="$parts /data/work/$region.part$n.osm.pbf"
  else
    parts="$parts /data/sources/$file"
  fi
  n=$((n + 1))
done
if [ "$n" -gt 1 ] && [ -z "$bbox" ]; then
  echo "several OSRM_PBF_URLS need an OSRM_BBOX (extracts are merged after cutting)"; exit 1
fi
if [ "$n" -gt 1 ]; then
  # shellcheck disable=SC2086 # one argument per part
  run "$osmium" osmium merge --overwrite -o "/data/$region.osm.pbf" $parts
else
  run "$osmium" cp "${parts# }" "/data/$region.osm.pbf"
fi
run "$osrm" osrm-extract -p /opt/car.lua "/data/$region.osm.pbf"
run "$osrm" osrm-partition "/data/$region.osrm"
run "$osrm" osrm-customize "/data/$region.osrm"
rm -rf "$data/work"
echo "ready: $data/$region.osrm (restart osrm: docker compose restart osrm)"
