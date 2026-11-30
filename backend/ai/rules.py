"""긴급도 규칙과 처리 경로 매핑 (기획서 2-2 기준).

모델이 예측한 유형·감정과 문의 원문을 받아 긴급도와 기본 처리 경로를 정합니다.
확신도가 낮거나 강한 불만이면 이관형으로 바꾸는 판단은 에이전트(LangGraph)가 합니다.
"""

import re

# 처리 경로 4갈래
ROUTE_LOOKUP = "조회형"      # 배송 조회 도구
ROUTE_TICKET = "접수형"      # 티켓 접수 도구 (티켓 종류만 다르게 저장)
ROUTE_FAQ = "FAQ형"          # FAQ 검색 후 답변
ROUTE_ESCALATE = "이관형"    # 상담원 배정

CATEGORY_TO_ROUTE = {
    "배송": ROUTE_LOOKUP,
    "주문 취소": ROUTE_TICKET,
    "교환": ROUTE_TICKET,
    "반품·환불": ROUTE_TICKET,
    "결제": ROUTE_FAQ,
    "상품": ROUTE_FAQ,
    "쿠폰·적립금·회원": ROUTE_FAQ,
    "기타": ROUTE_ESCALATE,
}

# 감정이 부정이면 긴급도 "높음"이 되는 돈 관련 유형
MONEY_CATEGORIES = {"반품·환불", "결제"}

# 이런 표현이 있으면 유형·감정과 관계없이 긴급도 "높음" (띄어쓰기는 무시하고 비교)
#   재촉·반복: 당장, 아직도, (벌써) 몇 번째 문의·연락
#     "당장 필요한 건 아니고", "목록에서 몇 번째 상품"은 재촉이 아니라 제외 (2026-11-30 점검)
#   돈 문제·분실 의심은 아래 is_payment_error / is_lost_parcel 로 (일어난 일만, 일반 질문은 제외)
URGENT = re.compile(r"당장(?!필요한건아니|은아니|급한건아니|은괜찮)|아직도"
                    r"|몇번째(문의|연락|말씀|전화|얘기|이야기|글|요청|인지|입니다|예요|에요|계속|똑같|같은)")

# 분실 의심: 고객 손에 물건이 없는데 시스템은 '배송 완료' → 택배사 확인이 필요해 FAQ 안내로 끝내면 안 됨 (긴급도 높음 → 담당자 연결)
#   2026-11-27 확장 세트 S005 "배송완료라고 찍으셨는데 문 앞에 아무것도 없어요!! 분실된 것 같은데 … 급해요!"가
#   FAQ F26(못 받았을 때 확인할 곳)으로 3번 중 2번 자동 답변됨. 시연 데이터도 이 경우를 '분실 의심 → 긴급, 담당자 연결'로 둠
#   - '배송 완료' 표시 + 물건을 받지 못했다는 표현이 함께 있을 때
#     (2026-11-30 점검: '없어요'만 보면 "송장번호가 없어요", "상품은 문제없어요"까지 걸리고,
#      "아직 받지 못했어요", "택배가 안 와요"는 놓쳤음 → 물건·장소 + 없음, 받지 못함 표현으로 좁히고 넓힘)
#   - 또는 고객이 분실·도난이 일어났다고 말할 때 ("분실되면 어떻게 하나요?" 같은 일반 질문은 제외)
DELIVERED = re.compile(r"(배송|배달|수령)이?완료")
# 2026-11-30 재점검: '안 와요·안 오세요'만 보면 "적립금이 안 와요", "회수 기사님이 안 오세요"가, '상품이 없'은
# "상품이 없는 옵션"이 걸렸음 → '안 오다'는 물건이 주어일 때만, '없다'는 문장 끝 모양(없어요·없습니다·없는데 …)만
NOT_RECEIVED = re.compile(
    r"못받|받지못|안받았|수령(을|하지)?못|못찾|오지않|도착(을|하지)?않|도착(을)?안|어디로갔|어디로간|어디에있"
    r"|받은게없|받은적이없|받은것이없"
    r"|(물건|상품|(?<!교환)(?<!회수)(?<!반품)택배|박스|상자|아무것도|물품|소포|제품|주문한거|주문한것)(이|가|은|는|도)?(아직)?"   # '교환 택배'는 다른 이야기
    r"(없(어|습|네|더|다|는데|음)|안보|안왔|안와|안오|도착안|안들어)"
    r"|(문앞|현관|경비실|택배함|무인함|무인택배함|우편함)(에|앞에)?(도|는|엔|에는)?(없|안보)")
