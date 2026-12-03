"""맞추기 사다리 — 물건 목록에 좌표를 붙인다 (SPEC F3.3 · F3.4 · F3.5).

순서: ① PNU 지번 → 건물 ② 이름 지번(법정동 코드 목록) → 건물 ③ 도로명 + 건물번호 → 건물
④ 법정동 중심 (approx) ⑤ 시군구 중심 (approx) ⑥ 없음 (none).
①~③은 level "building", ④·⑤는 "approx", ⑥은 "none".
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from feed.coords import utmk_to_wgs84
from feed.model import Geo, Item, RoadRef


class IndexLike(Protocol):
    """맞추기에 필요한 색인 조회 — AddrIndex 가 이 꼴을 따른다."""

    def lot_building(self, code: str, san: bool, bon: int, bu: int) -> tuple[float, float] | None:
        """지번의 건물 좌표(UTM-K)."""
        ...

    def codes_for(self, sido: str, sgg: str, emd: str) -> list[str]:
        """시도·시군구·읍면동 이름의 법정동코드 목록."""
        ...

    def codes_for_emd(self, sido: str, emd: str) -> dict[str, list[str]]:
        """시도 안 읍면동 이름의 시군구별 법정동코드 목록."""
        ...

    def road_building(self, sido: str, road: str, bon: int, bu: int) -> tuple[float, float] | None:
        """도로명 + 건물번호의 건물 좌표(UTM-K)."""
        ...

    def ris_for(self, sido: str, sgg: str, emd: str) -> dict[str, list[str]]:
        """읍면동 안 리명 → 법정동코드 목록(리 없는 동은 빈 글자 키 하나)."""
        ...

    def emd_center(self, code: str) -> tuple[float, float] | None:
        """법정동 중심 좌표(UTM-K)."""
        ...

    def emd_name_center(self, sido: str, sgg: str, emd: str) -> tuple[float, float] | None:
        """읍면동 이름 중심 좌표(UTM-K) — 같은 이름 읍면동 전체."""
        ...

    def sgg_center(self, sido: str, sgg: str) -> tuple[float, float] | None:
        """시군구 중심 좌표(UTM-K)."""
        ...

    def sgg_code_known(self, prefix: str) -> bool:
        """법정동코드 앞 5자리(시군구)가 색인에 있는가 — 없으면 옛 행정구역 체계의 코드다."""
        ...

    def month(self) -> str:
        """색인 기준 달."""
        ...


def _old_pnu_code(index: IndexLike, item: Item) -> bool:
    """PNU 법정동코드가 옛 행정구역 체계(시군구 앞자리가 색인에 없음)인가.

    이때만 이름으로 찾은 새 코드를 쓴다. 지금 체계 코드인데 못 찾았다고 이름 코드로 넘어가면
    같은 읍면동 이름 아래 다른 리 · 동의 같은 번지 건물에 잘못 붙는다.
    """
    lot = item.lot
    if lot is None or not lot.emd_code:
        return False
    return not index.sgg_code_known(lot.emd_code[:5])


def _name_scope(index: IndexLike, item: Item) -> tuple[str, list[str]]:
    """이름으로 (시군구 이름, 법정동코드 목록)을 얻는다.

    시군구 이름으로 못 찾으면(구 개편 등) 같은 시도에서 읍면동 이름만으로 찾되,
    그 이름이 한 시군구에만 있을 때만 쓴다. 둘 이상의 시군구에 있으면 빈 목록.
    """
    codes = index.codes_for(item.sido, item.sigungu, item.emd or "")
    if codes or not item.emd:
        return item.sigungu, codes
    by_sgg = index.codes_for_emd(item.sido, item.emd)
    if len(by_sgg) != 1:
        return item.sigungu, []
    sgg, found = next(iter(by_sgg.items()))
    return sgg, found


def _has_word(text: str, word: str) -> bool:
    """리명이 물건명에 낱말로 나오는가.

    리명 바로 앞은 글 처음·공백·쉼표, 바로 뒤는 글 끝·공백·숫자·「산」·쉼표여야 한다.
    그래서 「봉서리」는 「신봉서리」 안에서 잡히지 않는다.
    """
    pattern = rf"(?<![^\s,]){re.escape(word)}(?![^\s,\d산])"
    return re.search(pattern, text) is not None


def _narrow(index: IndexLike, item: Item, sgg: str, codes: list[str]) -> list[str] | None:
    """이름으로 얻은 코드 후보를 리 하나로 좁힌다.

    후보가 하나뿐이면 그대로 쓴다. 둘 이상이면 읍면동의 리명 가운데 물건명에 낱말로 나온 것이
    정확히 하나일 때만 그 리의 코드를 준다. 못 좁히면 None — 이름 코드로 건물을 찾지 않는다.

    Args:
        index: 색인 조회기.
        item: 물건.
        sgg: 후보를 찾은 시군구 이름.
        codes: 이름으로 얻은 법정동코드 후보.

    Returns:
        좁힌 코드 목록, 또는 None(못 좁힘).
    """
    if len(codes) <= 1:
        return codes
    ris = index.ris_for(item.sido, sgg, item.emd or "")
    hits = [ri for ri in ris if ri and _has_word(item.name, ri)]
    if len(hits) != 1:
        return None
    return list(ris[hits[0]])


def _lot_building(index: IndexLike, item: Item) -> tuple[float, float] | None:
    """① · ② 단계: 지번으로 건물 좌표를 찾는다.

    PNU 법정동코드로 먼저 찾는다. 못 찾았고 그 코드가 옛 행정구역 체계일 때만
    이름으로 얻고 리로 좁힌 코드를 본다. 좁히지 못하면 이름 코드로 건물을 찾지 않는다.
    """
    lot = item.lot
    if lot is None:
        return None
    if lot.emd_code:
        xy = index.lot_building(lot.emd_code, lot.san, lot.bon, lot.bu)
        if xy is not None or not _old_pnu_code(index, item):
            return xy
    sgg, codes = _name_scope(index, item)
    for code in _narrow(index, item, sgg, codes) or []:
        if code == lot.emd_code:
            continue
        xy = index.lot_building(code, lot.san, lot.bon, lot.bu)
        if xy is not None:
            return xy
    return None


def _road_building(index: IndexLike, sido: str, road: RoadRef) -> tuple[float, float] | None:
    """③ 단계: 도로명 + 건물번호. 「…번지」로 못 찾으면 「…번길」로 한 번 더 본다."""
    xy = index.road_building(sido, road.road, road.bon, road.bu)
    if xy is None and road.road.endswith("번지"):
        alt = road.road[: -len("번지")] + "번길"
        xy = index.road_building(sido, alt, road.bon, road.bu)
    return xy


def _find_building(index: IndexLike, item: Item) -> tuple[float, float] | None:
    """①~③ 단계: 건물 좌표(UTM-K)를 찾는다."""
    xy = _lot_building(index, item)
    if xy is not None:
        return xy
    if item.road is not None:
        return _road_building(index, item.sido, item.road)
    return None


def _approx_center(index: IndexLike, item: Item) -> tuple[float, float] | None:
    """④ · ⑤ 단계: 법정동 중심, 없으면 읍면동 이름 중심, 그래도 없으면 시군구 중심(UTM-K).

    PNU 코드가 지금 체계이면 그 코드의 중심만 본다. PNU 코드가 없거나 옛 체계이면 이름으로
    얻은 코드를 리로 좁혀 그 리의 중심을 본다. 좁히지 못하고 후보가 둘 이상이면 읍면동 이름 중심.
    """
    lot = item.lot
    pnu = lot.emd_code if lot is not None and lot.emd_code else None
    centers: list[str] = []
    if pnu is not None:
        centers.append(pnu)
    name_sgg: str | None = None
    if pnu is None or _old_pnu_code(index, item):
        sgg, codes = _name_scope(index, item)
        if codes:
            narrowed = _narrow(index, item, sgg, codes)
            if narrowed is None:
                name_sgg = sgg
            else:
                centers.extend(narrowed)
    for code in centers:
        xy = index.emd_center(code)
        if xy is not None:
            return xy
    if name_sgg is not None:
        xy = index.emd_name_center(item.sido, name_sgg, item.emd or "")
        if xy is not None:
            return xy
    return index.sgg_center(item.sido, item.sigungu)


def _to_geo(xy: tuple[float, float], level: Literal["building", "approx"]) -> Geo:
    """UTM-K 좌표를 WGS84 경위도(소수 5자리)로 바꾼다."""
    lng, lat = utmk_to_wgs84(xy[0], xy[1])
    return Geo(round(lat, 5), round(lng, 5), level)


def make_geocoder(index: IndexLike) -> Callable[[Sequence[Item]], dict[str, Geo]]:
    """색인을 물려 받아 `run.Geocoder` 꼴(물건 목록 → {item_id: Geo})을 만든다.

    Args:
        index: 색인 조회기(AddrIndex 또는 같은 꼴의 가짜).

    Returns:
        물건 목록을 받아 물건 식별자별 좌표를 돌려주는 함수.
    """

    def geocode(items: Sequence[Item]) -> dict[str, Geo]:
        result: dict[str, Geo] = {}
        for item in items:
            xy = _find_building(index, item)
            if xy is not None:
                result[item.item_id] = _to_geo(xy, "building")
                continue
            xy = _approx_center(index, item)
            if xy is not None:
                result[item.item_id] = _to_geo(xy, "approx")
            else:
                result[item.item_id] = Geo(None, None, "none")
        return result

    return geocode
