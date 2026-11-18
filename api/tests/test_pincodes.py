"""Pincode reference data: source readers, aggregation, the canonical file, the committed data."""

import gzip
from pathlib import Path

import pytest

from app.pincodes import (
    CANONICAL_HEADER,
    aggregate,
    aggregate_file,
    read_canonical,
    read_geonames,
    read_indiapost,
)

API = Path(__file__).resolve().parents[1]

GEONAMES = """\
IN\t110017\tSaket\tDelhi\t07\tSouth Delhi\t\t\t\t28.52\t77.21\t4
IN\t110017\tMalviya Nagar\tDelhi\t07\tSouth Delhi\t\t\t\t28.53\t77.20\t4
IN\t110017\tTypo Office\tDelhi\t07\tSouth Delhi\t\t\t\t2.85\t77.21\t1
IN\t201301\tNoida Sector 18\tUttar Pradesh\t36\tGautam Buddha Nagar\t\t\t\t28.57\t77.32\t4
IN\t011001\tBad Code\tDelhi\t07\tX\t\t\t\t28.6\t77.2\t1
US\t10001\tNew York\tNY\t\t\t\t\t\t40.7\t-74.0\t4
"""

INDIAPOST = """\
circlename,regionname,divisionname,officename,pincode,officetype,delivery,district,statename,latitude,longitude
Delhi Circle,DR,South,Saket S.O,110017,S.O,Delivery,SOUTH DELHI,DELHI,28.52,77.21
Delhi Circle,DR,South,Malviya Nagar S.O,110017,S.O,Delivery,SOUTH DELHI,DELHI,28.53,77.20
Delhi Circle,DR,South,Unknown B.O,110017,B.O,Delivery,SOUTH DELHI,DELHI,NA,NA
"""


def test_geonames_reader_skips_bad_rows_and_aggregates_with_the_median() -> None:
    places = list(read_geonames(GEONAMES.splitlines(keepends=True)))
    assert {p.pincode for p in places} == {"110017", "201301"}  # "011001" and US dropped
    assert len([p for p in places if p.pincode == "110017"]) == 2  # 2.85 N: outside India
    by_pin = {c.pincode: c for c in aggregate(places)}
    saket = by_pin["110017"]
    assert (saket.lat, saket.lng, saket.places) == (28.525, 77.205, 2)
    assert (saket.district, saket.state) == ("South Delhi", "Delhi")


def test_indiapost_reader_gives_the_same_shape() -> None:
    places = list(read_indiapost(INDIAPOST.splitlines(keepends=True)))
    (saket,) = aggregate(places)
    assert (saket.pincode, saket.lat, saket.lng, saket.places) == ("110017", 28.525, 77.205, 2)
    assert (saket.district, saket.state) == ("South Delhi", "Delhi")  # title-cased


def test_canonical_file_round_trip_is_deterministic(tmp_path) -> None:
    raw = tmp_path / "IN.txt"
    raw.write_text(GEONAMES, encoding="utf-8")
    a, b = tmp_path / "a.csv.gz", tmp_path / "b.csv.gz"
    assert aggregate_file("geonames", raw, a) == 2
    aggregate_file("geonames", raw, b)
    assert a.read_bytes() == b.read_bytes()  # gzip mtime pinned: reproducible bytes
    assert [c.pincode for c in read_canonical(a)] == ["110017", "201301"]
    with gzip.open(a, "rt") as fh:
        assert fh.readline().strip().split(",") == CANONICAL_HEADER


def test_canonical_reader_rejects_other_columns(tmp_path) -> None:
    f = tmp_path / "x.csv"
    f.write_text("pin,lat,lng\n110017,28.5,77.2\n")
    with pytest.raises(ValueError, match="expected columns"):
        read_canonical(f)


def test_committed_data_and_test_fixture_are_canonical() -> None:
    data = read_canonical(API / "data" / "pincodes.csv.gz")
    assert len(data) > 15000
    assert {"110017", "201301", "400001", "560001"} <= {c.pincode for c in data}
    fixture = read_canonical(API / "tests" / "fixtures" / "pincodes_test.csv")
    assert len(fixture) >= 10
