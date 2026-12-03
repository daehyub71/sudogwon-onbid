"""온비드 원본 응답을 정규화된 물건 모델로 바꾸는 순수 함수 모음.

금액·날짜·최저가율·원문 링크·물건명·지번/도로명 단서를 다룬다.
파일이나 네트워크 I/O는 하지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from feed.model import Item, LotRef, RoadRef

# 물건명 꼬리의 "망 ○○○ 지분 …" 구절 (망 뒤 공백 필수 — "망월동"은 제외)
_PERSON_TAIL_RE = re.compile(r"\s*(?:및\s*그\s*대지권\s*중\s*)?(?<![가-힣])망\s[가-힣]{2,4}.*$")

# 물건명 지번: 법정동 이름 뒤의 "산? 본번[-부번]" (동·호·층 등 뒤따르는 숫자는 제외)
_LOT_NAME_RE = re.compile(
    r"(?<![가-힣0-9])[가-힣]+[0-9]*(?:동|리|가)\s*(산)?\s?(\d{1,4})(?:-(\d{1,4}))?"
    r"(?![\d-]*\s?(?:동|호|층|번길|길|로)(?![가-힣]))"
)

# 물건명 도로명: "○○로 12" · "○○길 12-3"
_ROAD_NAME_RE = re.compile(
    r"(?<![가-힣0-9])([가-힣0-9]+(?:로|길))"
    r"(?:\s*(\d{1,5})\s*(번길|길))?"
    r"\s*(\d{1,5})(?:-(\d{1,4}))?(?!\d)(?!가(?![가-힣]))"
)
_COMMA_NUM_RE = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+")

_DIGITS_RE = re.compile(r"[0-9]+")
_PNU_RE = re.compile(r"[0-9]{19}")
_BID_DT_RE = re.compile(r"[0-9]{12}")

_ORIGIN_SENTINEL_YEAR = 2999
_URL_BASE = "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"


def _text(raw: Mapping[str, Any], key: str) -> str | None:
    """원본 값을 공백을 뗀 글자로 바꾼다. 없거나 빈 값이면 None.

    Args:
        raw: 온비드 원본 한 건.
        key: 열 이름.

    Returns:
        글자 값, 또는 None.
    """
    value = raw.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_amount(value: object) -> int | None:
    """금액을 양의 정수로 읽는다.

    Args:
        value: 정수 또는 숫자만으로 된 글자.

    Returns:
        1 이상의 정수. 0·음수·빈 글자·숫자가 아닌 글자면 None.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if _DIGITS_RE.fullmatch(text):
            number = int(text)
            return number if number > 0 else None
    return None


def parse_min_bid(value: object) -> tuple[int | None, str | None]:
    """최저입찰가를 금액과 원문 글자로 나눈다.

    Args:
        value: 원본 최저입찰가 값(숫자 글자 또는 "비공개" 같은 글자).

    Returns:
        (금액, 숫자가 아닐 때의 원문 글자). 없으면 (None, None).
    """
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, int):
        return parse_amount(value), None
    if isinstance(value, float):
        if value.is_integer():
            return parse_amount(int(value)), None
        return None, None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None, None
        if _DIGITS_RE.fullmatch(text):
            return parse_amount(text), None
        if _COMMA_NUM_RE.fullmatch(text):
            return parse_amount(int(text.replace(",", ""))), None
        return None, text
    return None, None


def calc_rate(min_bid: int | None, appraisal: int | None) -> float | None:
    """최저가율(최저입찰가 ÷ 감정가)을 소수 4자리로 구한다.

    1을 넘어도 자르지 않는다.

    Args:
        min_bid: 최저입찰가(원).
        appraisal: 감정가(원).

    Returns:
        최저가율. 어느 한쪽이 없거나 감정가가 0 이하면 None.
    """
    if min_bid is None or appraisal is None or appraisal <= 0:
        return None
    return round(min_bid / appraisal, 4)


