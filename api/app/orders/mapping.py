"""Which column holds which field. Customers' files name columns differently ("Mobile No",
"Consignee", "AWB", "Amount to collect"), so common names are matched automatically and the
dispatcher confirms the mapping. A confirmed mapping is saved per header fingerprint.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    required: bool
    synonyms: tuple[str, ...]
    example: str


# Order matters: earlier fields win a column first (e.g. "order id" before "id").
FIELDS: tuple[Field, ...] = (
    Field("externalRef", "Order ref", False,
          ("order id", "order no", "order number", "order ref", "order", "ref", "reference",
           "awb", "awb no", "invoice", "invoice no", "shipment id", "id"), "ORD-24811"),
    Field("customerName", "Customer name", False,
          ("customer name", "customer", "name", "consignee", "consignee name", "receiver",
           "recipient", "contact name"), "Neha Gupta"),
    Field("customerPhone", "Phone", False,
          ("phone", "mobile", "mobile no", "mobile number", "phone number", "contact",
           "contact no", "contact number", "ph", "cell", "whatsapp"), "90000 00003"),
    Field("address", "Address", True,
          ("address", "full address", "delivery address", "shipping address", "address line 1",
           "address 1", "addr", "customer address", "location"), "A-12, Block C, Saket"),
    Field("address2", "Address line 2", False,
          ("address line 2", "address 2", "addr 2", "locality", "area"), "Near PVR"),
    Field("landmark", "Landmark", False, ("landmark", "near", "nearby"), "Opp. Select City"),
    Field("pincode", "Pincode", False,
          ("pincode", "pin code", "pin", "zip", "zip code", "postal code", "postcode"), "110017"),
    Field("demand", "Units", False,
          ("units", "qty", "quantity", "packages", "pkgs", "boxes", "items", "pieces",
           "no of packages"), "2"),
    Field("codAmount", "COD (₹)", False,
          ("cod", "cod amount", "amount to collect", "collectable", "collectable amount",
           "cash to collect", "amount", "cod value"), "1250"),
    Field("timeWindow", "Time window", False,
          ("time window", "time slot", "slot", "delivery slot", "delivery time", "window",
           "time"), "10am-12pm"),
    Field("timeWindowStart", "Window start", False,
          ("from", "slot start", "window start", "start time", "from time"), "10:00"),
    Field("timeWindowEnd", "Window end", False,
          ("to", "slot end", "window end", "end time", "to time"), "12:00"),
    Field("deliveryDate", "Delivery date", False,
          ("delivery date", "date", "ship date", "dispatch date", "delivery day"), "18/11/2026"),
    Field("notes", "Notes", False,
          ("notes", "note", "instructions", "delivery instructions", "remarks", "comments"),
          "Call before delivery"),
)  # fmt: skip
FIELD_KEYS = {f.key for f in FIELDS}
_EXACT_ONLY = {"order", "amount", "contact", "location", "address", "phone", "mobile", "window"}

# The template's columns, in order (also the headers it auto-maps from).
TEMPLATE_HEADERS = [
    ("Order ref", "externalRef"), ("Customer name", "customerName"), ("Phone", "customerPhone"),
    ("Address", "address"), ("Landmark", "landmark"), ("Pincode", "pincode"),
    ("Units", "demand"), ("COD (₹)", "codAmount"), ("Time window", "timeWindow"),
    ("Delivery date", "deliveryDate"), ("Notes", "notes"),
]  # fmt: skip


def _norm(header: str) -> str:
    h = header.lower().replace("₹", " ").replace("(rs)", " ").replace("(inr)", " ")
    h = re.sub(r"[^a-z0-9]+", " ", h)
    h = re.sub(r"\b(no|num|nbr)\b", "no", h)
    return " ".join(h.split())


def suggest_mapping(headers: list[str]) -> dict[str, int]:
    """field -> column index for the columns we recognise (exact synonym first, then a
    synonym contained in the header, e.g. "Customer Mobile No." -> phone)."""
    normed = [_norm(h) for h in headers]
    taken: set[int] = set()
    out: dict[str, int] = {}
    for exact in (True, False):
        for f in FIELDS:
            if f.key in out:
                continue
            for syn in f.synonyms:
                if not exact and (len(syn) < 5 or syn in _EXACT_ONLY):
                    continue  # "to", "pin", "order", "amount": only as the whole header
                hit = next(
                    (
                        i for i, h in enumerate(normed)
                        if i not in taken and h and (
                            h == syn if exact else re.search(rf"\b{re.escape(syn)}\b", h)
                        )
                    ),
                    None,
                )  # fmt: skip
                if hit is not None:
                    out[f.key] = hit
                    taken.add(hit)
                    break
    # A file with a single time column + start/end pair: prefer the pair.
    if "timeWindowStart" in out and "timeWindowEnd" in out:
        out.pop("timeWindow", None)
    return out


def fingerprint(headers: list[str]) -> str:
    return hashlib.sha256("\x1f".join(_norm(h) for h in headers).encode()).hexdigest()


def check_mapping(mapping: dict[str, int | None], width: int) -> dict[str, int]:
    """Validate a mapping from the client: known fields, columns in range, no column twice,
    the address mapped. Returns it without the unmapped (None) fields."""
    clean = {k: v for k, v in mapping.items() if v is not None}
    unknown = set(clean) - FIELD_KEYS
    if unknown:
        raise ValueError(f"unknown fields: {', '.join(sorted(unknown))}")
    for k, v in clean.items():
        if not 0 <= v < width:
            raise ValueError(f"column {v} for {k} is out of range")
    if len(set(clean.values())) != len(clean):
        raise ValueError("a column can only be mapped to one field")
    if "address" not in clean:
        raise ValueError("map the Address column")
    if ("timeWindowStart" in clean) != ("timeWindowEnd" in clean):
        raise ValueError("map both the window start and end columns, or neither")
    return clean
