#!/bin/bash
# 평일 자동 갱신 (launchd 08:30 · 월~금). 순서:
#   잠금 → 주말 확인 → main·작업 트리 확인 → pull → 실행(feed.run) → main 에 history 커밋
#   → data 브랜치에 피드 스냅샷(부모 없는 커밋 1개) → 푸시.
# 실패하면 종료 코드 1. 메일 알림은 feed.run 이 이미 보낸다.
# 환경변수:
#   DAILY_TEST=1    시험 모드 — 이때만 RUN_CMD 를 받는다. 아니면 RUN_CMD 는 무시한다.
#   RUN_CMD         (DAILY_TEST=1 일 때만) 실행 명령. 기본은 venv/bin/python -m feed.run
#   DAILY_NOW       기준 날짜 YYYY-MM-DD (기본 KST 오늘)
#   DAILY_FORCE=1   주말 건너뛰기를 무시
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p logs

# 기준 날짜 (KST). 시험에서는 DAILY_NOW 로 바꿔 끼운다.
if [ -n "${DAILY_NOW:-}" ]; then
  TODAY="$DAILY_NOW"
else
  TODAY="$(TZ=Asia/Seoul date +%Y-%m-%d)"
fi
LOG="$ROOT/logs/daily-$TODAY.log"

# 로그는 날짜별 파일에 덧붙이고 표준 출력에도 보낸다
log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }

# 요일 번호 (1=월 … 7=일)
weekday() {
  if [ -n "${DAILY_NOW:-}" ]; then
    date -j -f %Y-%m-%d "$DAILY_NOW" +%u 2>/dev/null || date -d "$DAILY_NOW" +%u
  else
    TZ=Asia/Seoul date +%u
  fi
}

# 잠금: mkdir 이 원자적이므로 디렉터리로 잠근다. 안에 실행 pid 와 시작 시각(epoch)을 적는다.
# 잠금이 있으면: pid 가 살아 있고 6시간 안이면 건너뛴다. 죽었거나 6시간이 넘었으면 지우고 계속한다.
LOCK_DIR="$ROOT/.daily.lock"
LOCK_MAX_AGE=21600
TMPD=""
cleanup() {
  rm -rf -- "$LOCK_DIR"
  if [ -n "$TMPD" ]; then rm -rf -- "$TMPD"; fi
}
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  LOCK_PID="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
  LOCK_START="$(cat "$LOCK_DIR/started" 2>/dev/null || echo 0)"
  NOW_EPOCH="$(date +%s)"
  ALIVE=0
  if [ -n "$LOCK_PID" ] && kill -0 "$LOCK_PID" 2>/dev/null; then ALIVE=1; fi
  if [ "$ALIVE" -eq 1 ] && [ $((NOW_EPOCH - LOCK_START)) -lt "$LOCK_MAX_AGE" ]; then
    log "잠금($LOCK_DIR, pid $LOCK_PID)이 있어 다른 실행 중 — 이번 실행은 건너뛴다"
    exit 0
  fi
  log "오래된 잠금을 지웠다 (pid ${LOCK_PID:-없음}, 살아 있음 $ALIVE, 시작 $LOCK_START)"
  rm -rf -- "$LOCK_DIR"
  if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "잠금을 다시 잡지 못했다 — 다른 실행 중 — 이번 실행은 건너뛴다"
    exit 0
  fi
fi
printf '%s\n' "$$" > "$LOCK_DIR/pid"
date +%s > "$LOCK_DIR/started"
trap cleanup EXIT

log "=== 시작 $TODAY ==="

# 주말은 온비드가 갱신하지 않으므로 건너뛴다
if [ "${DAILY_FORCE:-0}" != "1" ] && [ "$(weekday)" -ge 6 ]; then
  log "주말이라 건너뛴다 (DAILY_FORCE=1 이면 실행)"
  exit 0
fi

# main 이 아니거나 추적 파일에 커밋 안 된 변경이 있으면 건너뛴다 (사용자 작업을 섞지 않는다)
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [ "$BRANCH" != "main" ]; then
  log "현재 브랜치가 main 이 아니다($BRANCH) — 건너뛴다"
  exit 0
fi
if ! git diff --quiet || ! git diff --cached --quiet; then
  log "추적 파일에 커밋 안 된 변경이 있어 건너뛴다"
  exit 0
fi

# 원격이 있으면 최신을 받는다 (빨리 감기만 허용)
HAS_ORIGIN=0
if git remote get-url origin >/dev/null 2>&1; then HAS_ORIGIN=1; fi
if [ "$HAS_ORIGIN" -eq 1 ]; then
  if ! git pull --ff-only origin refs/heads/main >> "$LOG" 2>&1; then
    log "pull 실패 (--ff-only) — 수동 확인이 필요하다"
    exit 1
  fi
  log "pull 완료"
fi

# 실행 — 실패하면 피드는 직전 것 그대로 남는다. RUN_CMD 는 시험 모드(DAILY_TEST=1)에서만 쓴다.
if [ "${DAILY_TEST:-0}" = "1" ] && [ -n "${RUN_CMD:-}" ]; then
  RUN="$RUN_CMD"
else
  RUN="venv/bin/python -m feed.run"
