"""data/raw 의 가장 최근 날짜 파일 6개로 M0 통계를 출력한다.

표준 출력만 쓴다. 인증키·URL 은 다루지 않는다.
"""

from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
SIDO_ORDER = ["seoul", "gyeonggi", "incheon"]
SIDO_LABEL = {"seoul": "서울", "gyeonggi": "경기", "incheon": "인천"}
NAME_PATTERN = re.compile(r"[가-힣]{2,4}\s*(외\s*\d+\s*(인|명)|소유|지분)")
ID_FIELDS = ["onbidCltrno", "onbidPbancNo", "pbctNo", "cltrMngNo"]


def _missing(value: Any) -> bool:
    """결측(None, 빈 문자열, "-") 여부."""
    if value is None:
        return True
    text = str(value).strip()
    return text in ("", "-")


def _text(value: Any) -> str:
    """결측이 아니면 공백 제거 문자열, 결측이면 빈 문자열."""
    return "" if _missing(value) else str(value).strip()


def _latest_files() -> tuple[str, list[tuple[str, str, Path]]]:
    """가장 최근 날짜의 파일 목록을 (시도, pvct, 경로) 로 돌려준다.

    Returns:
        날짜 문자열과 파일 목록.

    Raises:
        SystemExit: 파일이 없거나 6개가 아닐 때.
    """
    pattern = re.compile(r"onbid_(seoul|gyeonggi|incheon)_([yn])_(\d{8})\.json$")
    found: dict[str, list[tuple[str, str, Path]]] = defaultdict(list)
    for path in RAW_DIR.glob("onbid_*.json"):
        match = pattern.search(path.name)
        if match:
            found[match.group(3)].append((match.group(1), match.group(2).upper(), path))
    if not found:
        sys.exit("오류: data/raw 에 파일이 없습니다")
    latest = max(found)
    files = sorted(found[latest], key=lambda t: (SIDO_ORDER.index(t[0]), t[1]))
    if len(files) != 6:
        sys.exit(f"오류: 최근 날짜 {latest} 파일이 {len(files)}개 (6개 필요)")
    return latest, files


def _load(files: list[tuple[str, str, Path]]) -> list[dict[str, Any]]:
    """파일들을 읽어 항목마다 시도 키를 붙인 리스트로 만든다."""
    rows: list[dict[str, Any]] = []
    for sido, _pvct, path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data:
            item["_sido"] = sido
            rows.append(item)
    return rows


def _pct(part: int, whole: int) -> str:
    """백분율 문자열."""
    return f"{(100.0 * part / whole) if whole else 0.0:6.2f}%"


def _fill_block(rows: list[dict[str, Any]], label: str) -> None:
    """채움률 블록을 출력한다."""
    n = len(rows)
    print(f"\n[채움률] {label} (n={n})")
    for field in ["ltnoPnu", "rdnmPnu", "lctnSggnm", "lctnEmdNm", "apslEvlAmt"]:
        filled = sum(1 for r in rows if not _missing(r.get(field)))
        print(f"  {field:<28} {_pct(filled, n)}  ({filled})")
    lowest = [r for r in rows if not _missing(r.get("lowstBidPrcIndctCont"))]
    numeric = 0
    for r in lowest:
        text = str(r["lowstBidPrcIndctCont"]).replace(",", "").strip()
        try:
            float(text)
            numeric += 1
        except ValueError:
            pass
    print(f"  {'lowstBidPrcIndctCont':<28} {_pct(len(lowest), n)}  ({len(lowest)})")
    print(f"  {'  └ 숫자로 변환 가능':<28} {_pct(numeric, n)}  ({numeric})")
    all4 = sum(
        1 for r in rows if all(not _missing(r.get(f)) for f in ID_FIELDS)
    )
    print(f"  {'4개 식별자 모두 있음':<28} {_pct(all4, n)}  ({all4})")
    print(f"  {'  └ 대상: ' + ', '.join(ID_FIELDS):<28}")


def _dist_block(rows: list[dict[str, Any]], label: str) -> None:
    """분포 블록을 출력한다."""
    n = len(rows)
    print(f"\n[분포] {label} (n={n})")
    for field in ["pbctStatNm", "prptDivNm", "cltrUsgMclsCtgrNm"]:
        counter = Counter(_text(r.get(field)) or "(결측)" for r in rows)
        print(f"  {field}:")
        for value, count in counter.most_common():
            print(f"    {value:<30} {count:>7}  {_pct(count, n)}")
    buckets = Counter()
    for r in rows:
        raw = _text(r.get("usbdNft"))
        if raw == "":
            buckets["(결측)"] += 1
            continue
        try:
            v = int(float(raw))
        except ValueError:
            buckets["(비숫자)"] += 1
            continue
        if v == 0:
            buckets["0"] += 1
        elif v <= 2:
            buckets["1~2"] += 1
        elif v <= 5:
            buckets["3~5"] += 1
        else:
            buckets["6+"] += 1
    print("  usbdNft:")
    for key in ["0", "1~2", "3~5", "6+", "(결측)", "(비숫자)"]:
        if buckets[key]:
            print(f"    {key:<30} {buckets[key]:>7}  {_pct(buckets[key], n)}")


