"""feed/publish.py 테스트 — 피드 행 만들기·결정적 직렬화·원자적 쓰기·변경 기록."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from feed import publish
from feed.model import FEED_KEYS, Change, Geo, Item
from feed.publish import (
    append_history,
    build_meta,
    build_rows,
    dump_items,
    read_feed_rows,
    to_feed_row,
    write_feed,
)


def make_item(**overrides: object) -> Item:
    """테스트용 물건을 만든다. 값만 바꿔 쓴다."""
    base: dict[str, object] = {
        "item_id": "2026-0700-041560:6121169",
        "name": "경기도 시흥시 월곶동 1005-1 근린생활시설",
        "sido": "경기도",
        "sigungu": "시흥시",
        "emd": "월곶동",
        "use": "상가용및업무용건물",
        "prpt": "기타일반재산",
        "appraisal": 3077976000,
        "min_bid": 2444000000,
        "min_bid_text": None,
        "rate": 0.794,
        "fail_count": 3,
        "status": "입찰준비중",
        "bid_start": "2026-12-14T10:00:00+09:00",
        "bid_end": None,
        "private_ok": False,
        "batch": False,
        "url": None,
        "lot": None,
        "road": None,
    }
    base.update(overrides)
    return Item(**base)  # type: ignore[arg-type]


BUILDING = Geo(37.39123456, 126.73456789, "building")
NO_GEO = Geo(None, None, "none")


def test_publish_to_feed_row_batch_true_adds_bat() -> None:
    """일괄입찰이면 bat 을 true 로 싣고, pv 바로 뒤에 놓는다."""
    row = to_feed_row(make_item(batch=True), BUILDING, "2026-12-03")

    assert row["bat"] is True
    keys = list(row.keys())
    assert keys[keys.index("pv") + 1] == "bat"


def test_publish_to_feed_row_batch_false_omits_bat() -> None:
    """일괄입찰이 아니면 bat 을 싣지 않는다(크기를 아낀다)."""
    row = to_feed_row(make_item(batch=False), BUILDING, "2026-12-03")

    assert "bat" not in row


def test_publish_to_feed_row_drops_none_columns() -> None:
    """None 인 열은 빼고, 남은 열은 FEED_KEYS 순서를 지킨다."""
    row = to_feed_row(make_item(), BUILDING, "2026-11-29")

    assert list(row.keys()) == [
        "id", "nm", "sd", "sgg", "emd", "lat", "lng", "geo", "use", "prpt",
        "apr", "min", "rate", "fail", "stat", "bs", "pv", "seen",
    ]
    assert "mint" not in row
    assert "be" not in row
    assert "url" not in row
    assert [k for k in row if k in FEED_KEYS] == list(row.keys())


def test_publish_to_feed_row_keeps_false_and_zero_values() -> None:
    """None 만 뺀다. False 와 0 은 값이므로 남는다."""
    row = to_feed_row(make_item(fail_count=0), BUILDING, "2026-11-29")

    assert row["pv"] is False
    assert row["fail"] == 0


def test_publish_to_feed_row_omits_coords_when_geo_none() -> None:
    """geo 수준이 none 이면 lat·lng 를 넣지 않는다."""
    row = to_feed_row(make_item(), NO_GEO, "2026-11-29")

    assert "lat" not in row
    assert "lng" not in row
    assert row["geo"] == "none"


def test_publish_to_feed_row_rounds_coords_to_5_decimals() -> None:
    """좌표는 소수 5자리로 반올림한다."""
    row = to_feed_row(make_item(), Geo(37.123456789, 126.987654321, "approx"), "2026-11-29")

    assert row["lat"] == 37.12346
    assert row["lng"] == 126.98765
    assert row["geo"] == "approx"


def test_publish_to_feed_row_maps_column_names() -> None:
    """열 이름 대응: 짧은 열 이름으로 옮긴다."""
    row = to_feed_row(make_item(min_bid_text="비공개", min_bid=None), BUILDING, "2026-11-29")

    assert row["id"] == "2026-0700-041560:6121169"
    assert row["nm"].startswith("경기도 시흥시")
    assert row["sd"] == "경기도"
    assert row["sgg"] == "시흥시"
    assert row["apr"] == 3077976000
    assert row["mint"] == "비공개"
    assert "min" not in row
    assert row["stat"] == "입찰준비중"
    assert row["bs"] == "2026-12-14T10:00:00+09:00"
    assert row["seen"] == "2026-11-29"


def test_publish_build_rows_inherits_seen_from_prev_rows() -> None:
    """이전 피드에 같은 id 가 있으면 그 seen 을 이어받고, 새 물건은 today 를 쓴다."""
    old = make_item()
    new = make_item(item_id="2026-0700-000001:1", name="새 물건")
    prev = [{"id": old.item_id, "seen": "2026-11-01"}]

    rows = build_rows([old, new], {}, prev, "2026-11-29")
    seen = {r["id"]: r["seen"] for r in rows}

    assert seen[old.item_id] == "2026-11-01"
    assert seen[new.item_id] == "2026-11-29"


def test_publish_build_rows_attaches_geo_and_defaults_to_none() -> None:
    """좌표가 없는 물건은 geo none 으로 붙는다."""
    item = make_item()
    rows = build_rows([item], {}, None, "2026-11-29")

    assert rows[0]["geo"] == "none"
    assert "lat" not in rows[0]


def test_publish_build_rows_sorted_by_id() -> None:
    """결과는 id 오름차순이다."""
    a = make_item(item_id="B-2:1")
    b = make_item(item_id="A-1:1")
    rows = build_rows([a, b], {}, None, "2026-11-29")

    assert [r["id"] for r in rows] == ["A-1:1", "B-2:1"]


def test_publish_dump_items_deterministic_across_input_order() -> None:
    """입력 순서를 섞어도 build_rows → dump_items 결과 바이트가 같다."""
    items = [
        make_item(item_id="2026-0700-000002:1", name="둘째"),
        make_item(item_id="2026-0700-000001:1", name="첫째"),
        make_item(item_id="2026-0700-000003:1", name="셋째"),
    ]
    geos = {items[0].item_id: BUILDING}

    first = dump_items(build_rows(items, geos, None, "2026-11-29"))
    second = dump_items(build_rows(list(reversed(items)), geos, None, "2026-11-29"))

    assert first == second


def test_publish_dump_items_format_and_roundtrip() -> None:
    """줄 구조가 SPEC 형식이고, json.loads 로 원래 목록이 된다."""
    rows = build_rows(
        [make_item(item_id="A-1:1"), make_item(item_id="B-2:1", name="두 번째")],
        {"A-1:1": BUILDING},
        None,
        "2026-11-29",
    )
    data = dump_items(rows)
    text = data.decode("utf-8")
    lines = text.split("\n")

    assert lines[0] == "["
    assert lines[1].endswith(",")
    assert not lines[2].endswith(",")
    assert lines[3] == "]"
    assert text.endswith("]\n")
    assert "경기도" in text  # ensure_ascii=False
    assert json.loads(text) == rows


def test_publish_dump_items_empty_list() -> None:
    """빈 목록은 `[`·`]` 두 줄이다."""
    assert dump_items([]) == b"[\n]\n"


def test_publish_build_meta_counts_and_sources() -> None:
    """건수·시도별·좌표 수준별 집계와 출처 표기."""
    rows = [
        {"id": "a", "sd": "서울특별시", "geo": "building"},
        {"id": "b", "sd": "경기도", "geo": "approx"},
        {"id": "c", "sd": "서울특별시", "geo": "none"},
    ]
    meta = build_meta(rows, "2026-11-29T09:00:00+09:00", "2026-10")

    assert meta["schema_version"] == 2
    assert meta["generated_at"] == "2026-11-29T09:00:00+09:00"
    assert meta["count"] == 3
    assert meta["counts"]["sd"] == {"경기도": 1, "서울특별시": 2}
    assert meta["counts"]["geo"] == {"building": 1, "approx": 1, "none": 1}
    assert meta["sources"][0]["name"] == "한국자산관리공사 온비드"
    assert meta["sources"][1]["month"] == "2026-10"
    assert meta["notes"]["rate"] == "최저가율 = 최저입찰가 ÷ 감정가"


def test_publish_build_meta_zero_geo_levels_present() -> None:
    """좌표 수준이 0건이어도 세 수준 모두 싣는다."""
    meta = build_meta([], "2026-11-29T09:00:00+09:00", None)

    assert meta["counts"]["geo"] == {"building": 0, "approx": 0, "none": 0}
    assert meta["count"] == 0
    assert meta["sources"][1]["month"] is None


def test_publish_write_feed_roundtrip(tmp_path: Path) -> None:
    """쓴 뒤 읽으면 같은 목록이 나온다."""
    out = tmp_path / "feed"
    rows = build_rows([make_item()], {}, None, "2026-11-29")
    meta = build_meta(rows, "2026-11-29T09:00:00+09:00", "2026-10")

    write_feed(out, dump_items(rows), meta)

    assert read_feed_rows(out) == rows
    loaded_meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert loaded_meta == meta
    assert (out / "meta.json").read_text(encoding="utf-8").endswith("\n")


def test_publish_write_feed_leaves_no_temp_files(tmp_path: Path) -> None:
    """쓰기가 끝나면 out_dir 에는 두 파일만 남는다."""
    out = tmp_path / "feed"
    write_feed(out, b"[\n]\n", {"count": 0})

    assert sorted(p.name for p in out.iterdir()) == ["items.json", "meta.json"]


def test_publish_write_feed_failure_keeps_old_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """바꿔치기가 실패하면 기존 파일이 그대로이고 임시 파일도 남지 않는다."""
    out = tmp_path / "feed"
    write_feed(out, b"[\n]\n", {"count": 0})

    def broken_replace(src: str, dst: str) -> None:
        raise OSError("디스크 오류 모의")

    monkeypatch.setattr(publish.os, "replace", broken_replace)
    with pytest.raises(OSError):
        write_feed(out, b'[\n{"id":"x"}\n]\n', {"count": 1})

    assert (out / "items.json").read_bytes() == b"[\n]\n"
    assert sorted(p.name for p in out.iterdir()) == ["items.json", "meta.json"]


def test_publish_read_feed_rows_missing_returns_none(tmp_path: Path) -> None:
    """items.json 이 없으면 None."""
    assert read_feed_rows(tmp_path / "nothing") is None


def test_publish_append_history_new_file_has_header(tmp_path: Path) -> None:
    """새 달 파일이면 머리줄을 먼저 쓰고, 쓴 줄 수를 돌려준다."""
    hist = tmp_path / "history"
    changes = [
        Change("2026-11-29", "new", "A-1:1", "", "", ""),
        Change("2026-11-29", "changed", "A-1:1", "min", "2444000000", "2300000000"),
    ]

    n = append_history(hist, changes)

    assert n == 2
    lines = (hist / "2026-11.csv").read_text(encoding="utf-8").split("\n")
    assert lines[0] == "date,kind,id,field,old,new"
    assert lines[1] == "2026-11-29,new,A-1:1,,,"
    assert lines[2] == "2026-11-29,changed,A-1:1,min,2444000000,2300000000"


def test_publish_append_history_appends_without_second_header(tmp_path: Path) -> None:
    """기존 파일에는 덧붙이기만 하고 머리줄을 다시 쓰지 않는다."""
    hist = tmp_path / "history"
    append_history(hist, [Change("2026-11-29", "new", "A-1:1", "", "", "")])
    append_history(hist, [Change("2026-11-30", "ended", "A-1:1", "", "", "")])

    with (hist / "2026-11.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))

    assert rows[0] == ["date", "kind", "id", "field", "old", "new"]
    assert len(rows) == 3
    assert rows[2][1] == "ended"


def test_publish_append_history_splits_by_month(tmp_path: Path) -> None:
    """변경 날짜의 달이 다르면 파일이 나뉜다."""
    hist = tmp_path / "history"
    n = append_history(
        hist,
        [
            Change("2026-11-30", "new", "A:1", "", "", ""),
            Change("2026-12-01", "new", "B:1", "", "", ""),
        ],
    )

    assert n == 2
    assert (hist / "2026-11.csv").exists()
    assert (hist / "2026-12.csv").exists()


def test_publish_append_history_no_changes_creates_nothing(tmp_path: Path) -> None:
    """변경이 없으면 파일도 폴더도 만들지 않고 0을 돌려준다."""
    hist = tmp_path / "history"

    assert append_history(hist, []) == 0
    assert not hist.exists()


def test_publish_write_feed_sets_file_mode_0644(tmp_path: Path) -> None:
    """쓴 파일의 권한은 0644 다(임시 파일의 0600 을 그대로 두지 않는다)."""
    out = tmp_path / "feed"
    write_feed(out, b"[\n]\n", {"count": 0})

    assert (out / "items.json").stat().st_mode & 0o777 == 0o644
    assert (out / "meta.json").stat().st_mode & 0o777 == 0o644


def test_publish_write_feed_second_replace_failure_restores_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """두 번째 교체가 실패하면 첫 번째로 바뀐 파일을 원래 바이트로 되돌린다."""
    out = tmp_path / "feed"
    write_feed(out, b"[\n]\n", {"count": 0})
    old_items = (out / "items.json").read_bytes()
    old_meta = (out / "meta.json").read_bytes()

    real_replace = publish.os.replace
    calls: list[str] = []

    def flaky_replace(src: str, dst: str) -> None:
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("두 번째 교체 모의 실패")
        real_replace(src, dst)

    monkeypatch.setattr(publish.os, "replace", flaky_replace)
    with pytest.raises(OSError):
        write_feed(out, b'[\n{"id":"x"}\n]\n', {"count": 1})

    assert (out / "items.json").read_bytes() == old_items
    assert (out / "meta.json").read_bytes() == old_meta
    assert sorted(p.name for p in out.iterdir()) == ["items.json", "meta.json"]
