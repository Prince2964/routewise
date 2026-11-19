from app.plans import polyline


def test_round_trip_and_known_value() -> None:
    pts = [(28.5308, 77.2737), (28.541573, 77.236468), (28.5308, 77.2737)]
    assert polyline.decode(polyline.encode(pts)) == pts
    # Google's documented example at precision 5.
    example = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    assert polyline.encode(example, precision=5) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert polyline.decode("", 6) == []
