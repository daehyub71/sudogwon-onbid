"""피드 변경 기록 — 직전 피드와 이번 피드를 비교한다. 순수 함수, 입출력 없음."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from feed.model import WATCHED_KEYS, Change


def _as_text(row: Mapping[str, Any], field: str) -> str:
    """열 값을 글자로 바꾼다. 열이 없으면 빈 글자다."""
    return str(row[field]) if field in row else ""


def diff_feeds(
    prev: Sequence[Mapping[str, Any]] | None,
    cur: Sequence[Mapping[str, Any]],
    today: str,
) -> list[Change]:
    """직전 피드와 이번 피드를 비교해 변경 기록 목록을 만든다.

    감시 열(WATCHED_KEYS)만 기록하며, 결과는 (id, kind, field) 순으로 정렬한다.

    Args:
        prev: 직전 피드 줄 목록. None 이면 첫 실행이므로 기록하지 않는다.
        cur: 이번 피드 줄 목록.
        today: 기록 날짜(YYYY-MM-DD).

    Returns:
        변경 기록 목록. 입력 순서와 무관하게 같은 결과를 낸다.
    """
    if prev is None:
        return []

    before = {row["id"]: row for row in prev}
    after = {row["id"]: row for row in cur}

    changes: list[Change] = []
    for item_id in after.keys() - before.keys():
        changes.append(Change(today, "new", item_id, "", "", ""))
    for item_id in before.keys() - after.keys():
        changes.append(Change(today, "ended", item_id, "", "", ""))

    for item_id in before.keys() & after.keys():
        old_row = before[item_id]
        new_row = after[item_id]
        for field in WATCHED_KEYS:
            # 양쪽 모두 열이 없거나, 있고 값이 같으면 변경이 아니다.
            if (field in old_row) == (field in new_row) and (
                old_row.get(field) == new_row.get(field)
            ):
                continue
            changes.append(
                Change(
                    today,
                    "changed",
                    item_id,
                    field,
                    _as_text(old_row, field),
                    _as_text(new_row, field),
                )
            )

    changes.sort(key=lambda c: (c.id, c.kind, c.field))
    return changes
