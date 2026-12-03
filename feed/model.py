"""모듈 사이 계약 — 정규화 결과의 열과 형.

이 파일은 주 세션이 고정한다. 열을 바꿀 때는 SPEC §6과 테스트를 함께 바꾼다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class LotRef:
    """지번 단서.

    Attributes:
        emd_code: 법정동코드 10자리. 온비드 PNU가 있을 때만 채운다.
        san: 산 지번 여부.
        bon: 본번.
        bu: 부번(없으면 0).
        source: 본번·부번을 어디서 읽었는지 — PNU 또는 물건명.
    """

    emd_code: str | None
    san: bool
    bon: int
    bu: int
    source: Literal["pnu", "name"]


@dataclass(frozen=True)
class RoadRef:
    """도로명 주소 단서 — 도로명과 건물번호."""

    road: str
    bon: int
    bu: int


@dataclass(frozen=True)
class Item:
    """정규화된 물건 한 건. 좌표는 M2에서 따로 붙인다.

    Attributes:
        item_id: `물건관리번호:공매조건번호`.
        name: 물건명(소유·지분에 든 사람 이름 구절을 잘라 낸 것).
        sido: 시도.
        sigungu: 시군구(구가 있는 시는 "안산시 단원구"처럼 함께).
        emd: 읍면동.
        use: 용도 중분류 이름.
        prpt: 재산 유형 이름.
        appraisal: 감정가(원). 없거나 0이면 None.
        min_bid: 최저입찰가(원). 숫자가 아니면 None.
        min_bid_text: 최저입찰가가 숫자가 아닐 때의 원문 글자(예: "비공개").
        rate: 최저가율 = min_bid ÷ appraisal, 소수 4자리. 1을 넘어도 자르지 않는다.
        fail_count: 유찰 횟수.
        status: 입찰 상태 이름.
        bid_start: 입찰 시작(KST, ISO 8601). 일정 미정이면 None.
        bid_end: 입찰 마감.
        private_ok: 수의계약 가능 여부.
        url: 온비드 원문 링크. 식별자 4개가 모두 있을 때만.
        lot: 지번 단서.
        road: 도로명 단서.
        batch: 일괄입찰 여부(batcBidYn). 금액은 묶인 물건 합계다.
    """

    item_id: str
    name: str
    sido: str
    sigungu: str
    emd: str | None
    use: str | None
    prpt: str | None
    appraisal: int | None
    min_bid: int | None
    min_bid_text: str | None
    rate: float | None
    fail_count: int
    status: str
    bid_start: str | None
    bid_end: str | None
    private_ok: bool
    url: str | None
    lot: LotRef | None
    road: RoadRef | None
    batch: bool = False


@dataclass(frozen=True)
class Geo:
    """좌표 붙이기 결과. level 이 none 이면 lat·lng 는 None 이다."""

    lat: float | None
    lng: float | None
    level: Literal["building", "approx", "none"]


# 피드 한 줄(dict)의 열 순서 — SPEC §6. 값이 없는 열은 뺀다.
FEED_KEYS: tuple[str, ...] = (
    "id", "nm", "sd", "sgg", "emd", "lat", "lng", "geo", "use", "prpt",
    "apr", "min", "mint", "rate", "fail", "stat", "bs", "be", "pv", "bat", "url", "seen",
)
# 어떤 물건에도 반드시 있는 열
FEED_REQUIRED: tuple[str, ...] = ("id", "nm", "sd", "sgg", "geo", "fail", "stat", "pv", "seen")
# 값이 바뀌면 변경 기록에 남기는 열 (SPEC F2.4)
WATCHED_KEYS: tuple[str, ...] = ("min", "fail", "stat", "bs", "be")
SCHEMA_VERSION = 2
FEED_LIMIT_BYTES = 15 * 1024 * 1024  # SPEC N2
# 수도권 좌표 범위 (SPEC F4.4) — 서쪽 끝은 인천 옹진군 백령도(경도 약 124.6)
LAT_RANGE: tuple[float, float] = (36.8, 38.4)
LNG_RANGE: tuple[float, float] = (124.5, 127.9)


@dataclass(frozen=True)
class Change:
    """변경 기록 한 줄 — history/YYYY-MM.csv 의 열 순서와 같다.

    kind 가 new·ended 면 field·old·new 는 빈 글자다.
    """

    date: str
    kind: Literal["new", "changed", "ended"]
    id: str
    field: str
    old: str
    new: str


@dataclass(frozen=True)
class SizeRecord:
    """실행 한 번의 크기 기록 — history/sizes.csv 의 열 순서와 같다."""

    date: str
    count: int
    feed_bytes: int
    change_rows: int
    git_bytes: int
    published: bool


@dataclass(frozen=True)
class Alert:
    """알림 한 건. cause 는 하루 한 번 제한의 열쇠다(예: feed_growth)."""

    cause: str
    message: str
