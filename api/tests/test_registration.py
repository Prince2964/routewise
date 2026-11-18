"""Registration numbers: the shared cases (also run by packages/shared)."""

import json
from pathlib import Path

import pytest

from app.registration import normalize_registration

CASES = json.loads(
    (
        Path(__file__).resolve().parents[2] / "packages/shared/fixtures/registration-cases.json"
    ).read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[repr(c["input"]) for c in CASES])
def test_registration_cases(case) -> None:
    if case["value"] is None:
        with pytest.raises(ValueError):
            normalize_registration(case["input"])
    else:
        reg = normalize_registration(case["input"])
        assert (reg.value, reg.unusual) == (case["value"], case["unusual"])