LOST = re.compile(r"분실(된것같|된거같|된듯|됐|되었|당했|한것같)|도난(당|된것같|된거같)|누가가져간"
                  r"|(택배|물건|상품|박스|상자|소포)(가|이)?(감쪽같이)?사라졌")   # '적립금이 사라졌어요'는 분실이 아님

# 결제 오류·중복 결제가 실제로 일어남 (초안의 [쇼핑몰 쪽 문제] 사과 신호, 2026-11-28 초안 평가 D08 + 긴급도 높음)
#   "카드 결제 문자가 두 번 왔어요"에 사과가 없었음. "중복 결제는 어떻게 하나요?", "중복 결제 내역은 어디서 보나요?",
#   "이중결제 되면 환불은 언제 되나요?" 같은 일반 질문은 일어난 일이 아니라 제외 (2026-11-30 점검)
#   숫자 "2번"도 "두 번"과 같이 봄 ("카드로 2번 결제됐어요")
TWICE = r"(두|2)번"
PAYMENT_ERROR = re.compile(
    rf"({TWICE}|중복|이중)(으로)?(결제|승인|청구|결제승인|결제가|승인이|청구가)(됐|되었|되어|이됐|이되었|가됐|가되었|이찍|이나갔|가나갔|이이루어|가이루어|처리됐)"
    rf"|결제(가|문자가|문자|내역이|내역에|승인이|승인)?(카드로)?{TWICE}(됐|되었|되어|왔|나갔|찍|승인됐|결제됐|청구됐|이루어|빠져)"
    rf"|(결제|승인|청구)(가|이)?(중복|이중)으로(됐|되었|되어|결제|승인|처리|청구|나갔)"
    rf"|(중복|이중)(결제|승인)(내역|건)(이|가)(있|생겼|찍|보여)"
    rf"|(돈|금액|결제금액)(이|은|만|도)?({TWICE})?빠져나갔|{TWICE}(이나|씩)?빠져나갔"
    rf"|카드로{TWICE}결제됐|{TWICE}이나결제")


def get_route(category: str) -> str:
    """유형의 기본 처리 경로. 정의되지 않은 유형은 상담원 이관."""
    return CATEGORY_TO_ROUTE.get(category, ROUTE_ESCALATE)


def has_urgent_expression(text: str) -> bool:
    compact = "".join(text.split())
    return bool(URGENT.search(compact)) or is_payment_error(compact) or is_lost_parcel(compact)


def is_payment_error(text: str) -> bool:
    """결제 오류·중복 결제가 실제로 일어났다는 문의인지 (띄어쓰기는 무시)"""
    return bool(PAYMENT_ERROR.search("".join(text.split())))


def is_lost_parcel(text: str) -> bool:
    """분실 의심 문의인지 (띄어쓰기는 무시)"""
    compact = "".join(text.split())
    if LOST.search(compact):
        return True
    return bool(DELIVERED.search(compact) and NOT_RECEIVED.search(compact))


def get_urgency(category: str, sentiment: str, text: str) -> str:
    """긴급도: 높음 / 보통 / 낮음."""
    if sentiment == "부정" and category in MONEY_CATEGORIES:
        return "높음"
    if has_urgent_expression(text):
        return "높음"

    route = get_route(category)
    if route in (ROUTE_LOOKUP, ROUTE_FAQ):
        return "낮음"
    # 접수형, 그리고 기획서에 따로 정하지 않은 이관형(기타)은 보통
    return "보통"
