"""feed.normalize — 금액·날짜·최저가율·원문 링크·물건명·주소 단서."""

from __future__ import annotations

import copy
import glob
import json
import random
import re
from pathlib import Path
from typing import Any

import pytest

from feed import normalize as nz
from feed.model import Item, LotRef, RoadRef

ROOT = Path(__file__).resolve().parents[1]
Fx = dict[str, dict[str, Any]]


# ── 금액 ──────────────────────────────────────────────
@pytest.mark.parametrize(
    ("value", "expected"),
    [(256000000, 256000000), ("123", 123), (None, None), (0, None), ("0", None),
     ("비공개", None), ("", None), (-5, None)],
)
def test_normalize_parse_amount(value: object, expected: int | None) -> None:
    assert nz.parse_amount(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("373248000", (373248000, None)), (5, (5, None)), ("비공개", (None, "비공개")),
     (None, (None, None)), ("", (None, None)), (" 비공개 ", (None, "비공개"))],
)
def test_normalize_parse_min_bid(value: object, expected: tuple[int | None, str | None]) -> None:
    assert nz.parse_min_bid(value) == expected


def test_normalize_calc_rate() -> None:
    assert nz.calc_rate(373248000, 256000000) == 1.458  # 1을 넘어도 자르지 않는다
    assert nz.calc_rate(1, 3) == 0.3333
    assert nz.calc_rate(None, 100) is None
    assert nz.calc_rate(100, None) is None
    assert nz.calc_rate(100, 0) is None


# ── 날짜 ──────────────────────────────────────────────
@pytest.mark.parametrize(
    ("value", "expected"),
    [("202612141000", "2026-12-14T10:00:00+09:00"), (202701071600, "2027-01-07T16:00:00+09:00"),
     ("299912301000", None), ("299901021600", None), (None, None), ("", None),
     ("20261214", None), ("202613991000", None), ("abcdefghijkl", None)],
)
def test_normalize_parse_bid_dt(value: object, expected: str | None) -> None:
    assert nz.parse_bid_dt(value) == expected


# ── 원문 링크 ─────────────────────────────────────────
def test_normalize_build_url(fx: Fx) -> None:
    assert nz.build_url(fx["basic"]) == (
        "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"
        "?onbidCltrno=1573873&onbidPbancNo=662306&pbctNo=9621163&pbctCdtnNo=3912726"
    )


@pytest.mark.parametrize("key", ["onbidCltrno", "onbidPbancNo", "pbctNo", "pbctCdtnNo"])
def test_normalize_build_url_missing_identifier(fx: Fx, key: str) -> None:
    raw = copy.deepcopy(fx["basic"])
    raw[key] = None
    assert nz.build_url(raw) is None
    del raw[key]
    assert nz.build_url(raw) is None


# ── 물건명 ────────────────────────────────────────────
def test_normalize_clean_name_cuts_person_phrase(fx: Fx) -> None:
    cleaned = nz.clean_name(fx["person_name"]["onbidCltrNm"])
    assert cleaned == "서울특별시 동작구 사당동 220-164 제401호 ,제비101호"
    assert "홍길동" not in cleaned


def test_normalize_clean_name_keeps_share_phrase_and_collapses_spaces(fx: Fx) -> None:
    assert nz.clean_name(fx["share_phrase"]["onbidCltrNm"]) == (
        "경기도 고양시 덕양구 오금동 2-6 (공유지분 8661분의 419)"
    )
    padded = "경기도 가평군 가평읍 산유리 산74-6   "
    assert nz.clean_name(padded) == "경기도 가평군 가평읍 산유리 산74-6"
    assert nz.clean_name("대지 중 망 김가상의 지분 2분의 1") == "대지 중"
    assert nz.clean_name("망월동 12-3 대지") == "망월동 12-3 대지"  # 동 이름은 건드리지 않는다


# ── PNU ───────────────────────────────────────────────
@pytest.mark.parametrize(
    ("value", "expected"),
    [("4122010200004830006", "4122010200104830006"),  # 일반 0 → 1
     ("4182025032100740006", "4182025032200740006"),  # 산 1 → 2
     (None, None), ("", None), ("123", None), ("4122010200204830006", None),
     ("41220102000048300AB", None)],
)
def test_normalize_standard_pnu(value: str | None, expected: str | None) -> None:
    assert nz.standard_pnu(value) == expected


