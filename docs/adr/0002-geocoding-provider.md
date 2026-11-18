# ADR 0002: Geocoding provider

- **Status:** Proposed. The bake-off results and the decision are filled in before #20.
- **Issue:** #11 (11b)

## Context

Every imported order address needs a pin. The geocoder must be good with messy Indian
addresses ("H.No 45, Gali no 3, Nr Shiv Mandir, Lajpat Nagar-IV"), say how sure it is, and
return the pincode it placed the address in. That pincode is the main signal of our area check.

Its terms must also fit how RouteWise works:

- We show pins on our own MapLibre maps, not the provider's.
- We keep pins in each org's address book, so an address is never paid for twice.
- We share provider results between orgs, as hashes only, in `geocode_cache`.
- We feed the pins to a route optimizer that predicts ETAs.

The code is provider-neutral: `Geocoder` in `api/app/geocode`, with Google, Mappls and Nominatim
implemented, the shared cache, and the area check in `assess.py`. This ADR picks the production
provider.

## Options

| Provider | Data in India | Confidence / pincode in answer | Cost | Terms that matter to us |
|---|---|---|---|---|
| **Google** | Strong | Location type and partial match; pincode as a component | Paid per request | Results may not be shown on non-Google maps. Coordinates may be cached for 30 days at most. Implemented and tested with recorded responses only; no key in use. |
| **Mappls** (MapmyIndia) | India specialist | `confidenceScore`, `geocodeLevel`, `pincode` | Not published: quote from sales | Not found publicly. Need written answers on storage, caching, display on our maps, and use with the optimizer. |
| **Ola Maps** | Growing; built on OSM | Not checked | Free up to 100,000 per month, then ₹0.099 per request (from 1 Sep 2026) | 2026 terms bar use "in connection with" AI/ML systems, including "algorithm optimization" and "predictive analytics", and bar benchmarking. Not tried, for those reasons. |
| **Nominatim** (OSM) | Uneven for house-level addresses; good for named places | Match rank; postcode when OSM has it | Free on the public server (1 request/s, no bulk use); self-hosting costs a server | ODbL: storing and showing results is allowed with attribution. |

## Bake-off

How it's run: `python -m app.cli geocode-bakeoff --providers mappls,nominatim`, against
`api/bakeoff/delhi_ncr_places.csv`.

- **The dataset:** 60 public places across Delhi NCR, queried the way dispatchers type them.
- **Ground truth:** candidates come from OpenStreetMap. Each one is checked by hand on
  satellite imagery and marked `verified=yes`. Because OSM truth favours Nominatim, the
  verified-only table decides.
- **Metrics:**
  - share of pins within 200 m, plus the median and 90th-percentile error
  - pincode match rate
  - how well confidence predicts accuracy
  - response time
  - cost per 1,000 lookups
- **Pincode centroids:** the run also measures how far GeoNames centroids are from the true
  points (and India Post centroids, if available). This decides whether the distance hint can
  ever be switched on.

Results: *to be added from `docs/bakeoff/geocoding-<date>.md`.*

## Decision

*To be made from the bake-off and the providers' written terms, before #20.*

## Consequences

- **Switching providers:** set `GEOCODER` and add the keys. Shared-cache entries are per
  provider, so switching starts with a cold cache.
- **Pins already stored are unaffected:** dispatchers' manual pins stay in each org's address
  book and are never shared.
- **If the chosen provider limits caching:** set `geocode_cache_ttl_s` to its limit (30 days
  is the default and the maximum). Run `python -m app.cli purge-geocode-cache` on a schedule
  (#20).
