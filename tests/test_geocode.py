"""맞추기 사다리 시험 — 가짜 색인 클래스로 단계마다 한 건씩 확인한다."""

from __future__ import annotations

from dataclasses import replace

from feed.coords import utmk_to_wgs84
from feed.geocode import make_geocoder
from feed.model import Geo, Item, LotRef, RoadRef

SIDO = "가상도"
GU = "가상시 가구"
EMD = "가동"
CODE_1 = "1000000001"
CODE_2 = "1000000002"
OLD_CODE = "9900000001"  # 시군구 앞자리(99000)가 색인에 없는 옛 체계 코드

XY_LOT = (200000.0, 500000.0)
XY_LOT_OTHER = (200500.0, 500500.0)
XY_ROAD = (201000.0, 501000.0)
XY_EMD = (202000.0, 502000.0)
XY_SGG = (203000.0, 503000.0)


class FakeIndex:
    """AddrIndex 와 같은 메서드를 가진 가짜 색인. 조회 기록을 남긴다."""

    def __init__(
        self,
        lots: dict[tuple[str, bool, int, int], tuple[float, float]] | None = None,
        codes: dict[tuple[str, str, str], list[str]] | None = None,
        roads: dict[tuple[str, str, int, int], tuple[float, float]] | None = None,
        emd: dict[str, tuple[float, float]] | None = None,
        sgg: dict[tuple[str, str], tuple[float, float]] | None = None,
        by_name: dict[tuple[str, str], dict[str, list[str]]] | None = None,
        ris: dict[tuple[str, str, str], dict[str, list[str]]] | None = None,
        name_centers: dict[tuple[str, str, str], tuple[float, float]] | None = None,
    ) -> None:
        self.lots = lots or {}
        self.codes = codes or {}
        self.by_name = by_name or {}
        self.ris = ris or {}
        self.name_centers = name_centers or {}
        self.roads = roads or {}
        self.emd = emd or {}
        self.sgg = sgg or {}
        self.calls: list[str] = []

    def ris_for(self, sido: str, sgg: str, emd: str) -> dict[str, list[str]]:
        self.calls.append("ris")
        return {k: list(v) for k, v in self.ris.get((sido, sgg, emd), {}).items()}

    def emd_name_center(self, sido: str, sgg: str, emd: str) -> tuple[float, float] | None:
        self.calls.append("name_center")
        return self.name_centers.get((sido, sgg, emd))

    def lot_building(self, code: str, san: bool, bon: int, bu: int) -> tuple[float, float] | None:
        self.calls.append(f"lot:{code}")
        return self.lots.get((code, san, bon, bu))

    def codes_for(self, sido: str, sgg: str, emd: str) -> list[str]:
        self.calls.append("codes")
        return list(self.codes.get((sido, sgg, emd), []))

    def codes_for_emd(self, sido: str, emd: str) -> dict[str, list[str]]:
        self.calls.append("by_name")
        return {k: list(v) for k, v in self.by_name.get((sido, emd), {}).items()}

    def road_building(self, sido: str, road: str, bon: int, bu: int) -> tuple[float, float] | None:
        self.calls.append(f"road:{road}")
        return self.roads.get((sido, road, bon, bu))

    def emd_center(self, code: str) -> tuple[float, float] | None:
        self.calls.append(f"emd:{code}")
        return self.emd.get(code)

    def sgg_center(self, sido: str, sgg: str) -> tuple[float, float] | None:
        self.calls.append("sgg")
        return self.sgg.get((sido, sgg))

    def sgg_code_known(self, prefix: str) -> bool:
        self.calls.append(f"prefix:{prefix}")
        known = {c[:5] for c, *_ in self.lots} | {c[:5] for c in self.emd}
        known |= {c[:5] for v in self.codes.values() for c in v}
        known |= {c[:5] for d in self.by_name.values() for v in d.values() for c in v}
        return prefix in known

    def month(self) -> str:
        return "2026-10"


def _item(**overrides: object) -> Item:
    """기본값이 채워진 물건 한 건."""
    base = Item(
        item_id="0001:01",
        name="가상 물건",
        sido=SIDO,
        sigungu=GU,
        emd=EMD,
        use="주거용",
        prpt="건물",
        appraisal=None,
        min_bid=None,
        min_bid_text=None,
        rate=None,
        fail_count=0,
        status="유찰",
        bid_start=None,
        bid_end=None,
        private_ok=False,
        url=None,
        lot=None,
        road=None,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def _geo(xy: tuple[float, float], level: str) -> Geo:
    """기대값: UTM-K → 경위도 → 소수 5자리."""
    lng, lat = utmk_to_wgs84(*xy)
    return Geo(round(lat, 5), round(lng, 5), level)  # type: ignore[arg-type]


def _run(index: FakeIndex, item: Item) -> Geo:
    geocoder = make_geocoder(index)
    return geocoder([item])[item.item_id]


def test_step1_pnu_lot_building() -> None:
    index = FakeIndex(lots={(CODE_1, False, 1, 0): XY_LOT})
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_LOT, "building")


