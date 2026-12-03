"""주소 색인 시험 — 가짜 이름·가짜 코드로 만든 작은 cp949 원본으로 만든다.

실제 주소 DB 줄은 저장소에 넣지 않는다.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from feed.addr_index import AddrIndex, build_index

SIDO = "가상도"
GU_A = "가상시 가구"
GU_B = "가상시 나구"
GU_C = "가상시 다구"
CODE_A = "1000000001"
CODE_B = "2000000001"
CODE_C = "3000000001"
CODE_D = "5000000001"
CODE_E = "4000000001"

# 건물 원본 33열 중 쓰는 열만 0부터 번호를 매긴다 (열 번호 - 1)
_BUILD_COLS = 33
_JIBUN_COLS = 20


def _build_line(
    sido: str,
    sgg: str,
    road: str,
    bon: int,
    bu: int,
    bmn: str,
    x: str,
    y: str,
) -> str:
    """건물 원본 한 줄(33열)을 만든다."""
    cols = [""] * _BUILD_COLS
    cols[0] = "11"
    cols[1] = sido
    cols[2] = sgg
    cols[5] = road
    cols[7] = str(bon)
    cols[8] = str(bu)
    cols[10] = bmn
    cols[23] = x
    cols[24] = y
    return "|".join(cols)


def _jibun_line(
    code: str,
    sido: str,
    sgg: str,
    emd: str,
    san: int,
    bon: int,
    bu: int,
    bmn: str,
    ri: str = "",
) -> str:
    """지번 원본 한 줄(20열)을 만든다. 리명은 다섯째 열(인덱스 4)이다."""
    cols = [""] * _JIBUN_COLS
    cols[0] = code
    cols[1] = sido
    cols[2] = sgg
    cols[3] = emd
    cols[4] = ri
    cols[5] = str(san)
    cols[6] = str(bon)
    cols[7] = str(bu)
    cols[18] = bmn
    return "|".join(cols)


BUILD_ROWS: list[str] = [
    _build_line(SIDO, GU_A, "가상로", 5, 0, "B000", "", ""),  # 건물은 있으나 좌표 없음
    _build_line(SIDO, GU_A, "가상로", 5, 0, "B001", "200000", "500000"),
    _build_line(SIDO, GU_A, "가상로", 5, 0, "B002", "200100", "500200"),
    _build_line(SIDO, GU_A, "가상로", 6, 0, "B003", "", ""),
    _build_line(SIDO, GU_A, "가상로", 7, 0, "B020", "200300", "500400"),
    _build_line(SIDO, GU_A, "가상로", 8, 0, "B030", "200900", "500900"),  # 어느 지번과도 안 이어짐
    _build_line(SIDO, GU_A, "가상번길", 13, 0, "B040", "300000", "600000"),
    _build_line(SIDO, GU_B, "가상로", 1, 0, "B101", "100", "1000"),
    _build_line(SIDO, GU_B, "가상로", 2, 0, "B102", "200", "1002"),
    _build_line(SIDO, GU_B, "가상로", 3, 0, "B103", "300", "1004"),
    _build_line(SIDO, GU_B, "가상로", 4, 0, "B104", "400", "1010"),
    _build_line(SIDO, GU_C, "가상로", 1, 0, "C001", "", ""),
    _build_line(SIDO, GU_B, "가상로", 14, 0, "B105", "", ""),  # 나구의 「가동」 — 좌표 없음
]

JIBUN_ROWS: list[str] = [
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 0, 1, 0, "B000"),
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 0, 1, 0, "B001"),
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 0, 1, 0, "B002"),
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 0, 2, 0, "B003"),
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 1, 1, 0, "B020"),
    _jibun_line(CODE_B, SIDO, GU_B, "나동", 0, 1, 0, "B101"),
    _jibun_line(CODE_B, SIDO, GU_B, "나동", 0, 2, 0, "B102"),
    _jibun_line(CODE_B, SIDO, GU_B, "나동", 0, 3, 0, "B103"),
    _jibun_line(CODE_B, SIDO, GU_B, "나동", 0, 4, 0, "B104"),
    _jibun_line(CODE_C, SIDO, GU_C, "다동", 0, 1, 0, "C001"),
    _jibun_line(CODE_D, SIDO, GU_B, "가동", 0, 1, 0, "B105"),  # 「가동」이 두 시군구에 있다
]


# 같은 「가동」 아래 리가 둘(가리 · 나리) — 같은 번지 1번이 리마다 있다
RI_JIBUN_ROWS: list[str] = [
    _jibun_line(CODE_A, SIDO, GU_A, "가동", 0, 1, 0, "B001", ri="가리"),
    _jibun_line(CODE_E, SIDO, GU_A, "가동", 0, 1, 0, "B002", ri="나리"),
]


def _write_sources(
    folder: Path,
    build_rows: list[str] | None = None,
    jibun_rows: list[str] | None = None,
) -> Path:
    """가짜 원본 6개를 cp949 로 쓴다. 수도권 세 시도 파일은 같은 내용을 가상 시도 한 개로 나눈다."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = BUILD_ROWS if build_rows is None else build_rows
    jibun = JIBUN_ROWS if jibun_rows is None else jibun_rows
    for sido in ("seoul", "gyunggi", "incheon"):
        # 세 파일 모두 같은 가짜 줄을 쓰면 중복 키가 생기므로 첫 파일에만 넣는다
        body_build = rows if sido == "seoul" else []
        body_jibun = jibun if sido == "seoul" else []
        (folder / f"match_build_{sido}.txt").write_bytes(
            ("\r\n".join(body_build) + ("\r\n" if body_build else "")).encode("cp949")
        )
        (folder / f"match_jibun_{sido}.txt").write_bytes(
            ("\r\n".join(body_jibun) + ("\r\n" if body_jibun else "")).encode("cp949")
        )
    return folder


