#!/bin/bash
# 예약 실행(launchd) 설치 도우미.
# 저장소의 plist 원본(__ROOT__ 자리표시)을 이 저장소의 절대 경로로 채워
# ~/Library/LaunchAgents/com.sudogwon-onbid.daily.plist 에 쓰고 plutil 로 검사한다.
# 등록(launchctl)은 기본으로 실행하지 않는다. 명령만 보여 준다.
# 사용: scripts/install_launchd.sh          사본 만들기 + 검사 + 등록 명령 출력
#       scripts/install_launchd.sh --load   위에 더해 launchctl 로 등록한다
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/scripts/launchd/com.sudogwon-onbid.daily.plist"
LABEL="com.sudogwon-onbid.daily"
TARGET_DIR="$HOME/Library/LaunchAgents"
TARGET="$TARGET_DIR/$LABEL.plist"

LOAD=0
for arg in "$@"; do
  case "$arg" in
    --load) LOAD=1 ;;
    *) echo "알 수 없는 옵션: $arg" >&2; exit 2 ;;
  esac
done

# 로그 폴더가 있어야 launchd 가 출력 파일을 연다
mkdir -p "$ROOT/logs" "$TARGET_DIR"

# sed 치환용으로 경로의 특수 문자(\ & |)를 이스케이프한다
ESC_ROOT="$(printf '%s' "$ROOT" | sed -e 's/[\\&|]/\\&/g')"
sed -e "s|__ROOT__|$ESC_ROOT|g" "$SRC" > "$TARGET"

if grep -q '__ROOT__' "$TARGET"; then
  echo "자리표시가 남았다 — 설치 중단: $TARGET" >&2
  rm -f -- "$TARGET"
  exit 1
fi
plutil -lint "$TARGET" >/dev/null
echo "사본 작성·검사 완료: $TARGET"

if [ "$LOAD" -eq 1 ]; then
  # 이미 등록돼 있으면 먼저 내린다 (없으면 무시)
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$TARGET"
  echo "등록 완료: gui/$(id -u)/$LABEL"
else
  echo "등록 명령 (이 스크립트는 실행하지 않는다):"
  echo "  launchctl bootstrap gui/$(id -u) \"$TARGET\""
  echo "또는 scripts/install_launchd.sh --load"
fi
