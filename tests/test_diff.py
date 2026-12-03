"""feed/diff.py 테스트 — 직전 피드와 이번 피드를 비교해 변경 기록을 만든다."""

from __future__ import annotations

import random
from typing import Any

from feed.diff import diff_feeds
from feed.model import Change

TODAY = "2026-11-29"


def _row(item_id: str, **extra: Any) -> dict[str, Any]:
    """테스트용 피드 한 줄을 만든다."""
    base: dict[str, Any] = {
        "id": item_id,
        "nm": "경기도 시흥시 월곶동 1005-1 근린생활시설",
        "sd": "경기도",
        "sgg": "시흥시",
        "lat": 37.38512,
        "lng": 126.74231,
        "geo": "building",
        "apr": 3077976000,
        "min": 2444000000,
        "fail": 3,
        "stat": "입찰준비중",
        "bs": "2026-12-14T10:00:00+09:00",
        "be": "2027-01-07T16:00:00+09:00",
        "pv": False,
        "seen": "2026-11-28",
    }
    base.update(extra)
    return base


def _without(row: dict[str, Any], key: str) -> dict[str, Any]:
    """열 하나를 뺀 복사본을 돌려준다."""
    copied = dict(row)
    del copied[key]
    return copied


def test_diff_first_run_returns_empty() -> None:
    """직전 피드가 없으면(첫 실행) 변경 기록은 비어 있다."""
    assert diff_feeds(None, [_row("a")], TODAY) == []


def test_diff_no_change_returns_empty() -> None:
    """같은 물건이 같은 값이면 변경 기록이 없다."""
    feed = [_row("a"), _row("b")]
    assert diff_feeds(feed, [_row("a"), _row("b")], TODAY) == []


def test_diff_same_input_twice_returns_empty() -> None:
    """같은 객체를 양쪽에 넣어도 변경 기록이 없다."""
    feed = [_row("a")]
    assert diff_feeds(feed, feed, TODAY) == []


def test_diff_new_item() -> None:
    """이번 피드에만 있는 물건은 new 로 기록한다."""
    result = diff_feeds([_row("a")], [_row("a"), _row("b")], TODAY)
    assert result == [Change(TODAY, "new", "b", "", "", "")]


def test_diff_ended_item() -> None:
    """직전 피드에만 있던 물건은 ended 로 기록한다."""
    result = diff_feeds([_row("a"), _row("b")], [_row("a")], TODAY)
    assert result == [Change(TODAY, "ended", "b", "", "", "")]


def test_diff_min_changed() -> None:
    """감시 열 min 이 바뀌면 옛값·새값을 글자로 기록한다."""
    result = diff_feeds(
        [_row("a")], [_row("a", min=2300000000)], TODAY
    )
    assert result == [
        Change(TODAY, "changed", "a", "min", "2444000000", "2300000000"),
    ]


def test_diff_two_watched_fields_make_two_lines() -> None:
    """한 물건의 감시 열 두 개가 바뀌면 두 줄이며 열 이름 순서로 정렬된다."""
    result = diff_feeds(
        [_row("a")],
        [_row("a", min=2300000000, fail=4)],
        TODAY,
    )
    assert result == [
        Change(TODAY, "changed", "a", "fail", "3", "4"),
        Change(TODAY, "changed", "a", "min", "2444000000", "2300000000"),
    ]


def test_diff_field_added_old_is_empty() -> None:
    """직전에 없던 열이 생기면 옛값은 빈 글자다."""
    result = diff_feeds(
        [_without(_row("a"), "min")], [_row("a")], TODAY
    )
    assert result == [
        Change(TODAY, "changed", "a", "min", "", "2444000000"),
    ]


def test_diff_field_removed_new_is_empty() -> None:
    """열이 사라지면 새값은 빈 글자다."""
    result = diff_feeds(
        [_row("a")], [_without(_row("a"), "min")], TODAY
    )
    assert result == [
        Change(TODAY, "changed", "a", "min", "2444000000", ""),
    ]


def test_diff_unwatched_field_only_gives_no_line() -> None:
    """감시하지 않는 열(nm·lat·seen)만 바뀌면 기록하지 않는다."""
    result = diff_feeds(
        [_row("a")],
        [_row("a", nm="다른 물건명", lat=37.4, seen="2026-11-29")],
        TODAY,
    )
    assert result == []


def test_diff_input_order_does_not_change_result() -> None:
    """입력 순서를 섞어도 같은 결과가 나온다."""
    prev = [_row("a"), _row("b"), _row("c")]
    cur = [
        _row("a", min=2300000000),
        _row("c", fail=4),
        _row("d"),
        _row("b", stat="입찰진행중", min=1000),
    ]
    expected = diff_feeds(prev, cur, TODAY)

    shuffled_prev = list(prev)
    shuffled_cur = list(cur)
    rng = random.Random(0)
    rng.shuffle(shuffled_prev)
    rng.shuffle(shuffled_cur)

    assert diff_feeds(shuffled_prev, shuffled_cur, TODAY) == expected
    assert len(expected) == 5