def parse_bid_dt(value: object) -> str | None:
    """입찰 일시("YYYYMMDDHHMM")를 KST ISO 8601 글자로 바꾼다.

    Args:
        value: 12자리 숫자 글자 또는 정수.

    Returns:
        "YYYY-MM-DDTHH:MM:00+09:00" 형식. 연도 2999(일정 미정), 형식이나 달력상 틀린 값은 None.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not _BID_DT_RE.fullmatch(text):
        return None
    year = int(text[0:4])
    if year == _ORIGIN_SENTINEL_YEAR:
        return None
    try:
        moment = datetime(
            year,
            int(text[4:6]),
            int(text[6:8]),
            int(text[8:10]),
            int(text[10:12]),
        )
    except ValueError:
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:00") + "+09:00"


def build_url(raw: Mapping[str, Any]) -> str | None:
    """온비드 원문 상세 링크를 만든다.

    Args:
        raw: 온비드 원본 한 건.

    Returns:
        식별자 4개(onbidCltrno, onbidPbancNo, pbctNo, pbctCdtnNo)가 모두 있을 때의 링크.
        하나라도 없으면 None.
    """
    keys = ("onbidCltrno", "onbidPbancNo", "pbctNo", "pbctCdtnNo")
    values: dict[str, str] = {}
    for key in keys:
        text = _text(raw, key)
        if text is None:
            return None
        values[key] = text
    return (
        f"{_URL_BASE}?onbidCltrno={values['onbidCltrno']}"
        f"&onbidPbancNo={values['onbidPbancNo']}"
        f"&pbctNo={values['pbctNo']}"
        f"&pbctCdtnNo={values['pbctCdtnNo']}"
    )


# 「단독주택(김가상)」 꼴 — 용도 낱말 바로 뒤의 한글 3자 괄호(이름 어디에 있든)
_PERSON_PAREN_RE = re.compile(r"(주택|대지|토지|건물|임야)\(([가-힣]{3})\)")
# 그 괄호 안에 와도 사람 이름이 아니라고 보는 낱말 (동·리 등 끝 글자 예외는 _is_person_paren)
_PAREN_KEEP_WORDS: frozenset[str] = frozenset(
    {"이스트", "웨스트", "일괄매각", "주차장", "사무소", "고시원", "재공매", "미준공", "멸실"}
)
_PAREN_KEEP_ENDINGS = "동리가읍면로길층호"


def _is_person_paren(match: re.Match[str]) -> bool:
    """괄호 안 세 글자가 사람 이름으로 볼 만한지 본다(남겨 둘 낱말·지명 꼴이면 False)."""
    word = match.group(2)
    if word in _PAREN_KEEP_WORDS or word[-1] in _PAREN_KEEP_ENDINGS:
        return False
    return True


def has_person_tail(name: str) -> bool:
    """물건명에 사람 이름으로 보이는 꼴이 있는지 본다.

    「망 ○○○」 꼴(소유·지분 구절)도 True 로 본다.

    Args:
        name: 물건명.

    Returns:
        사람 이름으로 보이는 꼴이면 True.
    """
    if _PERSON_TAIL_RE.search(name) is not None:
        return True
    return any(_is_person_paren(m) for m in _PERSON_PAREN_RE.finditer(name))


def clean_name(name: str) -> str:
    """물건명에서 소유·지분에 든 사람 이름 구절을 잘라 낸다.

    "(공유지분 N분의 M)" 같은 구절은 그대로 둔다. 「단독주택(○○○)」
    괄호도 사람 이름으로 보이면 괄호째 뗀다.

    Args:
        name: 온비드 원본 물건명.

    Returns:
        정리된 물건명.
    """
    cut = _PERSON_TAIL_RE.sub("", name)
    if cut != name:
        cut = cut.strip(" \t\r\n,(")
    collapsed = re.sub(r"\s+", " ", cut).strip(" \t\r\n,")
    stripped = _PERSON_PAREN_RE.sub(
        lambda m: m.group(1) if _is_person_paren(m) else m.group(0),
        collapsed,
    )
    return stripped.strip(" \t\r\n,")


def standard_pnu(onbid_pnu: str | None) -> str | None:
    """온비드 PNU를 표준 PNU로 바꾼다.

    11번째 글자가 0(일반)이면 1, 1(산)이면 2로 바꾼다.

    Args:
        onbid_pnu: 온비드 원본 PNU(19자리 숫자).

    Returns:
        표준 PNU. 19자리 숫자가 아니거나 11번째 글자가 0·1이 아니면 None.
    """
    if onbid_pnu is None or not _PNU_RE.fullmatch(onbid_pnu):
        return None
    flag = onbid_pnu[10]
    if flag == "0":
        new_flag = "1"
    elif flag == "1":
        new_flag = "2"
    else:
        return None
    return onbid_pnu[:10] + new_flag + onbid_pnu[11:]


def parse_lot_from_name(name: str) -> tuple[bool, int, int] | None:
    """물건명에서 지번(산 여부, 본번, 부번)을 읽는다.

    Args:
        name: 물건명.

    Returns:
        (산 여부, 본번, 부번. 없으면 0). 읽지 못하면 None.
    """
    match = _LOT_NAME_RE.search(name)
    if match is None:
        return None
    san = match.group(1) is not None
    bon = int(match.group(2))
    bu = int(match.group(3)) if match.group(3) else 0
    return san, bon, bu


def parse_lot(raw: Mapping[str, Any]) -> LotRef | None:
    """원본 한 건에서 지번 단서를 만든다.

    PNU의 지번 자리가 0이 아니면 PNU를, 아니면 물건명의 지번을 쓴다.

    Args:
        raw: 온비드 원본 한 건.

    Returns:
        지번 단서. 어디서도 읽지 못하면 None.
    """
    pnu = _text(raw, "ltnoPnu")
    has_pnu = pnu is not None and _PNU_RE.fullmatch(pnu) is not None
    if has_pnu and pnu is not None and pnu[11:] != "00000000":
        return LotRef(
            pnu[:10],
            pnu[10] == "1",
            int(pnu[11:15]),
            int(pnu[15:19]),
            "pnu",
        )
    parsed = parse_lot_from_name(str(raw.get("onbidCltrNm") or ""))
    if parsed is None:
        return None
    san, bon, bu = parsed
    emd_code = pnu[:10] if has_pnu and pnu is not None else None
    return LotRef(emd_code, san, bon, bu, "name")


def parse_road(name: str) -> RoadRef | None:
    """물건명에서 도로명과 건물번호를 읽는다.

    Args:
        name: 물건명.

    Returns:
        도로명 단서. 없으면 None.
    """
    match = _ROAD_NAME_RE.search(name)
    if match is None:
        return None
    road = match.group(1)
    if match.group(2):
        road += match.group(2) + match.group(3)
    bu = int(match.group(5)) if match.group(5) else 0
    return RoadRef(road, int(match.group(4)), bu)


def _fail_count(value: object) -> int:
    """유찰 횟수를 정수로 읽는다. 읽지 못하면 0.

    Args:
        value: 원본 usbdNft 값.

    Returns:
        유찰 횟수.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _DIGITS_RE.fullmatch(value.strip()):
        return int(value.strip())
    return 0


