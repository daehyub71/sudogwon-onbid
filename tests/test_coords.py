"""feed/coords.py 테스트 — UTM-K(EPSG:5179) ↔ WGS84 좌표 변환.

기준점은 주 세션이 다른 구현으로 따로 계산한 값이다. 테스트 값을 맞추려고 바꾸지 않는다.
"""

from __future__ import annotations

import math

import pytest

from feed.coords import utmk_to_wgs84, wgs84_to_utmk

# (이름, x 동쪽 m, y 북쪽 m, 경도 lng, 위도 lat)
REFERENCE_POINTS = [
    ("origin", 1000000.000, 2000000.000, 127.5, 38.0),
    ("seoul_cityhall", 953901.165, 1952032.081, 126.978, 37.5665),
    ("incheon_cityhall", 929706.056, 1939974.666, 126.7052, 37.4563),
    ("suwon", 958201.789, 1918404.119, 127.0286, 37.2636),
    ("baengnyeong", 749582.424, 1998284.337, 124.65, 37.95),
    ("gapyeong", 1000879.996, 1981138.467, 127.51, 37.83),
    ("anseong", 980427.816, 1890189.303, 127.28, 37.01),
]


@pytest.mark.parametrize(
    ("name", "x", "y", "lng", "lat"),
    REFERENCE_POINTS,
    ids=[p[0] for p in REFERENCE_POINTS],
)
def test_coords_utmk_to_wgs84_reference(
    name: str, x: float, y: float, lng: float, lat: float
) -> None:
    """기준점의 UTM-K 좌표가 경위도로 1e-7 도(약 1cm) 이내로 맞는다."""
    got_lng, got_lat = utmk_to_wgs84(x, y)
    assert got_lng == pytest.approx(lng, abs=1e-7)
    assert got_lat == pytest.approx(lat, abs=1e-7)


@pytest.mark.parametrize(
    ("name", "x", "y", "lng", "lat"),
    REFERENCE_POINTS,
    ids=[p[0] for p in REFERENCE_POINTS],
)
def test_coords_wgs84_to_utmk_reference(
    name: str, x: float, y: float, lng: float, lat: float
) -> None:
    """기준점의 경위도가 UTM-K 좌표로 0.005 m 이내로 맞는다."""
    got_x, got_y = wgs84_to_utmk(lng, lat)
    assert got_x == pytest.approx(x, abs=0.005)
    assert got_y == pytest.approx(y, abs=0.005)


def test_coords_origin_is_exact() -> None:
    """원점 (1000000, 2000000) 은 정확히 (127.5°E, 38°N) 이다."""
    lng, lat = utmk_to_wgs84(1000000.0, 2000000.0)
    assert lng == pytest.approx(127.5, abs=1e-9)
    assert lat == pytest.approx(38.0, abs=1e-9)


def test_coords_round_trip_grid() -> None:
    """수도권 범위 격자에서 경위도 → UTM-K → 경위도 왕복 오차가 1e-9 도 이내다."""
    lngs = [124.5 + (128.0 - 124.5) * i / 8 for i in range(9)]
    lats = [36.8 + (38.4 - 36.8) * j / 8 for j in range(9)]
    for lng in lngs:
        for lat in lats:
            x, y = wgs84_to_utmk(lng, lat)
            back_lng, back_lat = utmk_to_wgs84(x, y)
            assert back_lng == pytest.approx(lng, abs=1e-9)
            assert back_lat == pytest.approx(lat, abs=1e-9)


def test_coords_direction_x_east_y_north() -> None:
    """x 가 커지면 경도가 커지고, y 가 커지면 위도가 커진다."""
    base_lng, base_lat = utmk_to_wgs84(1000000.0, 2000000.0)
    east_lng, _ = utmk_to_wgs84(1000100.0, 2000000.0)
    _, north_lat = utmk_to_wgs84(1000000.0, 2000100.0)
    assert east_lng > base_lng
    assert north_lat > base_lat


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_coords_non_finite_input_raises(bad: float) -> None:
    """nan·inf 입력은 ValueError 를 낸다 (두 함수 모두)."""
    with pytest.raises(ValueError):
        utmk_to_wgs84(bad, 2000000.0)
    with pytest.raises(ValueError):
        utmk_to_wgs84(1000000.0, bad)
    with pytest.raises(ValueError):
        wgs84_to_utmk(bad, 37.5)
    with pytest.raises(ValueError):
        wgs84_to_utmk(127.0, bad)
