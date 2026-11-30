"""새 평가 사례 24개 (data/test/agent_cases_holdout.json): 12/3 측정 전에 확정한 '보류 세트'라 결과를 본 뒤 고치지 않음.

2026-11-30 전문가 점검: 기존 23·128사례는 결과를 보며 정답·프롬프트를 고친 적이 있어 '개발 세트'.
→ 처음 보는 사례로 한 번만 재기 위해 새로 쓰고 파일 내용을 고정 (해시가 바뀌면 이 테스트가 실패).
   고쳐야 한다면 고친 이유를 docs/agent_eval.md 에 남기고 PPT에는 '보류 세트'라 부르지 않음.
"""

import hashlib
import json
from pathlib import Path

FILE = Path(__file__).resolve().parents[2] / "data" / "test" / "agent_cases_holdout.json"
FROZEN_SHA256 = "fa2a5f13e7ea37f7773b7476835f15635937b6465e9b5f47ac3d4085459f2d81"
DECISIONS = {"자동 답변", "답변 초안", "담당자 연결"}
TOOLS = {"FAQ 검색", "배송 조회", "티켓 접수", "상담원 이관"}


def test_holdout_is_frozen():
    data = FILE.read_bytes().replace(b"\r\n", b"\n")   # 줄바꿈(Windows/Linux) 차이는 무시
    assert hashlib.sha256(data).hexdigest() == FROZEN_SHA256, "보류 세트가 바뀌었습니다 (docstring 참고)"


def test_holdout_cases_are_well_formed():
    cases = json.loads(FILE.read_text(encoding="utf-8"))
    assert 20 <= len(cases) <= 30 and len({c["id"] for c in cases}) == len(cases)
    assert sum(len(c["expected_decision"]) > 1 for c in cases) <= 3          # 정답 두 개 이상 허용은 최소로
    for c in cases:
        assert set(c["expected_decision"]) <= DECISIONS and set(c["expected_tool"]) <= TOOLS, c["id"]
        assert ("ORD-" in c["text"]) == bool(c.get("order")), c["id"]        # 주문 문의는 주문번호와 함께
