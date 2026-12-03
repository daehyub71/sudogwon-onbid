"""피드 파일(items.json·meta.json)과 변경 기록(history) 만들기·쓰기.

모든 출력은 같은 입력이면 같은 바이트가 되도록 정렬·직렬화한다.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from feed.model import FEED_KEYS, SCHEMA_VERSION, Change, Geo, Item

GEO_LEVELS: tuple[str, ...] = ("building", "approx", "none")
HISTORY_HEADER: tuple[str, ...] = ("date", "kind", "id", "field", "old", "new")


def to_feed_row(item: Item, geo: Geo, seen: str) -> dict[str, Any]:
    """물건 한 건을 피드 한 줄(짧은 열 이름)로 바꾼다.

    값이 None 인 열은 넣지 않고, 남은 열은 FEED_KEYS 순서를 따른다.
    geo 수준이 none 이면 좌표를 넣지 않는다.

    Args:
        item: 정규화된 물건.
        geo: 좌표 붙이기 결과.
        seen: 처음 본 날짜(YYYY-MM-DD).

    Returns:
        열 이름을 키로 하는 dict.
    """
    coords: dict[str, Any] = {}
    if geo.level != "none":
        coords = {
            "lat": None if geo.lat is None else round(geo.lat, 5),
            "lng": None if geo.lng is None else round(geo.lng, 5),
        }
    values: dict[str, Any] = {
        "id": item.item_id,
        "nm": item.name,
        "sd": item.sido,
        "sgg": item.sigungu,
        "emd": item.emd,
        **coords,
        "geo": geo.level,
        "use": item.use,
        "prpt": item.prpt,
        "apr": item.appraisal,
        "min": item.min_bid,
        "mint": item.min_bid_text,
        "rate": item.rate,
        "fail": item.fail_count,
        "stat": item.status,
        "bs": item.bid_start,
        "be": item.bid_end,
        "pv": item.private_ok,
        "bat": True if item.batch else None,
        "url": item.url,
        "seen": seen,
    }
    return {key: values[key] for key in FEED_KEYS if values.get(key) is not None}


def build_rows(
    items: Sequence[Item],
    geos: Mapping[str, Geo],
    prev_rows: Sequence[Mapping[str, Any]] | None,
    today: str,
) -> list[dict[str, Any]]:
    """물건 목록을 피드 행 목록으로 만든다.

    seen 은 이전 피드에 같은 id 가 있으면 그 값을 잇고, 없으면 today 를 쓴다.

    Args:
        items: 정규화된 물건 목록.
        geos: 물건 id 별 좌표 붙이기 결과. 없는 물건은 geo none.
        prev_rows: 직전 피드 행 목록(없으면 None).
        today: 오늘 날짜(YYYY-MM-DD).

    Returns:
        id 오름차순으로 정렬된 피드 행 목록.
    """
    prev_seen: dict[str, str] = {}
    for row in prev_rows or []:
        if "id" in row and "seen" in row:
            prev_seen[str(row["id"])] = str(row["seen"])

    rows = [
        to_feed_row(
            item,
            geos.get(item.item_id, Geo(None, None, "none")),
            prev_seen.get(item.item_id, today),
        )
        for item in items
    ]
    return sorted(rows, key=lambda row: row["id"])


def dump_items(rows: Sequence[Mapping[str, Any]]) -> bytes:
    """피드 행 목록을 한 물건당 한 줄인 JSON 배열 바이트로 만든다.

    Args:
        rows: 피드 행 목록.

    Returns:
        UTF-8 바이트. 같은 입력이면 같은 바이트다.
    """
    if not rows:
        return b"[\n]\n"
    lines = [
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows
    ]
    body = ",\n".join(lines)
    return f"[\n{body}\n]\n".encode()


def build_meta(
    rows: Sequence[Mapping[str, Any]],
    generated_at: str,
    addr_db_month: str | None,
) -> dict[str, Any]:
    """meta.json 내용을 만든다.

    Args:
        rows: 피드 행 목록.
        generated_at: 생성 시각(ISO 8601).
        addr_db_month: 행정안전부 주소 DB 기준 월(없으면 None).

    Returns:
        meta 사전. 시도별 건수는 이름순, 좌표 수준 세 가지는 항상 싣는다.
    """
    sido_counts = Counter(str(row.get("sd", "")) for row in rows)
    geo_counts = Counter(str(row.get("geo", "none")) for row in rows)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "count": len(rows),
        "counts": {
            "sd": {name: sido_counts[name] for name in sorted(sido_counts)},
            "geo": {level: geo_counts.get(level, 0) for level in GEO_LEVELS},
        },
        "sources": [
            {
                "name": "한국자산관리공사 온비드",
                "via": "공공데이터포털 온비드 부동산 물건목록 조회서비스",
            },
            {
                "name": "행정안전부 주소정보",
                "via": "주소기반산업지원서비스 내비게이션용DB",
                "month": addr_db_month,
            },
        ],
        "notes": {"rate": "최저가율 = 최저입찰가 ÷ 감정가"},
    }


def write_feed(out_dir: Path, items_bytes: bytes, meta: Mapping[str, Any]) -> None:
    """items.json 과 meta.json 을 임시 파일에 쓴 뒤 os.replace 로 바꿔 끼운다.

    중간에 실패하면 기존 파일은 그대로 두고, 임시 파일은 지운다.

    Args:
        out_dir: 피드 폴더(없으면 만든다).
        items_bytes: items.json 내용.
        meta: meta.json 내용.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_bytes = (
        json.dumps(meta, indent=1, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    targets = {"items.json": items_bytes, "meta.json": meta_bytes}

    temps: list[tuple[str, str]] = []
    replaced: list[str] = []
    originals: dict[str, bytes | None] = {}
    try:
        for name, data in targets.items():
            fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=f".{name}.", suffix=".tmp")
            temps.append((tmp_path, name))
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.chmod(tmp_path, 0o644)
        for name in targets:
            originals[name] = _read_or_none(out_dir / name)
        for tmp_path, name in temps:
            os.replace(tmp_path, out_dir / name)
            replaced.append(name)
    except BaseException:
        _restore_files(out_dir, originals, replaced)
        raise
    finally:
        for tmp_path, _ in temps:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)


