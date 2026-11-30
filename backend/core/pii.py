"""개인정보 가리기: LangSmith 추적 기록(backend/core/tracing.py)과 LLM에 보내는 고객 글(backend/ai/prompts.customer_text)에 씀.

2026-11-30 전문가 점검: 예전 규칙은 숫자 경계를 \\b 로 봐서, 한글 조사가 바로 붙으면("010-1234-5678로", "20261103-0042번",
"01012345678입니다") 가리지 못했음 (파이썬 정규식은 한글도 글자로 봐서 숫자와 조사 사이에 경계가 없음).
→ 경계를 '앞뒤가 숫자·하이픈이 아님'으로 보고, 계좌번호·+82 전화번호도 가림.

    mask_text("010-1234-5678로 연락 주세요")              → "<전화번호>로 연락 주세요"
    mask_text("주문번호 20261103-0042번", keep_order=True) → 그대로 (LLM이 주문 문의를 이해하도록)
"""

import re

_B = r"(?<![\d-])"   # 앞이 숫자·하이픈이 아님 (한글 조사·공백·문장 시작은 괜찮음)
_E = r"(?![\d-])"    # 뒤가 숫자·하이픈이 아님

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
RRN = re.compile(_B + r"\d{6}-?[1-4]\d{6}" + _E)                          # 주민등록번호
CARD = re.compile(_B + r"\d{4}-?\d{4}-?\d{4}-?\d{4}" + _E)                # 카드번호
ORDER = re.compile(r"(?<!INQ-)" + _B + r"\d{8}-\d{4}" + _E)               # 주문번호 (문의 번호 INQ-…는 가리지 않음)
PHONE = re.compile(r"(?<![\d-])(?:\+82[- ]?|0)\d{1,2}[- ]?\d{3,4}[- ]?\d{4}" + _E)
GROUPED = re.compile(_B + r"\d{2,6}(?:[- ]\d{2,7}){1,4}" + _E)          # 하이픈으로 나뉜 긴 번호 (계좌번호 등)
LONG = re.compile(_B + r"\d{10,16}" + _E)                                 # 붙여 쓴 긴 번호 (운송장·계좌)


def _grouped(m: re.Match) -> str:
    """하이픈으로 나뉜 번호 중 숫자가 10자리 이상인 것만 (날짜 2026-11-30, 금액 등은 그대로)"""
    digits = sum(ch.isdigit() for ch in m.group(0))
    return "<계좌번호>" if 10 <= digits <= 16 else m.group(0)


def mask_text(text: str, keep_order: bool = False) -> str:
    """keep_order: 주문번호(8자리-4자리)는 남김 (LLM 처리용). 추적 기록에는 주문번호도 가림"""
    if not text:
        return text
    text = EMAIL.sub("<이메일>", text)
    text = RRN.sub("<주민등록번호>", text)
    text = CARD.sub("<카드번호>", text)
    if keep_order:
        kept: list[str] = []
        text = ORDER.sub(lambda m: kept.append(m.group(0)) or f"\x00{len(kept) - 1}\x00", text)
    else:
        text = ORDER.sub("<주문번호>", text)
    text = PHONE.sub("<전화번호>", text)
    text = GROUPED.sub(_grouped, text)
    text = LONG.sub("<번호>", text)
    if keep_order:
        text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return text
