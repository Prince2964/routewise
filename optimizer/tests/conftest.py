import json
import os
import urllib.error
import urllib.request

import pytest

_OSRM_URL = os.environ.get("OSRM_URL", "http://localhost:5000").rstrip("/")


@pytest.fixture(scope="session")
def osrm_url() -> str:
    """URL of a live OSRM server (OSRM_URL, default localhost:5000). Skips the test if down."""
    try:
        with urllib.request.urlopen(
            f"{_OSRM_URL}/nearest/v1/driving/77.2090,28.6139", timeout=2
        ) as res:
            json.load(res)
    except (urllib.error.URLError, OSError, ValueError):
        pytest.skip(f"OSRM not reachable at {_OSRM_URL}")
    return _OSRM_URL
