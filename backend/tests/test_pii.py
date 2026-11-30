"""개인정보 가림 (backend/core/pii.py): 한글 조사가 붙은 번호도 가림 (2026-11-30 전문가 점검)"""

import pytest

from backend.ai.prompts import customer_text
from backend.core import tracing
from backend.core.pii import mask_text


@pytest.mark.parametrize("text, masked", [
    ("010-1234-5678로 연락주세요", "<전화번호>로 연락주세요"),
    ("01012345678입니다", "<전화번호>입니다"),
    ("+82-10-1234-5678", "<전화번호>"),
    ("주문번호 20261103-0042번", "주문번호 <주문번호>번"),
    ("국민은행 110-123-456789로 환불", "국민은행 <계좌번호>로 환불"),
    ("운송장 743158526982 확인", "운송장 <번호> 확인"),
    ("카드 1234-5678-9012-3456로", "카드 <카드번호>로"),
    ("900101-1234567", "<주민등록번호>"),
    ("abc@test.com 으로", "<이메일> 으로"),
])
def test_masks_numbers_followed_by_korean(text, masked):
    assert mask_text(text) == masked
    assert tracing.mask(text) == masked          # LangSmith 기록도 같은 규칙


@pytest.mark.parametrize("text", ["2026-11-30에 받았어요", "6,000원 차감", "INQ-20261117-0003 문의", "키 175cm 70kg", "2개 시켰어요"])
def test_keeps_ordinary_numbers(text):
    assert mask_text(text) == text


def test_llm_text_keeps_order_number_but_hides_contacts():
    """LLM에는 주문번호는 남기고(주문 문의 처리), 전화·계좌번호는 가림"""
    out = customer_text("주문번호 20261103-0042번 취소하고 110-123-456789로 환불, 010-1234-5678로 연락 주세요")
    assert "20261103-0042" in out and "110-123-456789" not in out and "010-1234-5678" not in out
