# osmium-tool for cutting/merging OSM extracts (used by prepare.ps1).
# Built locally as routewise/osmium:1.15; there is no official upstream image.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends osmium-tool time \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /data
