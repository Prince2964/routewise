"""Phone numbers: normalize what people type into E.164 (`+919000000001`), India by default.

Accepts `9000000001`, `09000000001`, `919000000001`, `+91 90000-00001`, `0091...`, and E.164
numbers from other countries. Indian mobiles must be 10 digits starting with 6-9.
"""

from __future__ import annotations

import re

E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
_INDIAN_MOBILE = re.compile(r"^[6-9][0-9]{9}$")
_SEPARATORS = re.compile(r"[\s\-().]")


def normalize_phone(raw: str) -> str:
    """Return the E.164 form, or raise ValueError."""
    s = _SEPARATORS.sub("", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    if not s.startswith("+"):
        if _INDIAN_MOBILE.match(s):
            s = "+91" + s
        elif len(s) == 11 and s.startswith("0") and _INDIAN_MOBILE.match(s[1:]):
            s = "+91" + s[1:]
        elif len(s) == 12 and s.startswith("91") and _INDIAN_MOBILE.match(s[2:]):
            s = "+" + s
        else:
            raise ValueError("not a valid phone number")
    if not E164.match(s):
        raise ValueError("not a valid phone number")
    if s.startswith("+91") and not _INDIAN_MOBILE.match(s[3:]):
        raise ValueError("not a valid Indian mobile number")
    return s


def mask_phone(phone: str) -> str:
    """For logs: +91******0001."""
    return phone[:3] + "*" * max(0, len(phone) - 7) + phone[-4:]
