"""온비드 공매 물건목록을 수도권(서울·경기·인천) 전량 받아 data/raw 에 저장한다.

시도 3곳 × pvctTrgtYn(N, Y) 6개 그룹을 페이지 단위로 순회하며, 그룹별 원본 항목을
`data/raw/onbid_{sido}_{yn}_{YYYYMMDD}.json` 으로 저장한다. 인증키는 프로젝트 루트 `.env` 의
`ONBID_SERVICE_KEY` 에서 읽으며 어떤 출력에도 남기지 않는다.
"""

from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
RAW_DIR = ROOT / "data" / "raw"

API_URL = "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2"
SIDOS: list[tuple[str, str]] = [
    ("seoul", "서울특별시"),
    ("gyeonggi", "경기도"),
    ("incheon", "인천광역시"),
]
PVCT_VALUES = ["N", "Y"]
PAGE_CAP = 20
NUM_OF_ROWS = 5000
TIMEOUT_SEC = 60
MAX_ATTEMPTS = 3
RETRY_WAITS = [2, 5]
CALL_GAP_SEC = 0.3
MACOS_CAFILE = "/etc/ssl/cert.pem"

_ssl_ctx: ssl.SSLContext | None = None
_service_key = ""


class ApiError(Exception):
    """API 호출 실패(게이트웨이 오류·resultCode 오류·응답 형식 오류)."""


def _load_service_key() -> str:
    """`.env` 에서 ONBID_SERVICE_KEY 를 읽어 unquote 한 값을 돌려준다.

    Returns:
        디코딩된 서비스 키 문자열.

    Raises:
        SystemExit: 키가 없을 때. 키 값은 메시지에 넣지 않는다.
    """
    if not ENV_PATH.exists():
        sys.exit("오류: .env 파일이 없습니다")
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("ONBID_SERVICE_KEY="):
            raw = line.split("=", 1)[1].strip().strip('"').strip("'")
            if raw:
                return urllib.parse.unquote(raw)
    sys.exit("오류: .env 에 ONBID_SERVICE_KEY 가 없습니다")


def _sanitize(text: str) -> str:
    """메시지에 섞인 인증키를 가린다."""
    out = text
    if _service_key:
        out = out.replace(_service_key, "***")
        out = out.replace(urllib.parse.quote(_service_key, safe=""), "***")
        out = out.replace(urllib.parse.quote_plus(_service_key), "***")
    return out


def _context() -> ssl.SSLContext:
    """기본 SSL 컨텍스트를 돌려준다(필요 시 교체)."""
    global _ssl_ctx
    if _ssl_ctx is None:
        _ssl_ctx = ssl.create_default_context()
    return _ssl_ctx


def _is_ssl_error(exc: BaseException) -> bool:
    """SSL 인증서 검증 오류인지 판별한다."""
    if isinstance(exc, ssl.SSLError):
        return True
    return isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ssl.SSLError)


def _parse_payload(raw: bytes) -> tuple[list[Any], int]:
    """응답 본문을 해석해 (항목 리스트, totalCount) 를 돌려준다.

    Args:
        raw: 응답 본문 바이트.

    Returns:
        항목 리스트와 totalCount.

    Raises:
        ApiError: 게이트웨이 오류, resultCode 오류, 형식 오류.
    """
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError("응답이 JSON 이 아님") from exc
    if not isinstance(obj, dict):
        raise ApiError("응답 최상위가 객체가 아님")
    if "OpenAPI_ServiceResponse" in obj:
        hdr = (obj["OpenAPI_ServiceResponse"] or {}).get("cmmMsgHeader") or {}
        raise ApiError(
            f"게이트웨이 오류 errMsg={hdr.get('errMsg')} "
            f"returnReasonCode={hdr.get('returnReasonCode')} "
            f"returnAuthMsg={hdr.get('returnAuthMsg')}"
        )
    if isinstance(obj.get("response"), dict):
        obj = obj["response"]
    header = obj.get("header") or {}
    code = str(header.get("resultCode"))
    if code == "03":
        return [], 0
    if code != "00":
        raise ApiError(f"resultCode={code} resultMsg={header.get('resultMsg')}")
    body = obj.get("body") or {}
    total = int(body.get("totalCount") or 0)
    items_node = body.get("items")
    if isinstance(items_node, dict):
        item = items_node.get("item")
        if item is None:
            items: list[Any] = []
        elif isinstance(item, dict):
            items = [item]
        else:
            items = list(item)
    elif isinstance(items_node, list):
        items = items_node
    else:
        items = []
    return items, total


