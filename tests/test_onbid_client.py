"""feed.onbid_client — 응답 봉투 · 재시도 · 페이지 순회 · 일부 실패 시 전체 실패."""

from __future__ import annotations

from typing import Any

import pytest

from feed import onbid_client as oc

KEY = "FAKE+KEY/for=tests"
NO_SLEEP = lambda _: None  # noqa: E731


def ok(items: list[dict[str, Any]], total: int) -> dict[str, Any]:
    return {"header": {"resultCode": "00", "resultMsg": "NORMAL_CODE"},
            "body": {"totalCount": total, "items": items}}


GATEWAY = {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
    "errMsg": "NO_OPENAPI_SERVICE_ERROR", "returnAuthMsg": "해당 오픈API 서비스가 없거나 폐기됨",
    "returnReasonCode": "12"}}}


# ── 봉투 ──────────────────────────────────────────────
def test_onbid_client_parse_envelope_service_ok() -> None:
    page = oc.parse_envelope(ok([{"a": 1}, {"a": 2}], 7))
    assert (page.items, page.total_count) == ([{"a": 1}, {"a": 2}], 7)


def test_onbid_client_parse_envelope_shapes() -> None:
    wrapped = {"response": ok([{"a": 1}], 1)}
    assert oc.parse_envelope(wrapped).items == [{"a": 1}]
    nested = ok([], 2)
    nested["body"]["items"] = {"item": [{"a": 1}, {"a": 2}]}
    assert oc.parse_envelope(nested).items == [{"a": 1}, {"a": 2}]
    single = ok([], 1)
    single["body"]["items"] = {"item": {"a": 1}}
    assert oc.parse_envelope(single).items == [{"a": 1}]
    empty = ok([], 0)
    empty["body"]["items"] = None
    assert oc.parse_envelope(empty).items == []


