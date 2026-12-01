"""개인정보 가리기: LangSmith 추적 기록(backend/core/tracing.py)과 LLM에 보내는 고객 글(backend/ai/prompts.customer_text)에 씀.

2026-11-30 전문가 점검: 예전 규칙은 숫자 경계를 \\b 로 봐서, 한글 조사가 바로 붙으면("010-1234-5678로", "20261103-0042번",
"01012345678입니다") 가리지 못했음 (파이썬 정규식은 한글도 글자로 봐서 숫자와 조사 사이에 경계가 없음).
→ 경계를 '앞뒤가 숫자·하이픈이 아님'으로 보고, 계좌번호·+82 전화번호도 가림.
재점검(같은 날): 공백으로 나뉜 숫자("2026-11-30 14:30", "사이즈 250 260 270 280")까지 계좌번호로 가려 LLM이 날짜·옵션을
못 보던 문제 → 하이픈으로 나뉜 번호만 계좌번호로 봄. 하이픈 없는 주문번호(202611030042, "20261103 0042")도 주문번호로.

    mask_text("010-1234-5678로 연락 주세요")              → "<전화번호>로 연락 주세요"
    mask_text("주문번호 20261103-0042번", keep_order=True) → 그대로 (LLM이 주문 문의를 이해하도록)
"""

import re

_B = r"(?<![\d-])"   # 앞이 숫자·하이픈이 아님 (한글 조사·공백·문장 시작은 괜찮음)
_E = r"(?![\d-])"    # 뒤가 숫자·하이픈이 아님

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
RRN = re.compile(_B + r"\d{6}-?[1-4]\d{6}" + _E)                          # 주민등록번호
CARD = re.compile(_B + r"\d{4}-?\d{4}-?\d{4}-?\d{4}" + _E)                # 카드번호
# 주문번호: 20261103-0042 · 202611030042 · 20261103 0042 (문의 번호 INQ-…는 가리지 않음, schemas.inquiry 와 같은 꼴)
ORDER = re.compile(r"(?<!INQ-)" + _B + r"20\d{6}[- ]?\d{4}" + _E)
PHONE = re.compile(r"(?<![\d-])(?:\+82[- ]?|0)\d{1,2}[- ]?\d{3,4}[- ]?\d{4}" + _E)   # 0으로 시작해 사이즈·날짜와 안 헷갈림
GROUPED = re.compile(_B + r"\d{2,6}(?:-\d{2,7}){1,4}" + _E)               # 하이픈으로 나뉜 긴 번호 (계좌번호 등)
LONG = re.compile(_B + r"\d{10,16}" + _E)                                 # 붙여 쓴 긴 번호 (운송장·계좌)
# 가린 자리 표시: LLM 답에 그대로 남으면 고객에게 보내지 않게 (graph.check_answer, drafting)
TOKEN = re.compile(r"<(이메일|주민등록번호|카드번호|주문번호|전화번호|계좌번호|번호)>")
_SLOT = "\x00"   # 주문번호를 잠시 빼 두는 자리 표시 (고객 글에서는 미리 지움)


def _grouped(m: re.Match) -> str:
    """하이픈으로 나뉜 번호 중 숫자가 10자리 이상인 것만 (날짜 2026-11-30, 금액 등은 그대로)"""
    digits = sum(ch.isdigit() for ch in m.group(0))
    return "<계좌번호>" if 10 <= digits <= 16 else m.group(0)


def mask_text(text: str, keep_order: bool = False) -> str:
    """keep_order: 주문번호는 남김 (LLM 처리용). 추적 기록에는 주문번호도 가림"""
    if not text:
        return text
    text = text.replace(_SLOT, "")   # 고객이 보낸 NUL 문자가 자리 표시와 섞이지 않게 (재점검: IndexError)
    text = EMAIL.sub("<이메일>", text)
    text = RRN.sub("<주민등록번호>", text)
    text = CARD.sub("<카드번호>", text)
    kept: list[str] = []
    if keep_order:
        text = ORDER.sub(lambda m: kept.append(m.group(0)) or f"{_SLOT}{len(kept) - 1}{_SLOT}", text)
    else:
        text = ORDER.sub("<주문번호>", text)
    text = PHONE.sub("<전화번호>", text)
    text = GROUPED.sub(_grouped, text)
    text = LONG.sub("<번호>", text)
    if keep_order:
        text = re.sub(f"{_SLOT}(\\d+){_SLOT}", lambda m: kept[int(m.group(1))], text)
    return text


def has_masked_token(text: str | None) -> list[str]:
    """답변에 남은 가린 자리 표시 (예: ['<전화번호>'])"""
    return sorted({m.group(0) for m in TOKEN.finditer(text or "")})
