"""Orders import: cell parsers, header mapping, address keys, file reading, row validation."""

import io
from datetime import date, datetime

import pytest
from openpyxl import Workbook

from app.orders.address import address_key, area_of, normalize_address
from app.orders.files import FileError, read_table
from app.orders.mapping import check_mapping, fingerprint, suggest_mapping
from app.orders.parsing import (
    parse_cod_paise,
    parse_delivery_date,
    parse_pincode,
    parse_time_window,
    parse_units,
    pincode_in_text,
)
from app.orders.validate import cross_check, validate_row

H = 3600


@pytest.mark.parametrize(
    ("raw", "paise"),
    [
        ("1250", 125000), ("₹1,250", 125000), ("Rs. 1250/-", 125000), ("rs1250", 125000),
        ("INR 1,250.50", 125050), ("1250.505", 125051), ("0", 0), ("", 0), ("-", 0),
        ("Prepaid", 0), ("PAID", 0), ("  ₹ 89  ", 8900),
    ],
)  # fmt: skip
def test_cod_to_paise(raw, paise) -> None:
    assert parse_cod_paise(raw) == paise


@pytest.mark.parametrize("raw", ["abc", "-50", "12,50,00,00,000"])
def test_bad_cod(raw) -> None:
    with pytest.raises(ValueError):
        parse_cod_paise(raw)


@pytest.mark.parametrize(
    ("raw", "window"),
    [
        ("10am-12pm", (10 * H, 12 * H)), ("10:00-12:00", (10 * H, 12 * H)),
        ("10-12", (10 * H, 12 * H)), ("10 AM to 12 PM", (10 * H, 12 * H)),
        ("1000-1200", (10 * H, 12 * H)), ("9:30 am – 11:30 am", (9 * H + 1800, 11 * H + 1800)),
        ("10-12pm", (10 * H, 12 * H)), ("2-5pm", (14 * H, 17 * H)), ("2-5", (14 * H, 17 * H)),
        ("12pm-3pm", (12 * H, 15 * H)), ("11am-1pm", (11 * H, 13 * H)),
        ("18:00-24:00", (18 * H, 24 * H)), ("10.30-12.30", (10 * H + 1800, 12 * H + 1800)),
        ("", None), ("Any time", None),
    ],
)  # fmt: skip
def test_time_windows(raw, window) -> None:
    assert parse_time_window(raw) == window


@pytest.mark.parametrize("raw", ["12pm-10am", "14:00-13:00", "morning", "10", "25:00-26:00"])
def test_bad_time_windows(raw) -> None:
    with pytest.raises(ValueError):
        parse_time_window(raw)


def test_window_ending_before_start_message() -> None:
    with pytest.raises(ValueError, match="ends before it starts"):
        parse_time_window("15:00-13:00")


@pytest.mark.parametrize(
    "raw",
    ["18/11/2026", "18-11-2026", "18.11.2026", "2026-11-18", "18/11/26", "18 Nov 2026",
     "18th November 2026", "18-Nov-2026", "46344", "2026-11-18 00:00:00",
     date(2026, 11, 18), datetime(2026, 11, 18, 9, 0)],
)  # fmt: skip
def test_delivery_dates(raw) -> None:
    assert parse_delivery_date(raw) == date(2026, 11, 18)


def test_dates_are_day_first() -> None:
    assert parse_delivery_date("03/04/2026") == date(2026, 4, 3)
    with pytest.raises(ValueError):
        parse_delivery_date("11/18/2026")  # US order: month 18 doesn't exist


def test_pincodes_and_units() -> None:
    assert parse_pincode("110 017") == "110017"
    assert parse_pincode("110017.0") == "110017"
    for bad in ("11001", "011001", "1100170", "abcdef"):
        with pytest.raises(ValueError, match="must be 6 digits"):
            parse_pincode(bad)
    assert pincode_in_text("A-12, Saket, New Delhi - 110017") == "110017"
    assert pincode_in_text("Sector 18, Noida 201 301") == "201301"
    assert pincode_in_text("Flat 1234567, no pin") is None
    assert parse_units("") == 1 and parse_units("3") == 3 and parse_units("2.0") == 2
    with pytest.raises(ValueError):
        parse_units("two")


def test_address_normalization_and_keys() -> None:
    a = "Flat 12, Sec-18, Nr. Metro Stn, Noida 201301"
    b = "flat 12 sector 18 near metro station noida"
    assert normalize_address(a, "201301") == normalize_address(b, "201301")
    assert address_key(a, "201301") == address_key(b, "201301")
    assert address_key(a, "201301") != address_key(a, "201303")
    assert normalize_address("B-4/12, DLF Ph3") == "b 4 12 dlf phase 3"
    assert area_of("A-12, Block C, Saket, New Delhi 110017") == "Saket, New Delhi"