fi
log "실행: $RUN"
if ! bash -c "$RUN" >> "$LOG" 2>&1; then
  log "실행 실패 — 피드는 직전 것 그대로 둔다 (알림은 feed.run 이 보냈다)"
  exit 1
fi
log "실행 완료"

# history 밖에서 바뀐 추적 파일이 있으면 커밋하지 않는다
OUTSIDE="$(git diff --name-only HEAD | grep -v '^history/' || true)"
if [ -n "$OUTSIDE" ]; then
  log "history/ 밖의 추적 파일이 바뀌어 커밋하지 않고 끝낸다: $(echo "$OUTSIDE" | tr '\n' ' ')"
  exit 1
fi

# main: history/ 아래 바뀐 파일만 커밋한다 (자동 커밋이라 Co-Authored-By 줄은 넣지 않는다)
if [ -d history ]; then git add -A -- history; fi
if git diff --cached --quiet; then
  log "history 변화 없음 — main 커밋 없음"
else
  git commit -q -m "data: daily feed history $TODAY" >> "$LOG" 2>&1
  log "main 커밋: $(git rev-parse --short HEAD)"
fi

ITEMS="data/feed/items.json"
META="data/feed/meta.json"
if [ ! -f "$ITEMS" ] || [ ! -f "$META" ]; then
  log "피드 파일($ITEMS, $META)이 없다 — 실패"
  exit 1
fi

# data 브랜치: items.json · meta.json 두 파일만 든 부모 없는 커밋 하나.
# 임시 인덱스로 트리를 만들어 작업 트리와 main 은 건드리지 않는다.
TMPD="$(mktemp -d)"
NEW_TREE="$(
  export GIT_INDEX_FILE="$TMPD/index"
  git read-tree --empty
  git update-index --add --cacheinfo "100644,$(git hash-object -w "$ITEMS"),items.json"
  git update-index --add --cacheinfo "100644,$(git hash-object -w "$META"),meta.json"
  git write-tree
)"
DATA_CHANGED=0
OLD_TREE="$(git rev-parse -q --verify 'refs/heads/data^{tree}' 2>/dev/null || true)"
if [ "$NEW_TREE" = "$OLD_TREE" ]; then
  log "data 변화 없음 — 직전 data 커밋을 그대로 둔다"
else
  DATA_COMMIT="$(git commit-tree "$NEW_TREE" -m "data: feed snapshot $TODAY")"
  git update-ref refs/heads/data "$DATA_COMMIT"
  log "data 커밋 생성"
  DATA_CHANGED=1
fi

# 푸시: main 은 그대로 밀고, data 는 커밋 1개로 덮어쓴다
if [ "$HAS_ORIGIN" -eq 1 ]; then
  if ! git push origin refs/heads/main:refs/heads/main >> "$LOG" 2>&1; then
    log "main 푸시 실패 — 로컬 커밋은 남아 있다"
    exit 1
  fi
  if ! git push --force origin refs/heads/data:refs/heads/data >> "$LOG" 2>&1; then
    log "data 푸시 실패 — 로컬 data 커밋은 남아 있다"
    exit 1
  fi
  log "푸시 완료 (main · data)"
  # 공매 사이트 다시 빌드 (SPEC D16) — 새 피드가 올라갔을 때만. 훅 주소는 .env 에만 두고 기록에 남기지 않는다.
  # 훅이 실패해도 수집은 성공으로 끝낸다(사이트는 직전 배포 그대로).
  if [ "$DATA_CHANGED" -eq 1 ]; then
    HOOK=""
    if [ -f .env ]; then
      HOOK="$(grep -E '^CF_DEPLOY_HOOK=' .env | head -1 | cut -d= -f2- | tr -d '"'"'"' \r')"
    fi
    if [ -z "$HOOK" ]; then
      log "배포 훅 없음 — 사이트 다시 빌드 건너뜀"
    elif curl -fsS -X POST -o /dev/null --max-time 30 "$HOOK" 2>/dev/null; then
      log "배포 훅 호출 완료"
    else
      log "배포 훅 호출 실패 — 사이트는 직전 배포 그대로"
    fi
  fi
else
  log "원격 없음 — 푸시 건너뜀"
fi

# 한 줄 요약: 물건 수 · 좌표 수준 비율 · data 커밋 해시 앞 7자리
PY="venv/bin/python"
if [ ! -x "$PY" ]; then PY="python3"; fi
SUMMARY_PY='
import collections, json, sys
items = json.load(open(sys.argv[1], encoding="utf-8"))
n = len(items)
c = collections.Counter(i.get("geo", "none") for i in items)
def pct(k):
    return 100.0 * c.get(k, 0) / n if n else 0.0
print("물건 %d건 · 좌표 building %.1f%% · approx %.1f%% · none %.1f%%" % (n, pct("building"), pct("approx"), pct("none")))
'
SUMMARY="$("$PY" -c "$SUMMARY_PY" "$ITEMS" 2>/dev/null || echo "요약 계산 실패")"
DATA_SHA="$(git rev-parse --short=7 refs/heads/data)"
log "요약: $SUMMARY · data 커밋 $DATA_SHA"
log "=== 끝 $TODAY ==="
exit 0
