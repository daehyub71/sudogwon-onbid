"""feed/watch.py 테스트 — 크기 기록(sizes.csv)과 알림 규칙."""

from __future__ import annotations

import os
from pathlib import Path

from feed.model import FEED_LIMIT_BYTES, Alert, SizeRecord
from feed.watch import SIZES_HEADER, append_size, dir_size, judge, read_sizes

MB = 1024 * 1024


def rec(
    date: str = "2026-11-20",
    *,
    count: int = 100,
    feed_bytes: int = 5 * MB,
    change_rows: int = 0,
    git_bytes: int = 0,
    published: bool = True,
) -> SizeRecord:
    """테스트용 크기 기록을 만든다."""
    return SizeRecord(date, count, feed_bytes, change_rows, git_bytes, published)


def causes(alerts: list[Alert]) -> list[str]:
    """알림 목록에서 원인 이름만 뽑는다."""
    return [a.cause for a in alerts]


def test_watch_dir_size_sums_files_recursively(tmp_path: Path) -> None:
    """폴더 아래 모든 파일 크기의 합."""
    (tmp_path / "a.bin").write_bytes(b"x" * 10)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.bin").write_bytes(b"y" * 25)

    assert dir_size(tmp_path) == 35


def test_watch_dir_size_missing_is_zero(tmp_path: Path) -> None:
    """없는 폴더는 0."""
    assert dir_size(tmp_path / "nothing") == 0


def test_watch_dir_size_does_not_follow_symlink(tmp_path: Path) -> None:
    """심볼릭 링크가 가리키는 파일은 세지 않는다."""
    target = tmp_path / "outside.bin"
    target.write_bytes(b"z" * 1000)
    folder = tmp_path / "feed"
    folder.mkdir()
    (folder / "real.bin").write_bytes(b"r" * 7)
    os.symlink(target, folder / "link.bin")

    assert dir_size(folder) == 7


def test_watch_sizes_roundtrip_with_single_header(tmp_path: Path) -> None:
    """쓰고 읽으면 같다. 머리줄은 한 번만 쓴다."""
    path = tmp_path / "history" / "sizes.csv"
    first = rec("2026-11-20", published=True)
    second = rec("2026-11-21", published=False, change_rows=3)

    append_size(path, first)
    append_size(path, second)

    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines[0] == SIZES_HEADER
    assert lines.count(SIZES_HEADER) == 1
    assert lines[1].endswith(",1")
    assert lines[2].endswith(",0")
    assert read_sizes(path) == [first, second]


def test_watch_read_sizes_missing_is_empty(tmp_path: Path) -> None:
    """파일이 없으면 빈 목록."""
    assert read_sizes(tmp_path / "sizes.csv") == []


def test_watch_judge_no_history_small_feed_no_alert() -> None:
    """기록이 없고 크기가 경고 기준 이하이면 알림이 없다."""
    assert judge([], rec(feed_bytes=5 * MB)) == []


def test_watch_judge_feed_limit_exceeded_says_not_published() -> None:
    """한도를 넘으면 feed_limit 알림이고 내보내지 않는다는 말이 든다."""
    alerts = judge([], rec(feed_bytes=FEED_LIMIT_BYTES + 1))

    assert causes(alerts) == ["feed_limit"]
    assert "내보내지 않음" in alerts[0].message


def test_watch_judge_feed_limit_exact_is_not_alert() -> None:
    """정확히 한도면 feed_limit 이 아니다. 경고(warn)는 한도 이하일 때만 본다."""
    alerts = judge([], rec(feed_bytes=FEED_LIMIT_BYTES))

    assert causes(alerts) == ["feed_warn"]


def test_watch_judge_feed_warn_between_warn_and_limit() -> None:
    """경고 기준을 넘고 한도 이하이면 feed_warn."""
    alerts = judge([], rec(feed_bytes=12 * MB + 1), warn_bytes=12 * MB)

    assert causes(alerts) == ["feed_warn"]


