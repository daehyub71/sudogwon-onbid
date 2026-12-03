"""피드 검사 — 내보내기 전에 피드 전체의 열·형·좌표·건수를 확인한다. 순수 함수."""

from __future__ import annotations

import datetime
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from feed.model import FEED_KEYS, FEED_REQUIRED, LAT_RANGE, LNG_RANGE
from feed.normalize import has_person_tail

# 같은 종류 문제는 이 개수까지만 줄로 싣는다.
_SAMPLE_LIMIT = 5
_GEO_VALUES = ("building", "approx", "none")
_SIDO_VALUES = ("서울특별시", "경기도", "인천광역시")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00")
# 물건명에 사람 이름처럼 보이는 구절(「망 홍길동」 꼴) — 개인정보 안전망
_PERSON_NAME_RE = re.compile(r"(?<![가-힣])망\s[가-힣]{2,4}")


def _is_int(value: object) -> bool:
    """bool 을 뺀 정수인지 본다."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    """bool 을 뺀 int 또는 float 인지 본다."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_float(value: object) -> bool:
    """float 인지 본다."""
    return isinstance(value, float)


def _is_non_empty_str(value: object) -> bool:
    """비지 않은 str 인지 본다."""
    return isinstance(value, str) and value.strip() != ""


def _is_date(value: object) -> bool:
    """YYYY-MM-DD 날짜 글자인지 본다."""
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_datetime(value: object) -> bool:
    """+09:00 이 붙은 ISO 8601 일시 글자인지 본다."""
    if not isinstance(value, str) or _DATETIME_RE.fullmatch(value) is None:
        return False
    try:
        datetime.datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


# 열 이름 → 형 검사 함수. 열이 있을 때만 검사한다.
_TYPE_CHECKS: dict[str, Callable[[object], bool]] = {
    "id": _is_non_empty_str,
    "nm": _is_non_empty_str,
    "sd": lambda v: v in _SIDO_VALUES,
    "sgg": _is_non_empty_str,
    "stat": _is_non_empty_str,
    "seen": _is_date,
    "fail": lambda v: _is_int(v) and v >= 0,  # type: ignore[operator]
    "pv": lambda v: isinstance(v, bool),
    "bat": lambda v: v is True,
    "apr": lambda v: _is_int(v) and v > 0,  # type: ignore[operator]
    "min": lambda v: _is_int(v) and v > 0,  # type: ignore[operator]
    "rate": lambda v: _is_number(v) and v > 0,  # type: ignore[operator]
    "lat": _is_float,
    "lng": _is_float,
    "geo": lambda v: v in _GEO_VALUES,
    "bs": _is_datetime,
    "be": _is_datetime,
}


class _Report:
    """문제를 종류(group)별로 모은다. 한 종류는 처음 몇 건만 줄로 싣는다."""

    def __init__(self) -> None:
        self._groups: dict[str, list[str]] = {}

    def add(self, group: str, message: str) -> None:
        """문제 한 건을 종류에 더한다."""
        self._groups.setdefault(group, []).append(message)

    def lines(self) -> list[str]:
        """종류별 처음 몇 건과 「…외 N건」 줄을 돌려준다."""
        out: list[str] = []
        for messages in self._groups.values():
            out.extend(messages[:_SAMPLE_LIMIT])
            if len(messages) > _SAMPLE_LIMIT:
                out.append(f"…외 {len(messages) - _SAMPLE_LIMIT}건")
        return out


def _ident(row: Mapping[str, Any], index: int) -> str:
    """문제 메시지에 쓸 행 이름. id 가 글자면 id, 아니면 행 번호."""
    value = row.get("id")
    if isinstance(value, str) and value:
        return value
    return f"{index + 1}번째 행"


def _check_coords(row: Mapping[str, Any], ident: str, report: _Report) -> None:
    """geo 와 좌표가 서로 맞는지, 좌표가 수도권 범위인지 본다."""
    geo = row.get("geo")
    has_lat = "lat" in row
    has_lng = "lng" in row

    if geo == "none":
        if has_lat or has_lng:
            report.add("좌표", f"{ident}: geo 가 none 인데 좌표가 있음")
        return
    if geo not in ("building", "approx"):
        return  # geo 형 문제는 형 검사에서 이미 알린다.

    if not (has_lat and has_lng):
        report.add("좌표", f"{ident}: geo 가 {geo} 인데 좌표가 없음")
        return
    lat, lng = row["lat"], row["lng"]
    if not (_is_float(lat) and _is_float(lng)):
        return  # 형 문제는 형 검사에서 이미 알린다.
    if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]):
        report.add("좌표", f"{ident}: 좌표가 수도권 범위 밖")


def check_feed(
    rows: Sequence[Mapping[str, Any]],
    prev_count: int | None,
    *,
    drop_limit: float = 0.30,
) -> list[str]:
    """피드 전체를 검사하고 문제마다 한국어 한 줄을 돌려준다.

    예외를 내지 않는다. 같은 종류의 문제는 처음 5건만 싣고 「…외 N건」으로 줄인다.

    Args:
        rows: 이번 피드 줄 목록.
        prev_count: 직전 피드 건수. None 이면 급감 검사를 하지 않는다.
        drop_limit: 허용 감소율. 이보다 많이 줄면 문제다.

    Returns:
        문제 줄 목록. 빈 목록이면 통과.
    """
    report = _Report()

    if len(rows) == 0:
        report.add("건수 0", "피드 건수가 0 이다")
    if prev_count is not None and prev_count > 0:
        if len(rows) < prev_count * (1 - drop_limit):
            report.add(
                "건수 급감",
                f"건수 급감: 직전 {prev_count}건 → 이번 {len(rows)}건 "
                f"(허용 감소율 {drop_limit:.0%})",
            )

    for index, row in enumerate(rows):
        ident = _ident(row, index)

        for key in row:
            if key not in FEED_KEYS:
                report.add("알 수 없는 열", f"{ident}: 알 수 없는 열 '{key}'")

        for key in FEED_REQUIRED:
            if key not in row:
                report.add("필수 열 없음", f"{ident}: 필수 열 '{key}' 없음")

        for key, check in _TYPE_CHECKS.items():
            if key in row and not check(row[key]):
                report.add(f"형: {key}", f"{ident}: '{key}' 형이 맞지 않음")

        _check_coords(row, ident, report)

        name = row.get("nm")
        if isinstance(name, str) and (_PERSON_NAME_RE.search(name) or has_person_tail(name)):
            report.add("개인정보", f"{ident}: 물건명에 사람 이름으로 보이는 구절")

    ids = [row["id"] for row in rows if isinstance(row.get("id"), str)]
    for item_id, count in Counter(ids).items():
        if count > 1:
            report.add("id 중복", f"id 중복: {item_id} ({count}건)")

    return report.lines()