# ── 지번 단서 ─────────────────────────────────────────
@pytest.mark.parametrize(
    ("name", "expected"),
    [("경기도 평택시 장당동 483-6 201호 근린생활시설", (False, 483, 6)),
     ("경기도 화성시 장안면 장안리 산 36-1 임야", (True, 36, 1)),
     ("경기도 가평군 가평읍 산유리 산74-6   ", (True, 74, 6)),
     ("경기도 광주시 남종면 삼성리 234, 235-2", (False, 234, 0)),
     ("서울특별시 종로구 종로1가 24 근린생활시설", (False, 24, 0)),
     ("경기도 안산시 단원구 원곡동 994-6 제316동 제3층 제318호 판매시설", (False, 994, 6)),
     ("경기도 화성시 만세구 큰나래2길 53, 제1층 제122호 근린생활시설", None),
     ("경기도 구리시 한다리길23번길 9  202호 연립주택", None),
     ("서울특별시 강남구 역삼동 101동 1203호", None),  # 동·호 숫자는 지번이 아니다
     ("석수역 주변 도시개발구역 주차장 용지(B1)", None),
     ("블록형단독주택용지 A6", None)],
)
def test_normalize_parse_lot_from_name(name: str, expected: tuple[bool, int, int] | None) -> None:
    assert nz.parse_lot_from_name(name) == expected


def test_normalize_parse_lot(fx: Fx) -> None:
    assert nz.parse_lot(fx["basic"]) == LotRef("4122010200", False, 483, 6, "pnu")
    assert nz.parse_lot(fx["pnu_san"]) == LotRef("4182025032", True, 74, 6, "pnu")
    # 지번 자리가 00000000 이면 물건명의 첫 지번, 법정동코드는 PNU 것
    assert nz.parse_lot(fx["pnu_zero_lot"]) == LotRef("4161035024", False, 234, 0, "name")
    assert nz.parse_lot(fx["name_lot"]) == LotRef(None, False, 994, 6, "name")
    assert nz.parse_lot(fx["name_san_lot"]) == LotRef(None, True, 36, 1, "name")
    assert nz.parse_lot(fx["road_only"]) is None
    assert nz.parse_lot(fx["unreadable"]) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [("경기도 화성시 만세구 큰나래2길 53, 제1층 제122호 근린생활시설", RoadRef("큰나래2길", 53, 0)),
     ("경기도 구리시 한다리길23번길 9  202호 연립주택", RoadRef("한다리길23번길", 9, 0)),
     ("경기도 고양시 덕양구 지축로 50 근린생활시설 73개호", RoadRef("지축로", 50, 0)),
     ("서울특별시 중구 세종대로 110-2 업무시설", RoadRef("세종대로", 110, 2)),
     ("경기도 평택시 장당동 483-6 201호 근린생활시설", None),
     ("블록형단독주택용지 A6", None)],
)
def test_normalize_parse_road(name: str, expected: RoadRef | None) -> None:
    assert nz.parse_road(name) == expected


# ── 한 건 ─────────────────────────────────────────────
def test_normalize_item_basic(fx: Fx) -> None:
    assert nz.normalize_item(fx["basic"]) == Item(
        item_id="2022-0100-002855:3912726",
        name="경기도 평택시 장당동 483-6 201호 근린생활시설",
        sido="경기도",
        sigungu="평택시",
        emd="장당동",
        use=fx["basic"]["cltrUsgMclsCtgrNm"],
        prpt=fx["basic"]["prptDivNm"],
        appraisal=256000000,
        min_bid=373248000,
        min_bid_text=None,
        rate=1.458,
        fail_count=1,
        status="입찰준비중",
        bid_start=None,
        bid_end=None,
        private_ok=False,
        url=(
            "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"
            "?onbidCltrno=1573873&onbidPbancNo=662306&pbctNo=9621163&pbctCdtnNo=3912726"
        ),
        lot=LotRef("4122010200", False, 483, 6, "pnu"),
        road=None,
    )


