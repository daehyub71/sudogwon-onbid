"""T0-4 지번 맞춤률 표본 측정 — 주소 DB(저장소 밖)로 물건 20,901건이 어느 단계에서 맞는지 센다.

사용: venv/bin/python scripts/m0_match.py [주소DB 폴더] [원본 폴더]
주소 값은 출력하지 않고 건수만 낸다(공개 저장소 — 주소 DB 줄을 남기지 않는다).
"""
from __future__ import annotations

import collections
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from feed.model import Item  # noqa: E402
from feed.normalize import normalize_all  # noqa: E402
from feed.run import _load_raw_dir  # noqa: E402

SIDO_FILES = ("seoul", "gyunggi", "incheon")


def load_index(folder: Path) -> tuple[dict, dict, dict, dict]:
    """색인 4개: 지번 → 건물관리번호 · 건물 → 좌표 유무 · 이름 → 법정동코드 · 도로명 → 건물."""
    lot2b: dict[tuple[str, bool, int, int], set[str]] = collections.defaultdict(set)
    name2codes: dict[tuple[str, str, str], set[str]] = collections.defaultdict(set)
    for s in SIDO_FILES:
        with open(folder / f"match_jibun_{s}.txt", encoding="cp949") as h:
            for line in h:
                c = line.rstrip("\r\n").split("|")
                code, sido, sgg, emd = c[0], c[1], c[2], c[3]
                lot2b[(code, c[5] == "1", int(c[6] or 0), int(c[7] or 0))].add(c[18])
                name2codes[(sido, sgg, emd)].add(code)
    b2xy: dict[str, bool] = {}
    road2b: dict[tuple[str, str, int, int], set[str]] = collections.defaultdict(set)
    for s in SIDO_FILES:
        with open(folder / f"match_build_{s}.txt", encoding="cp949") as h:
            for line in h:
                c = line.rstrip("\r\n").split("|")
                b2xy[c[10]] = bool(c[23].strip() and c[24].strip())
                road2b[(c[1], c[5], int(c[7] or 0), int(c[8] or 0))].add(c[10])
    return lot2b, b2xy, name2codes, road2b


def classify(it: Item, lot2b: dict, b2xy: dict, name2codes: dict, road2b: dict) -> str:
    """사다리 단계 이름 하나를 돌려준다."""
    if it.lot is not None:
        lot = it.lot
        key = (it.sido, it.sigungu, it.emd or "")
        codes = {lot.emd_code} if lot.emd_code else name2codes.get(key, set())
        hits: set[str] = set()
        for cd in codes:
            hits |= lot2b.get((cd, lot.san, lot.bon, lot.bu), set())
        if hits:
            ok = any(b2xy.get(b, False) for b in hits)
            return f"{lot.source}:건물" if ok else f"{lot.source}:건물(좌표 없음)"
        if not codes:
            step = f"{lot.source}:읍면동 이름 못 찾음"
        else:
            step = f"{lot.source}:지번에 건물 없음"
    else:
        step = "지번 없음"
    if it.road is not None:
        hits = road2b.get((it.sido, it.road.road, it.road.bon, it.road.bu), set())
        if hits:
            return step + " → 도로명:건물"
        return step + " → 도로명:못 찾음"
    return step


def main() -> int:
    default = os.path.expanduser("~/.cache/sudogwon-onbid/juso/x")
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else default)
    raw = Path(sys.argv[2] if len(sys.argv) > 2 else "data/raw")
    items = normalize_all(_load_raw_dir(raw))
    lot2b, b2xy, name2codes, road2b = load_index(folder)
    cnt: collections.Counter[str] = collections.Counter()
    by_prpt: collections.Counter[tuple[str, str]] = collections.Counter()
    for it in items:
        k = classify(it, lot2b, b2xy, name2codes, road2b)
        cnt[k] += 1
        building = k.endswith(":건물") and "좌표 없음" not in k
        by_prpt[(it.use or "-", "건물" if building else "못 찾음")] += 1
    n = len(items)
    print(f"물건 {n}건")
    for k, v in cnt.most_common():
        print(f"  {v:6d}  {v / n * 100:5.1f}%  {k}")
    good = sum(v for k, v in cnt.items() if k.endswith(":건물") and "좌표 없음" not in k)
    print(f"건물 좌표 찾음 {good}건 {good / n * 100:.1f}%")
    print("용도별(못 찾음 많은 순, 상위 12)")
    uses = {u for u, _ in by_prpt}
    rows = sorted(uses, key=lambda u: -by_prpt[(u, "못 찾음")])[:12]
    for u in rows:
        a, b = by_prpt[(u, "건물")], by_prpt[(u, "못 찾음")]
        print(f"  {u}: 건물 {a} · 못 찾음 {b} ({b / (a + b) * 100:.0f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
