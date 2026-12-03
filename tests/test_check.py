"""feed/check.py 테스트 — 발행 전 피드 검사. 문제 목록이 비면 통과."""

from __future__ import annotations

from typing import Any

from feed.check import check_feed

_MISSING = object()


def _row(index: int = 1, **overrides: Any) -> dict[str, Any]:
    """정상 피드 한 줄을 만든다. 값을 _MISSING 으로 주면 그 열을 뺀다."""
    row: dict[str, Any] = {
        "id": f"2026-0700-{index:06d}:1",
        "nm": "경기도 시흥시 월곶동 1005-1 근린생활시설",
        "sd": "경기도",
        "sgg": "시흥시",
        "emd": "월곶동",
        "lat": 37.38512,
        "lng": 126.74231,
        "geo": "building",
        "use": "상가용및업무용건물",
        "prpt": "기타일반재산",
        "apr": 3077976000,
        "min": 2444000000,
        "rate": 0.794,
        "fail": 3,
        "stat": "입찰준비중",
        "bs": "2026-12-14T10:00:00+09:00",
        "be": "2027-01-07T16:00:00+09:00",
        "pv": False,
        "url": "https://www.onbid.co.kr/op/cltr/x",
        "seen": "2026-11-29",
    }
    for key, value in overrides.items():
        if value is _MISSING:
            row.pop(key, None)
        else:
            row[key] = value
    return row


def _good_rows() -> list[dict[str, Any]]:
    return [_row(1), _row(2), _row(3)]


def test_check_feed_valid_rows_pass() -> None:
    """정상 줄 3건은 문제 없이 통과한다."""
    assert check_feed(_good_rows(), prev_count=3) == []


def test_check_feed_missing_required_column() -> None:
    """필수 열(stat)이 없으면 문제로 잡는다."""
    problems = check_feed([_row(1, stat=_MISSING)], prev_count=None)
    assert any("stat" in p and "없음" in p for p in problems)


def test_check_feed_unknown_column() -> None:
    """FEED_KEYS 에 없는 열이 있으면 문제로 잡는다."""
    problems = check_feed([_row(1, extra_col="x")], prev_count=None)
    assert any("extra_col" in p for p in problems)


def test_check_feed_bat_true_passes_and_string_fails() -> None:
    """bat 은 true 만 허용한다. 문자열 "Y" 는 형 문제다."""
    assert check_feed([_row(1, bat=True)], prev_count=None) == []
    problems = check_feed([_row(1, bat="Y")], prev_count=None)
    assert any("bat" in p for p in problems)


def test_check_feed_bad_type_fail_negative() -> None:
    """fail 이 음수면 형 문제다."""
    problems = check_feed([_row(1, fail=-1)], prev_count=None)
    assert any("fail" in p for p in problems)


def test_check_feed_bad_type_fail_bool() -> None:
    """fail 이 bool 이면 형 문제다(bool 은 int 로 세지 않는다)."""
    problems = check_feed([_row(1, fail=True)], prev_count=None)
    assert any("fail" in p for p in problems)


def test_check_feed_bad_type_pv_not_bool() -> None:
    """pv 가 bool 이 아니면 형 문제다."""
    problems = check_feed([_row(1, pv="no")], prev_count=None)
    assert any("pv" in p for p in problems)


def test_check_feed_bad_type_min_zero() -> None:
    """min 이 0 이면 양의 정수가 아니므로 문제다."""
    problems = check_feed([_row(1, min=0)], prev_count=None)
    assert any("min" in p for p in problems)


def test_check_feed_bad_type_rate_zero() -> None:
    """rate 가 0 이면 0 초과가 아니므로 문제다."""
    problems = check_feed([_row(1, rate=0)], prev_count=None)
    assert any("rate" in p for p in problems)


def test_check_feed_bad_type_lat_int() -> None:
    """lat 이 float 가 아니면 형 문제다."""
    problems = check_feed([_row(1, lat=37)], prev_count=None)
    assert any("lat" in p for p in problems)


def test_check_feed_bad_geo_value() -> None:
    """geo 가 정해진 세 값이 아니면 문제다."""
    problems = check_feed([_row(1, geo="exact")], prev_count=None)
    assert any("geo" in p for p in problems)


def test_check_feed_bad_seen_format() -> None:
    """seen 이 YYYY-MM-DD 가 아니면 문제다."""
    problems = check_feed([_row(1, seen="2026/11/29")], prev_count=None)
    assert any("seen" in p for p in problems)


def test_check_feed_bad_bid_datetime_format() -> None:
    """bs 가 +09:00 ISO 꼴이 아니면 문제다."""
    problems = check_feed([_row(1, bs="2026-12-14T10:00:00Z")], prev_count=None)
    assert any("bs" in p for p in problems)