def test_normalize_item_batch_flag(fx: Fx) -> None:
    """batcBidYn 이 Y 면 일괄입찰, N·없음이면 일괄입찰이 아니다."""
    yes = copy.deepcopy(fx["basic"])
    yes["batcBidYn"] = "Y"
    assert nz.normalize_item(yes).batch is True

    no = copy.deepcopy(fx["basic"])
    no["batcBidYn"] = "N"
    assert nz.normalize_item(no).batch is False

    missing = copy.deepcopy(fx["basic"])
    missing.pop("batcBidYn", None)
    assert nz.normalize_item(missing).batch is False


def test_normalize_item_cases(fx: Fx) -> None:
    private = nz.normalize_item(fx["min_private"])
    assert (private.min_bid, private.min_bid_text, private.rate) == (None, "비공개", None)
    assert private.appraisal == 1000080000

    zero = nz.normalize_item(fx["apr_zero"])
    assert (zero.appraisal, zero.rate, zero.min_bid) == (None, None, 33571850000)
    assert nz.normalize_item(fx["apr_none"]).appraisal is None

    dated = nz.normalize_item(fx["date_normal"])
    assert dated.bid_start == "2026-12-14T10:00:00+09:00"
    assert dated.bid_end == "2027-01-07T16:00:00+09:00"
    assert dated.rate == round(2444000000 / 3077976000, 4)

    pv = nz.normalize_item(fx["pvct_yes"])
    assert (pv.private_ok, pv.status) == (True, "수의계약가능")

    road = nz.normalize_item(fx["road_only"])
    assert (road.lot, road.road) == (None, RoadRef("큰나래2길", 53, 0))
    assert road.sigungu == "화성시 만세구"

    person = nz.normalize_item(fx["person_name"])
    assert "홍길동" not in person.name
    assert person.lot == LotRef(None, False, 220, 164, "name")


@pytest.mark.parametrize("key", ["cltrMngNo", "pbctCdtnNo", "lctnSdnm", "onbidCltrNm"])
def test_normalize_item_requires_identity(fx: Fx, key: str) -> None:
    raw = copy.deepcopy(fx["basic"])
    raw[key] = None
    with pytest.raises(ValueError):
        nz.normalize_item(raw)


def test_normalize_all_sorted_and_order_independent(fx: Fx) -> None:
    raws = [fx[k] for k in ("basic", "date_normal", "min_private", "pnu_san", "road_only")]
    first = nz.normalize_all(raws)
    shuffled = list(raws)
    random.Random(7).shuffle(shuffled)
    assert nz.normalize_all(shuffled) == first
    assert [i.item_id for i in first] == sorted(i.item_id for i in first)
    assert len(first) == 5


# ── 실측 원본 전량 (data/raw 가 있을 때만) ────────────
def _raw_items() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in sorted(glob.glob(str(ROOT / "data" / "raw" / "onbid_*_20261129.json"))):
        items.extend(json.loads(Path(path).read_text(encoding="utf-8")))
    return items


def test_normalize_full_raw_agrees_with_pnu() -> None:
    raws = _raw_items()
    if not raws:
        pytest.skip("data/raw 실측 원본 없음")
    items = nz.normalize_all(raws)
    assert len(items) == len(raws) == 20901
    assert len({i.item_id for i in items}) == len(items)
    assert not [i.name for i in items if re.search(r"망\s[가-힣]{2,4}\s?(의\s)?지분", i.name)]

    # 물건명에서 읽은 지번이 PNU 정답과 맞는 비율
    checked = agreed = 0
    for raw in raws:
        pnu = raw.get("ltnoPnu")
        if not pnu or pnu[11:] == "00000000":
            continue
        checked += 1
        truth = (pnu[10] == "1", int(pnu[11:15]), int(pnu[15:]))
        agreed += nz.parse_lot_from_name(raw["onbidCltrNm"]) == truth
    assert checked > 9000
    assert agreed / checked >= 0.99

    by_source = {"pnu": 0, "name": 0, "road": 0, "none": 0}
    for item in items:
        if item.lot is not None:
            by_source[item.lot.source] += 1
        elif item.road is not None:
            by_source["road"] += 1
        else:
            by_source["none"] += 1
    assert by_source["pnu"] > 9000
    assert by_source["name"] > 10000
    assert by_source["none"] < 400