def test_watch_judge_feed_warn_exact_warn_is_not_alert() -> None:
    """정확히 경고 기준이면 알리지 않는다."""
    alerts = judge([], rec(feed_bytes=12 * MB), warn_bytes=12 * MB)

    assert alerts == []


def test_watch_judge_growth_exactly_30_percent_is_not_alert() -> None:
    """직전 성공 대비 정확히 30% 증가는 알리지 않는다."""
    history = [rec("2026-11-20", feed_bytes=10_000_000)]
    alerts = judge(history, rec("2026-11-21", feed_bytes=13_000_000), warn_bytes=10**9)

    assert "feed_growth" not in causes(alerts)


def test_watch_judge_growth_over_30_percent_alerts() -> None:
    """30%를 넘으면 feed_growth."""
    history = [rec("2026-11-20", feed_bytes=10_000_000)]
    alerts = judge(history, rec("2026-11-21", feed_bytes=13_000_001), warn_bytes=10**9)

    assert causes(alerts) == ["feed_growth"]


def test_watch_judge_growth_uses_last_published_record() -> None:
    """직전 기록이 published False 면 그 앞의 성공 기록과 비교한다."""
    history = [
        rec("2026-11-19", feed_bytes=10_000_000, published=True),
        rec("2026-11-20", feed_bytes=1_000_000, published=False),
    ]
    # 실패한 1MB 와 비교하면 크게 늘었겠지만, 성공 기록 10MB 와 비교하면 30% 이내다.
    alerts = judge(history, rec("2026-11-21", feed_bytes=12_000_000), warn_bytes=10**9)

    assert "feed_growth" not in causes(alerts)


def test_watch_judge_growth_skipped_when_baseline_zero() -> None:
    """직전 성공 기록의 크기가 0이면 비교하지 않는다."""
    history = [rec("2026-11-20", feed_bytes=0)]
    alerts = judge(history, rec("2026-11-21", feed_bytes=5 * MB), warn_bytes=10**9)

    assert alerts == []


def test_watch_judge_change_spike_needs_five_published_records() -> None:
    """지난 성공 기록이 5건 미만이면 change_spike 는 뜨지 않는다."""
    history = [rec(f"2026-11-{d:02d}", change_rows=10) for d in range(10, 14)]
    alerts = judge(history, rec("2026-11-20", change_rows=10_000), warn_bytes=10**9)

    assert "change_spike" not in causes(alerts)


def test_watch_judge_change_spike_over_factor_alerts() -> None:
    """최근 20건 평균의 5배를 넘으면 change_spike."""
    history = [rec(f"2026-11-{d:02d}", change_rows=10) for d in range(1, 6)]
    alerts = judge(history, rec("2026-11-20", change_rows=51), warn_bytes=10**9)

    assert causes(alerts) == ["change_spike"]


def test_watch_judge_change_spike_exact_factor_is_not_alert() -> None:
    """평균의 정확히 5배면 알리지 않는다."""
    history = [rec(f"2026-11-{d:02d}", change_rows=10) for d in range(1, 6)]
    alerts = judge(history, rec("2026-11-20", change_rows=50), warn_bytes=10**9)

    assert "change_spike" not in causes(alerts)


def test_watch_judge_change_spike_average_zero_no_alert() -> None:
    """평균이 0이면 change_spike 는 뜨지 않는다."""
    history = [rec(f"2026-11-{d:02d}", change_rows=0) for d in range(1, 7)]
    alerts = judge(history, rec("2026-11-20", change_rows=100), warn_bytes=10**9)

    assert "change_spike" not in causes(alerts)


