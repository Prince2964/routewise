"""Validating staged rows: each row's cells -> a parsed order or row-numbered issues.

Issues are {"field", "level", "message"}. Errors block the row (fix it or skip it); warnings
don't. File-level checks (the same order ref twice, the same address twice) run over all rows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.orders.address import address_key
from app.orders.parsing import (
    clean_text,
    parse_cod_paise,
    parse_delivery_date,
    parse_pincode,
    parse_time_window,
    parse_units,
    pincode_in_text,
)
from app.phone import normalize_phone

ADDRESS_MAX = 500


@dataclass
class RowResult:
    row_number: int
    parsed: dict | None
    issues: list[dict] = field(default_factory=list)

    @property
    def status(self) -> str:
        if any(i["level"] == "error" for i in self.issues):
            return "error"
        return "warning" if self.issues else "valid"

    def error(self, field_key: str, message: str) -> None:
        self.issues.append({"field": field_key, "level": "error", "message": message})

    def warn(self, field_key: str, message: str) -> None:
        self.issues.append({"field": field_key, "level": "warning", "message": message})


def _cell(cells: list[str], mapping: dict[str, int], key: str) -> str:
    i = mapping.get(key)
    return cells[i].strip() if i is not None and i < len(cells) else ""


def validate_row(
    row_number: int,
    cells: list[str],
    mapping: dict[str, int],
    *,
    default_date: date,
    ref_prefix: str,
) -> RowResult:
    r = RowResult(row_number, None)
    get = lambda key: _cell(cells, mapping, key)

    ref = clean_text(get("externalRef"), 64) if "externalRef" in mapping else None
    if "externalRef" in mapping and not ref:
        r.error("externalRef", "Order ref is empty")
    ref = ref or f"{ref_prefix}-{row_number}"

    address = ", ".join(p for p in (clean_text(get("address"), ADDRESS_MAX),
                                    clean_text(get("address2"), 200)) if p)  # fmt: skip
    if not address:
        r.error("address", "Customer address field is empty")
    elif len(address.replace(" ", "")) < 6:
        r.error("address", f"Address '{address}' is too short to find")

    pincode: str | None = None
    raw_pin = get("pincode")
    if raw_pin:
        try:
            pincode = parse_pincode(raw_pin)
        except ValueError as e:
            r.error("pincode", _cap(str(e)))
    else:
        pincode = pincode_in_text(address)
        if not pincode and address:
            r.warn("pincode", "No pincode: the pin may be less accurate")

    phone = None
    if raw_phone := get("customerPhone"):
        try:
            phone = normalize_phone(raw_phone)
        except ValueError:
            r.error("customerPhone", f"'{raw_phone}' is not a valid 10-digit number")

    cod = 0
    try:
        cod = parse_cod_paise(get("codAmount"))
    except ValueError as e:
        r.error("codAmount", _cap(str(e)))

    demand = 1
    try:
        demand = parse_units(get("demand"))
    except ValueError as e:
        r.error("demand", _cap(str(e)))

    window = None
    try:
        if "timeWindowStart" in mapping:
            start, end = get("timeWindowStart"), get("timeWindowEnd")
            window = parse_time_window(f"{start}-{end}") if start or end else None
        else:
            window = parse_time_window(get("timeWindow"))
    except ValueError as e:
        r.error("timeWindow", _cap(str(e)))

    delivery = default_date
    if raw_date := get("deliveryDate"):
        try:
            delivery = parse_delivery_date(raw_date)
        except ValueError as e:
            r.error("deliveryDate", _cap(str(e)))

    r.parsed = {
        "externalRef": ref,
        "customerName": clean_text(get("customerName"), 120),
        "customerPhone": phone,
        "address": address,
        "landmark": clean_text(get("landmark"), 200),
        "pincode": pincode,
        "addressKey": address_key(address, pincode) if address else None,
        "demand": demand,
        "codPaise": cod,
        "windowStart": window[0] if window else None,
        "windowEnd": window[1] if window else None,
        "deliveryDate": delivery.isoformat(),
        "notes": clean_text(get("notes"), 500),
    }
    return r


def _cap(message: str) -> str:
    return message[:1].upper() + message[1:]


def cross_check(results: list[RowResult]) -> None:
    """File-level checks: an order ref used twice (error on the later rows) and the same
    address on two orders (a warning: often legitimate, worth a look)."""
    refs: dict[str, int] = {}
    addresses: dict[str, int] = {}
    for r in results:
        p = r.parsed
        if p is None or r.status == "error":
            continue
        first = refs.setdefault(p["externalRef"], r.row_number)
        if first != r.row_number:
            r.error("externalRef", f"Order ref {p['externalRef']} is also on row {first}")
            continue
        key = p["addressKey"]
        if key:
            seen = addresses.setdefault(key, r.row_number)
            if seen != r.row_number:
                r.warn("address", f"Same address as row {seen}")
