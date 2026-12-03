"""온비드 공매 물건 목록 API 클라이언트.

응답 봉투 해석, 재시도, 페이지 순회, 수도권 전체 수집을 담당한다.
실제 HTTP 호출은 `http_fetch` 한 곳에만 있고, 나머지는 주입된 `fetch` 로 동작한다.
인증키는 예외 메시지·로그에 남기지 않는다.
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

API_URL = "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2"
SIDOS: tuple[str, ...] = ("서울특별시", "경기도", "인천광역시")
PVCT_VALUES: tuple[str, ...] = ("N", "Y")
NUM_OF_ROWS = 5000

PRPT_DIV_CD = "0002,0003,0004,0005,0006,0007,0008,0010,0011,0013"
DSPS_MTHOD_CD = "0001"
TIMEOUT_SEC = 60
PAGE_GAP_SEC = 0.3
MACOS_CAFILE = "/etc/ssl/cert.pem"
SERVICE_KEY_ENV = "ONBID_SERVICE_KEY"
MASK = "***"

OK_CODE = "00"
NO_DATA_CODE = "03"


class OnbidApiError(Exception):
    """온비드 API 호출 또는 응답 해석 실패.

    메시지에는 인증키가 들어가지 않는다.
    """


@dataclass(frozen=True)
class Page:
    """한 번의 응답에서 얻은 항목과 전체 건수.

    Attributes:
        items: 항목 목록(원본 dict 그대로).
        total_count: 응답이 알려준 전체 건수.
    """

    items: list[dict[str, Any]]
    total_count: int


Fetch = Callable[[dict[str, str]], object]


def parse_envelope(payload: object) -> Page:
    """API 응답 JSON 을 해석해 `Page` 를 돌려준다.

    Args:
        payload: 해석된 JSON 객체(파이썬 객체).

    Returns:
        항목 목록과 전체 건수. resultCode "03"(자료 없음)이면 빈 Page.

    Raises:
        OnbidApiError: 게이트웨이 오류, 서비스 오류, 형식이 맞지 않는 응답.
    """
    if not isinstance(payload, dict):
        raise OnbidApiError("응답 최상위가 객체가 아님")

    if "OpenAPI_ServiceResponse" in payload:
        wrapper = payload["OpenAPI_ServiceResponse"]
        hdr = wrapper.get("cmmMsgHeader") if isinstance(wrapper, dict) else None
        hdr = hdr if isinstance(hdr, dict) else {}
        raise OnbidApiError(
            f"게이트웨이 오류 returnReasonCode={hdr.get('returnReasonCode')} "
            f"errMsg={hdr.get('errMsg')} returnAuthMsg={hdr.get('returnAuthMsg')}"
        )

    obj: dict[str, Any] = payload
    inner = payload.get("response")
    if isinstance(inner, dict):
        obj = inner

    header = obj.get("header")
    if not isinstance(header, dict) or "resultCode" not in header:
        raise OnbidApiError("응답에 header.resultCode 가 없음")
    code = str(header["resultCode"])
    if code == NO_DATA_CODE:
        return Page([], 0)
    if code != OK_CODE:
        raise OnbidApiError(f"resultCode={code} resultMsg={header.get('resultMsg')}")

    body = obj.get("body")
    if not isinstance(body, dict):
        raise OnbidApiError("응답 body 가 객체가 아님 또는 없음")
    if body.get("totalCount") is None:
        raise OnbidApiError("응답 body.totalCount 가 없음")
    try:
        total = int(body["totalCount"])
    except (TypeError, ValueError):
        raise OnbidApiError("응답 body.totalCount 가 정수가 아님") from None

    items_node = body.get("items")
    items: list[dict[str, Any]]
    if items_node is None:
        items = []
    elif isinstance(items_node, list):
        items = items_node
    elif isinstance(items_node, dict):
        item = items_node.get("item")
        if item is None:
            items = []
        elif isinstance(item, dict):
            items = [item]
        elif isinstance(item, list):
            items = item
        else:
            raise OnbidApiError("items.item 형식이 맞지 않음")
    else:
        raise OnbidApiError("items 형식이 맞지 않음")
    if not all(isinstance(entry, dict) for entry in items):
        raise OnbidApiError("items 안에 객체가 아닌 항목이 있음")
    return Page(items, total)


def build_params(sido: str, pvct: str, page_no: int, service_key: str) -> dict[str, str]:
    """목록 조회 쿼리 파라미터를 만든다.

    Args:
        sido: 시·도 이름(`SIDOS` 중 하나).
        pvct: 유찰 대상 여부, "N" 또는 "Y".
        page_no: 페이지 번호(1부터).
        service_key: 디코딩된 인증키.

    Returns:
        요청 쿼리 파라미터 dict.

    Raises:
        ValueError: pvct 가 "N"·"Y" 가 아닐 때.
    """
    if pvct not in PVCT_VALUES:
        raise ValueError(f"pvct 는 N 또는 Y 여야 함: {pvct!r}")
    return {
        "serviceKey": service_key,
        "resultType": "json",
        "pageNo": str(page_no),
        "numOfRows": str(NUM_OF_ROWS),
        "lctnSdnm": sido,
        "dspsMthodCd": DSPS_MTHOD_CD,
        "prptDivCd": PRPT_DIV_CD,
        "pvctTrgtYn": pvct,
    }


def load_service_key(env: Mapping[str, str]) -> str:
    """환경 값에서 인증키를 꺼내 디코딩한다.

    Args:
        env: 환경 변수 매핑(보통 `os.environ` 또는 `.env` 파싱 결과).

    Returns:
        디코딩된 인증키.

    Raises:
        OnbidApiError: 키가 없거나 비어 있을 때. 메시지에 키 값은 없다.
    """
    raw = str(env.get(SERVICE_KEY_ENV, "")).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1]
    raw = raw.strip()
    if not raw:
        raise OnbidApiError(f"{SERVICE_KEY_ENV} 가 없거나 비어 있음")
    return urllib.parse.unquote(raw)


def sanitize(text: str, service_key: str) -> str:
    """문자열에 섞인 인증키 원문·인코딩형을 `***` 로 가린다.

    Args:
        text: 가릴 문자열.
        service_key: 디코딩된 인증키. 빈 값이면 아무것도 바꾸지 않는다.

    Returns:
        가려진 문자열.
    """
    if not service_key:
        return text
    out = text.replace(service_key, MASK)
    out = out.replace(urllib.parse.quote(service_key, safe=""), MASK)
    out = out.replace(urllib.parse.quote_plus(service_key), MASK)
    return out


def call_with_retry(
    fetch: Fetch,
    params: dict[str, str],
    *,
    attempts: int = 3,
    waits: Sequence[float] = (2.0, 5.0),
    sleep: Callable[[float], None] = time.sleep,
) -> Page:
    """호출과 해석을 묶어 실패 시 다시 시도한다.

    Args:
        fetch: 쿼리 파라미터를 받아 해석된 JSON 을 돌려주는 함수.
        params: 쿼리 파라미터(serviceKey 포함).
        attempts: 최대 시도 횟수.
        waits: 시도 사이 대기 초. 마지막 시도 뒤에는 대기하지 않는다.
        sleep: 대기 함수(테스트에서 주입).

    Returns:
        해석된 `Page`.

    Raises:
        OnbidApiError: 모든 시도가 실패했을 때. 원래 예외는 잇지 않는다(키 노출 방지).
    """
    last_name = ""
    last_msg = ""
    for i in range(attempts):
        try:
            return parse_envelope(fetch(params))
        except Exception as exc:  # noqa: BLE001 - 어떤 실패든 재시도 대상
            last_name = type(exc).__name__
            last_msg = str(exc)
            if i < attempts - 1 and waits:
                sleep(waits[min(i, len(waits) - 1)])
    detail = sanitize(last_msg, params.get("serviceKey", ""))
    raise OnbidApiError(
        f"온비드 호출 {attempts}회 모두 실패: {last_name}: {detail}"
    ) from None


def _item_key(item: dict[str, Any]) -> object:
    """중복 검사용 물건 식별 값을 만든다.

    cltrMngNo·pbctCdtnNo 가 둘 다 있으면 그 쌍, 아니면 정렬된 JSON 글자.

    Args:
        item: 원본 물건 한 건.

    Returns:
        해시 가능한 식별 값.
    """
    cltr = item.get("cltrMngNo")
    cdtn = item.get("pbctCdtnNo")
    if cltr is not None and cdtn is not None:
        return (str(cltr), str(cdtn))
    return json.dumps(item, sort_keys=True, ensure_ascii=False)


def fetch_group(
    fetch: Fetch,
    sido: str,
    pvct: str,
    service_key: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    page_cap: int = 20,
) -> list[dict[str, Any]]:
    """한 시도·유찰 구분의 전체 페이지를 모은다.

    Args:
        fetch: 한 번 호출하는 함수.
        sido: 시·도 이름.
        pvct: "N" 또는 "Y".
        service_key: 디코딩된 인증키.
        sleep: 페이지 사이 대기 함수(테스트에서 주입).
        page_cap: 최대 호출 페이지 수.

    Returns:
        모은 항목 목록.

    Raises:
        OnbidApiError: 빈 페이지가 먼저 오거나, page_cap 안에 다 못 받았을 때.
            일부만 받은 결과는 돌려주지 않는다.
    """
    collected: list[dict[str, Any]] = []
    seen: set[object] = set()
    total = 0
    for page_no in range(1, page_cap + 1):
        if page_no > 1:
            sleep(PAGE_GAP_SEC)
        params = build_params(sido, pvct, page_no, service_key)
        page = call_with_retry(fetch, params, sleep=sleep)
        if page_no == 1:
            total = page.total_count
            if total == 0:
                return []
        elif page.total_count != total:
            raise OnbidApiError(
                f"{sido}/{pvct} {page_no}페이지에서 전체 건수가 바뀜 "
                f"({total}건 → {page.total_count}건)"
            )
        if not page.items:
            raise OnbidApiError(
                f"{sido}/{pvct} {page_no}페이지가 비어 있음 "
                f"(전체 {total}건 중 {len(collected)}건만 받음)"
            )
        for item in page.items:
            key = _item_key(item)
            if key in seen:
                raise OnbidApiError(
                    f"{sido}/{pvct} {page_no}페이지에 같은 물건이 다시 나옴 "
                    f"(중복 페이지 또는 중복 항목)"
                )
            seen.add(key)
        collected.extend(page.items)
        if len(collected) >= total:
            return collected
    raise OnbidApiError(
        f"{sido}/{pvct} page_cap {page_cap}페이지 안에 전체를 받지 못함 "
        f"(전체 {total}건 중 {len(collected)}건)"
    )


def fetch_all(
    fetch: Fetch,
    service_key: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """수도권 전체(시·도 × 유찰 구분)를 순서대로 모은다.

    Args:
        fetch: 한 번 호출하는 함수.
        service_key: 디코딩된 인증키.
        sleep: 페이지 사이 대기 함수(테스트에서 주입).

    Returns:
        서울 N, 서울 Y, 경기 N, 경기 Y, 인천 N, 인천 Y 순으로 합친 목록.

    Raises:
        OnbidApiError: 한 그룹이라도 실패하면 그대로 올린다(부분 결과 없음).
    """
    merged: list[dict[str, Any]] = []
    for sido in SIDOS:
        for pvct in PVCT_VALUES:
            merged.extend(fetch_group(fetch, sido, pvct, service_key, sleep=sleep))
    return merged


def _read_body(url: str, context: ssl.SSLContext | None) -> bytes:
    """URL 을 호출해 본문 바이트를 돌려준다. HTTP 오류 본문도 바이트로 돌려준다.

    Args:
        url: 전체 요청 URL(키 포함이므로 예외 메시지에 싣지 않는다).
        context: SSL 컨텍스트. None 이면 기본값.

    Returns:
        응답 본문 바이트.
    """
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SEC, context=context) as resp:
            body: bytes = resp.read()
            return body
    except urllib.error.HTTPError as exc:
        # 게이트웨이 오류는 HTTP 400 본문으로 온다. 상태가 아니라 본문으로 판정한다.
        return exc.read()


def _is_ssl_error(exc: BaseException) -> bool:
    """SSL 인증서 검증 오류인지 판별한다.

    Args:
        exc: 발생한 예외.

    Returns:
        SSL 오류이면 True.
    """
    if isinstance(exc, ssl.SSLError):
        return True
    return isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ssl.SSLError)


def http_fetch(params: dict[str, str]) -> object:
    """온비드 API 를 실제로 호출하고 응답 본문을 JSON 으로 해석한다.

    SSL 인증서 오류가 나면 macOS 인증서 파일을 지정해 한 번 더 시도한다.
    테스트에서는 호출하지 않는다.

    Args:
        params: 쿼리 파라미터(serviceKey 포함).

    Returns:
        해석된 JSON 객체.

    Raises:
        OnbidApiError: 본문이 JSON 이 아닐 때.
        urllib.error.URLError: 네트워크 오류(호출 측 재시도 대상).
    """
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    try:
        raw = _read_body(url, None)
    except Exception as exc:  # noqa: BLE001 - SSL 여부로만 분기, 나머지는 그대로 올림
        if not _is_ssl_error(exc):
            raise
        raw = _read_body(url, ssl.create_default_context(cafile=MACOS_CAFILE))
    try:
        parsed: object = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise OnbidApiError("응답이 JSON 이 아님") from None
    return parsed
