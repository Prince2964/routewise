"""Phone numbers: normalize what people type into E.164 (`+919876543210`), India by default.

Accepts `9876543210`, `09876543210`, `919876543210`, `+91 98765-43210`, `0091...`, and E.164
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
    """For logs: +91******3210."""
    return phone[:3] + "*" * max(0, len(phone) - 7) + phone[-4:]
