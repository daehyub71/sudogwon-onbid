"""실행 크기 기록(sizes.csv)과 크기 알림 규칙.

판정은 코드가 한다. 알림 메시지는 물건 내용을 싣지 않는다.
"""

from __future__ import annotations

import csv
import datetime
import os
import re
from collections.abc import Sequence
from pathlib import Path

from feed.model import FEED_LIMIT_BYTES, Alert, SizeRecord

SIZES_HEADER = "date,count,feed_bytes,change_rows,git_bytes,published"
MB = 1024 * 1024
SPIKE_WINDOW = 20
SPIKE_MIN_RECORDS = 5
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _mb(num_bytes: int) -> str:
    """바이트를 MB 소수 1자리 문자열로 바꾼다."""
    return f"{num_bytes / MB:.1f} MB"


def dir_size(path: Path) -> int:
    """폴더 아래 파일 크기의 합. 심볼릭 링크는 따라가지도 세지도 않는다.

    Args:
        path: 폴더 경로. 없으면 0.

    Returns:
        바이트 합계.
    """
    if not path.exists():
        return 0
    if path.is_file() and not path.is_symlink():
        return path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            full = Path(root) / name
            if full.is_symlink():
                continue
            total += full.stat().st_size
    return total


def read_sizes(path: Path) -> list[SizeRecord]:
    """sizes.csv 를 읽는다.

    Args:
        path: 기록 파일 경로.

    Returns:
        기록 목록. 파일이 없으면 빈 목록.
    """
    if not path.exists():
        return []
    records: list[SizeRecord] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            record = _parse_size_row(row)
            if record is not None:
                records.append(record)
    return records


def _parse_size_row(row: dict[str, str | None]) -> SizeRecord | None:
    """기록 한 줄을 읽는다. 열이 모자라거나 형이 틀리면 None 을 돌려 건너뛰게 한다."""
    if None in row or any(value is None for value in row.values()):
        return None
    try:
        date = row["date"] or ""
        if _DATE_RE.fullmatch(date) is None:
            return None
        datetime.date.fromisoformat(date)
        return SizeRecord(
            date=date,
            count=int(row["count"] or ""),
            feed_bytes=int(row["feed_bytes"] or ""),
            change_rows=int(row["change_rows"] or ""),
            git_bytes=int(row["git_bytes"] or ""),
            published=row["published"] == "1",
        )
    except (KeyError, TypeError, ValueError):
        return None


def append_size(path: Path, record: SizeRecord) -> None:
    """기록 한 줄을 덧붙인다. 새 파일이면 머리줄을 먼저 쓴다.

    Args:
        path: 기록 파일 경로(폴더가 없으면 만든다).
        record: 이번 실행의 기록.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    needs_newline = not is_new and _lacks_final_newline(path)
    with path.open("a", encoding="utf-8", newline="") as handle:
        if needs_newline:
            handle.write("\n")
        writer = csv.writer(handle, lineterminator="\n")
        if is_new:
            writer.writerow(SIZES_HEADER.split(","))
        writer.writerow(
            (
                record.date,
                record.count,
                record.feed_bytes,
                record.change_rows,
                record.git_bytes,
                "1" if record.published else "0",
            )
        )


def _lacks_final_newline(path: Path) -> bool:
    """파일이 비어 있지 않고 개행으로 끝나지 않으면 True."""
    if path.stat().st_size == 0:
        return False
    with path.open("rb") as handle:
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) != b"\n"


def judge(
    history: Sequence[SizeRecord],
    cur: SizeRecord,
    *,
    growth_limit: float = 0.30,
    warn_bytes: int = 14 * 1024 * 1024,  # SPEC F6.2 — 실측 11.7MB 뒤 14MB로 (2026-11-29)
    limit_bytes: int = FEED_LIMIT_BYTES,
    change_factor: float = 5.0,
    git_week_bytes: int = 50 * 1024 * 1024,
) -> list[Alert]:
    """이번 실행 기록(cur)을 지난 기록(history)과 견줘 알림을 만든다.

    Args:
        history: 날짜 오름차순의 지난 기록(cur 제외).
        cur: 이번 실행 기록.
        growth_limit: 직전 성공 대비 허용 증가율.
        warn_bytes: 피드 경고 기준 크기.
        limit_bytes: 피드 한도 크기.
        change_factor: 변경 행 폭증 배수(최근 평균 대비).
        git_week_bytes: 7일 사이 git 증가 기준.

    Returns:
        알림 목록. 순서는 feed_limit, feed_warn, feed_growth, change_spike, git_growth.
    """
    alerts: list[Alert] = []
    published_past = [r for r in history if r.published]
    # 직전 성공: 날짜가 cur 이전(같은 날 포함)인 published 기록 중 날짜가 가장 늦은 것.
    # 같은 날짜면 목록에서 뒤에 있는 것을 쓴다.
    earlier_ok = [
        (index, r)
        for index, r in enumerate(published_past)
        if r.date <= cur.date
    ]
    last_ok = (
        max(earlier_ok, key=lambda pair: (pair[1].date, pair[0]))[1]
        if earlier_ok
        else None
    )

    if cur.feed_bytes > limit_bytes:
        alerts.append(
            Alert(
                "feed_limit",
                f"피드 {_mb(cur.feed_bytes)}, 한도 {_mb(limit_bytes)} 초과 — 내보내지 않음",
            )
        )
    elif cur.feed_bytes > warn_bytes:
        alerts.append(
            Alert(
                "feed_warn",
                f"피드 {_mb(cur.feed_bytes)}, 경고 기준 {_mb(warn_bytes)} 초과",
            )
        )

    if last_ok is not None and last_ok.feed_bytes > 0:
        growth = (cur.feed_bytes - last_ok.feed_bytes) / last_ok.feed_bytes
        if growth > growth_limit:
            alerts.append(
                Alert(
                    "feed_growth",
                    f"피드 {_mb(last_ok.feed_bytes)}에서 {_mb(cur.feed_bytes)}로 "
                    f"{growth * 100:.0f}% 증가, 기준 {growth_limit * 100:.0f}%",
                )
            )

    if len(published_past) >= SPIKE_MIN_RECORDS:
        recent = published_past[-SPIKE_WINDOW:]
        average = sum(r.change_rows for r in recent) / len(recent)
        if average > 0 and cur.change_rows > average * change_factor:
            alerts.append(
                Alert(
                    "change_spike",
                    f"변경 {cur.change_rows}행, 최근 평균 {average:.1f}행의 "
                    f"{change_factor:g}배 초과",
                )
            )

    cur_day = datetime.date.fromisoformat(cur.date)
    window = [
        r
        for r in history
        if 0 <= (cur_day - datetime.date.fromisoformat(r.date)).days <= 7
    ]
    if window:
        base = min(window, key=lambda r: r.date)
        if cur.git_bytes - base.git_bytes > git_week_bytes:
            alerts.append(
                Alert(
                    "git_growth",
                    f"git 저장소 7일 사이 {_mb(base.git_bytes)}에서 {_mb(cur.git_bytes)}로 "
                    f"증가, 기준 {_mb(git_week_bytes)} 초과",
                )
            )

    return alerts