def normalize_item(raw: Mapping[str, Any]) -> Item:
    """온비드 원본 한 건을 정규화된 물건으로 바꾼다.

    Args:
        raw: 온비드 원본 한 건.

    Returns:
        정규화된 물건.

    Raises:
        ValueError: 식별 열(cltrMngNo·pbctCdtnNo·lctnSdnm·onbidCltrNm) 중 하나가 없을 때.
    """
    cltr_no = _text(raw, "cltrMngNo")
    cdtn_no = _text(raw, "pbctCdtnNo")
    sido = _text(raw, "lctnSdnm")
    raw_name = _text(raw, "onbidCltrNm")
    if cltr_no is None or cdtn_no is None or sido is None or raw_name is None:
        raise ValueError("물건 식별 열(cltrMngNo·pbctCdtnNo·lctnSdnm·onbidCltrNm)이 비었다")

    appraisal = parse_amount(raw.get("apslEvlAmt"))
    min_bid, min_bid_text = parse_min_bid(raw.get("lowstBidPrcIndctCont"))

    return Item(
        item_id=f"{cltr_no}:{cdtn_no}",
        name=clean_name(raw_name),
        sido=sido,
        sigungu=_text(raw, "lctnSggnm") or "",
        emd=_text(raw, "lctnEmdNm"),
        use=_text(raw, "cltrUsgMclsCtgrNm"),
        prpt=_text(raw, "prptDivNm"),
        appraisal=appraisal,
        min_bid=min_bid,
        min_bid_text=min_bid_text,
        rate=calc_rate(min_bid, appraisal),
        fail_count=_fail_count(raw.get("usbdNft")),
        status=_text(raw, "pbctStatNm") or "",
        bid_start=parse_bid_dt(raw.get("cltrBidBgngDt")),
        bid_end=parse_bid_dt(raw.get("cltrBidEndDt")),
        private_ok=_text(raw, "pvctTrgtYn") == "Y",
        batch=_text(raw, "batcBidYn") == "Y",
        url=build_url(raw),
        lot=parse_lot(raw),
        road=parse_road(raw_name),
    )


def normalize_all(raws: Iterable[Mapping[str, Any]]) -> list[Item]:
    """원본 여러 건을 정규화해 item_id 오름차순으로 돌려준다.

    Args:
        raws: 온비드 원본 항목들.

    Returns:
        item_id 오름차순으로 정렬된 물건 목록.
    """
    items = [normalize_item(raw) for raw in raws]
    items.sort(key=lambda item: item.item_id)
    return items