def test_watch_judge_git_growth_window_inclusive_seven_days() -> None:
    """7일 이내(경계 포함)의 가장 오래된 기록을 기준으로 본다."""
    history = [
        rec("2026-11-19", git_bytes=0),   # 8일 전: 기준 아님
        rec("2026-11-20", git_bytes=10 * MB),  # 7일 전: 기준
        rec("2026-11-25", git_bytes=40 * MB),
    ]
    alerts = judge(history, rec("2026-11-27", git_bytes=70 * MB), warn_bytes=10**9)

    assert causes(alerts) == ["git_growth"]
    assert "git" in alerts[0].message


def test_watch_judge_git_growth_exact_limit_is_not_alert() -> None:
    """증가가 정확히 기준(50MB)이면 알리지 않는다."""
    history = [rec("2026-11-20", git_bytes=10 * MB)]
    alerts = judge(history, rec("2026-11-27", git_bytes=60 * MB), warn_bytes=10**9)

    assert "git_growth" not in causes(alerts)


def test_watch_judge_order_of_causes() -> None:
    """알림 순서는 limit, warn, growth, change_spike, git 순서다."""
    history = [
        rec(f"2026-11-{d:02d}", feed_bytes=MB, change_rows=1, git_bytes=0)
        for d in range(14, 19)
    ]
    alerts = judge(
        history,
        rec("2026-11-20", feed_bytes=FEED_LIMIT_BYTES + 1, change_rows=100, git_bytes=200 * MB),
    )

    assert causes(alerts) == ["feed_limit", "feed_growth", "change_spike", "git_growth"]


def test_watch_read_sizes_skips_broken_rows(tmp_path: Path) -> None:
    """개행 없이 끝난 깨진 줄과 잘못된 날짜 줄은 건너뛰고 나머지는 읽는다."""
    path = tmp_path / "sizes.csv"
    good = (
        f"{SIZES_HEADER}\n"
        "2026-11-20,100,5000000,0,1000,1\n"
        "2026-11-21,101,5000100,1,1100,1\n"
        "2026-11-3"
    )
    path.write_text(good, encoding="utf-8")
    assert [r.date for r in read_sizes(path)] == ["2026-11-20", "2026-11-21"]

    path.write_text(
        f"{SIZES_HEADER}\n2026-11-20,100,5000000,0,1000,1\n2026-13-40,1,1,0,0,1\n",
        encoding="utf-8",
    )
    assert [r.date for r in read_sizes(path)] == ["2026-11-20"]


def test_watch_append_size_after_unterminated_line_starts_new_line(tmp_path: Path) -> None:
    """개행 없이 끝난 파일에 덧붙이면 새 줄이 따로 떨어져 다시 읽힌다."""
    path = tmp_path / "sizes.csv"
    path.write_text(
        f"{SIZES_HEADER}\n2026-11-20,100,5000000,0,1000,1\n2026-11-21,101,5000100,1,1100,1\n"
        "2026-11-3",
        encoding="utf-8",
    )
    append_size(path, rec("2026-12-01", published=True))

    records = read_sizes(path)
    assert [r.date for r in records] == ["2026-11-20", "2026-11-21", "2026-12-01"]


def test_watch_judge_git_growth_uses_earliest_date_in_window() -> None:
    """7일 창의 기준은 목록 첫 줄이 아니라 날짜가 가장 이른 줄이다."""
    history = [
        rec("2026-12-05", git_bytes=10 * MB),
        rec("2026-12-01", git_bytes=100 * MB),
    ]
    cur = rec("2026-12-06", git_bytes=70 * MB)
    assert "git_growth" not in causes(judge(history, cur))


def test_watch_judge_feed_growth_uses_latest_published_not_list_order() -> None:
    """직전 성공 기록은 목록 순서가 아니라 날짜가 가장 늦은 published 기록이다."""
    history = [
        rec("2026-12-05", feed_bytes=2 * MB, published=True),
        rec("2026-12-01", feed_bytes=10 * MB, published=True),
    ]
    cur = rec("2026-12-06", feed_bytes=5 * MB)
    assert "feed_growth" in causes(judge(history, cur))