@pytest.fixture
def index_path(tmp_path: Path) -> Path:
    """가짜 원본으로 만든 색인 파일 경로."""
    src = _write_sources(tmp_path / "juso")
    out = tmp_path / "addr_index.sqlite"
    build_index(src, out, "2026-10")
    return out


@pytest.fixture
def ri_index_path(tmp_path: Path) -> Path:
    """같은 동 아래 리가 둘인 가짜 원본으로 만든 색인 파일 경로."""
    src = _write_sources(tmp_path / "juso", jibun_rows=RI_JIBUN_ROWS)
    out = tmp_path / "addr_index_ri.sqlite"
    build_index(src, out, "2026-10")
    return out


def test_addr_index_build_counts(tmp_path: Path) -> None:
    src = _write_sources(tmp_path / "juso")
    counts = build_index(src, tmp_path / "idx.sqlite", "2026-10")
    assert counts == {
        "lot": 11,
        "bld": 9,
        "road": 13,
        "emd": 4,
        "center": 2,
        "emd_name_center": 2,
        "sgg_center": 2,
    }


def test_addr_index_lot_building_picks_smallest_with_coords(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        # B000 은 번호가 가장 작지만 좌표가 없어 건너뛰고 B001 을 고른다
        assert index.lot_building(CODE_A, False, 1, 0) == (200000.0, 500000.0)


def test_addr_index_lot_building_san_is_separate(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.lot_building(CODE_A, True, 1, 0) == (200300.0, 500400.0)
        assert index.lot_building(CODE_A, False, 1, 0) != index.lot_building(CODE_A, True, 1, 0)


def test_addr_index_lot_building_none_without_coords(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.lot_building(CODE_A, False, 2, 0) is None
        assert index.lot_building(CODE_A, False, 99, 0) is None


def test_addr_index_codes_for_sorted(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.codes_for(SIDO, GU_A, "가동") == [CODE_A]
        assert index.codes_for(SIDO, GU_A, "없는동") == []


def test_addr_index_road_building(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.road_building(SIDO, "가상로", 5, 0) == (200000.0, 500000.0)
        assert index.road_building(SIDO, "가상로", 6, 0) is None
        assert index.road_building(SIDO, "가상번길", 13, 0) == (300000.0, 600000.0)


def test_addr_index_emd_center_median_odd_count(index_path: Path) -> None:
    # 코드 A 는 이어진 좌표 건물 3개(홀수) — x 200000·200100·200300 → 200100
    with AddrIndex(index_path) as index:
        assert index.emd_center(CODE_A) == (200100.0, 500200.0)


def test_addr_index_emd_center_median_even_count(index_path: Path) -> None:
    # 코드 B 는 4개(짝수) — x 100·200·300·400 → 250, y 1000·1002·1004·1010 → 1003
    with AddrIndex(index_path) as index:
        assert index.emd_center(CODE_B) == (250.0, 1003.0)


def test_addr_index_emd_center_none_without_coords(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.emd_center(CODE_C) is None


def test_addr_index_sgg_center_uses_all_buildings(index_path: Path) -> None:
    # 가구의 좌표 건물 5개 — 법정동에 안 이어진 B030 · B040 도 시군구 중앙값에 든다
    with AddrIndex(index_path) as index:
        assert index.sgg_center(SIDO, GU_A) == (200300.0, 500400.0)
        assert index.sgg_center(SIDO, GU_B) == (250.0, 1003.0)
        assert index.sgg_center(SIDO, GU_C) is None


def test_addr_index_codes_for_emd_by_sgg(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.codes_for_emd(SIDO, "가동") == {GU_A: [CODE_A], GU_B: [CODE_D]}
        assert index.codes_for_emd(SIDO, "나동") == {GU_B: [CODE_B]}
        assert index.codes_for_emd(SIDO, "없는동") == {}
        assert index.codes_for_emd("다른도", "가동") == {}


def test_addr_index_month(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        assert index.month() == "2026-10"


def test_addr_index_is_read_only(index_path: Path) -> None:
    with AddrIndex(index_path) as index:
        with pytest.raises(sqlite3.OperationalError):
            index._conn.execute("DELETE FROM meta")


def test_build_index_failure_keeps_existing_file(tmp_path: Path) -> None:
    out = tmp_path / "addr_index.sqlite"
    out.write_bytes(b"previous index")
    src = _write_sources(tmp_path / "juso")
    # 열이 모자란 줄 — 빌드 도중 예외가 난다
    (src / "match_build_seoul.txt").write_bytes("짧은|줄".encode("cp949") + b"\r\n")

    with pytest.raises(IndexError):
        build_index(src, out, "2026-10")

    assert out.read_bytes() == b"previous index"
    assert not list(tmp_path.glob("*.tmp"))


def test_build_index_rejects_bad_month(tmp_path: Path) -> None:
    src = _write_sources(tmp_path / "juso")
    with pytest.raises(ValueError):
        build_index(src, tmp_path / "idx.sqlite", "2026/10")


def test_addr_index_sgg_code_known(index_path: Path) -> None:
    # 색인에 있는 시군구 코드(앞 5자리)는 True, 옛 체계처럼 없는 앞자리는 False
    with AddrIndex(index_path) as index:
        assert index.sgg_code_known(CODE_A[:5]) is True
        assert index.sgg_code_known("99000") is False


def test_addr_index_ris_for_maps_ri_to_codes(ri_index_path: Path) -> None:
    # 리명 → 법정동코드. 같은 동 아래 리가 둘이면 두 키가 나온다
    with AddrIndex(ri_index_path) as index:
        assert index.ris_for(SIDO, GU_A, "가동") == {"가리": [CODE_A], "나리": [CODE_E]}
        assert index.ris_for(SIDO, GU_A, "없는동") == {}


def test_addr_index_ris_for_dong_without_ri_uses_empty_key(index_path: Path) -> None:
    # 리가 없는 동은 빈 글자 키 하나
    with AddrIndex(index_path) as index:
        assert index.ris_for(SIDO, GU_B, "나동") == {"": [CODE_B]}


def test_addr_index_codes_for_lists_each_code_once(ri_index_path: Path) -> None:
    with AddrIndex(ri_index_path) as index:
        assert index.codes_for(SIDO, GU_A, "가동") == [CODE_A, CODE_E]


def test_addr_index_emd_name_center_median_of_all_codes(ri_index_path: Path) -> None:
    # 「가동」의 두 리(코드 A·E) 건물 B001(200000,500000)·B002(200100,500200) 의 중앙값
    with AddrIndex(ri_index_path) as index:
        assert index.emd_name_center(SIDO, GU_A, "가동") == (200050.0, 500100.0)
        assert index.emd_name_center(SIDO, GU_A, "없는동") is None


def test_addr_index_emd_name_center_per_sgg(index_path: Path) -> None:
    # 같은 이름 「가동」이 두 시군구에 있어도 시군구별로 따로 본다 — 좌표 없는 쪽은 None
    with AddrIndex(index_path) as index:
        assert index.emd_name_center(SIDO, GU_B, "나동") == (250.0, 1003.0)
        assert index.emd_name_center(SIDO, GU_B, "가동") is None
        assert index.emd_name_center(SIDO, GU_C, "다동") is None