def test_onbid_client_parse_envelope_no_data_code() -> None:
    page = oc.parse_envelope({"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}})
    assert (page.items, page.total_count) == ([], 0)


def test_onbid_client_parse_envelope_service_error() -> None:
    with pytest.raises(oc.OnbidApiError, match="99"):
        oc.parse_envelope({"header": {"resultCode": "99", "resultMsg": "ERROR"}, "body": {}})


def test_onbid_client_parse_envelope_gateway_error() -> None:
    with pytest.raises(oc.OnbidApiError, match="12"):
        oc.parse_envelope(GATEWAY)


@pytest.mark.parametrize("payload", [None, [], "text", {}, {"header": {}}])
def test_onbid_client_parse_envelope_malformed(payload: object) -> None:
    with pytest.raises(oc.OnbidApiError):
        oc.parse_envelope(payload)


# ── 파라미터 · 키 ─────────────────────────────────────
def test_onbid_client_build_params() -> None:
    assert oc.build_params("경기도", "Y", 3, KEY) == {
        "serviceKey": KEY,
        "resultType": "json",
        "pageNo": "3",
        "numOfRows": "5000",
        "lctnSdnm": "경기도",
        "dspsMthodCd": "0001",
        "prptDivCd": "0002,0003,0004,0005,0006,0007,0008,0010,0011,0013",
        "pvctTrgtYn": "Y",
    }
    with pytest.raises(ValueError):
        oc.build_params("경기도", "A", 1, KEY)


def test_onbid_client_load_service_key() -> None:
    assert oc.load_service_key({"ONBID_SERVICE_KEY": "ab%2Bcd%3D"}) == "ab+cd="
    assert oc.load_service_key({"ONBID_SERVICE_KEY": ' "plain" '}) == "plain"
    for env in ({}, {"ONBID_SERVICE_KEY": ""}, {"ONBID_SERVICE_KEY": "  "}):
        with pytest.raises(oc.OnbidApiError):
            oc.load_service_key(env)


def test_onbid_client_sanitize_hides_key() -> None:
    text = f"GET ?serviceKey={KEY}&x=1 / FAKE%2BKEY%2Ffor%3Dtests"
    cleaned = oc.sanitize(text, KEY)
    assert KEY not in cleaned and "FAKE%2BKEY" not in cleaned
    assert "***" in cleaned


# ── 재시도 ────────────────────────────────────────────
SEOUL_N = {"serviceKey": KEY, "pageNo": "1", "lctnSdnm": "서울특별시", "pvctTrgtYn": "N"}

def test_onbid_client_call_with_retry_recovers() -> None:
    calls: list[int] = []
    sleeps: list[float] = []

    def fetch(params: dict[str, str]) -> object:
        calls.append(1)
        if len(calls) < 3:
            raise TimeoutError("timed out")
        return ok([{"a": 1}], 1)

    page = oc.call_with_retry(fetch, SEOUL_N, sleep=sleeps.append)
    assert page.items == [{"a": 1}]
    assert len(calls) == 3
    assert sleeps == [2.0, 5.0]


def test_onbid_client_call_with_retry_gives_up_and_hides_key() -> None:
    calls: list[int] = []

    def fetch(params: dict[str, str]) -> object:
        calls.append(1)
        raise RuntimeError(f"boom https://x?serviceKey={params['serviceKey']}")

    with pytest.raises(oc.OnbidApiError) as info:
        oc.call_with_retry(fetch, SEOUL_N, sleep=NO_SLEEP)
    assert len(calls) == 3
    assert KEY not in str(info.value)


def test_onbid_client_call_with_retry_retries_error_envelope() -> None:
    answers: list[object] = [GATEWAY, ok([{"a": 1}], 1)]

    def fetch(params: dict[str, str]) -> object:
        return answers.pop(0)

    page = oc.call_with_retry(fetch, SEOUL_N, sleep=NO_SLEEP)
    assert page.total_count == 1 and answers == []


# ── 페이지 순회 ───────────────────────────────────────
def paged(total: int, sizes: list[int], seen: list[dict[str, str]]) -> oc.Fetch:
    def fetch(params: dict[str, str]) -> object:
        seen.append(dict(params))
        page_no = int(params["pageNo"])
        size = sizes[page_no - 1] if page_no <= len(sizes) else 0
        return ok([{"p": page_no, "i": i} for i in range(size)], total)

    return fetch


def test_onbid_client_fetch_group_walks_pages() -> None:
    seen: list[dict[str, str]] = []
    items = oc.fetch_group(paged(12000, [5000, 5000, 2000], seen), "경기도", "N", KEY,
                           sleep=lambda _: None)
    assert len(items) == 12000
    assert [p["pageNo"] for p in seen] == ["1", "2", "3"]
    assert {p["lctnSdnm"] for p in seen} == {"경기도"}


def test_onbid_client_fetch_group_empty() -> None:
    seen: list[dict[str, str]] = []
    assert oc.fetch_group(paged(0, [], seen), "인천광역시", "Y", KEY, sleep=lambda _: None) == []
    assert len(seen) == 1


def test_onbid_client_fetch_group_short_is_error() -> None:
    seen: list[dict[str, str]] = []
    with pytest.raises(oc.OnbidApiError):
        oc.fetch_group(paged(12000, [5000, 5000], seen), "경기도", "N", KEY, sleep=lambda _: None)


def test_onbid_client_fetch_group_page_cap() -> None:
    seen: list[dict[str, str]] = []
    with pytest.raises(oc.OnbidApiError):
        oc.fetch_group(paged(10**9, [5000] * 50, seen), "경기도", "N", KEY,
                       sleep=lambda _: None, page_cap=4)
    assert len(seen) == 4


# ── 전량 ──────────────────────────────────────────────
def test_onbid_client_fetch_all_order_and_merge() -> None:
    seen: list[dict[str, str]] = []

    def fetch(params: dict[str, str]) -> object:
        seen.append(dict(params))
        return ok([{"sd": params["lctnSdnm"], "pv": params["pvctTrgtYn"]}], 1)

    items = oc.fetch_all(fetch, KEY, sleep=lambda _: None)
    assert [(p["lctnSdnm"], p["pvctTrgtYn"]) for p in seen] == [
        ("서울특별시", "N"), ("서울특별시", "Y"), ("경기도", "N"), ("경기도", "Y"),
        ("인천광역시", "N"), ("인천광역시", "Y"),
    ]
    assert len(items) == 6


def test_onbid_client_fetch_all_fails_whole_when_one_group_fails() -> None:
    def fetch(params: dict[str, str]) -> object:
        if params["lctnSdnm"] == "인천광역시":
            return GATEWAY
        return ok([{"x": 1}], 1)

    with pytest.raises(oc.OnbidApiError):
        oc.fetch_all(fetch, KEY, sleep=lambda _: None)


# ── Opus 검증에서 나온 결함 (T1-6) ────────────────────
def test_onbid_client_parse_envelope_ok_without_total_is_error() -> None:
    for payload in (
        {"header": {"resultCode": "00"}, "body": {"items": [{"a": 1}]}},
        {"header": {"resultCode": "00"}},
        {"header": {"resultCode": "00"}, "body": {"totalCount": "x", "items": []}},
    ):
        with pytest.raises(oc.OnbidApiError):
            oc.parse_envelope(payload)


def test_onbid_client_parse_envelope_non_dict_item_is_error() -> None:
    with pytest.raises(oc.OnbidApiError):
        oc.parse_envelope(ok(["x"], 1))  # type: ignore[list-item]


def test_onbid_client_fetch_group_total_change_is_error() -> None:
    def fetch(params: dict[str, str]) -> object:
        page_no = int(params["pageNo"])
        total = 10000 if page_no == 1 else 12000
        return ok([{"p": page_no, "i": i} for i in range(5000)], total)

    with pytest.raises(oc.OnbidApiError):
        oc.fetch_group(fetch, "경기도", "N", KEY, sleep=NO_SLEEP)


def test_onbid_client_fetch_group_repeated_page_is_error() -> None:
    def fetch(params: dict[str, str]) -> object:
        return ok([{"cltrMngNo": "2026-1", "pbctCdtnNo": i} for i in range(5000)], 10000)

    with pytest.raises(oc.OnbidApiError):
        oc.fetch_group(fetch, "경기도", "N", KEY, sleep=NO_SLEEP)


def test_onbid_client_fetch_group_repeated_page_without_ids_is_error() -> None:
    def fetch(params: dict[str, str]) -> object:
        return ok([{"i": i} for i in range(5000)], 10000)

    with pytest.raises(oc.OnbidApiError):
        oc.fetch_group(fetch, "경기도", "N", KEY, sleep=NO_SLEEP)