def test_header_mapping() -> None:
    headers = ["S.No", "AWB No.", "Consignee", "Mobile No.", "Full Address", "PIN", "Qty",
               "Amount to Collect (Rs)", "Slot", "Remarks"]  # fmt: skip
    assert suggest_mapping(headers) == {
        "externalRef": 1, "customerName": 2, "customerPhone": 3, "address": 4, "pincode": 5,
        "demand": 6, "codAmount": 7, "timeWindow": 8, "notes": 9,
    }  # fmt: skip
    # Generic words only match a whole header.
    assert "codAmount" not in suggest_mapping(["Order Amount", "Address"])
    assert suggest_mapping(["Ship to", "Address"]) == {"address": 1}
    # Start/end columns beat a single time column.
    m = suggest_mapping(["Address", "Time", "From", "To"])
    assert m["timeWindowStart"] == 2 and m["timeWindowEnd"] == 3 and "timeWindow" not in m
    assert fingerprint(["Order ID", "Address"]) == fingerprint([" order id ", "ADDRESS"])


def test_check_mapping() -> None:
    assert check_mapping({"address": 0, "pincode": None}, 3) == {"address": 0}
    for bad in ({"pincode": 1}, {"address": 0, "phone": 1}, {"address": 0, "pincode": 0},
                {"address": 5}, {"address": 0, "timeWindowStart": 1}):  # fmt: skip
        with pytest.raises(ValueError):
            check_mapping(bad, 3)


def test_read_csv_variants() -> None:
    utf8_bom = "﻿Order ID,Address\nA1,\"Saket, Delhi\"\n\n,\nA2,Noida\n".encode()
    t = read_table(utf8_bom, "orders.csv")
    assert t.headers == ["Order ID", "Address"]
    assert t.rows == [(2, ["A1", "Saket, Delhi"]), (5, ["A2", "Noida"])]  # blank rows counted
    semicolon = "Order;Address;COD\nA1;Saket;₹1.250\n".encode("cp1252", errors="replace")
    assert read_table(semicolon, "x.csv").headers == ["Order", "Address", "COD"]
    with pytest.raises(FileError, match=".xlsx"):
        read_table(b"x", "orders.xls")
    with pytest.raises(FileError):
        read_table(b"Order,Address\n", "orders.csv")


def test_read_xlsx() -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(["Order ID", "Address", "Pincode", "Date", "COD"])
    ws.append(["A1", "Saket", 110017, datetime(2026, 11, 18), 1250.0])
    ws.append([None, None, None, None, None])
    ws.append(["A2", "Noida", 201301.0, "18/11/2026", 99.5])
    buf = io.BytesIO()
    wb.save(buf)
    t = read_table(buf.getvalue(), "Orders.XLSX")
    assert t.rows == [
        (2, ["A1", "Saket", "110017", "2026-11-18", "1250"]),
        (4, ["A2", "Noida", "201301", "18/11/2026", "99.5"]),
    ]
    with pytest.raises(FileError, match="valid .xlsx"):
        read_table(b"not a zip", "x.xlsx")


MAP = {"externalRef": 0, "customerPhone": 1, "address": 2, "pincode": 3, "codAmount": 4,
       "timeWindow": 5}  # fmt: skip


def row(n, *cells):
    return validate_row(n, list(cells), MAP, default_date=date(2026, 11, 18), ref_prefix="IMP")


def test_validate_row_ok() -> None:
    r = row(2, "ORD-1", "98110 44210", "A-12, Saket", "110017", "₹1,250", "10am-12pm")
    assert r.status == "valid", r.issues
    assert r.parsed["customerPhone"] == "+919811044210"
    assert r.parsed["codPaise"] == 125000
    assert (r.parsed["windowStart"], r.parsed["windowEnd"]) == (10 * H, 12 * H)
    assert r.parsed["deliveryDate"] == "2026-11-18"
    assert r.parsed["demand"] == 1


def test_validate_row_errors_name_the_field() -> None:
    r = row(37, "ORD-2", "98765", "", "11001", "abc", "15:00-13:00")
    assert r.status == "error"
    by_field = {i["field"]: i["message"] for i in r.issues}
    assert by_field == {
        "address": "Customer address field is empty",
        "pincode": "Pincode '11001' must be 6 digits",
        "customerPhone": "'98765' is not a valid 10-digit number",
        "codAmount": "COD 'abc' is not an amount",
        "timeWindow": "Delivery window ends before it starts",
    }


def test_pincode_from_address_text_and_missing_pincode_warning() -> None:
    r = row(2, "ORD-3", "", "Sector 18, Noida 201301", "", "", "")
    assert r.parsed["pincode"] == "201301" and r.status == "valid"
    r = row(3, "ORD-4", "", "Sector 18, Noida", "", "", "")
    assert r.status == "warning" and r.issues[0]["field"] == "pincode"


def test_generated_refs_and_cross_checks() -> None:
    no_ref = validate_row(
        7, ["Saket Delhi", "110017"], {"address": 0, "pincode": 1},
        default_date=date(2026, 11, 18), ref_prefix="IMP-ab12",
    )  # fmt: skip
    assert no_ref.parsed["externalRef"] == "IMP-ab12-7"

    rows = [
        row(2, "ORD-1", "", "A-12, Saket", "110017", "", ""),
        row(3, "ORD-1", "", "B-7, Saket", "110017", "", ""),
        row(4, "ORD-2", "", "a 12  saket", "110017", "", ""),
    ]
    cross_check(rows)
    assert rows[0].status == "valid"
    assert rows[1].issues[-1]["message"] == "Order ref ORD-1 is also on row 2"
    assert rows[2].status == "warning"
    assert rows[2].issues[-1]["message"] == "Same address as row 2"
