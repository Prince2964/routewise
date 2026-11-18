"""Real geocoding providers behind the `Geocoder` interface.

Each maps its answer to a GeocodeResult: a point, a 0..1 confidence, and the pincode the
provider placed the address in (the main input of the area check in app.geocode.assess).

- GoogleGeocoder: Google Geocoding API. Implemented and tested with recorded responses only;
  Google's terms (no use with non-Google maps, 30-day caching) clash with our MapLibre maps.
- MapplsGeocoder: Mappls (MapmyIndia). REST API key (access_token) or OAuth client credentials.
- NominatimGeocoder: OpenStreetMap's Nominatim. The public server is limited to 1 request/s
  and no bulk use (enforced in config); suitable for the bake-off or a self-hosted instance.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import SecretStr

from app.geocode import GeocodeResult, LatLng
from app.geocode.http import GeocoderUnavailable, RateLimiter, redact, with_retries

INDIA = "in"


def _pin(value: object) -> str | None:
    s = str(value or "").strip().replace(" ", "")
    return s if len(s) == 6 and s.isdigit() else None


class _Base:
    name = "base"

    def __init__(
        self,
        client: httpx.AsyncClient,
        limiter: RateLimiter | None = None,
        retry_sleep: Any = None,
    ) -> None:
        self.client = client
        self.limiter = limiter
        self._retry_kw = {"sleep": retry_sleep} if retry_sleep else {}
        self.calls = 0

    async def _get(self, url: str, params: dict, headers: dict | None = None) -> httpx.Response:
        if self.limiter:
            await self.limiter.wait()
        self.calls += 1
        try:
            return await with_retries(
                lambda: self.client.get(url, params=params, headers=headers or {}),
                provider=self.name,
                **self._retry_kw,
            )
        except httpx.HTTPError as exc:  # never let a URL with a key reach the logs
            raise GeocoderUnavailable(redact(f"{self.name}: {type(exc).__name__}")) from None


# --------------------------------------------------------------------------- Google

GOOGLE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_CONFIDENCE = {
    "ROOFTOP": 0.95,
    "RANGE_INTERPOLATED": 0.8,
    "GEOMETRIC_CENTER": 0.6,
    "APPROXIMATE": 0.3,
}


class GoogleGeocoder(_Base):
    name = "google"

    def __init__(self, client: httpx.AsyncClient, api_key: SecretStr, **kw: Any) -> None:
        super().__init__(client, **kw)
        self._key = api_key

    async def geocode(self, address: str, pincode: str | None) -> GeocodeResult | None:
        components = "country:IN" + (f"|postal_code:{pincode}" if pincode else "")
        res = await self._get(
            GOOGLE_URL,
            {
                "address": address,
                "components": components,
                "region": INDIA,
                "key": self._key.get_secret_value(),
            },
        )
        body = res.json() if res.content else {}
        status = body.get("status")
        if status == "ZERO_RESULTS":
            return None
        if status in ("OVER_DAILY_LIMIT", "OVER_QUERY_LIMIT", "REQUEST_DENIED", "INVALID_REQUEST"):
            # Google puts the reason in error_message; it doesn't echo the key, but redact anyway.
            raise GeocoderUnavailable(redact(f"google: {status}"))
        if status != "OK" or not body.get("results"):
            raise GeocoderUnavailable(f"google: unexpected status {status!r}")
        r = body["results"][0]
        loc = r["geometry"]["location"]
        confidence = GOOGLE_CONFIDENCE.get(r["geometry"].get("location_type"), 0.3)
        if r.get("partial_match"):
            confidence -= 0.2
        postal = next(
            (
                c["long_name"]
                for c in r.get("address_components", [])
                if "postal_code" in c["types"]
            ),
            None,
        )
        return GeocodeResult(
            LatLng(float(loc["lat"]), float(loc["lng"])),
            round(max(0.0, confidence), 2),
            self.name,
            _pin(postal),
        )


# --------------------------------------------------------------------------- Mappls

# geocodeLevel -> confidence, when Mappls doesn't send confidenceScore.
MAPPLS_LEVELS = {
    "houseNumber": 0.9, "houseName": 0.9, "poi": 0.85, "street": 0.75,
    "subSubLocality": 0.6, "subLocality": 0.55, "locality": 0.45, "village": 0.45,
    "subDistrict": 0.3, "district": 0.25, "city": 0.25, "state": 0.1, "pincode": 0.3,
}  # fmt: skip


class MapplsGeocoder(_Base):
    """Mappls geocoding. Authenticates with a REST API key (access_token query parameter) or,
    failing that, an OAuth token from client credentials (cached until it expires)."""

    name = "mappls"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        geocode_url: str,
        token_url: str,
        rest_key: SecretStr | None = None,
        client_id: SecretStr | None = None,
        client_secret: SecretStr | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(client, **kw)
        self.geocode_url = geocode_url
        self.token_url = token_url
        self._rest_key = rest_key
        self._client_id = client_id
        self._client_secret = client_secret
        self._token: tuple[str, float] | None = None

    async def _auth(self) -> tuple[dict, dict]:
        """(query params, headers) carrying the credentials."""
        if self._rest_key:
            return {"access_token": self._rest_key.get_secret_value()}, {}
        if self._token is None or self._token[1] < time.time() + 60:
            if not (self._client_id and self._client_secret):
                raise GeocoderUnavailable("mappls: no credentials")
            res = await self.client.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id.get_secret_value(),
                    "client_secret": self._client_secret.get_secret_value(),
                },
            )
            if res.status_code != 200:
                raise GeocoderUnavailable(f"mappls: token request failed (HTTP {res.status_code})")
            body = res.json()
            self._token = (body["access_token"], time.time() + float(body.get("expires_in", 3600)))
        return {}, {"Authorization": f"bearer {self._token[0]}"}

    async def geocode(self, address: str, pincode: str | None) -> GeocodeResult | None:
        params, headers = await self._auth()
        query = f"{address}, {pincode}" if pincode and pincode not in address else address
        res = await self._get(
            self.geocode_url, {**params, "address": query, "itemCount": 1, "region": "IND"},
            headers,
        )  # fmt: skip
        if res.status_code in (401, 403):
            self._token = None
            raise GeocoderUnavailable(f"mappls: not authorised (HTTP {res.status_code})")
        if res.status_code == 204 or not res.content:
            return None
        if res.status_code != 200:
            raise GeocoderUnavailable(f"mappls: HTTP {res.status_code}")
        hit = _first_mappls_result(res.json())
        if hit is None:
            return None
        lat, lng = _float(hit.get("latitude")), _float(hit.get("longitude"))
        if lat is None or lng is None:
            return None
        score = _float(hit.get("confidenceScore"))
        confidence = score if score is not None else MAPPLS_LEVELS.get(hit.get("geocodeLevel"), 0.3)
        return GeocodeResult(
            LatLng(lat, lng), round(min(1.0, max(0.0, confidence)), 2), self.name,
            _pin(hit.get("pincode")),
        )  # fmt: skip


def _first_mappls_result(body: Any) -> dict | None:
    """Mappls has answered with `copResults` as an object or a list, or `results`."""
    if not isinstance(body, dict):
        return None
    hits = body.get("copResults", body.get("results"))
    if isinstance(hits, list):
        return hits[0] if hits else None
    return hits if isinstance(hits, dict) and hits else None


def _float(v: object) -> float | None:
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- Nominatim


class NominatimGeocoder(_Base):
    name = "nominatim"

    def __init__(self, client: httpx.AsyncClient, *, url: str, user_agent: str, **kw: Any) -> None:
        super().__init__(client, **kw)
        self.url = url
        self.user_agent = user_agent

    async def geocode(self, address: str, pincode: str | None) -> GeocodeResult | None:
        query = f"{address}, {pincode}" if pincode and pincode not in address else address
        res = await self._get(
            self.url,
            {"q": query, "format": "jsonv2", "addressdetails": 1, "limit": 1,
             "countrycodes": INDIA},
            {"User-Agent": self.user_agent},
        )  # fmt: skip
        if res.status_code in (403, 429):
            raise GeocoderUnavailable(f"nominatim: HTTP {res.status_code} (usage policy?)")
        if res.status_code != 200:
            raise GeocoderUnavailable(f"nominatim: HTTP {res.status_code}")
        hits = res.json()
        if not hits:
            return None
        h = hits[0]
        rank = int(h.get("place_rank") or 0)
        # Nominatim has no confidence score: use how specific the match is.
        confidence = 0.9 if rank >= 30 else 0.75 if rank >= 26 else 0.5 if rank >= 19 else 0.3
        return GeocodeResult(
            LatLng(float(h["lat"]), float(h["lon"])), confidence, self.name,
            _pin((h.get("address") or {}).get("postcode")),
        )  # fmt: skip