# ── Opus 검증에서 나온 결함 (T1-6) ────────────────────
@pytest.mark.parametrize(
    ("name", "expected"),
    [("경기도 시흥시 은계중앙로 306번길 69 근린생활시설", RoadRef("은계중앙로306번길", 69, 0)),
     ("경기도 부천시 소사로 12길 7-3 다세대주택", RoadRef("소사로12길", 7, 3)),
     ("인천광역시 미추홀구 문학길76, 제2층 제201호", RoadRef("문학길", 76, 0)),
     ("경기도 구리시 한다리길23번길 9  202호 연립주택", RoadRef("한다리길23번길", 9, 0))],
)
def test_normalize_parse_road_numbered_branch(name: str, expected: RoadRef) -> None:
    assert nz.parse_road(name) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [("경기도 부천시 은행동607번지 근린생활시설", (False, 607, 0)),
     ("경기도 부천시 원종동316 101동 202호", (False, 316, 0)),
     ("서울특별시 관악구 신림2동 123-4 대지", (False, 123, 4))],
)
def test_normalize_parse_lot_from_name_glued(name: str, expected: tuple[bool, int, int]) -> None:
    assert nz.parse_lot_from_name(name) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [("조망 양호 아파트", "조망 양호 아파트"), ("전망 좋은 대지", "전망 좋은 대지"),
     ("희망 공원 앞 대지", "희망 공원 앞 대지"), ("대지 지분 (망 홍길동)", "대지 지분"),
     ("대지 중 망 홍길동의 지분 2분의 1", "대지 중")],
)
def test_normalize_clean_name_only_cuts_standalone_marker(name: str, expected: str) -> None:
    assert nz.clean_name(name) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1,000,000", (1000000, None)), (1500000.0, (1500000, None)), (" 2,500 ", (2500, None)),
     ("1,00a", (None, "1,00a"))],
)
def test_normalize_parse_min_bid_loose_numbers(
    value: object, expected: tuple[int | None, str | None]
) -> None:
    assert nz.parse_min_bid(value) == expected


@pytest.mark.parametrize(("value", "expected"), [(" ", 0), ("3", 3), (None, 0), ("x", 0), (4, 4)])
def test_normalize_item_fail_count_tolerant(fx: Fx, value: object, expected: int) -> None:
    raw = copy.deepcopy(fx["basic"])
    raw["usbdNft"] = value
    assert nz.normalize_item(raw).fail_count == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "경기도 양평군 용문면 다문리 12-3 단독주택(김가상)",
            "경기도 양평군 용문면 다문리 12-3 단독주택",
        ),
        (
            "경기도 양평군 용문면 다문리 12-3 단독주택(주차장)",
            "경기도 양평군 용문면 다문리 12-3 단독주택(주차장)",
        ),
        (
            "경기도 시흥시 정왕동 1-2 지식산업센터(지산)",
            "경기도 시흥시 정왕동 1-2 지식산업센터(지산)",
        ),
        ("서울특별시 강서구 오피스텔(이스트)", "서울특별시 강서구 오피스텔(이스트)"),
        (
            "경기도 양평군 용문면 다문리 12-3 대지(다문리)",
            "경기도 양평군 용문면 다문리 12-3 대지(다문리)",
        ),
        ("단독주택(김가상) 및 대지", "단독주택 및 대지"),
        ("경기도 고양시 단독주택(성석동) 제2동", "경기도 고양시 단독주택(성석동) 제2동"),
    ],
)
def test_normalize_clean_name_cuts_person_paren(name: str, expected: str) -> None:
    """「주택·대지·토지·건물·임야(한글 3자)」 괄호를 떼되, 남겨 둘 낱말·지명 꼴은 둔다."""
    assert nz.clean_name(name) == expected


def test_normalize_has_person_tail_matches_both_shapes() -> None:
    """「망 ○○○」 꼴과 「단독주택(○○○)」 꼴 둘 다 True, 남겨 둘 낱말은 False."""
    from feed.normalize import has_person_tail

    assert has_person_tail("경기도 양평군 단독주택(김가상)") is True
    assert has_person_tail("대지 중 망 김가상의 지분 2분의 1") is True
    assert has_person_tail("경기도 양평군 용문면 다문리 12-3 단독주택(주차장)") is False
    assert has_person_tail("경기도 양평군 용문면 다문리 12-3 대지") is False