def _pnu_block(rows: list[dict[str, Any]], label: str) -> None:
    """PNU 길이·산 구분·고유 수 블록을 출력한다."""
    n = len(rows)
    lengths = Counter()
    mountain = Counter()
    pnus = set()
    no_pnu = 0
    for r in rows:
        pnu = _text(r.get("ltnoPnu"))
        if not pnu:
            no_pnu += 1
            continue
        pnus.add(pnu)
        lengths[len(pnu)] += 1
        if len(pnu) >= 11:
            mountain[pnu[10]] += 1
        else:
            mountain["(11자리 미만)"] += 1
    print(f"\n[PNU] {label} (n={n})")
    print(f"  고유 ltnoPnu 수: {len(pnus)}")
    print(f"  PNU 없는 행 수: {no_pnu}")
    print("  ltnoPnu 길이 분포:")
    for length, count in sorted(lengths.items()):
        print(f"    {length:>3}자리 {count:>7}  {_pct(count, n)}")
    print("  11번째 글자(1=일반, 2=산) 분포:")
    for key, count in sorted(mountain.items(), key=lambda t: str(t[0])):
        print(f"    {key!s:<14} {count:>7}")


def _region_block(rows: list[dict[str, Any]]) -> None:
    """시군구 상위 15곳을 출력한다."""
    counter: Counter[str] = Counter()
    for r in rows:
        sdnm = _text(r.get("lctnSdnm")) or "(결측)"
        sggnm = _text(r.get("lctnSggnm")) or "(결측)"
        counter[f"{sdnm} {sggnm}"] += 1
    print(f"\n[시군구 상위 15] (n={len(rows)})")
    for value, count in counter.most_common(15):
        print(f"  {value:<24} {count:>7}")


def _dup_block(rows: list[dict[str, Any]], label: str) -> None:
    """(cltrMngNo, pbctCdtnNo) 중복 수를 출력한다."""
    keys = Counter((_text(r.get("cltrMngNo")), _text(r.get("pbctCdtnNo"))) for r in rows)
    dup = sum(c - 1 for c in keys.values() if c > 1)
    print(f"\n[중복] {label}: 건수={len(rows)} 고유쌍={len(keys)} 중복수={dup}")


def _size_block(rows: list[dict[str, Any]]) -> None:
    """항목 바이트 통계를 출력한다."""
    sizes = [
        len(json.dumps(_strip(r), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for r in rows
    ]
    total = sum(sizes)
    avg = total / len(sizes) if sizes else 0
    print(f"\n[크기] 항목 평균 {avg:.1f} 바이트, 전체 {total / (1024 * 1024):.2f} MB (1MB=2^20)")


def _strip(row: dict[str, Any]) -> dict[str, Any]:
    """내부 표시용 키를 뺀 사본을 돌려준다."""
    return {k: v for k, v in row.items() if k != "_sido"}


def _name_block(rows: list[dict[str, Any]]) -> None:
    """onbidCltrNm 표본과 사람 이름 흔적 검사를 출력한다."""
    random.seed(7)
    per_sido = {s: [r for r in rows if r["_sido"] == s] for s in SIDO_ORDER}
    counts = {s: 40 // 3 + (1 if i < 40 % 3 else 0) for i, s in enumerate(SIDO_ORDER)}
    print("\n[onbidCltrNm 표본 40] (random.seed(7), 시도별 14/13/13)")
    for s in SIDO_ORDER:
        pool = [r for r in per_sido[s] if not _missing(r.get("onbidCltrNm"))]
        for r in random.sample(pool, min(counts[s], len(pool))):
            print(f"  [{SIDO_LABEL[s]}] {_text(r.get('onbidCltrNm'))}")

    hits = [r for r in rows if NAME_PATTERN.search(_text(r.get("onbidCltrNm")))]
    print(f"\n[사람 이름 흔적] 정규식 매칭 {len(hits)}건 / {len(rows)}건")
    for r in hits[:10]:
        name = _text(r.get("onbidCltrNm"))
        m = NAME_PATTERN.search(name)
        print(f"  [{SIDO_LABEL[r['_sido']]}] {name}  <- {m.group(0) if m else ''}")


def main() -> int:
    """통계를 출력한다."""
    latest, files = _latest_files()
    print(f"기준 날짜: {latest}")
    for sido, pvct, path in files:
        print(f"  파일: {path.relative_to(ROOT)} (시도={sido}, pvct={pvct})")
    rows = _load(files)

    print("\n" + "=" * 60)
    print("[전체]")
    _dup_block(rows, "전체")
    _fill_block(rows, "전체")
    _pnu_block(rows, "전체")
    _dist_block(rows, "전체")
    _region_block(rows)
    _size_block(rows)
    _name_block(rows)

    for sido in SIDO_ORDER:
        part = [r for r in rows if r["_sido"] == sido]
        print("\n" + "=" * 60)
        print(f"[{SIDO_LABEL[sido]}] {sido}")
        _dup_block(part, SIDO_LABEL[sido])
        _fill_block(part, SIDO_LABEL[sido])
        _pnu_block(part, SIDO_LABEL[sido])
        _dist_block(part, SIDO_LABEL[sido])
        _region_block(part)
    return 0


if __name__ == "__main__":
    sys.exit(main())