def test_check_feed_bad_sido_value() -> None:
    """sd 가 정해진 세 시도가 아니면 문제다."""
    problems = check_feed([_row(1, sd="부산광역시")], prev_count=None)
    assert any("sd" in p for p in problems)


def test_check_feed_duplicate_id() -> None:
    """id 가 중복되면 문제다."""
    problems = check_feed([_row(1), _row(1)], prev_count=None)
    assert any("중복" in p for p in problems)


def test_check_feed_geo_none_with_coordinates() -> None:
    """geo 가 none 인데 좌표가 있으면 문제다."""
    problems = check_feed([_row(1, geo="none")], prev_count=None)
    assert any("none" in p for p in problems)


def test_check_feed_geo_none_without_coordinates_passes() -> None:
    """geo 가 none 이고 좌표가 없으면 통과한다."""
    row = _row(1, geo="none", lat=_MISSING, lng=_MISSING)
    assert check_feed([row], prev_count=None) == []


def test_check_feed_building_missing_coordinates() -> None:
    """geo 가 building 인데 좌표가 없으면 문제다."""
    problems = check_feed([_row(1, lng=_MISSING)], prev_count=None)
    assert any("좌표" in p for p in problems)


def test_check_feed_coordinates_outside_range() -> None:
    """수도권 범위를 벗어난 좌표는 문제다."""
    problems = check_feed([_row(1, lat=35.1)], prev_count=None)
    assert any("좌표" in p for p in problems)


def test_check_feed_coordinates_on_range_boundary_pass() -> None:
    """범위 경계값(36.8, 127.9)은 통과한다."""
    rows = [_row(1, lat=36.8, lng=127.9)]
    assert check_feed(rows, prev_count=None) == []


def test_check_feed_drop_exactly_thirty_percent_passes() -> None:
    """건수가 정확히 30% 줄면(1000 → 700) 통과한다."""
    rows = [_row(i) for i in range(1, 701)]
    assert check_feed(rows, prev_count=1000) == []


def test_check_feed_drop_over_thirty_percent_fails() -> None:
    """건수가 30%를 넘게 줄면(1000 → 699) 문제다, 메시지에 두 건수가 든다."""
    rows = [_row(i) for i in range(1, 700)]
    problems = check_feed(rows, prev_count=1000)
    assert len(problems) == 1
    assert "1000" in problems[0] and "699" in problems[0]


def test_check_feed_prev_count_none_skips_drop_check() -> None:
    """직전 건수가 없으면 급감 검사를 하지 않는다."""
    rows = [_row(i) for i in range(1, 4)]
    assert check_feed(rows, prev_count=None) == []


def test_check_feed_zero_rows_always_fails() -> None:
    """건수 0 은 직전 건수와 상관없이 문제다."""
    problems = check_feed([], prev_count=None)
    assert len(problems) == 1
    assert "0" in problems[0]


def test_check_feed_person_name_pattern_reports_id_only() -> None:
    """물건명에 사람 이름 구절이 있으면 문제이며, 메시지에 이름을 옮기지 않는다."""
    row = _row(1, nm="망 홍길동 소유 지분 건물")
    problems = check_feed([row], prev_count=None)
    assert any("개인정보" in p or "이름" in p for p in problems)
    assert all("홍길동" not in p and "김가상" not in p for p in problems)
    assert any(row["id"] in p for p in problems)


def test_check_feed_many_same_problems_are_limited() -> None:
    """같은 종류 문제 8건은 처음 5건과 「…외 3건」 한 줄로 줄인다."""
    rows = [_row(i, fail=-1) for i in range(1, 9)]
    problems = check_feed(rows, prev_count=None)
    assert len(problems) == 6
    assert "외 3건" in problems[-1]


def test_check_feed_incheon_baengnyeong_coordinates_pass() -> None:
    """백령도(인천) 좌표는 수도권 범위 안이라 통과한다."""
    row = _row(1, lat=37.95, lng=124.65, geo="approx")
    assert check_feed([row], prev_count=None) == []


def test_check_feed_person_paren_name_reports_id_only() -> None:
    """「단독주택(○○○)」 꼴 물건명도 개인정보 문제이며 이름을 옮기지 않는다."""
    row = _row(1, nm="경기도 양평군 용문면 다문리 12-3 단독주택(김가상)")
    problems = check_feed([row], prev_count=None)
    assert any("이름" in p for p in problems)
    assert all("홍길동" not in p and "김가상" not in p for p in problems)
    assert any(row["id"] in p for p in problems)
