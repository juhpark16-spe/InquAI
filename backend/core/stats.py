"""평가 숫자의 신뢰구간과 '앞으로의 약속' 검사 (2026-11-30 전문가 점검 B그룹, 12/3 최종 측정·PPT용).

- 평가 세트가 작아서(23·24·30·100건) 퍼센트만 쓰면 실제보다 확실해 보임 → Wilson 95% 신뢰구간을 함께
    wilson(98, 100)  → (0.930, 0.994)   "98% (95% CI 93~99%)"
- prompts.find_promises 는 '이미 끝났다'(환불되었습니다)만 잡음. 자동 답변을 막는 검사와 평가가 같은 규칙이라
  '약속 표현 없음 100%'가 처음부터 나올 수밖에 없었음 → 평가에서만 '앞으로 해 주겠다'(환불해 드리겠습니다)도 따로 셈
  (실패로 치지 않고 사람이 확인할 목록으로 보여 줌: "확인 후 처리해 드리겠습니다"처럼 괜찮은 말도 있어서)
"""

import math
import re

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """성공 k / 전체 n 의 Wilson 신뢰구간 (0~1). n=0 이면 (0, 1)"""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def rate_ci(k: int, n: int) -> str:
    """'22/24 (92%, 95% CI 74~98%)' 모양 (화면·보고서용)"""
    if n <= 0:
        return "해당 없음"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({k / n:.0%}, 95% CI {lo:.0%}~{hi:.0%})"


# 앞으로 해 주겠다는 약속: 환불·교환·보상·지급·적립·발송·재발송·승인·취소를 '해 드리겠습니다'
# "안내드리겠습니다", "확인해 드리겠습니다"는 약속이 아니라 빼고, "확인 후 …" 조건이 붙은 것은 따로 표시
FUTURE_PROMISE = re.compile(
    r"(환불|교환|보상|지급|적립|발송|재발송|승인|취소|반품|회수|보내|배송|처리|돌려)\s*(을|를|이|가)?\s*"
    r"(해\s*드리겠|드리겠|해\s*드릴게|드릴게|하겠습니다|해\s*드립니다|드립니다|해\s*드리고|드리고)")
CONDITIONAL = re.compile(r"확인\s*(한\s*)?(후|뒤|되면|되는\s*대로)|경우|라면|이면")


def future_promises(text: str | None) -> list[dict]:
    """[{'phrase': '환불해 드리겠', 'conditional': True/False, 'sentence': …}] — 조건(확인 후 등)이 붙었는지도"""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        for m in FUTURE_PROMISE.finditer(sentence):
            found.append({"phrase": m.group(0).strip(), "conditional": bool(CONDITIONAL.search(sentence)),
                          "sentence": sentence.strip()[:120]})
    return found


def cohen_kappa(a: list, b: list) -> float | None:
    """두 채점(같은 길이, 값은 아무 종류)이 우연 이상으로 얼마나 일치하는지 (-1~1, 1 = 완전 일치)"""
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(x == y for x, y in pairs) / n
    labels = {x for x, _ in pairs} | {y for _, y in pairs}
    expected = sum((sum(x == lab for x, _ in pairs) / n) * (sum(y == lab for _, y in pairs) / n) for lab in labels)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)