def test_step2_name_lot_narrowed_by_ri_name_in_item_name() -> None:
    # 이름으로만 읽은 지번: 후보 코드가 둘이면 물건명에 나온 리명으로 하나를 고른다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
    )
    item = _item(name="가상 나리 1번지", lot=LotRef(None, False, 1, 0, "name"))
    geo = _run(index, item)
    assert geo == _geo(XY_LOT_OTHER, "building")
    assert f"lot:{CODE_1}" not in index.calls


def test_step3_road_building() -> None:
    index = FakeIndex(roads={(SIDO, "가상로", 5, 0): XY_ROAD})
    item = _item(road=RoadRef("가상로", 5, 0))
    assert _run(index, item) == _geo(XY_ROAD, "building")


def test_step3_road_beon_jeo_to_beon_gil() -> None:
    # 「…번지」로 못 찾으면 「번길」로 바꿔 한 번 더
    index = FakeIndex(roads={(SIDO, "가상번길", 13, 0): XY_ROAD})
    item = _item(road=RoadRef("가상번지", 13, 0))
    assert _run(index, item) == _geo(XY_ROAD, "building")


def test_step3_lot_without_building_falls_to_road() -> None:
    # 지번은 있으나 좌표 있는 건물이 없음 → 도로명 단계로
    index = FakeIndex(
        lots={},
        roads={(SIDO, "가상로", 5, 0): XY_ROAD},
        emd={CODE_1: XY_EMD},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"), road=RoadRef("가상로", 5, 0))
    assert _run(index, item) == _geo(XY_ROAD, "building")


def test_step4_emd_center_from_pnu_code() -> None:
    index = FakeIndex(emd={CODE_1: XY_EMD})
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_step4_emd_center_from_narrowed_ri_code() -> None:
    # 후보가 둘이고 물건명에 나온 리가 CODE_2 이면 그 리의 중심을 쓴다(첫 코드 CODE_1 이 아니다)
    index = FakeIndex(
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        emd={CODE_1: XY_LOT_OTHER, CODE_2: XY_EMD},
    )
    item = _item(name="가상 나리", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_step4_ambiguous_name_uses_emd_name_center() -> None:
    # 후보가 둘이고 리를 좁히지 못하면 읍면동 전체 중심을 쓴다
    index = FakeIndex(
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        emd={CODE_1: XY_LOT_OTHER},
        name_centers={(SIDO, GU, EMD): XY_EMD},
    )
    item = _item(name="가상 물건", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")
    assert f"emd:{CODE_1}" not in index.calls


def test_step4_ambiguous_without_name_center_goes_to_sgg() -> None:
    index = FakeIndex(
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        emd={CODE_1: XY_LOT_OTHER},
        sgg={(SIDO, GU): XY_SGG},
    )
    item = _item(name="가상 물건", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_SGG, "approx")


def test_step5_sgg_center() -> None:
    index = FakeIndex(sgg={(SIDO, GU): XY_SGG})
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_SGG, "approx")


def test_step6_none_when_nothing_matches() -> None:
    index = FakeIndex()
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"), road=RoadRef("가상로", 5, 0))
    assert _run(index, item) == Geo(None, None, "none")


def test_san_lot_does_not_match_plain_lot() -> None:
    # 산 지번 물건은 같은 번호의 산 아닌 지번 건물과 섞이지 않는다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT},
        emd={CODE_1: XY_EMD},
    )
    item = _item(lot=LotRef(CODE_1, True, 1, 0, "pnu"))
    geo = _run(index, item)
    assert geo == _geo(XY_EMD, "approx")


def test_same_input_same_result() -> None:
    index = FakeIndex(
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        lots={(CODE_2, False, 1, 0): XY_LOT},
    )
    item = _item(lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _run(index, item)


def test_coordinates_have_five_decimals() -> None:
    index = FakeIndex(lots={(CODE_1, False, 1, 0): XY_LOT})
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    geo = _run(index, item)
    assert geo.lat is not None and geo.lng is not None
    assert round(geo.lat, 5) == geo.lat
    assert round(geo.lng, 5) == geo.lng


def test_result_keyed_by_item_id() -> None:
    index = FakeIndex(emd={CODE_1: XY_EMD})
    items = [
        _item(item_id="A:1", lot=LotRef(CODE_1, False, 1, 0, "pnu")),
        _item(item_id="B:2"),
    ]
    result = make_geocoder(index)(items)
    assert set(result) == {"A:1", "B:2"}
    assert result["A:1"].level == "approx"
    assert result["B:2"].level == "none"


def test_name_fallback_unique_sgg_finds_building() -> None:
    # 옛 구 이름(시군구 불일치) — 같은 시도에서 읍면동 이름이 한 시군구에만 있으면 그 코드를 쓴다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT},
        by_name={(SIDO, EMD): {GU: [CODE_1]}},
    )
    item = _item(sigungu="옛 구", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_LOT, "building")


def test_name_fallback_ambiguous_name_is_not_used() -> None:
    # 두 시군구에 있는 이름은 이 경로를 쓰지 않는다 — 건물을 찾지 않고 다음 단계로 간다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT},
        by_name={(SIDO, EMD): {GU: [CODE_1], "가상시 다른구": [CODE_2]}},
        sgg={(SIDO, "옛 구"): XY_SGG},
    )
    item = _item(sigungu="옛 구", lot=LotRef(None, False, 1, 0, "name"))
    geo = _run(index, item)
    assert geo == _geo(XY_SGG, "approx")
    assert f"lot:{CODE_1}" not in index.calls