def _read_or_none(path: Path) -> bytes | None:
    """파일 바이트를 읽는다. 파일이 없거나 파일이 아니면 None.

    Args:
        path: 읽을 경로.

    Returns:
        바이트, 또는 None.
    """
    if path.is_file() and not path.is_symlink():
        return path.read_bytes()
    return None


def _restore_files(
    out_dir: Path,
    originals: Mapping[str, bytes | None],
    names: Sequence[str],
) -> None:
    """이미 바꿔 끼운 파일을 원래 바이트로 되돌린다. 없던 파일은 지운다.

    되돌리는 중 생긴 오류는 삼켜서, 원래 예외가 가려지지 않게 한다.

    Args:
        out_dir: 피드 폴더.
        originals: 파일 이름별 원래 바이트(없었으면 None).
        names: 바꿔 끼운 파일 이름 목록.
    """
    for name in names:
        original = originals.get(name)
        target = out_dir / name
        try:
            if original is None:
                if target.is_file() and not target.is_symlink():
                    target.unlink()
                continue
            fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=f".{name}.", suffix=".tmp")
            with os.fdopen(fd, "wb") as handle:
                handle.write(original)
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, target)
        except OSError:
            pass


def read_feed_rows(out_dir: Path) -> list[dict[str, Any]] | None:
    """items.json 을 읽어 피드 행 목록으로 돌려준다.

    Args:
        out_dir: 피드 폴더.

    Returns:
        파일이 없으면 None, 있으면 행 목록.
    """
    path = out_dir / "items.json"
    if not path.exists():
        return None
    loaded: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def append_history(history_dir: Path, changes: Sequence[Change]) -> int:
    """변경 기록을 달별 CSV(YYYY-MM.csv)에 덧붙인다.

    변경이 없으면 아무 파일도 만들지 않는다. 새 파일이면 머리줄을 먼저 쓴다.

    Args:
        history_dir: 기록 폴더.
        changes: 이번 실행의 변경 목록.

    Returns:
        쓴 줄 수(머리줄 제외).
    """
    if not changes:
        return 0
    by_month: dict[str, list[Change]] = {}
    for change in changes:
        by_month.setdefault(change.date[:7], []).append(change)

    history_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for month, month_changes in sorted(by_month.items()):
        path = history_dir / f"{month}.csv"
        is_new = not path.exists()
        with path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            if is_new:
                writer.writerow(HISTORY_HEADER)
            for change in month_changes:
                writer.writerow(
                    (change.date, change.kind, change.id, change.field, change.old, change.new)
                )
                written += 1
    return written
