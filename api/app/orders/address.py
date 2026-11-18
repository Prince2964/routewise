"""Address normalization and the address-book key.

Two spellings of one address should get the same key, so the org's address book (and its pins,
including manual corrections) is reused: "Flat 12, Sec-18, Nr. Metro Stn, Noida" and
"flat 12 sector 18 near metro station noida" both normalize to the same text.

The key is sha256(normalized text + "|" + pincode). The shared geocode cache (#11b) stores only
this hash, never the text.
"""

from __future__ import annotations

import hashlib
import re

from app.orders.parsing import pincode_in_text

# Common abbreviations in Indian addresses -> one spelling.
_WORDS = {
    "sec": "sector", "sect": "sector", "sctr": "sector",
    "ph": "phase", "phs": "phase",
    "opp": "opposite", "oppo": "opposite",
    "nr": "near", "nbr": "near",
    "bhd": "behind",
    "apt": "apartment", "apts": "apartments", "appt": "apartment",
    "blk": "block", "bldg": "building", "flr": "floor",
    "rd": "road", "st": "street", "mkt": "market", "stn": "station",
    "ngr": "nagar", "clny": "colony", "col": "colony", "extn": "extension", "ext": "extension",
    "hno": "house",
    "gf": "ground floor", "ff": "first floor", "sf": "second floor",
}  # fmt: skip

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SPACES = re.compile(r"\s+")
_LETTER_DIGIT = re.compile(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])")


def normalize_address(text: str, pincode: str | None = None) -> str:
    """Lower case, no punctuation, abbreviations expanded, the pincode itself removed."""
    s = (text or "").lower()
    if pincode:
        s = re.sub(rf"(?<!\d){pincode[:3]}\s?{pincode[3:]}(?!\d)", " ", s)
    s = _PUNCT.sub(" ", s)
    s = _LETTER_DIGIT.sub(" ", s)  # "sec18" -> "sec 18", "12a" -> "12 a"
    words = [_WORDS.get(w, w) for w in _SPACES.split(s) if w]
    return " ".join(words)


def address_key(text: str, pincode: str | None) -> str:
    normalized = normalize_address(text, pincode)
    return hashlib.sha256(f"{normalized}|{pincode or ''}".encode()).hexdigest()


def area_of(text: str) -> str:
    """A short label for tables: the last two comma-separated parts before the pincode/city,
    e.g. "A-12, Block C, Saket, New Delhi 110017" -> "Saket, New Delhi"."""
    pin = pincode_in_text(text)
    s = text.replace(pin, "") if pin else text
    parts = [p.strip(" -") for p in s.split(",") if p.strip(" -")]
    return ", ".join(parts[-2:]) if parts else text.strip()
