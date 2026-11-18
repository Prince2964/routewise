"""Vehicle registration numbers: normalize what people type, and say whether it looks Indian.

- Standard plates: state code, RTO district (1-2 digits), series (0-3 letters), number (1-4
  digits). `dl 1la 1120`, `DL1LA1120` and `DL-1LA-1120` all become `DL-1LA-1120`; `MH12AB1234`
  becomes `MH-12AB-1234`.
- Bharat series: `22 BH 1234 AA` becomes `22-BH-1234-AA`.
- Anything else made of letters and digits is accepted as typed (upper case, separators
  collapsed to single hyphens) and flagged as unusual, so the form can ask the user to
  double-check it. Only empty or obviously invalid values are rejected.

Mirrored in packages/shared/src/registration.ts; both run the cases in
packages/shared/fixtures/registration-cases.json.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# State and union-territory codes (including retired ones still on the road).
STATE_CODES = frozenset({
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN", "GA", "GJ", "HP", "HR", "JH",
    "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL", "OD", "OR", "PB", "PY",
    "RJ", "SK", "TN", "TR", "TS", "UA", "UK", "UP", "WB",
})  # fmt: skip

_ALLOWED = re.compile(r"^[A-Z0-9 .\-]+$")
_SEPARATORS = re.compile(r"[ .\-]+")
_STANDARD = re.compile(r"^([A-Z]{2})([0-9]{1,2})([A-Z]{0,3})([0-9]{1,4})$")
_BHARAT = re.compile(r"^([0-9]{2})BH([0-9]{4})([A-Z]{1,2})$")
MAX_LENGTH = 20


@dataclass(frozen=True)
class Registration:
    value: str
    unusual: bool


def normalize_registration(raw: str) -> Registration:
    """Return the stored form and whether it is an unusual format, or raise ValueError."""
    s = (raw or "").strip().upper()
    if not s:
        raise ValueError("enter a registration number")
    if len(s) > MAX_LENGTH or not _ALLOWED.match(s):
        raise ValueError("use only letters, digits, spaces and hyphens")
    compact = _SEPARATORS.sub("", s)
    if len(compact) < 4 or not any(c.isdigit() for c in compact):
        raise ValueError("this doesn't look like a registration number")

    if m := _STANDARD.match(compact):
        state, district, series, number = m.groups()
        return Registration(
            f"{state}-{district}{series}-{number}", unusual=state not in STATE_CODES
        )
    if m := _BHARAT.match(compact):
        year, number, letters = m.groups()
        return Registration(f"{year}-BH-{number}-{letters}", unusual=False)
    return Registration(_SEPARATORS.sub("-", s).strip("-"), unusual=True)
