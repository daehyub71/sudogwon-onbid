#!/bin/bash
# 결정적 검증 — ruff · mypy · pytest 를 차례로 돌려 단계별 한 줄로 요약한다.
# 실패한 단계의 출력은 .verify/<단계>.log 에 남는다. 하나라도 실패하면 종료 코드 1.
cd "$(dirname "$0")/.." || exit 1
mkdir -p .verify
PY=venv/bin/python
fail=0

step() {
  local name="$1"; shift
  if "$@" > ".verify/${name}.log" 2>&1; then
    echo "OK   ${name}: $(tail -n 1 ".verify/${name}.log")"
  else
    echo "FAIL ${name}: $(tail -n 1 ".verify/${name}.log")  (.verify/${name}.log)"
    fail=1
  fi
}

step ruff "$PY" -m ruff check feed tests scripts
step mypy "$PY" -m mypy feed
step pytest "$PY" -m pytest tests -q
# 피드 검사는 M3에서 feed/check.py 가 생기면 여기에 더한다.
exit $fail
