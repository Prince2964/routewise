"""Parsers for the cells of an orders file. Each returns the value or raises ValueError with a
message the dispatcher can act on ("'98765' is not a valid 10-digit number").

Units follow the rest of the app: money in integer paise, clock times in seconds since
midnight, dates as `datetime.date`.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

DAY_S = 86_400

# --------------------------------------------------------------------------- money

_ZERO_WORDS = {"", "-", "--", "—", "na", "n/a", "nil", "none", "prepaid", "paid", "online", "0"}
_CURRENCY = re.compile(r"(?i)(₹|rs\.?|inr|/-)")


def parse_cod_paise(raw: str) -> int:
    """'₹1,250', 'Rs. 1250/-', '1250.50', 'prepaid', '' -> integer paise (₹1 = 100)."""
    s = (raw or "").strip()
    if s.lower() in _ZERO_WORDS:
        return 0
    s = _CURRENCY.sub("", s).replace(",", "").replace(" ", "")
    try:
        amount = Decimal(s)
    except InvalidOperation:
        raise ValueError(f"COD '{raw.strip()}' is not an amount") from None
    if amount < 0:
        raise ValueError("COD can't be negative")
    if amount > Decimal(10000000):  # ₹1 crore: almost certainly a typo
        raise ValueError(f"COD '{raw.strip()}' is too large")
    # Round to the nearest paisa, halves up (same rule as units.to_meters in the optimizer).
    return int((amount * 100).quantize(Decimal(1), rounding="ROUND_HALF_UP"))


# --------------------------------------------------------------------------- time windows

_TIME = re.compile(
    r"^\s*(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?\s*$", re.IGNORECASE
)
_COMPACT = re.compile(r"^\s*(?P<h>\d{2})(?P<m>\d{2})\s*$")  # 1000
_RANGE_SPLIT = re.compile(r"\s*(?:-|–|—|\bto\b|\btill\b)\s*", re.IGNORECASE)


def _clock(text: str) -> tuple[int, bool]:
    """'10am' / '10:30' / '1000' -> (seconds, had_am_pm)."""
    m = _COMPACT.match(text)
    if m:
        h, mins, ap = int(m["h"]), int(m["m"]), None
    else:
        m = _TIME.match(text)
        if not m:
            raise ValueError
        h, mins, ap = int(m["h"]), int(m["m"] or 0), m["ap"]
    if mins > 59:
        raise ValueError
    if ap:
        if not 1 <= h <= 12:
            raise ValueError
        pm = ap.lower().startswith("p")
        h = (h % 12) + (12 if pm else 0)
    elif h > 24 or (h == 24 and mins):
        raise ValueError
    return h * 3600 + mins * 60, bool(ap)


def parse_time_window(raw: str) -> tuple[int, int] | None:
    """'10am-12pm', '10:00-12:00', '10-12', '10 AM to 12 PM', '1000-1200' -> (start_s, end_s).
    Empty -> None (any time). A shared am/pm applies to both ends ('10-12pm' -> 10:00-12:00).
    """
    s = (raw or "").strip()
    if not s or s.lower() in {"-", "any", "anytime", "any time", "all day"}:
        return None
    parts = _RANGE_SPLIT.split(s)
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"time window '{s}' should look like 10:00-12:00 or 10am-12pm")
    try:
        (start, start_ap), (end, end_ap) = _clock(parts[0]), _clock(parts[1])
    except ValueError:
        raise ValueError(f"time window '{s}' should look like 10:00-12:00 or 10am-12pm") from None
    # "10-12pm": the am/pm on the end applies to a bare start when that makes a valid range.
    if end_ap and not start_ap and start + 12 * 3600 < end:
        start += 12 * 3600
    # Bare hours with no am/pm: "2-5" in delivery slots means afternoon.
    if not start_ap and not end_ap and start < end and end <= 8 * 3600:
        start, end = start + 12 * 3600, end + 12 * 3600
    if end <= start:
        raise ValueError("delivery window ends before it starts")
    return start, end


# --------------------------------------------------------------------------- dates

_DATE_FORMATS = (
    "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y",
    "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d %b %y", "%b %d %Y",
)  # fmt: skip
_EXCEL_EPOCH = date(1899, 12, 30)


def parse_delivery_date(raw: str | date | datetime) -> date:
    """Indian day-first dates ('18/11/2026', '18-11-26', '18 Nov 2026'), ISO dates, Excel
    serial numbers ('46344') and dates already parsed by the xlsx reader."""
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = (raw or "").strip().replace(",", "")
    if not s:
        raise ValueError("delivery date is empty")
    if re.fullmatch(r"\d{5}(\.0+)?", s):  # Excel serial (days since 1899-12-30)
        return _EXCEL_EPOCH + timedelta(days=int(float(s)))
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    # "2026-11-18 00:00:00" from spreadsheets saved as text
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        raise ValueError(f"date '{s}' should look like 18/11/2026") from None


# --------------------------------------------------------------------------- the rest

_PINCODE = re.compile(r"^[1-9][0-9]{5}$")
_PINCODE_IN_TEXT = re.compile(r"(?<!\d)([1-9]\d{2})\s?(\d{3})(?!\d)")


def parse_pincode(raw: str) -> str:
    """'110 017', '110017.0' (Excel numbers) -> '110017'."""
    s = re.sub(r"\s+", "", (raw or "").strip())
    s = re.sub(r"\.0+$", "", s)
    if not _PINCODE.match(s):
        raise ValueError(f"pincode '{(raw or '').strip()}' must be 6 digits")
    return s


def pincode_in_text(text: str) -> str | None:
    """The last 6-digit pincode written inside an address, if any ('Saket, Delhi 110017')."""
    found = _PINCODE_IN_TEXT.findall(text or "")
    return "".join(found[-1]) if found else None


def parse_units(raw: str) -> int:
    """Packages / units for the stop: blank -> 1."""
    s = re.sub(r"\.0+$", "", (raw or "").strip())
    if not s:
        return 1
    if not re.fullmatch(r"\d{1,5}", s):
        raise ValueError(f"units '{s}' should be a whole number")
    return int(s)


def clean_text(raw: str | None, limit: int) -> str | None:
    """Collapse whitespace; None when empty. Longer values are cut at `limit` characters."""
    s = " ".join((raw or "").split())
    return s[:limit] if s else None