def _request_once(params: dict[str, str]) -> bytes:
    """한 번 HTTP 요청을 보내고 본문 바이트를 돌려준다.

    SSL 인증서 오류가 나면 macOS 인증서 파일을 cafile 로 지정해 한 번 더 시도한다.

    Args:
        params: 쿼리 파라미터(serviceKey 포함).

    Returns:
        응답 본문 바이트. HTTP 오류 본문도 바이트로 돌려준다.

    Raises:
        urllib.error.URLError: 네트워크 오류.
        ssl.SSLError: SSL 오류(cafile 재시도 후에도 실패한 경우).
    """
    global _ssl_ctx
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    for _ in range(2):
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_SEC, context=_context()) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            return exc.read()
        except Exception as exc:  # noqa: BLE001 - SSL 여부로 분기 후 나머지는 상위에서 처리
            cafile_set = getattr(_ssl_ctx, "_cafile_set", False)
            if _is_ssl_error(exc) and _ssl_ctx is not None and not cafile_set:
                _ssl_ctx = ssl.create_default_context(cafile=MACOS_CAFILE)
                _ssl_ctx._cafile_set = True  # type: ignore[attr-defined]
                continue
            raise
    raise ApiError("SSL 인증서 검증 실패")


def _fetch_page(params: dict[str, str], counter: list[int]) -> tuple[list[Any], int]:
    """한 페이지를 재시도 포함으로 받는다.

    Args:
        params: 쿼리 파라미터.
        counter: 호출 수 누적 카운터(요청마다 +1, 재시도 포함).

    Returns:
        항목 리스트와 totalCount.

    Raises:
        ApiError: 재시도 후에도 실패.
    """
    last_msg = "알 수 없는 오류"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        counter[0] += 1
        try:
            raw = _request_once(params)
            items, total = _parse_payload(raw)
            time.sleep(CALL_GAP_SEC)
            return items, total
        except ApiError as exc:
            last_msg = _sanitize(str(exc))
        except urllib.error.URLError as exc:
            last_msg = _sanitize(f"네트워크 오류 {type(exc.reason).__name__}: {exc.reason}")
        except Exception as exc:  # noqa: BLE001 - 타임아웃 등 모든 호출 실패를 재시도
            last_msg = _sanitize(f"호출 오류 {type(exc).__name__}")
        if attempt < MAX_ATTEMPTS:
            time.sleep(RETRY_WAITS[attempt - 1])
    raise ApiError(last_msg)


def _fetch_group(
    sido_key: str, sido_name: str, pvct: str, today: str
) -> tuple[bool, int, int, float]:
    """시도·pvctTrgtYn 한 그룹을 끝까지 받아 저장한다.

    Args:
        sido_key: 파일명용 시도 키(seoul 등).
        sido_name: API 에 보낼 시도명.
        pvct: pvctTrgtYn 값(N 또는 Y).
        today: YYYYMMDD 문자열.

    Returns:
        (성공 여부, 받은 건수, 호출 수, 소요 초).
    """
    started = time.monotonic()
    counter = [0]
    items: list[Any] = []
    total: int | None = None
    page = 1
    error: str | None = None
    while True:
        if page > PAGE_CAP:
            error = f"페이지 상한 {PAGE_CAP} 도달, 누적 {len(items)}/{total}"
            break
        params = {
            "serviceKey": _service_key,
            "resultType": "json",
            "pageNo": str(page),
            "numOfRows": str(NUM_OF_ROWS),
            "lctnSdnm": sido_name,
            "dspsMthodCd": "0001",
            "prptDivCd": "0002,0003,0004,0005,0006,0007,0008,0010,0011,0013",
            "pvctTrgtYn": pvct,
        }
        try:
            page_items, page_total = _fetch_page(params, counter)
        except ApiError as exc:
            error = str(exc)
            break
        if total is None:
            total = page_total
        if not page_items:
            break
        items.extend(page_items)
        if len(items) >= total:
            break
        page += 1

    elapsed = time.monotonic() - started
    ok = error is None
    line = (
        f"{sido_key} pvct={pvct} totalCount={total if total is not None else '-'} "
        f"받은건수={len(items)} 호출수={counter[0]} 초={elapsed:.1f}"
    )
    if not ok:
        line += f" 실패={error}"
    print(line, flush=True)

    if ok:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        out = RAW_DIR / f"onbid_{sido_key}_{pvct.lower()}_{today}.json"
        out.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return ok, len(items), counter[0], elapsed


def main() -> int:
    """6개 그룹을 순회해 저장하고 합계를 출력한다.

    Returns:
        모든 그룹이 성공하면 0, 하나라도 실패하면 1.
    """
    global _service_key
    _service_key = _load_service_key()
    today = date.today().strftime("%Y%m%d")
    started = time.monotonic()
    total_items = 0
    total_calls = 0
    all_ok = True
    for sido_key, sido_name in SIDOS:
        for pvct in PVCT_VALUES:
            result = _fetch_group(sido_key, sido_name, pvct, today)
            ok = result[0]
            if not ok:
                all_ok = False
                continue
            total_items += result[1]
            total_calls += result[2]
    print(
        f"합계 건수={total_items} 호출수={total_calls} "
        f"총초={time.monotonic() - started:.1f}",
        flush=True,
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
