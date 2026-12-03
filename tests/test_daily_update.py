"""scripts/daily_update.sh · scripts/install_launchd.sh 시험.

임시 원격(bare) · 작업 저장소 · 가짜 RUN_CMD 로 돌린다. launchctl 은 실행하지 않는다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "daily_update.sh"
INSTALL = ROOT / "scripts" / "install_launchd.sh"
PLIST = ROOT / "scripts" / "launchd" / "com.sudogwon-onbid.daily.plist"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "tester",
    "GIT_AUTHOR_EMAIL": "tester@example.invalid",
    "GIT_COMMITTER_NAME": "tester",
    "GIT_COMMITTER_EMAIL": "tester@example.invalid",
}

# 가짜 feed.run — data/feed 두 파일과 history 한 줄을 쓴다. 실패 시뮬레이션은 FAKE_FAIL=1.
FAKE_RUN = """#!/bin/bash
set -euo pipefail
if [ "${FAKE_FAIL:-0}" = "1" ]; then echo "가짜 실패" >&2; exit 1; fi
mkdir -p data/feed history
printf '%s' "$FAKE_ITEMS" > data/feed/items.json
printf '{"schema_version":1}' > data/feed/meta.json
printf '%s\\n' "$FAKE_TAG" >> history/2026-12.csv
"""

ITEMS_A = '[{"id":"1","geo":"building"},{"id":"2","geo":"none"}]'
ITEMS_B = '[{"id":"1","geo":"building"},{"id":"3","geo":"approx"},{"id":"4","geo":"building"}]'


def _git_env() -> dict[str, str]:
    """git 이 쓰는 환경 — 사용자 전역 설정을 건드리지 않도록 HOME 을 바꾼다."""
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("TMPDIR", "/tmp")}
    env.update(GIT_ENV)
    return env


def git(cwd: Path, *args: str) -> str:
    """git 명령을 실행하고 표준 출력을 돌려준다."""
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=_git_env()
    )
    return result.stdout.strip()


def count(work: Path, ref: str) -> int:
    """ref 의 커밋 수를 센다. 없으면 0."""
    result = subprocess.run(
        ["git", "rev-list", "--count", ref],
        cwd=work,
        capture_output=True,
        text=True,
        env=_git_env(),
    )
    return int(result.stdout.strip()) if result.returncode == 0 else 0


def log_text(work: Path, day: str = "2026-12-03") -> str:
    """날짜별 로그 전문."""
    return (work / "logs" / f"daily-{day}.log").read_text(encoding="utf-8")


def run_script(work: Path, tmp: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    """스크립트를 한 번 돌린다. 기본: 시험 모드 · 2026-12-03(목) · 가짜 RUN_CMD · 피드 A."""
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp)}
    env.update(GIT_ENV)
    env.update(
        {
            "DAILY_TEST": "1",
            "DAILY_NOW": "2026-12-03",
            "RUN_CMD": f"bash {tmp / 'fake_run.sh'}",
            "FAKE_ITEMS": ITEMS_A,
            "FAKE_TAG": "run",
        }
    )
    env.update(extra)
    return subprocess.run(
        ["bash", str(work / "scripts" / "daily_update.sh")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )


def write_lock(work: Path, pid: int, started: int) -> None:
    """잠금 디렉터리를 만들고 pid · 시작 시각을 적는다."""
    lock = work / ".daily.lock"
    lock.mkdir()
    (lock / "pid").write_text(f"{pid}\n", encoding="utf-8")
    (lock / "started").write_text(f"{started}\n", encoding="utf-8")


def dead_pid() -> int:
    """이미 끝난 프로세스의 pid (살아 있지 않다)."""
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    """bare 원격과 원격에 연결된 작업 저장소(main 한 커밋)를 만든다."""
    bare = tmp_path / "remote.git"
    work = tmp_path / "work"
    bare.mkdir()
    work.mkdir()
    git(bare, "init", "--bare", "-q", "-b", "main")
    git(work, "init", "-q", "-b", "main")
    (work / ".gitignore").write_text("data/\nlogs/\n.daily.lock\n.env\n", encoding="utf-8")
    (work / "README.md").write_text("시험 저장소\n", encoding="utf-8")
    (work / "scripts").mkdir()
    shutil.copy(SCRIPT, work / "scripts" / "daily_update.sh")
    (tmp_path / "fake_run.sh").write_text(FAKE_RUN, encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "chore: init")
    git(work, "remote", "add", "origin", str(bare))
    git(work, "push", "-q", "-u", "origin", "main")
    return work, bare


def test_first_run_makes_main_commit_and_orphan_data(
    repo: tuple[Path, Path], tmp_path: Path
) -> None:
    """첫 실행: main 커밋 1 · data 브랜치 커밋 1(부모 없음) · 원격에도 올라간다."""
    work, bare = repo
    before = count(work, "main")
    result = run_script(work, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert count(work, "main") == before + 1
    assert count(work, "refs/heads/data") == 1
    assert git(work, "rev-list", "--parents", "-n", "1", "refs/heads/data").count(" ") == 0
    assert git(work, "show", "refs/heads/data:items.json") == ITEMS_A
    assert "data" in git(bare, "branch", "--list")


def test_changed_feed_replaces_data_with_single_commit(
    repo: tuple[Path, Path], tmp_path: Path
) -> None:
    """피드가 바뀌면 data 는 여전히 커밋 1개이고 내용은 새것이다."""
    work, _ = repo
    assert run_script(work, tmp_path).returncode == 0
    first = git(work, "rev-parse", "refs/heads/data")
    result = run_script(work, tmp_path, FAKE_ITEMS=ITEMS_B, FAKE_TAG="run2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert count(work, "refs/heads/data") == 1
    assert git(work, "rev-parse", "refs/heads/data") != first
    assert git(work, "show", "refs/heads/data:items.json") == ITEMS_B


def test_same_feed_keeps_data_commit(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """피드가 같으면 data 커밋 해시가 그대로다."""
    work, _ = repo
    assert run_script(work, tmp_path).returncode == 0
    first = git(work, "rev-parse", "refs/heads/data")
    result = run_script(work, tmp_path, FAKE_TAG="run-again")
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(work, "rev-parse", "refs/heads/data") == first


def test_failing_run_exits_1_and_keeps_data(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """RUN_CMD 가 실패하면 1로 끝나고 data 는 그대로다."""
    work, _ = repo
    assert run_script(work, tmp_path).returncode == 0
    first = git(work, "rev-parse", "refs/heads/data")
    result = run_script(work, tmp_path, FAKE_FAIL="1", FAKE_ITEMS=ITEMS_B)
    assert result.returncode == 1
    assert git(work, "rev-parse", "refs/heads/data") == first
    assert git(work, "show", "refs/heads/data:items.json") == ITEMS_A


def test_dirty_tracked_file_skips_without_commit(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """추적 파일이 더러우면 0으로 끝나고 아무 커밋도 만들지 않는다."""
    work, _ = repo
    before = count(work, "main")
    (work / "README.md").write_text("사용자 작업\n", encoding="utf-8")
    result = run_script(work, tmp_path)
    assert result.returncode == 0
    assert count(work, "main") == before
    assert subprocess.run(
        ["git", "rev-parse", "-q", "--verify", "refs/heads/data"], cwd=work, capture_output=True
    ).returncode != 0


def test_live_fresh_lock_skips(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """살아 있는 pid 의 잠금(6시간 안)이면 건너뛰고 잠금을 그대로 둔다."""
    work, _ = repo
    before = count(work, "main")
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        write_lock(work, sleeper.pid, int(time.time()))
        result = run_script(work, tmp_path)
    finally:
        sleeper.kill()
        sleeper.wait()
    assert result.returncode == 0
    assert "다른 실행 중" in log_text(work)
    assert (work / ".daily.lock").is_dir()
    assert count(work, "main") == before


def test_dead_pid_lock_is_removed_and_run_continues(
    repo: tuple[Path, Path], tmp_path: Path
) -> None:
    """죽은 pid 의 잠금은 지우고 실행을 계속한다."""
    work, _ = repo
    write_lock(work, dead_pid(), int(time.time()))
    result = run_script(work, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "오래된 잠금을 지웠다" in log_text(work)
    assert count(work, "refs/heads/data") == 1
    assert not (work / ".daily.lock").exists()


def test_old_lock_of_live_pid_is_removed(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """살아 있어도 시작한 지 6시간이 넘은 잠금은 지우고 실행을 계속한다."""
    work, _ = repo
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        write_lock(work, sleeper.pid, int(time.time()) - 7 * 3600)
        result = run_script(work, tmp_path)
    finally:
        sleeper.kill()
        sleeper.wait()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "오래된 잠금을 지웠다" in log_text(work)
    assert count(work, "refs/heads/data") == 1


def test_run_cmd_ignored_without_daily_test(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """DAILY_TEST 가 없으면 RUN_CMD 를 무시한다 — 가짜 명령은 실행되지 않는다."""
    work, _ = repo
    marker = tmp_path / "ran.marker"
    result = run_script(work, tmp_path, DAILY_TEST="0", RUN_CMD=f"touch {marker}")
    assert not marker.exists()
    # 기본 명령(venv/bin/python -m feed.run)은 이 저장소에 없으므로 실패한다
    assert result.returncode == 1
    assert "venv/bin/python -m feed.run" in log_text(work)


def test_weekend_is_skipped(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """토요일(KST)에는 건너뛰고 커밋하지 않는다."""
    work, _ = repo
    assert date.fromisoformat("2026-12-05").weekday() == 5
    before = count(work, "main")
    result = run_script(work, tmp_path, DAILY_NOW="2026-12-05")
    assert result.returncode == 0
    assert "주말" in log_text(work, "2026-12-05")
    assert count(work, "main") == before


def test_no_remote_skips_push(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """원격이 없으면 푸시 없이 0으로 끝나고 로컬 data 는 만든다."""
    work, _ = repo
    git(work, "remote", "remove", "origin")
    result = run_script(work, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "원격 없음 — 푸시 건너뜀" in log_text(work)
    assert count(work, "refs/heads/data") == 1


def test_install_writes_plist_without_placeholder(tmp_path: Path) -> None:
    """설치 도우미는 시험용 HOME 아래에 __ROOT__ 없는 사본을 쓰고 plutil 을 통과한다.

    launchctl 은 실행하지 않는다(--load 없음).
    """
    work = tmp_path / "work"
    (work / "scripts" / "launchd").mkdir(parents=True)
    shutil.copy(INSTALL, work / "scripts" / "install_launchd.sh")
    shutil.copy(PLIST, work / "scripts" / "launchd" / PLIST.name)
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    result = subprocess.run(
        ["bash", str(work / "scripts" / "install_launchd.sh")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    target = home / "Library" / "LaunchAgents" / "com.sudogwon-onbid.daily.plist"
    text = target.read_text(encoding="utf-8")
    assert "__ROOT__" not in text
    assert str(work) in text
    assert "launchctl bootstrap" in result.stdout
    lint = subprocess.run(["plutil", "-lint", str(target)], capture_output=True, text=True)
    assert lint.returncode == 0, lint.stdout + lint.stderr
    assert (work / "logs").is_dir()


class _HookHandler(BaseHTTPRequestHandler):
    """POST 를 세는 가짜 배포 훅."""

    calls: list[str] = []

    def do_POST(self) -> None:  # noqa: N802
        _HookHandler.calls.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        return


def _serve_hook() -> HTTPServer:
    _HookHandler.calls = []
    server = HTTPServer(("127.0.0.1", 0), _HookHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_deploy_hook_called_only_when_data_changes(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """새 data 커밋을 푸시했을 때만 훅을 부르고, 훅 주소는 기록에 남기지 않는다."""
    work, _ = repo
    server = _serve_hook()
    try:
        url = f"http://127.0.0.1:{server.server_port}/secret-hook-token"
        (work / ".env").write_text(f"CF_DEPLOY_HOOK={url}\n", encoding="utf-8")
        first = run_script(work, tmp_path)
        assert first.returncode == 0, first.stdout + first.stderr
        assert _HookHandler.calls == ["/secret-hook-token"]
        assert "배포 훅 호출 완료" in first.stdout
        same = run_script(work, tmp_path, FAKE_TAG="run2")
        assert same.returncode == 0
        assert len(_HookHandler.calls) == 1
        logs = "".join(p.read_text(encoding="utf-8") for p in (work / "logs").glob("*"))
        assert "secret-hook-token" not in first.stdout + first.stderr + same.stdout + logs
    finally:
        server.shutdown()


def test_deploy_hook_failure_keeps_success(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """훅이 실패해도 수집은 성공(0)으로 끝난다."""
    work, _ = repo
    (work / ".env").write_text("CF_DEPLOY_HOOK=http://127.0.0.1:9/nope\n", encoding="utf-8")
    result = run_script(work, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "배포 훅 호출 실패" in result.stdout


def test_no_deploy_hook_is_skipped(repo: tuple[Path, Path], tmp_path: Path) -> None:
    """훅 주소가 없으면 건너뛴다."""
    work, _ = repo
    result = run_script(work, tmp_path)
    assert result.returncode == 0
    assert "배포 훅 없음" in result.stdout
