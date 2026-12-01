"""2차 보류 세트 24개 (data/test/agent_cases_holdout2.json, 2026-12-01 확정).

1차 보류 세트(agent_cases_holdout.json)는 결과(H14·H16)를 보고 코드를 고쳐 더는 '처음 보는 문의'가 아님.
→ 최종 코드로 처음 한 번만 재는 새 세트. 결과를 본 뒤 정답·코드를 이 세트에 맞춰 고치지 않음 (해시가 바뀌면 실패).
"""

import hashlib
import json
from pathlib import Path

from backend.tests.test_holdout_cases import DECISIONS, TOOLS

FILE = Path(__file__).resolve().parents[2] / "data" / "test" / "agent_cases_holdout2.json"
FIRST = Path(__file__).resolve().parents[2] / "data" / "test" / "agent_cases_holdout.json"
FROZEN_SHA256 = "a66e3504e022d91450a630c2af9da835ff521eb69ffb5fc28cc0dfd465528f64"


def test_holdout2_is_frozen():
    data = FILE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == FROZEN_SHA256, "2차 보류 세트가 바뀌었습니다 (docstring 참고)"


def test_holdout2_cases_are_well_formed_and_new():
    cases = json.loads(FILE.read_text(encoding="utf-8"))
    first = {c["text"] for c in json.loads(FIRST.read_text(encoding="utf-8"))}
    assert len(cases) == 24 and len({c["id"] for c in cases}) == 24
    assert sum(len(c["expected_decision"]) > 1 for c in cases) <= 3
    for c in cases:
        assert set(c["expected_decision"]) <= DECISIONS and set(c["expected_tool"]) <= TOOLS, c["id"]
        assert ("ORD-" in c["text"]) == bool(c.get("order")), c["id"]
        assert c["text"] not in first, c["id"]
