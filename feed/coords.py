"""UTM-K(EPSG:5179) ↔ WGS84 경위도 변환.

UTM-K 는 횡축 메르카토르(Transverse Mercator)다. 타원체는 GRS80, 원점 위도 38°N,
중앙 자오선 127.5°E, 축척 계수 0.9996, 가산 값 동 1,000,000 m · 북 2,000,000 m.
역변환·순변환 모두 Krüger 급수(n 의 4차 항까지)를 쓴다. 수도권 범위에서 왕복 오차는 1mm 미만이다.

주석: ITRF2000·GRS80 과 WGS84 의 차이는 1m 미만이라 기준계 변환 없이 같은 경위도로 본다.
"""

from __future__ import annotations

import math

# GRS80 타원체
_A = 6378137.0
_INV_F = 298.257222101
_F = 1.0 / _INV_F

# UTM-K 투영 상수
_LON0_DEG = 127.5
_LAT0_DEG = 38.0
_K0 = 0.9996
_FALSE_EASTING = 1000000.0
_FALSE_NORTHING = 2000000.0

# 평면 n = f / (2 - f)
_N = _F / (2.0 - _F)
_E2 = 2.0 * _F - _F * _F
_E = math.sqrt(_E2)

# 정규 반지름 A0 = a / (1 + n) · (1 + n²/4 + n⁴/64)
_A0 = _A / (1.0 + _N) * (1.0 + _N**2 / 4.0 + _N**4 / 64.0)

# 순변환 계수 α_j (j = 1..4)
_ALPHA = (
    _N / 2.0 - 2.0 * _N**2 / 3.0 + 5.0 * _N**3 / 16.0 + 41.0 * _N**4 / 180.0,
    13.0 * _N**2 / 48.0 - 3.0 * _N**3 / 5.0 + 557.0 * _N**4 / 1440.0,
    61.0 * _N**3 / 240.0 - 103.0 * _N**4 / 140.0,
    49561.0 * _N**4 / 161280.0,
)

# 역변환 계수 β_j (j = 1..4)
_BETA = (
    _N / 2.0 - 2.0 * _N**2 / 3.0 + 37.0 * _N**3 / 96.0 - _N**4 / 360.0,
    _N**2 / 48.0 + _N**3 / 15.0 - 437.0 * _N**4 / 1440.0,
    17.0 * _N**3 / 480.0 - 37.0 * _N**4 / 840.0,
    4397.0 * _N**4 / 161280.0,
)

# 등각위도 → 측지위도 계수 δ_j (j = 1..4)
_DELTA = (
    2.0 * _N - 2.0 * _N**2 / 3.0 - 2.0 * _N**3 + 116.0 * _N**4 / 45.0,
    7.0 * _N**2 / 3.0 - 8.0 * _N**3 / 5.0 - 227.0 * _N**4 / 45.0,
    56.0 * _N**3 / 15.0 - 136.0 * _N**4 / 35.0,
    4279.0 * _N**4 / 630.0,
)


def _forward_xi_eta(phi: float, lon_diff: float) -> tuple[float, float]:
    """측지위도·경도차를 적도 기준 가우스 좌표 (ξ, η) 로 바꾼다.

    Args:
        phi: 측지위도(라디안).
        lon_diff: 중앙 자오선으로부터의 경도차(라디안).

    Returns:
        (ξ, η), 정규 반지름으로 나누기 전 무차원 값이다.
    """
    # 측지위도 → 등각위도 χ (닫힌 식)
    tau = math.tan(phi)
    sigma = math.sinh(_E * math.atanh(_E * math.sin(phi)))
    tau_p = tau * math.sqrt(1.0 + sigma * sigma) - sigma * math.sqrt(1.0 + tau * tau)
    chi = math.atan(tau_p)

    # 구면 좌표 → 가우스 구면 좌표 ξ', η'
    xi_p = math.atan2(math.sin(chi), math.cos(chi) * math.cos(lon_diff))
    eta_p = math.atanh(math.cos(chi) * math.sin(lon_diff))

    xi = xi_p
    eta = eta_p
    for j, alpha in enumerate(_ALPHA, start=1):
        xi += alpha * math.sin(2 * j * xi_p) * math.cosh(2 * j * eta_p)
        eta += alpha * math.cos(2 * j * xi_p) * math.sinh(2 * j * eta_p)
    return xi, eta


# 원점 위도의 ξ — 북쪽 좌표는 이 값을 기준으로 잡는다.
_XI0 = _forward_xi_eta(math.radians(_LAT0_DEG), 0.0)[0]


def _check_finite(*values: float) -> None:
    """입력이 모두 유한한 수인지 확인한다.

    Args:
        *values: 검사할 값들.

    Raises:
        ValueError: 값 중 하나라도 nan 또는 inf 이면.
    """
    for value in values:
        if not math.isfinite(value):
            raise ValueError(f"유한한 수가 아니다: {value}")


def utmk_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """UTM-K 좌표를 WGS84 경위도로 바꾼다.

    Args:
        x: 동쪽 방향 좌표(m). 가산 값 1,000,000 이 원점 자오선이다.
        y: 북쪽 방향 좌표(m). 가산 값 2,000,000 이 원점 위도다.

    Returns:
        (경도 lng, 위도 lat), 도 단위.

    Raises:
        ValueError: x 또는 y 가 nan·inf 이면.
    """
    _check_finite(x, y)
    xi = (y - _FALSE_NORTHING) / (_K0 * _A0) + _XI0
    eta = (x - _FALSE_EASTING) / (_K0 * _A0)

    xi_p = xi
    eta_p = eta
    for j, beta in enumerate(_BETA, start=1):
        xi_p -= beta * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= beta * math.cos(2 * j * xi) * math.sinh(2 * j * eta)

    # 가우스 구면 좌표 → 등각위도 χ 와 중앙 자오선으로부터의 경도차 l
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    lon_diff = math.atan2(math.sinh(eta_p), math.cos(xi_p))

    # 등각위도 → 측지위도
    lat = chi
    for j, delta in enumerate(_DELTA, start=1):
        lat += delta * math.sin(2 * j * chi)

    lng = math.radians(_LON0_DEG) + lon_diff
    return math.degrees(lng), math.degrees(lat)


def wgs84_to_utmk(lng: float, lat: float) -> tuple[float, float]:
    """WGS84 경위도를 UTM-K 좌표로 바꾼다. 왕복 검증용이다.

    Args:
        lng: 경도(도). 동경은 양수다.
        lat: 위도(도).

    Returns:
        (x, y), 미터 단위. x 는 동쪽, y 는 북쪽이다.

    Raises:
        ValueError: lng 또는 lat 이 nan·inf 이면.
    """
    _check_finite(lng, lat)
    phi = math.radians(lat)
    lon_diff = math.radians(lng - _LON0_DEG)
    xi, eta = _forward_xi_eta(phi, lon_diff)

    x = _FALSE_EASTING + _K0 * _A0 * eta
    y = _FALSE_NORTHING + _K0 * _A0 * (xi - _XI0)
    return x, y