def test_name_fallback_center_uses_unique_code() -> None:
    index = FakeIndex(
        emd={CODE_1: XY_EMD},
        by_name={(SIDO, EMD): {GU: [CODE_1]}},
    )
    item = _item(sigungu="옛 구", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_original_name_match_does_not_use_fallback() -> None:
    # 원래 이름으로 찾히면 결과도 경로도 그대로다
    index = FakeIndex(
        lots={(CODE_2, False, 1, 0): XY_LOT},
        codes={(SIDO, GU, EMD): [CODE_2]},
        by_name={(SIDO, EMD): {GU: [CODE_1], "가상시 다른구": [CODE_1]}},
    )
    item = _item(lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_LOT, "building")
    assert "by_name" not in index.calls


def test_pnu_code_missing_uses_name_code_building() -> None:
    # PNU 법정동코드가 색인에 없음(옛 행정구역 코드) → 이름 코드로 건물을 찾는다
    index = FakeIndex(
        lots={(CODE_2, False, 1, 0): XY_LOT},
        codes={(SIDO, GU, EMD): [CODE_2]},
    )
    item = _item(lot=LotRef(OLD_CODE, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_LOT, "building")
    assert index.calls.index(f"lot:{OLD_CODE}") < index.calls.index(f"lot:{CODE_2}")


def test_current_pnu_code_without_building_does_not_jump_to_other_code() -> None:
    # PNU 코드가 지금 체계(시군구 앞자리가 색인에 있음)인데 그 지번에 건물이 없으면,
    # 같은 이름의 다른 리 · 동 코드로 넘어가지 않는다
    # (다른 필지의 같은 번지 건물에 붙는 것을 막는다)
    index = FakeIndex(
        lots={(CODE_2, False, 1, 0): XY_LOT},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        emd={CODE_1: XY_EMD},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_EMD, "approx")
    assert f"lot:{CODE_2}" not in index.calls


def test_pnu_code_building_skips_name_codes() -> None:
    # PNU 코드로 건물이 있으면 이름 코드는 보지 않는다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_2]},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_LOT, "building")
    assert "codes" not in index.calls
    assert f"lot:{CODE_2}" not in index.calls


def test_pnu_center_missing_uses_name_code_center() -> None:
    index = FakeIndex(
        emd={CODE_2: XY_EMD},
        codes={(SIDO, GU, EMD): [CODE_2]},
    )
    item = _item(lot=LotRef(OLD_CODE, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_current_pnu_code_without_center_goes_to_sgg() -> None:
    # 지금 체계 코드의 중심이 없으면 다른 코드의 중심이 아니라 시군구 중심으로 간다
    index = FakeIndex(
        emd={CODE_2: XY_EMD},
        codes={(SIDO, GU, EMD): [CODE_2]},
        sgg={(SIDO, GU): XY_SGG},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_SGG, "approx")


def test_pnu_center_present_skips_name_code_center() -> None:
    index = FakeIndex(
        emd={CODE_1: XY_EMD, CODE_2: XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_2]},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_EMD, "approx")
    assert f"emd:{CODE_2}" not in index.calls


def test_both_centers_missing_falls_to_sgg() -> None:
    index = FakeIndex(
        sgg={(SIDO, GU): XY_SGG},
        codes={(SIDO, GU, EMD): [CODE_2]},
    )
    item = _item(lot=LotRef(CODE_1, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_SGG, "approx")


def test_same_bon_in_other_ri_is_not_used() -> None:
    # 같은 면·같은 번지의 다른 리 건물에 붙지 않는다 — 물건명에 나온 리(나리)의 건물만 쓴다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
    )
    item = _item(name="가상 가리 1번지", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_LOT, "building")
    assert f"lot:{CODE_2}" not in index.calls


def test_ri_name_absent_from_item_name_is_not_building() -> None:
    # 리명이 물건명에 없으면 같은 번지 건물이 있어도 건물로 치지 않는다 — 읍면동 중심(approx)
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        name_centers={(SIDO, GU, EMD): XY_EMD},
    )
    item = _item(name="가상 물건 1번지", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_two_ri_names_in_item_name_is_not_building() -> None:
    # 리명이 두 개 나오면 어느 리인지 정할 수 없어 건물로 치지 않는다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        name_centers={(SIDO, GU, EMD): XY_EMD},
    )
    item = _item(name="가상 가리 나리 1번지", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")
    assert f"lot:{CODE_1}" not in index.calls
    assert f"lot:{CODE_2}" not in index.calls


def test_ri_inside_longer_ri_name_is_not_matched() -> None:
    # 「봉서리」가 「신봉서리」 안에서 잡히지 않는다 — 「신봉서리」 리의 건물만 쓴다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"봉서리": [CODE_1], "신봉서리": [CODE_2]}},
    )
    item = _item(name="가상 신봉서리 1번지", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_LOT_OTHER, "building")


def test_ri_name_boundaries_accept_suffix_forms() -> None:
    # 리명 뒤가 「산」·숫자·쉼표·글 끝이면 나온 것으로 본다
    for name in ("가상 나리산 1번지", "가상 나리1", "가상,나리 1번지", "나리"):
        index = FakeIndex(
            lots={(CODE_2, False, 1, 0): XY_LOT_OTHER},
            codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
            ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        )
        item = _item(name=name, lot=LotRef(None, False, 1, 0, "name"))
        assert _run(index, item) == _geo(XY_LOT_OTHER, "building"), name


def test_ri_name_followed_by_hangul_is_not_matched() -> None:
    # 리명 뒤에 한글이 바로 붙으면 나온 것으로 보지 않는다
    index = FakeIndex(
        lots={(CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        name_centers={(SIDO, GU, EMD): XY_EMD},
    )
    item = _item(name="가상 나리가 1번지", lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_EMD, "approx")


def test_dong_without_ri_single_code_building_unchanged() -> None:
    # 리가 없는 동: 후보 코드가 하나면 지금처럼 그 코드의 건물을 쓴다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT},
        codes={(SIDO, GU, EMD): [CODE_1]},
        ris={(SIDO, GU, EMD): {"": [CODE_1]}},
    )
    item = _item(lot=LotRef(None, False, 1, 0, "name"))
    assert _run(index, item) == _geo(XY_LOT, "building")


def test_old_pnu_code_name_path_is_narrowed() -> None:
    # 옛 PNU 코드 보정 경로도 같은 리 좁히기를 거친다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
    )
    item = _item(name="가상 나리 1번지", lot=LotRef(OLD_CODE, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_LOT_OTHER, "building")
    assert f"lot:{CODE_1}" not in index.calls


def test_old_pnu_code_ambiguous_name_is_not_building() -> None:
    # 옛 PNU 코드 보정 경로에서도 리를 좁히지 못하면 이름 코드로 건물을 찾지 않는다
    index = FakeIndex(
        lots={(CODE_1, False, 1, 0): XY_LOT, (CODE_2, False, 1, 0): XY_LOT_OTHER},
        codes={(SIDO, GU, EMD): [CODE_1, CODE_2]},
        ris={(SIDO, GU, EMD): {"가리": [CODE_1], "나리": [CODE_2]}},
        sgg={(SIDO, GU): XY_SGG},
    )
    item = _item(name="가상 물건", lot=LotRef(OLD_CODE, False, 1, 0, "pnu"))
    assert _run(index, item) == _geo(XY_SGG, "approx")
    assert f"lot:{CODE_1}" not in index.calls
    assert f"lot:{CODE_2}" not in index.calls
