# Geocoder bake-off data

`delhi_ncr_places.csv`: 60 **public places** in Delhi NCR (malls, hospitals, metro stations,
markets, monuments). No personal data. `query` is written the way a dispatcher types an
address (abbreviations, partial addresses); `name` is the place's proper name.

Ground truth (`truth_lat`, `truth_lng`):

- `truth_source=osm, verified=no`: a candidate point from OpenStreetMap (Nominatim, searched
  by name). **Check each one** on satellite imagery or another map; correct it if needed and
  set `verified=yes`.
- Empty: OSM didn't find the place (or found one in another city). Fill in the point by hand,
  set `truth_source=manual` and `verified=yes`.

Because OSM supplies the candidates, unverified rows favour Nominatim; the report therefore
has a separate table for verified rows only.

Run it (calls the real APIs; keys from `api/.env`):

    python -m app.cli geocode-bakeoff --providers mappls,nominatim
    python -m app.cli geocode-bakeoff --providers mappls,nominatim --centroids indiapost=ip.csv.gz

The report goes to `docs/bakeoff/`. The results feed `docs/adr/0002`.
