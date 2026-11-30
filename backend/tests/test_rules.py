"""긴급도 규칙: 분실 의심 (2026-11-27, 확장 세트 S005)"""

import pytest

from backend.ai.rules import get_urgency, is_lost_parcel


@pytest.mark.parametrize("text", [
    "택배 기사님은 배송완료라고 찍으셨는데 문 앞에 아무것도 없어요!! 분실된 것 같은데 빨리 찾아주시든지 조치해주세요 급해요!",
    "배송 완료라고 뜨는데 물건을 못 받았어요. 문 앞에도 경비실에도 없습니다.",
    "배송 완료로 떴는데 받은 게 없어요",
    "택배 기사님이 배송 완료 문자를 보냈는데 경비실에도 없고 택배함에도 없어요.",
    "어제 온 택배가 분실됐어요. 확인해 주세요.",
])
def test_lost_parcel_is_urgent(text):
    assert is_lost_parcel(text)
    assert get_urgency("배송", "중립", text) == "높음"


@pytest.mark.parametrize("text", [
    "지금 주문하면 보통 며칠 만에 받을 수 있어요?",
    "11월 10일에 주문한 패딩이 아직 안 왔어요. 지금 어디쯤 있나요?",
    "택배가 분실되면 어떻게 처리되나요?",
    "배송 완료 후 며칠 안에 반품 신청해야 하나요?",
])
def test_ordinary_shipping_question_is_not_lost(text):
    assert not is_lost_parcel(text)
    assert get_urgency("배송", "중립", text) == "낮음"


@pytest.mark.parametrize("text", [
    "ORD-2026-1042 하나 주문했는데 카드 결제 문자가 두 번 왔어요. 확인 부탁드립니다.",
    "같은 금액이 두 번 결제됐어요.",
    "중복 결제가 됐는데 하나 취소해 주세요.",
    "결제하다가 오류가 났는데 돈은 빠져나갔어요.",
])
def test_payment_error(text):
    from backend.ai.rules import is_payment_error
    assert is_payment_error(text)


@pytest.mark.parametrize("text", [
    "중복 결제는 어떻게 하나요?",   # 일반 질문 (일어난 일이 아님)
    "두 번 결제하면 무이자 할부가 되나요?",
    "현금영수증은 어떻게 발급받을 수 있나요?",
])
def test_not_payment_error(text):
    from backend.ai.rules import is_payment_error
    assert not is_payment_error(text)


# 2026-11-30 점검: 오탐·미탐 고침 ---------------------------------------------------------------

@pytest.mark.parametrize("text, lost", [
    ("배송완료라고 나오는데 아직 받지 못했어요", True),
    ("배송 완료로 뜨는데 택배가 안 와요", True),
    ("배송완료 됐는데 수령하지 못했습니다", True),
    ("문 앞에 둔 택배가 사라졌어요", True),
    ("배송 완료된 상품 반품하려는데 송장번호가 없어요", False),
    ("배송완료 받았는데 상품은 문제없어요. 쿠폰 문의드려요", False),
    ("배송완료된 니트 교환 가능 사이즈가 없나요? 재고가 없는데", False),
    ("적립금이 사라졌어요", False),
])
def test_lost_parcel_misses_and_false_alarms(text, lost):
    assert is_lost_parcel(text) is lost


@pytest.mark.parametrize("text, error", [
    ("카드로 2번 결제됐어요", True),
    ("결제가 2번 됐습니다", True),
    ("돈이 두 번 빠져나갔어요", True),
    ("같은 주문이 두 번 결제 승인됐어요", True),
    ("결제가 두 번 이루어졌어요", True),
    ("중복 결제 내역은 어디서 확인하나요?", False),
    ("중복 결제 문자 오면 어떻게 해야 하나요?", False),
    ("이중결제 되면 환불은 언제 되나요?", False),
])
def test_payment_error_misses_and_false_alarms(text, error):
    from backend.ai.rules import is_payment_error
    assert is_payment_error(text) is error
    assert (get_urgency("결제", "중립", text) == "높음") is error   # 일어난 결제 오류만 긴급


@pytest.mark.parametrize("text, urgent", [
    ("당장 환불해 주세요", True),
    ("벌써 몇 번째 문의인지 모르겠어요", True),
    ("당장 필요한 건 아니고 천천히 보내 주세요", False),
    ("목록에서 몇 번째 상품이 제일 인기 있어요?", False),
])
def test_urgent_words(text, urgent):
    assert (get_urgency("상품", "중립", text) == "높음") is urgent


# 2026-11-30 재점검: 고친 규칙의 새 오탐·미탐 ------------------------------------------------------

@pytest.mark.parametrize("text, lost", [
    ("배송완료 됐어요 그런데 왜 아직 적립금이 안 와요?", False),
    ("배송완료됐어요. 상품이 없는 옵션으로 왔어요", False),
    ("배송완료된 상품 반품 회수 언제 오나요? 기사님이 안 오세요", False),
    ("수령완료했는데 사이즈 교환 택배는 안 오나요", False),
    ("배송완료 처리됐는데 도착을 안 했어요", True),
    ("배송완료라는데 상품이 없어요", True),
])
def test_lost_parcel_second_review(text, lost):
    assert is_lost_parcel(text) is lost


@pytest.mark.parametrize("text", ["중복결제 내역이 있어요", "결제가 중복으로 됐어요", "두 번 청구됐어요"])
def test_payment_error_second_review(text):
    from backend.ai.rules import is_payment_error
    assert is_payment_error(text)
