"""feed/run.py 테스트 — 수집·정규화·검사·기록·알림을 한 번 돌리는 조립 계층.

실제 온비드 API 와 메일은 쓰지 않는다. 파일은 pytest tmp_path 안에만 쓴다.
"""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
from typing import Any

import pytest

from feed import watch
from feed.addr_index import build_index
from feed.model import Alert
from feed.run import RunPaths, load_env_file, main, no_geocoder, run_once

TODAY = "2026-11-30"
NEXT_DAY = "2026-12-01"
GEN_AT = "2026-11-30T09:00:00+09:00"
GEN_AT_2 = "2026-11-30T18:00:00+09:00"
BASE_NAMES = ["basic", "date_normal", "min_private", "pnu_san", "road_only", "pvct_yes"]
FAKE_KEY = "FAKEKEY123"


def raw_list(fx: dict[str, dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    """픽스처 사례 이름 목록을 원본 dict 목록으로 복사해 돌려준다."""
    return [copy.deepcopy(fx[name]) for name in names]


def ten_raws(fx: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """기본 6건에 가상 관리번호 4건을 더해 10건을 만든다."""
    raws = raw_list(fx, BASE_NAMES)
    for i in range(4):
        extra = copy.deepcopy(fx["basic"])
        extra["cltrMngNo"] = f"2026-9999-00000{i}"
        raws.append(extra)
    return raws


def make_paths(root: Path) -> RunPaths:
    """임시 폴더 아래의 실행 경로 묶음을 만든다."""
    return RunPaths(
        feed_dir=root / "data" / "feed",
        history_dir=root / "history",
        state_dir=root / "data" / "state",
        git_dir=root / "no-git",
    )


class Recorder:
    """알림을 모아 두는 가짜 sender."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[Alert], bool]] = []

    def __call__(self, alerts: Any, published: bool) -> bool:
        self.calls.append((list(alerts), published))
        return True


def snapshot(paths: RunPaths) -> dict[str, bytes]:
    """피드·변경 기록 파일의 바이트를 모은다(없으면 키가 없다)."""
    out: dict[str, bytes] = {}
    for name in ("items.json", "meta.json"):
        p = paths.feed_dir / name
        if p.exists():
            out[name] = p.read_bytes()
    for p in sorted(paths.history_dir.glob("????-??.csv")):
        out[p.name] = p.read_bytes()
    return out


def sizes_rows(paths: RunPaths) -> list[dict[str, str]]:
    """sizes.csv 를 행 목록으로 읽는다."""
    path = paths.history_dir / "sizes.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_run_first_run_publishes_feed(tmp_path: Path, fx: dict[str, dict[str, Any]]) -> None:
    paths = make_paths(tmp_path)
    sender = Recorder()
    raws = raw_list(fx, BASE_NAMES)

    result = run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT, sender)

    assert result.ok is True
    assert result.published is True
    assert result.count == 6
    assert result.change_rows == 0
    assert result.summary.startswith(f"OK {TODAY} 물건 6건")
    assert (paths.feed_dir / "items.json").exists()
    assert (paths.feed_dir / "meta.json").exists()
    assert not (paths.history_dir / f"{TODAY[:7]}.csv").exists()
    rows = json.loads((paths.feed_dir / "items.json").read_text(encoding="utf-8"))
    assert len(rows) == 6
    assert all(row["geo"] == "none" for row in rows)
    assert len(sizes_rows(paths)) == 1
    assert sizes_rows(paths)[0]["published"] == "1"
    assert sender.calls == []


def test_run_same_input_twice_keeps_feed_bytes(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)
    raws = raw_list(fx, BASE_NAMES)

    run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT, Recorder())
    first = (paths.feed_dir / "items.json").read_bytes()
    result = run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT_2, Recorder())

    assert result.ok is True
    assert (paths.feed_dir / "items.json").read_bytes() == first
    assert not (paths.history_dir / f"{TODAY[:7]}.csv").exists()
    assert len(sizes_rows(paths)) == 2


def test_run_next_day_records_changed_ended_new(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)
    day1 = raw_list(fx, BASE_NAMES)
    run_once(lambda: day1, no_geocoder, paths, TODAY, GEN_AT, Recorder())
    seen_before = {
        row["id"]: row["seen"]
        for row in json.loads((paths.feed_dir / "items.json").read_text(encoding="utf-8"))
    }

    day2 = raw_list(fx, [n for n in BASE_NAMES if n != "road_only"] + ["name_lot"])
    for raw in day2:
        if raw["cltrMngNo"] == fx["min_private"]["cltrMngNo"]:
            raw["lowstBidPrcIndctCont"] = "1234500000"
    result = run_once(lambda: day2, no_geocoder, paths, NEXT_DAY, GEN_AT, Recorder())

    assert result.ok is True
    assert result.published is True
    with (paths.history_dir / f"{NEXT_DAY[:7]}.csv").open(encoding="utf-8", newline="") as handle:
        changes = list(csv.DictReader(handle))
    kinds = sorted(row["kind"] for row in changes)
    assert kinds == ["changed", "ended", "new"]
    assert result.change_rows == 3

    rows = {r["id"]: r for r in json.loads((paths.feed_dir / "items.json").read_text("utf-8"))}
    for item_id, seen in seen_before.items():
        if item_id in rows:
            assert rows[item_id]["seen"] == seen
    new_ids = [row["id"] for row in changes if row["kind"] == "new"]
    assert rows[new_ids[0]]["seen"] == NEXT_DAY


def test_run_collect_failure_keeps_files(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)
    raws = raw_list(fx, BASE_NAMES)
    run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT, Recorder())
    before = snapshot(paths)

    def broken() -> list[dict[str, Any]]:
        raise RuntimeError(f"serviceKey={FAKE_KEY} 응답 실패")

    sender = Recorder()
    result = run_once(broken, no_geocoder, paths, NEXT_DAY, GEN_AT, sender)

    assert result.ok is False
    assert result.published is False
    assert snapshot(paths) == before
    assert [a.cause for a in result.alerts] == ["collect_failed"]
    assert FAKE_KEY not in result.alerts[0].message
    assert FAKE_KEY not in result.summary
    assert all(FAKE_KEY not in line for line in result.errors)
    assert sender.calls and sender.calls[0][1] is False
    last = sizes_rows(paths)[-1]
    assert last["published"] == "0"
    assert last["count"] == "0"


def test_run_collect_failure_without_prior_feed_writes_nothing(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)

    def broken() -> list[dict[str, Any]]:
        raise ConnectionError("network")

    result = run_once(broken, no_geocoder, paths, TODAY, GEN_AT, Recorder())

    assert result.ok is False
    assert not (paths.feed_dir / "items.json").exists()
    assert not (paths.feed_dir / "meta.json").exists()
    assert result.summary.startswith(f"FAIL {TODAY}")


def test_run_count_drop_fails_check(tmp_path: Path, fx: dict[str, dict[str, Any]]) -> None:
    paths = make_paths(tmp_path)
    run_once(lambda: ten_raws(fx), no_geocoder, paths, TODAY, GEN_AT, Recorder())
    before = snapshot(paths)

    sender = Recorder()
    result = run_once(
        lambda: raw_list(fx, BASE_NAMES), no_geocoder, paths, NEXT_DAY, GEN_AT, sender
    )

    assert result.ok is False
    assert result.errors
    assert [a.cause for a in result.alerts] == ["check_failed"]
    assert snapshot(paths) == before


def test_run_normalize_failure_keeps_files(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)
    run_once(lambda: raw_list(fx, BASE_NAMES), no_geocoder, paths, TODAY, GEN_AT, Recorder())
    before = snapshot(paths)

    broken = raw_list(fx, BASE_NAMES)
    broken[0]["cltrMngNo"] = None
    result = run_once(lambda: broken, no_geocoder, paths, NEXT_DAY, GEN_AT, Recorder())

    assert result.ok is False
    assert [a.cause for a in result.alerts] == ["normalize_failed"]
    assert snapshot(paths) == before


def test_run_feed_limit_skips_publish(
    tmp_path: Path, fx: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = make_paths(tmp_path)
    run_once(lambda: raw_list(fx, BASE_NAMES), no_geocoder, paths, TODAY, GEN_AT, Recorder())
    before = snapshot(paths)

    monkeypatch.setattr(
        watch, "judge", lambda history, cur, **kw: [Alert("feed_limit", "한도 초과")]
    )
    changed = raw_list(fx, BASE_NAMES)
    changed[0]["lowstBidPrcIndctCont"] = "1111100000"
    sender = Recorder()
    result = run_once(lambda: changed, no_geocoder, paths, NEXT_DAY, GEN_AT, sender)

    assert result.ok is True
    assert result.published is False
    assert result.summary.startswith("SKIP")
    assert snapshot(paths) == before
    assert sender.calls[0][1] is False


def test_run_sender_exception_does_not_escape(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)

    def broken() -> list[dict[str, Any]]:
        raise ValueError("boom")

    def bad_sender(alerts: Any, published: bool) -> bool:
        raise RuntimeError("메일 서버 오류")

    result = run_once(broken, no_geocoder, paths, TODAY, GEN_AT, bad_sender)

    assert result.ok is False
    assert result.alerts


def test_run_no_alerts_does_not_call_sender(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    paths = make_paths(tmp_path)
    sender = Recorder()

    result = run_once(
        lambda: raw_list(fx, BASE_NAMES), no_geocoder, paths, TODAY, GEN_AT, sender
    )

    assert result.ok is True
    assert result.alerts == ()
    assert sender.calls == []


def test_run_load_env_file_parses_lines(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# 주석 줄\n\n  \nA=1\nB=\"two words\"\nC='x'\nD=a=b\nE\n",
        encoding="utf-8",
    )

    assert load_env_file(env_file) == {"A": "1", "B": "two words", "C": "x", "D": "a=b"}


def test_run_load_env_file_missing_returns_empty(tmp_path: Path) -> None:
    assert load_env_file(tmp_path / "none.env") == {}


def test_run_main_from_raw_publishes_without_api(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "onbid_test_n_20261130.json").write_text(
        json.dumps(raw_list(fx, BASE_NAMES), ensure_ascii=False), encoding="utf-8"
    )
    out_root = tmp_path / "out"

    code = main(
        [
            "--from-raw",
            str(raw_dir),
            "--out-root",
            str(out_root),
            "--no-mail",
            "--today",
            TODAY,
            "--addr-index",
            str(_empty_index(tmp_path)),
        ]
    )

    assert code == 0
    assert (out_root / "data" / "feed" / "items.json").exists()


def test_run_export_failure_restores_feed_bytes(
    tmp_path: Path, fx: dict[str, dict[str, Any]]
) -> None:
    """변경 기록 쓰기가 실패하면 피드 파일을 직전 바이트로 되돌리고 실패로 끝낸다."""
    paths = make_paths(tmp_path)
    day1 = raw_list(fx, BASE_NAMES)
    assert run_once(lambda: day1, no_geocoder, paths, TODAY, GEN_AT, Recorder()).ok is True
    before_items = (paths.feed_dir / "items.json").read_bytes()
    before_meta = (paths.feed_dir / "meta.json").read_bytes()

    (paths.history_dir / f"{NEXT_DAY[:7]}.csv").mkdir(parents=True)
    day2 = raw_list(fx, [n for n in BASE_NAMES if n != "road_only"] + ["name_lot"])
    sender = Recorder()
    result = run_once(lambda: day2, no_geocoder, paths, NEXT_DAY, GEN_AT_2, sender)

    assert result.ok is False
    assert result.published is False
    assert (paths.feed_dir / "items.json").read_bytes() == before_items
    assert (paths.feed_dir / "meta.json").read_bytes() == before_meta
    assert [a.cause for a in result.alerts] == ["publish_failed"]
    assert sender.calls and sender.calls[0][0][0].cause == "publish_failed"
    assert sizes_rows(paths)[-1]["published"] == "0"


def test_run_export_failure_on_first_run_writes_no_feed(
    tmp_path: Path, fx: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """피드가 없던 첫 실행에서 내보내기가 실패하면 items.json·meta.json 을 남기지 않는다."""
    import feed.run as run_mod

    def broken_history(history_dir: Path, changes: Any) -> int:
        raise OSError("기록 쓰기 모의 실패")

    monkeypatch.setattr(run_mod, "append_history", broken_history)
    paths = make_paths(tmp_path)
    raws = raw_list(fx, BASE_NAMES)
    result = run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT, Recorder())

    assert result.ok is False
    assert result.published is False
    assert not (paths.feed_dir / "items.json").exists()
    assert not (paths.feed_dir / "meta.json").exists()
    assert [a.cause for a in result.alerts] == ["publish_failed"]


def test_run_dir_size_error_is_treated_as_zero(
    tmp_path: Path, fx: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """크기를 재다 실패해도 run_once 는 예외를 내지 않고 0 으로 보고 성공한다."""

    def broken_size(path: Path) -> int:
        raise FileNotFoundError("크기 재기 모의 실패")

    monkeypatch.setattr(watch, "dir_size", broken_size)
    paths = make_paths(tmp_path)
    raws = raw_list(fx, BASE_NAMES)
    result = run_once(lambda: raws, no_geocoder, paths, TODAY, GEN_AT, Recorder())

    assert result.ok is True
    assert result.published is True
    assert sizes_rows(paths)[-1]["git_bytes"] == "0"


def _empty_index(tmp_path: Path) -> Path:
    """빈 원본으로 만든 색인 — 실제 주소 DB 에 기대지 않는다."""
    src = tmp_path / "juso"
    src.mkdir(exist_ok=True)
    for name in ("seoul", "gyunggi", "incheon"):
        (src / f"match_build_{name}.txt").write_bytes(b"")
        (src / f"match_jibun_{name}.txt").write_bytes(b"")
    out = tmp_path / "addr_index.sqlite"
    build_index(src, out, "2026-10")
    return out


def _capture_alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Alert, ...]]:
    """메일 발송을 가로채 보낸 알림 묶음을 모은다(실제 메일은 보내지 않는다)."""
    import feed.mailer as mailer_mod

    sent: list[tuple[Alert, ...]] = []

    def fake_send(alerts: Any, env: Any, state: Any, today: Any, published: Any) -> bool:
        sent.append(tuple(alerts))
        return True

    monkeypatch.setattr(mailer_mod, "send_alerts", fake_send)
    return sent


def test_run_main_without_addr_index_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _capture_alerts(monkeypatch)
    out_root = tmp_path / "out"
    code = main(
        [
            "--from-raw",
            str(tmp_path),
            "--out-root",
            str(out_root),
            "--today",
            TODAY,
            "--addr-index",
            str(tmp_path / "missing.sqlite"),
        ]
    )

    assert code == 1
    assert "주소 색인이 없다" in capsys.readouterr().out
    assert not (out_root / "data" / "feed" / "items.json").exists()
    assert len(sent) == 1
    assert len(sent[0]) == 1
    assert sent[0][0].cause == "addr_index_missing"
    assert "python -m feed.addr_index build" in sent[0][0].message


def test_run_main_unreadable_addr_index_alerts_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 색인 자리에 SQLite 가 아닌 파일이 있으면 열 수 없는 것으로 보고 같은 알림을 보낸다
    sent = _capture_alerts(monkeypatch)
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"not a sqlite database at all" * 10)
    code = main(
        [
            "--from-raw",
            str(tmp_path),
            "--out-root",
            str(tmp_path / "out"),
            "--today",
            TODAY,
            "--addr-index",
            str(bad),
        ]
    )

    assert code == 1
    assert len(sent) == 1
    assert sent[0][0].cause == "addr_index_missing"


def test_run_main_addr_index_alert_mail_failure_does_not_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 메일이 실패해도 실행은 1로 끝날 뿐 예외로 죽지 않는다
    import feed.mailer as mailer_mod

    def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("smtp down")

    monkeypatch.setattr(mailer_mod, "send_alerts", broken)
    code = main(
        [
            "--from-raw",
            str(tmp_path),
            "--out-root",
            str(tmp_path / "out"),
            "--today",
            TODAY,
            "--addr-index",
            str(tmp_path / "missing.sqlite"),
        ]
    )
    assert code == 1
