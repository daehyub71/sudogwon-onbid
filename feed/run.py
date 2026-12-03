"""한 번의 실행 — 수집 → 정규화 → 좌표 → 검사 → 기록 → 알림을 조립한다.

실패하거나 검사에 걸리면 피드·변경 기록 파일을 건드리지 않는다.
`run_once` 는 예외를 밖으로 내지 않는다.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from feed import mailer, watch
from feed import onbid_client as oc
from feed.addr_index import DEFAULT_INDEX_PATH, AddrIndex
from feed.check import check_feed
from feed.diff import diff_feeds
from feed.geocode import make_geocoder
from feed.model import Alert, Geo, Item, SizeRecord
from feed.normalize import normalize_all
from feed.publish import (
    append_history,
    build_meta,
    build_rows,
    dump_items,
    read_feed_rows,
    write_feed,
)

KST = timezone(timedelta(hours=9))
MB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class RunPaths:
    """실행이 읽고 쓰는 폴더 묶음.

    Attributes:
        feed_dir: items.json · meta.json 이 있는 폴더.
        history_dir: YYYY-MM.csv · sizes.csv 가 있는 폴더.
        state_dir: alerts_sent.json 이 있는 폴더.
        git_dir: 크기를 잴 .git 폴더.
    """

    feed_dir: Path
    history_dir: Path
    state_dir: Path
    git_dir: Path


@dataclass(frozen=True)
class RunResult:
    """한 번 실행의 결과.

    Attributes:
        ok: 수집·검사가 끝까지 성공했는가.
        published: 피드 파일을 썼는가.
        count: 물건 수(실패면 0).
        change_rows: 변경 기록 줄 수(실패면 0).
        feed_bytes: items.json 바이트 수(실패면 0).
        alerts: 이번 실행의 알림.
        errors: 검사에서 나온 문제 줄들.
        summary: 한 줄 요약. 키·물건 내용은 넣지 않는다.
    """

    ok: bool
    published: bool
    count: int
    change_rows: int
    feed_bytes: int
    alerts: tuple[Alert, ...]
    errors: tuple[str, ...]
    summary: str


Geocoder = Callable[[Sequence[Item]], Mapping[str, Geo]]
Sender = Callable[[Sequence[Alert], bool], bool]


def no_geocoder(items: Sequence[Item]) -> Mapping[str, Geo]:
    """좌표를 붙이지 않는다(M2 전 자리표시). 모든 물건이 none 이 된다.

    Args:
        items: 정규화된 물건 목록.

    Returns:
        빈 매핑.
    """
    del items
    return {}


def _now_kst() -> datetime:
    """현재 시각(KST)."""
    return datetime.now(KST)


def _safe_dir_size(path: Path) -> int:
    """폴더 크기를 잰다. 재다 실패하면 0 으로 본다."""
    try:
        return watch.dir_size(path)
    except Exception:  # noqa: BLE001 — 크기 재기 실패가 실행을 막지 않는다
        return 0


def _read_or_none(path: Path) -> bytes | None:
    """파일 바이트를 읽는다. 파일이 없거나 파일이 아니면 None."""
    if path.is_file() and not path.is_symlink():
        return path.read_bytes()
    return None


def _restore_export(before: Mapping[Path, bytes | None]) -> None:
    """내보내기 전 바이트로 되돌린다. 없던 파일은 지운다. 되돌리기 오류는 삼킨다."""
    for path, original in before.items():
        try:
            if original is None:
                if path.is_file() and not path.is_symlink():
                    path.unlink()
                continue
            tmp = path.with_name(f".{path.name}.restore.tmp")
            tmp.write_bytes(original)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except OSError:
            pass


def _failure(
    paths: RunPaths,
    sizes_path: Path,
    today: str,
    sender: Sender,
    alert: Alert,
    errors: tuple[str, ...] = (),
) -> RunResult:
    """실패 한 건을 기록하고 알림을 보낸 뒤 결과를 돌려준다."""
    record = SizeRecord(today, 0, 0, 0, _safe_dir_size(paths.git_dir), False)
    _safe_append_size(sizes_path, record)
    alerts = (alert,)
    _safe_send(sender, alerts, False)
    return RunResult(
        ok=False,
        published=False,
        count=0,
        change_rows=0,
        feed_bytes=0,
        alerts=alerts,
        errors=errors,
        summary=f"FAIL {today} {alert.message}",
    )


def _safe_append_size(path: Path, record: SizeRecord) -> None:
    """크기 기록을 남긴다. 기록 실패가 실행을 막지 않게 예외를 삼킨다."""
    try:
        watch.append_size(path, record)
    except Exception:  # noqa: BLE001 — 기록 실패는 실행 결과를 바꾸지 않는다
        pass


def _safe_send(sender: Sender, alerts: Sequence[Alert], published: bool) -> None:
    """알림을 보낸다. sender 의 예외는 삼킨다."""
    if not alerts:
        return
    try:
        sender(alerts, published)
    except Exception:  # noqa: BLE001 — 메일 실패가 수집을 막지 않는다
        pass


def run_once(
    fetch_raw: Callable[[], list[dict[str, Any]]],
    geocoder: Geocoder,
    paths: RunPaths,
    today: str,
    generated_at: str,
    sender: Sender,
    *,
    addr_db_month: str | None = None,
) -> RunResult:
    """수집부터 알림까지 한 번 돌린다. 예외를 밖으로 내지 않는다.

    Args:
        fetch_raw: 온비드 원본 목록을 돌려주는 함수.
        geocoder: 물건 목록에 좌표를 붙이는 함수.
        paths: 실행 경로 묶음.
        today: 실행 날짜(YYYY-MM-DD, KST).
        generated_at: meta.json 에 적을 생성 시각(ISO 8601).
        sender: (알림들, 피드를 내보냈는가) 를 받아 메일을 보내는 함수.
        addr_db_month: 주소 DB 기준 달(없으면 None).

    Returns:
        실행 결과.
    """
    sizes_path = paths.history_dir / "sizes.csv"
    try:
        try:
            raws = fetch_raw()
        except Exception as exc:  # noqa: BLE001 — 메시지 원문은 싣지 않는다
            return _failure(
                paths,
                sizes_path,
                today,
                sender,
                Alert("collect_failed", f"수집 실패: {type(exc).__name__}"),
            )

        try:
            items = normalize_all(raws)
        except Exception as exc:  # noqa: BLE001
            return _failure(
                paths,
                sizes_path,
                today,
                sender,
                Alert("normalize_failed", f"정규화 실패: {type(exc).__name__}"),
            )

        prev_rows = read_feed_rows(paths.feed_dir)
        geos = geocoder(items)
        rows = build_rows(items, geos, prev_rows, today)

        problems = check_feed(rows, len(prev_rows) if prev_rows is not None else None)
        if problems:
            first = problems[0]
            return _failure(
                paths,
                sizes_path,
                today,
                sender,
                Alert("check_failed", f"검사 실패 {len(problems)}건: {first}"),
                tuple(problems),
            )

        items_bytes = dump_items(rows)
        changes = diff_feeds(prev_rows, rows, today)
        cur = SizeRecord(
            today,
            len(rows),
            len(items_bytes),
            len(changes),
            _safe_dir_size(paths.git_dir),
            True,
        )
        alerts = watch.judge(watch.read_sizes(sizes_path), cur)

        if any(a.cause == "feed_limit" for a in alerts):
            published = False
            summary = f"SKIP {today} 피드 한도 초과 — 내보내지 않음 · 물건 {len(rows)}건"
        else:
            export_files = [paths.feed_dir / "items.json", paths.feed_dir / "meta.json"]
            export_files += [
                paths.history_dir / f"{month}.csv"
                for month in sorted({c.date[:7] for c in changes})
            ]
            before = {path: _read_or_none(path) for path in export_files}
            try:
                write_feed(
                    paths.feed_dir, items_bytes, build_meta(rows, generated_at, addr_db_month)
                )
                append_history(paths.history_dir, changes)
            except Exception as exc:  # noqa: BLE001 — 피드와 기록은 전부 되거나 전부 안 된다
                _restore_export(before)
                return _failure(
                    paths,
                    sizes_path,
                    today,
                    sender,
                    Alert("publish_failed", f"내보내기 실패: {type(exc).__name__}"),
                )
            published = True
            summary = (
                f"OK {today} 물건 {len(rows)}건 · 변경 {len(changes)}줄 · "
                f"피드 {len(items_bytes) / MB:.1f}MB · 알림 {len(alerts)}건"
            )

        record = SizeRecord(
            today,
            len(rows),
            len(items_bytes),
            len(changes),
            cur.git_bytes,
            published,
        )
        _safe_append_size(sizes_path, record)
        _safe_send(sender, alerts, published)
        return RunResult(
            ok=True,
            published=published,
            count=len(rows),
            change_rows=len(changes),
            feed_bytes=len(items_bytes),
            alerts=tuple(alerts),
            errors=(),
            summary=summary,
        )
    except Exception as exc:  # noqa: BLE001 — run_once 는 예외를 밖으로 내지 않는다
        return _failure(
            paths,
            sizes_path,
            today,
            sender,
            Alert("run_failed", f"실행 실패: {type(exc).__name__}"),
        )


def load_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE 줄을 읽는다. 빈 줄·# 주석은 무시하고 값의 양끝 따옴표는 벗긴다.

    Args:
        path: .env 파일 경로. 없으면 빈 매핑.

    Returns:
        키와 값의 매핑.
    """
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def _load_raw_dir(folder: Path) -> list[dict[str, Any]]:
    """폴더의 onbid_*.json 목록 파일들을 합쳐 원본 목록으로 돌려준다."""
    merged: list[dict[str, Any]] = []
    for file in sorted(folder.glob("onbid_*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        merged.extend(data)
    return merged


def _open_index(path: Path) -> AddrIndex | None:
    """주소 색인을 연다. 파일이 없거나 SQLite 로 읽을 수 없으면 None.

    Args:
        path: 색인 파일 경로.

    Returns:
        읽을 수 있는 색인 조회기, 또는 None.
    """
    if not path.is_file():
        return None
    index: AddrIndex | None = None
    try:
        index = AddrIndex(path)
        index.month()
    except sqlite3.Error:
        if index is not None:
            index.close()
        return None
    return index


def main(argv: Sequence[str] | None = None) -> int:
    """명령행 진입점.

    Args:
        argv: 인자 목록(없으면 sys.argv 를 쓴다).

    Returns:
        성공이면 0, 실패면 1.
    """
    import argparse

    parser = argparse.ArgumentParser(description="온비드 공매 물건 피드를 한 번 갱신한다.")
    parser.add_argument("--from-raw", type=Path, default=None, help="원본 폴더(API 호출 없음)")
    parser.add_argument("--out-root", type=Path, default=ROOT, help="출력 루트(기본: 저장소 루트)")
    parser.add_argument("--no-mail", action="store_true", help="메일을 보내지 않는다")
    parser.add_argument("--today", default=None, help="실행 날짜 YYYY-MM-DD(기본: KST 오늘)")
    parser.add_argument(
        "--addr-index",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help="주소 색인 SQLite(기본: ~/.cache/sudogwon-onbid/addr_index.sqlite)",
    )
    args = parser.parse_args(argv)

    now = _now_kst()
    today = args.today or now.date().isoformat()
    generated_at = now.replace(microsecond=0).isoformat()

    env: dict[str, str] = {**load_env_file(ROOT / ".env"), **dict(os.environ)}
    out_root: Path = args.out_root
    paths = RunPaths(
        feed_dir=out_root / "data" / "feed",
        history_dir=out_root / "history",
        state_dir=out_root / "data" / "state",
        git_dir=ROOT / ".git",
    )

    if args.from_raw is not None:
        from_raw: Path = args.from_raw

        def fetch() -> list[dict[str, Any]]:
            return _load_raw_dir(from_raw)

    else:

        def fetch() -> list[dict[str, Any]]:
            return oc.fetch_all(oc.http_fetch, oc.load_service_key(env))

    def sender(alerts: Sequence[Alert], published: bool) -> bool:
        if args.no_mail:
            return False
        return mailer.send_alerts(
            alerts, env, paths.state_dir / "alerts_sent.json", today, published
        )

    index = _open_index(args.addr_index)
    if index is None:
        # 피드는 내지 않는다 — 알림만 보내고 실패로 끝낸다
        print("주소 색인이 없다 — python -m feed.addr_index build <주소DB 폴더> <YYYY-MM>")
        missing = Alert(
            "addr_index_missing",
            "주소 색인이 없어 실행하지 않았다: python -m feed.addr_index build …",
        )
        _safe_send(sender, (missing,), False)
        return 1
    with index:
        result = run_once(
            fetch,
            make_geocoder(index),
            paths,
            today,
            generated_at,
            sender,
            addr_db_month=index.month(),
        )
    print(result.summary)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
