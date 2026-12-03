"""테스트 공용 — 저장소 루트를 import 경로에 넣고 픽스처를 읽는다."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def fx() -> dict[str, dict[str, Any]]:
    """실응답에서 뽑은 경계 사례(사람 이름·식별자는 가상으로 바꿈)."""
    path = ROOT / "tests" / "fixtures" / "onbid_items.json"
    data: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return data
