"""시연용 DB 만들기: 개발 DB를 비우고 계정·FAQ·모의 주문과 최근 2주치 시연 문의를 넣습니다.

    python -m backend.database.seed_demo --reset

- 지우기 전에 지금 DB와 첨부 사진을 data/backups/ 에 복사해 둡니다 (되돌릴 수 있게).
- 문의는 앱이 실제로 저장하는 형식 그대로 만듭니다: 분석 결과, AI 실행 기록, 자동 답변·초안·상담원 답변,
  자동 배정·발송 작업 기록, 알림 기록, 티켓, 고객 평가, 추가 문의, 상담원 공유 메모.
  AI 모델·OpenAI는 부르지 않습니다 (빠르고, 돌릴 때마다 같은 결과).
- 지난주보다 이번 주 문의가 조금 많게 만들어 대시보드의 "지난 기간 대비"가 보이게 합니다.
- 오래된 문의는 대부분 답변 완료, 최근 문의는 미처리로 남겨 "지금 처리할 일"이 채워집니다.
- 시연 문의의 조회 비밀번호는 모두 DEMO_LOOKUP_PASSWORD (고객 화면 "내 문의 조회"에서 이메일과 함께 입력).
"""

import argparse
import random
import re
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.ai.rules import get_route, get_urgency
from backend.ai.prompts import CONFIDENCE_THRESHOLD
from backend.core.config import get_settings
from backend.core.security import hash_password
from backend.database import seed_admin, seed_data
from backend.database.models import (AdminAuditLog, AdminUser, AgentLog, AnalysisResult, CustomerMessage, Customer, Inquiry,
                                     InquiryNote, Notification, Order, Payment, PointHistory, Response, Ticket, as_utc,
                                     utcnow)
from backend.database.seed_details import approval_no
from backend.database.session import Base, SessionLocal, engine, init_db
from backend.services import sla, uploads
from backend.services.policy import partial_refund
from backend.services.assignment import pick_assignee
from backend.tools.orders import shipping_summary

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "data" / "backups"
DEMO_LOOKUP_PASSWORD = "test1234"
LLM_LABEL = "gpt-5-mini (reasoning_effort=low)"
SEED = 20261116
DAYS = 14


# 모의 주문 상품(seed_data.PRODUCTS)의 종류. 문의 내용을 주문한 상품에 맞추는 데 씀
PRODUCT_KIND = {
    "맨투맨": "옷", "데님 팬츠": "옷", "패딩 조끼": "옷", "니트 가디건": "옷", "유아 내복": "옷",
    "러닝화": "신발", "크로스백": "가방", "이어폰": "전자",
    "텀블러": "주방", "프라이팬": "주방", "이불": "침구", "캠핑": "캠핑",
    "세럼": "화장품", "선크림": "화장품",
}


def product_kind(name: str) -> str | None:
    return next((k for key, k in PRODUCT_KIND.items() if key in name), None)


def short_name(name: str) -> str:
    """'오버핏 코튼 맨투맨 (그레이, L)' → '오버핏 코튼 맨투맨' (문의 문장에 넣을 이름)"""
    return re.sub(r"\s*\(.*?\)", "", name).strip()


@dataclass
class Scenario:
    category: str
    title: str
    content: str | dict[str, str]  # 상품 종류마다 다른 문장이면 {종류: 문장}. {p} = 주문한 상품 이름
    decision: str                 # 자동 답변 / 답변 초안 / 담당자 연결
    tool: str                     # FAQ 검색 / 배송 조회 / 티켓 접수 / 상담원 이관
    answer: str                   # AI 답변(자동 답변·초안) 또는 상담원이 보낼 답변
    sentiment: str = "중립"
    decided_by: str = "LLM"
    faqs: list[str] = field(default_factory=list)
    order_status: tuple[str, ...] = ()   # 주문이 필요한 문의: 이 상태의 주문 중에서 고름
    ticket: str | None = None            # 환불 / 교환 / 취소 / 이관
    confidence: float = 0.95
    reason: str = ""
    exclude: tuple[str, ...] = ()        # 이 글자가 들어간 상품은 고르지 않음 (예: FREE 사이즈는 사이즈 교환 불가)
    delivered_days: tuple[int, int] | None = None  # 배송 완료 후 며칠 지난 문의인지 (이야기가 맞도록)
    # 답변 초안: 상담원이 고쳐 보낸 답변 예시 (없으면 그대로 보냄). 초안 수정 분석(/admin/drafts)에 쓰임
    edits: tuple[str, ...] = ()

    def text_for(self, order: Order | None) -> str:
        if isinstance(self.content, dict):
            text = self.content[product_kind(order.product_name)]
        else:
            text = self.content
        return text.format(p=short_name(order.product_name)) if order else text

    @property
    def kinds(self) -> set[str] | None:
        """이 문의에 맞는 상품 종류 (None = 아무 상품)"""
        return set(self.content) if isinstance(self.content, dict) else None


S = Scenario
# 문장 규칙: 특정 주문을 확인해야 하는 문의(배송 상태·파손·중복 결제·환불·교환·특정 상품의 적립금 등)는 반드시 주문에 연결 (order_status)
#   → 문의 끝에 "(주문번호 …)"가 붙고 상담원 화면에 주문 정보가 보임. 주문번호 없이 상담 가능한 것은 일반 질문
#   (배송비·현금영수증 방법·쿠폰 조건·무이자 할부·사이즈 추천·재입고·운영 시간·단체 구매)뿐
SCENARIOS: list[tuple[Scenario, int]] = [  # (시나리오, 뽑힐 비중)
    # ---- 자동 답변 (FAQ로 바로 답함) ----
    (S("결제", "현금영수증 신청 방법", "계좌이체로 결제했는데 현금영수증은 어떻게 받을 수 있나요?", "자동 답변", "FAQ 검색",
       "계좌이체로 결제하신 경우 주문서의 현금영수증 신청란에 휴대폰 번호나 사업자번호를 입력하시면 입금 확인 후 자동 발급됩니다. "
       "주문 후에는 마이페이지 > 주문내역 > 영수증 신청에서 신청하실 수 있습니다.", faqs=["F01"],
       reason="FAQ F01로 답할 수 있는 결제 문의"), 4),
    (S("쿠폰·적립금·회원", "쿠폰이 적용되지 않아요", "장바구니에서 쿠폰을 골랐는데 할인이 안 들어가요. 조건이 따로 있나요?", "자동 답변",
       "FAQ 검색", "쿠폰마다 최소 주문 금액, 적용 대상 상품, 사용 기간이 정해져 있습니다. 결제 화면에서 쿠폰명 옆 '조건 보기'를 누르시면 "
       "적용되지 않는 이유를 확인하실 수 있습니다.", faqs=["F05"], reason="FAQ F05 쿠폰 적용 조건"), 4),
    (S("쿠폰·적립금·회원", "적립금 언제 들어오나요", "지난주에 받은 {p} 적립금이 아직 안 들어왔어요. 언제 적립되나요?", "자동 답변", "FAQ 검색",
       "상품 적립금은 구매 확정 다음 날 적립됩니다. 구매 확정을 따로 하지 않으시면 배송 완료 7일 후 자동으로 확정됩니다.",
       faqs=["F06"], reason="FAQ F06 적립 시점", order_status=("배송 완료",), delivered_days=(2, 9)), 3),
    (S("배송", "제주도 배송비", "제주도도 3만원 넘으면 무료배송인가요?", "자동 답변", "FAQ 검색",
       "기본 배송비는 3,000원이며 3만원 이상 주문 시 무료입니다. 다만 제주 및 도서산간 지역은 3,000원이 추가됩니다.",
       faqs=["F15"], reason="FAQ F15 배송비"), 3),
    (S("상품", "품절 상품 재입고", "니트 아이보리 M 사이즈 품절인데 언제 다시 들어오나요?", "자동 답변", "FAQ 검색",
       "재입고 일정은 상품마다 달라 미리 안내드리기 어렵습니다. 상품 페이지의 '재입고 알림 신청'을 누르시면 입고 즉시 문자로 알려 드립니다.",
       faqs=["F11"], reason="FAQ F11 재입고"), 3),
    (S("결제", "무이자 할부 되나요", "20만원짜리 코트 사려는데 무이자 할부 몇 개월까지 되나요?", "자동 답변", "FAQ 검색",
       "5만원 이상 카드 결제 시 할부를 선택하실 수 있습니다. 무이자 할부 카드와 개월 수는 매달 바뀌므로 결제 화면의 "
       "'카드사 무이자 안내'에서 확인해 주세요.", faqs=["F03"], reason="FAQ F03 할부"), 2),
    (S("쿠폰·적립금·회원", "비밀번호를 잊어버렸어요", "로그인 비밀번호가 기억이 안 나요. 어떻게 찾나요?", "자동 답변", "FAQ 검색",
       "로그인 화면의 '비밀번호 찾기'를 누르고 가입하신 이메일이나 휴대폰 번호로 본인 인증을 하시면 새 비밀번호를 설정하실 수 있습니다.",
       faqs=["F08"], reason="FAQ F08 비밀번호 찾기"), 2),
    (S("배송", "주문한 상품 언제 와요", "며칠 전에 주문한 {p} 지금 어디쯤 왔는지 알고 싶어요.", "자동 답변", "배송 조회",
       "주문하신 상품은 현재 배송 중이며, 보통 출고 후 1~2일 안에 받으실 수 있습니다. 운송장 번호로 택배사 사이트에서 위치를 확인하실 수 있습니다.",
       faqs=["F14"], order_status=("출고", "배송 중"), reason="주문번호로 배송 상태 조회 후 안내"), 4),
    (S("교환", "맞교환 되나요", "새 상품 먼저 받고 기존 상품을 보내는 맞교환이 가능한가요?", "자동 답변", "FAQ 검색",
       "맞교환은 어렵습니다. 교환을 신청하시면 기존 상품을 먼저 회수해 검수한 뒤 2~3영업일 안에 교환 상품을 보내 드립니다.",
       faqs=["F31"], reason="FAQ F31 맞교환"), 2),
    # '기타' 유형은 규칙상 늘 담당자 연결 (실제 분류 모델도 '기타' 0.94) → FAQ F44가 있어도 상담원이 답함 (2026-11-30 재점검)
    (S("기타", "고객센터 운영 시간", "전화 상담은 몇 시까지 되나요?", "담당자 연결", "상담원 이관",
       "전화 상담은 평일 오전 10시부터 오후 5시까지(점심시간 12시~1시 제외) 운영하며 주말과 공휴일은 쉽니다. 1:1 문의는 24시간 남기실 수 있습니다.",
       faqs=["F44"], decided_by="규칙", reason="기타 유형 → 담당자 (규칙), FAQ F44 참고"), 2),

    # ---- 답변 초안 (AI가 쓰고 상담원이 확인) ----
    (S("반품·환불", "환불 금액이 적게 들어왔어요", "{p} 반품했는데 환불이 결제한 금액보다 6천원 적게 들어왔어요. 왜 그런가요?", "답변 초안",
       "FAQ 검색", "단순 변심 반품은 왕복 배송비 6,000원이 환불 금액에서 차감됩니다. 차감 내역은 마이페이지 > 주문내역 > 환불 상세에서 "
       "확인하실 수 있습니다. 불량으로 반품하신 경우라면 말씀해 주세요. 확인 후 차감액을 돌려드리겠습니다.",
       faqs=["F35"], order_status=("배송 완료",), reason="FAQ F35로 설명 가능하나 불량 여부 확인이 필요해 초안", delivered_days=(3, 30),
       edits=("환불 금액이 적게 들어와 놀라셨을 것 같습니다. 단순 변심 반품은 왕복 배송비 6,000원이 환불 금액에서 차감됩니다. "
              "차감 내역은 마이페이지 > 주문내역 > 환불 상세에서 확인하실 수 있습니다. 불량으로 반품하신 경우라면 말씀해 주세요. "
              "확인 후 차감액을 돌려드리겠습니다.",
              "확인해 보니 고객님은 불량 사유로 반품하셨는데 배송비가 잘못 차감되었습니다. 차감된 6,000원은 오늘 다시 환불 처리했으며 "
              "카드사에 따라 3~5영업일 안에 반영됩니다. 불편을 드려 죄송합니다.")), 4),
    (S("주문 취소", "수량 일부만 취소하고 싶어요", "{p} 2개 주문했는데 1개만 취소할 수 있을까요?", "답변 초안", "티켓 접수",
       "출고 전이라 부분 취소가 가능합니다. 요청하신 1개의 취소를 접수했으며, 무료배송 기준(3만원) 아래가 되면 배송비 3,000원이 "
       "차감될 수 있습니다.", faqs=["F28"], order_status=("결제 완료", "상품 준비 중"), ticket="취소",
       reason="부분 취소 접수, 배송비 차감 여부 확인 필요",
       edits=("출고 전이라 부분 취소가 가능합니다. 요청하신 1개의 취소를 접수했으며, 남은 금액이 3만원 이상이라 배송비는 "
              "차감되지 않습니다. 취소 금액은 1~3영업일 안에 결제하신 수단으로 환불됩니다.",
              "출고 전이라 부분 취소가 가능합니다. 요청하신 1개의 취소를 접수했습니다.")), 3),
    (S("상품", "사이즈 추천 부탁드려요", "평소 66 입는데 이 원피스 M이 맞을까요? 어깨가 좀 넓은 편이에요.", "답변 초안", "FAQ 검색",
       "상품 페이지 하단 '사이즈 정보'에서 실측 사이즈를 확인하실 수 있습니다. 어깨가 넓은 편이시면 어깨너비 실측과 가지고 계신 옷을 "
       "비교해 보시길 권해 드립니다.", faqs=["F12"], reason="개인 체형 문의라 초안 후 상담원 확인",
       edits=("이 원피스는 정사이즈로 나왔고 M 어깨너비 실측은 38cm입니다. 평소 66을 입으시고 어깨가 넓은 편이시면 L을 권해 드립니다. "
              "상품 페이지 하단 '사이즈 정보'에서 다른 부위 실측도 확인하실 수 있습니다.",
              "상품 페이지 하단 '사이즈 정보'에서 실측 사이즈를 확인하실 수 있습니다. 어깨가 넓은 편이시면 어깨너비 실측과 가지고 계신 옷을 "
              "비교해 보시길 권해 드립니다. 혹시 사이즈가 맞지 않으면 받으신 뒤 7일 안에 교환하실 수 있습니다.")), 3),

    (S("배송", "배송지 바꾸고 싶어요", "{p} 주문했는데 이사를 가게 돼서 배송지를 바꾸고 싶어요.", "답변 초안", "배송 조회",
       "아직 출고 전이라 배송지를 바꾸실 수 있습니다. 마이페이지 > 주문내역 > 배송지 변경에서 새 주소를 입력해 주세요. "
       "출고된 뒤에는 택배사에 직접 요청하셔야 합니다.", faqs=["F22"], order_status=("결제 완료", "상품 준비 중"),
       reason="출고 전 배송지 변경, 주문 상태 확인 후 초안",
       edits=("아직 출고 전이라 배송지를 바꾸실 수 있습니다. 마이페이지 > 주문내역 > 배송지 변경에서 새 주소를 입력해 주세요.",
              "아직 출고 전이라 배송지를 바꾸실 수 있습니다. 마이페이지 > 주문내역 > 배송지 변경에서 새 주소를 입력해 주세요. "
              "출고된 뒤에는 택배사에 직접 요청하셔야 합니다. 이사 준비로 바쁘실 텐데 새 주소로 잘 받으시길 바랍니다.")), 3),
    (S("교환", "다른 색상으로 교환되나요", "{p} 받았는데 화면이랑 색이 달라요. 다른 색으로 바꿀 수 있나요?", "답변 초안", "FAQ 검색",
       "받으신 날로부터 7일 안에 다른 색상으로 교환하실 수 있습니다. 단순 변심 교환은 왕복 배송비 6,000원이 들며, "
       "마이페이지 > 주문내역 > 교환 신청에서 원하시는 색상을 고르시면 됩니다.", faqs=["F19", "F42"], order_status=("배송 완료",),
       reason="색상 교환 문의, 실물 색 차이 여부 확인이 필요해 초안", exclude=("FREE",), delivered_days=(0, 6),
       edits=("화면과 색이 달라 실망하셨을 것 같아 죄송합니다. 받으신 날로부터 7일 안에 다른 색상으로 교환하실 수 있습니다. "
              "상품 사진과 실물 색 차이로 인한 교환이라 이번에는 배송비 없이 교환해 드리겠습니다. 마이페이지 > 주문내역 > 교환 신청에서 "
              "원하시는 색상을 골라 주세요.",
              "받으신 날로부터 7일 안에 다른 색상으로 교환하실 수 있습니다. 단순 변심 교환은 왕복 배송비 6,000원이 듭니다. "
              "마이페이지 > 주문내역 > 교환 신청에서 원하시는 색상을 고르시면 됩니다.")), 3),
    (S("배송", "출고가 너무 늦어요", "{p} 주문한 지 며칠 지났는데 아직 상품 준비 중이에요. 언제 보내 주시나요?", "답변 초안", "배송 조회",
       "주문하신 상품은 현재 상품 준비 중입니다. 평일 오후 2시 이전 주문은 당일, 이후 주문은 다음 영업일에 출고되며, "
       "출고되면 문자로 운송장 번호를 보내 드립니다.",
       sentiment="부정", faqs=["F14"], order_status=("상품 준비 중",), reason="출고 지연 불만, 지연 사유 확인이 필요해 초안",
       edits=("오래 기다리시게 해서 죄송합니다. 주문하신 상품은 입고가 늦어져 아직 상품 준비 중입니다. 내일 입고 예정이며 "
              "입고되는 대로 바로 출고해 드리겠습니다. 출고되면 문자로 운송장 번호를 보내 드립니다.",
              "오래 기다리시게 해서 죄송합니다. 주문하신 상품은 현재 상품 준비 중입니다. 평일 오후 2시 이전 주문은 당일, 이후 주문은 "
              "다음 영업일에 출고되며, 출고되면 문자로 운송장 번호를 보내 드립니다.")), 3),

    # ---- 담당자 연결 (사람이 처리) ----
    (S("배송", "상품이 파손되어 왔어요", {
        "주방": "택배 상자를 열어보니 {p} 상품이 찌그러져 있었어요. 너무 속상하네요. 어떻게 해야 하나요?",
        "캠핑": "택배 상자를 열어보니 {p} 다리 하나가 휘어져 있었어요. 너무 속상하네요. 어떻게 해야 하나요?",
        "화장품": "택배 상자를 열어보니 {p} 용기가 깨져서 내용물이 다 샜어요. 너무 속상하네요. 어떻게 해야 하나요?",
        "가방": "받은 {p} 가죽에 찍힌 자국이 크게 나 있어요. 배송 중에 상한 것 같아요. 어떻게 해야 하나요?",
        "전자": "받은 {p} 충전 케이스가 깨져서 왔어요. 너무 속상하네요. 어떻게 해야 하나요?"},
       "담당자 연결", "상담원 이관", "불편을 드려 정말 죄송합니다. 택배사 파손으로 확인되어 새 상품으로 바로 교환해 드리고, "
       "파손된 상품은 회수하지 않으셔도 됩니다. 내일 출고 예정입니다.", sentiment="부정",
       order_status=("배송 완료",), ticket="교환", reason="파손 신고 → 사진·택배사 확인이 필요해 담당자 연결", delivered_days=(0, 4)), 3),
    (S("반품·환불", "환불이 아직 안 들어왔어요", "{p} 반품한 지 일주일이 넘었는데 아직 환불이 안 됐어요. 빨리 처리해 주세요.",
       "담당자 연결", "티켓 접수", "기다리시게 해서 죄송합니다. 확인해 보니 물류센터 검수가 늦어졌습니다. 오늘 환불 처리했으며 "
       "카드사 반영까지 3~5영업일 걸릴 수 있습니다.", sentiment="부정", decided_by="규칙",
       order_status=("배송 완료",), ticket="환불", reason="돈 관련 부정 문의 → 긴급, 담당자 연결 (규칙)", delivered_days=(9, 30)), 3),
    (S("결제", "결제가 두 번 됐어요", "{p} 하나 주문했는데 카드 결제 문자가 두 번 왔어요. 확인 부탁드립니다.", "담당자 연결", "상담원 이관",
       "확인해 보니 결제 오류로 중복 승인이 되었습니다. 한 건은 오늘 승인 취소했으며 카드사에 따라 3~5영업일 안에 반영됩니다. "
       "불편을 드려 죄송합니다.", sentiment="부정", decided_by="규칙", reason="결제 오류 의심 → 긴급 (규칙)",
       order_status=("출고", "배송 중")), 2),   # 출고된 주문으로 (출고 전 주문은 시연 장면 3-1·4의 문의·취소용으로 남김)
    (S("배송", "배송 완료인데 못 받았어요", "{p} 배송 완료라고 나오는데 문 앞에도 경비실에도 없어요.", "담당자 연결", "상담원 이관",
       "택배사에 확인해 보니 옆 동 경비실로 잘못 배달되었습니다. 기사님이 오늘 중으로 다시 가져다 드린다고 합니다.",
       sentiment="부정", decided_by="규칙", order_status=("배송 완료",), reason="분실 의심 → 긴급, 담당자 연결 (규칙)",
       delivered_days=(0, 3)), 2),
    (S("교환", "사이즈 교환 신청", {
        "옷": "{p} 받았는데 생각보다 작아요. 한 치수 큰 걸로 교환하고 싶어요.",
        "신발": "{p} 신어 보니 발볼이 끼어요. 한 치수 큰 걸로 교환하고 싶어요."}, "담당자 연결", "티켓 접수",
       "교환 접수했습니다. 1~3영업일 안에 기사님이 방문해 회수하고, 검수 후 큰 사이즈로 보내 드리겠습니다.",
       order_status=("배송 완료",), ticket="교환", reason="교환 접수 → 담당자 처리", exclude=("FREE",), delivered_days=(0, 6)), 3),
    (S("주문 취소", "주문 취소해 주세요", "{p} 주문이 실수로 두 번 들어갔어요. 하나 취소해 주세요.", "담당자 연결", "티켓 접수",
       "중복 주문 건 취소 처리했습니다. 결제하신 수단으로 1~3영업일 안에 환불됩니다.",
       order_status=("결제 완료", "상품 준비 중"), ticket="취소", reason="취소 요청 접수"), 3),
    # ---- 시연용 새 장면 (2026-11-25): 무통장입금 취소 → 환불 계좌 칸 / 반품 → 회수 접수 → 승인 → 환불 진행 ----
    (S("주문 취소", "무통장 입금한 주문 취소", "{p} 주문하고 어제 무통장으로 입금했는데 필요 없어져서 취소하고 싶어요. 환불은 어떻게 받나요?",
       "답변 초안", "티켓 접수",
       "주문 취소 요청이 접수되었습니다. 무통장입금으로 결제하셔서 환불받으실 계좌가 필요합니다. 문의 조회(회원은 내 쇼핑 > 내 문의)의 "
       "[내용 보충 · 추가 문의]에서 '환불 계좌' 칸에 은행·예금주·계좌번호를 입력해 주시면 확인 후 1~2영업일 안에 환불해 드리겠습니다. "
       "개인정보 보호를 위해 계좌번호는 문의 내용에 적지 말아 주세요.",
       faqs=["F20", "F29"], order_status=("결제 완료", "상품 준비 중"), ticket="취소",
       reason="출고 전 취소 요청 접수 (무통장입금 → 환불 계좌 필요)"), 1),
    (S("반품·환불", "반품 신청할게요", "{p} 받아 봤는데 생각했던 것과 달라서 반품하고 싶어요.", "답변 초안", "티켓 접수",
       "반품 요청이 접수되었습니다. 1~3영업일 안에 택배 기사님이 방문해 상품을 회수하며, 단순 변심 반품은 왕복 배송비 6,000원이 "
       "환불 금액에서 차감됩니다. 회수한 상품의 검수가 끝나면 3영업일 안에 환불해 드리겠습니다.",
       faqs=["F16", "F17"], order_status=("배송 완료",), ticket="환불", delivered_days=(1, 5),
       reason="단순 변심 반품 요청 접수 → 상담원이 회수 접수 후 승인"), 1),
    (S("기타", "단체 주문 문의", "회사 행사용으로 같은 티셔츠 80장 정도 사려고 하는데 할인이 되나요?", "담당자 연결", "상담원 이관",
       "단체 주문 문의 감사합니다. 50장 이상은 담당 부서에서 견적을 따로 드립니다. 원하시는 색상·사이즈 수량을 알려 주시면 견적서를 보내 드리겠습니다.",
       faqs=["F48"], decided_by="규칙", reason="기타 유형 → 담당자 (규칙), 견적은 담당 부서 (FAQ F48 참고)"), 1),
    (S("상품", "제품 불량 같아요", {
        "전자": "받은 {p} 충전이 안 되고 전원도 안 켜져요. 불량인 것 같습니다.",
        "옷": "받은 {p} 박음질이 처음부터 뜯어져 있어요. 불량인 것 같습니다.",
        "신발": "받은 {p} 밑창이 한쪽만 들떠 있어요. 불량인 것 같습니다.",
        "가방": "받은 {p} 지퍼가 걸려서 열리지 않아요. 불량인 것 같습니다.",
        "주방": "받은 {p} 처음부터 흠집이 나 있고 마감이 불량이에요. 불량인 것 같습니다.",
        "캠핑": "받은 {p} 다리 고정 부분이 헐거워서 펴지지 않아요. 불량인 것 같습니다.",
        "침구": "받은 {p} 커버 지퍼가 고장 나 있고 솔기도 터져 있어요. 불량인 것 같습니다.",
        "화장품": "받은 {p} 펌프가 눌리지 않아서 쓸 수가 없어요. 불량인 것 같습니다."}, "담당자 연결", "상담원 이관",
       "불편을 드려 죄송합니다. 초기 불량으로 확인되어 새 제품으로 교환해 드리겠습니다. 회수 기사님이 방문할 예정입니다.",
       sentiment="부정", faqs=["F13"], order_status=("배송 완료",), reason="불량 의심 → 담당자 확인", delivered_days=(0, 25)), 2),
    (S("쿠폰·적립금·회원", "적립금이 사라졌어요", "분명히 5천원 있었는데 오늘 보니 적립금이 없어졌어요.", "담당자 연결", "상담원 이관",
       "확인해 보니 적립일로부터 1년이 지나 소멸된 적립금입니다. 소멸 7일 전 안내 문자가 발송되었지만 이번에는 사과의 의미로 "
       "3,000원을 다시 적립해 드렸습니다.", sentiment="부정", confidence=0.72, decided_by="규칙",
       reason="유형 확신도 0.72 < 0.8 → 담당자 연결 (규칙)"), 2),
]

# 시연을 녹화하는 '지금'에도 화면이 살아 있도록, 실행 시각 기준으로 늘 만드는 미처리 문의 (접수 몇 분 전, 시나리오).
# 기한(주말 제외, 긴급 4시간, 그 외 24시간)이 남은 상태라 대시보드 '기한 임박 문의'·🔔 알림·처리 대기열에 나타남
LIVE = [
    (23 * 60 + 25, "출고가 너무 늦어요"),        # 기한 35분 남음 → 기한 임박 목록 맨 위, 🔔 기한 임박 알림
    (21 * 60, "배송지 바꾸고 싶어요"),           # 기한 3시간 남음
    (5 * 60, "사이즈 교환 신청"),                # 승인할 교환 티켓
    (4 * 60 + 30, "무통장 입금한 주문 취소"),    # 무통장입금 → 요청 카드 '환불 계좌 아직 없음', 고객 화면 환불 계좌 칸
    (3 * 60 + 10, "반품 신청할게요"),            # 회수 전 → 요청 카드 안 [반품 회수 접수] → 승인 → 환불 진행 탭
    (150, "결제가 두 번 됐어요"),                # 긴급, 중복 승인 정리 전 → [중복 승인 1건 취소] 바로 처리 시연
    (130, "환불이 아직 안 들어왔어요"),          # 긴급, 기한 1시간 50분 남음
    (50, "상품이 파손되어 왔어요"),              # 긴급, 방금 배정됨 → 🔔 배정 알림
]
LIVE_FOLLOW_UP = ("답변 보고 다시 여쭤요. 혹시 오늘 안에 처리될 수 있을까요? 급하게 필요해서요.", 12)   # (내용, 몇 분 전)
LIVE_BAD_RATING_MIN = 30          # 30분 전 고객 👎 → 🔔 평가 알림
SEEN_HOURS = 3                    # 상담원이 알림을 마지막으로 본 시각 (지금 - 3시간) → 최근 일만 '새 알림'
# 확인 후 다시 안내: 상담원이 "확인 후 안내드리겠습니다"를 먼저 보낸 문의 1건 (기한 40분 남음 → 🔔 다시 안내 알림·대시보드 카드)
# 상담원이 답한 완료 문의 중 앞의 제목부터 찾아 씀: 제목 → (확인할 내용, 먼저 보낸 답변)
LIVE_RECHECK_MIN = 40
LIVE_RECHECK = {
    "배송 완료인데 못 받았어요": ("택배사 배달 위치 확인 결과",
                                 "불편을 드려 죄송합니다. 택배사에 배달 위치 확인을 요청드렸습니다. 확인되는 대로 다시 안내드리겠습니다."),
    "상품이 파손되어 왔어요": ("택배사 파손 사고 회신 → 교환 일정",
                               "불편을 드려 죄송합니다. 보내 주신 사진으로 택배사에 파손 사고 접수를 요청드렸습니다. "
                               "택배사 회신을 받는 대로 교환 일정을 다시 안내드리겠습니다."),
    "환불이 아직 안 들어왔어요": ("물류센터 반품 검수 완료일",
                                  "기다리시게 해서 죄송합니다. 물류센터에 반품 검수 진행 상황을 확인 요청드렸습니다. "
                                  "확인되는 대로 환불 일정을 다시 안내드리겠습니다."),
}

REDRAFT_ASKS = ["더 짧게", "사과를 먼저", "더 정중하게", "회수·환불 일정 안내 추가"]  # AnswerComposer 의 요청 버튼과 같음
FOLLOW_UPS = ["답변 감사합니다. 그런데 한 가지 더 여쭤봐도 될까요? 다른 색상으로도 교환이 되나요?",
              "알려주신 대로 했는데 아직 해결이 안 됐어요. 다시 확인 부탁드립니다."]
# 긴급 문의의 상담원 공유 메모: 문의 내용과 맞는 것만 (시나리오 제목 → 메모)
NOTES = {
    "상품이 파손되어 왔어요": "택배사에 파손 사고 접수함. 회신 오면 고객에게 교환 일정 안내 예정",
    "환불이 아직 안 들어왔어요": "물류센터에 반품 검수 진행 상황 문의함 (내일 오전 회신)",
    "결제가 두 번 됐어요": "카드사에 승인 내역 확인 요청함 (내일 오전 회신)",
    "배송 완료인데 못 받았어요": "택배 기사님과 통화함. 옆 동 경비실 배달 여부 확인 중",
}


def backup(stamp: str) -> Path | None:
    """지금 SQLite DB와 첨부 사진을 data/backups/ 에 복사 (서버가 켜져 있어도 안전한 SQLite 백업 API 사용)"""
    url = get_settings().resolved_database_url
    if not url.startswith("sqlite:///"):
        raise SystemExit("시연 DB 초기화는 개발용 SQLite에서만 합니다. (DATABASE_URL 확인)")
    db_file = Path(url.removeprefix("sqlite:///"))
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = None
    if db_file.exists():
        target = BACKUP_DIR / f"inquai-{stamp}.db"
        with sqlite3.connect(db_file) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
    upload_dir = Path(uploads.UPLOAD_DIR)
    if upload_dir.exists() and any(upload_dir.iterdir()):
        shutil.move(str(upload_dir), BACKUP_DIR / f"uploads-{stamp}")
    return target


def _kst_time(day: datetime, rng: random.Random) -> datetime:
    """그날 KST 9시~22시 사이 (오후에 조금 더 많게)"""
    hour = rng.choices(range(9, 23), weights=[2, 3, 4, 4, 3, 4, 4, 4, 3, 3, 3, 2, 2, 1])[0]
    return day.replace(hour=hour, minute=rng.randint(0, 59), second=rng.randint(0, 59))


def _pick_order(db: Session, sc: Scenario, at: datetime, used: set[int], rng: random.Random) -> Order | None:
    """시나리오에 맞는 상태·상품 종류이고, 문의 시각(at) 전에 주문(배송 완료)된 주문 하나 (없으면 None).
    한 주문은 문의 하나에만 씀 (같은 주문에 파손·불량·환불 문의가 겹치지 않게)"""
    orders = db.scalars(select(Order).where(Order.order_status.in_(sc.order_status)).order_by(Order.id)).all()
    orders = [o for o in orders if o.id not in used
              and as_utc(o.ordered_at) < at and (o.delivered_at is None or as_utc(o.delivered_at) < at)]
    if sc.delivered_days:
        lo, hi = sc.delivered_days
        orders = [o for o in orders if o.delivered_at
                  and timedelta(days=lo) <= at - as_utc(o.delivered_at) <= timedelta(days=hi)]
    if sc.kinds is not None:
        orders = [o for o in orders if product_kind(o.product_name) in sc.kinds]
    orders = [o for o in orders if not any(x in o.product_name for x in sc.exclude)]
    return rng.choice(orders) if orders else None


def _shift_order(order: Order, delta: timedelta) -> None:
    """주문의 모든 날짜를 delta 만큼 옮김 (주문·결제·배송 완료·반품·결제 내역·배송 추적)"""
    for name in ("ordered_at", "paid_at", "delivered_at", "return_requested_at", "picked_up_at"):
        if getattr(order, name) is not None:
            setattr(order, name, as_utc(getattr(order, name)) + delta)
    for row in [*order.payments, *order.shipment_events]:
        row.at = as_utc(row.at) + delta


def seed_inquiries(db: Session, *, now: datetime | None = None, days: int = DAYS, seed: int = SEED) -> int:
    """최근 days일치 시연 문의를 만듭니다 (커밋은 부르는 쪽에서). 만든 문의 수를 돌려줌"""
    rng = random.Random(seed)
    now = now or utcnow()
    settings = get_settings()
    model_version = f"{settings.category_model_version}+{settings.sentiment_model_version}"
    password_hash = hash_password(DEMO_LOOKUP_PASSWORD)
    customers = db.scalars(select(Customer).order_by(Customer.id)).all()
    scenarios, weights = zip(*SCENARIOS)
    today = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)

    # 날짜별 문의 수: 지난주 2~4건, 이번 주 3~6건 (오늘은 지금 시각까지만)
    plan: list[datetime] = []
    for back in range(days - 1, -1, -1):
        day = today - timedelta(days=back)
        n = rng.randint(2, 4) if back >= 7 else rng.randint(3, 6)
        times = sorted(_kst_time(day, rng) for _ in range(n))
        plan += [t.astimezone(timezone.utc) for t in times if t.astimezone(timezone.utc) < now - timedelta(minutes=10)]
    # 접수 시각은 '평일 기준 n분 전' (답변 기한이 주말을 세지 않으므로 평일 어느 날 녹화해도 남은 기한이 같게.
    # 주말에 실행하면 기한이 월요일로 밀려 '기한 임박' 장면이 나오지 않음 → 녹화는 평일에, docs/demo_scenario.md)
    live_times = {sla.sub_weekday_time(now, timedelta(minutes=m)): title for m, title in LIVE}
    plan = sorted(plan + list(live_times))

    detail_rng = random.Random(seed + 1)   # 시나리오별 결제·환불·적립금 내역용 (위 문의 생성 순서에 영향 없게 따로)
    seq: dict[str, int] = {}
    used_orders: set[int] = set()
    follow_ups = notes = 0
    edit_turn = edits_done = 0   # 고친 문장이 있는 AI 초안: 번갈아 고침 (보낸 초안이 6건 안팎이라 확률로 정하면 '많이 고침'이 없는 날이 생김)
    admin = db.scalar(select(AdminUser).where(AdminUser.role == "admin").order_by(AdminUser.id))
    # 시연에서 꼭 보여야 할 미처리 문의: 실행 시각 기준 LIVE 문의 (시나리오 고정, 처리하지 않고 남김)
    by_title = {sc.title: sc for sc in scenarios}
    forced = {i: live_times[t] for i, t in enumerate(plan) if t in live_times}
    # 고정 문의의 주문을 먼저 정해 둠 (앞 문의들이 맞는 주문을 다 써 버리지 않게)
    reserved = {}
    for idx, title in forced.items():
        o = _pick_order(db, by_title[title], plan[idx], used_orders, rng)
        if o is None and plan[idx] < now:
            # 접수 시각이 '평일 기준'이라 주말을 건너 금요일로 가면, '지금 기준 n일 전'에 만든 주문이 그보다 늦을 수 있음
            # → 지금 기준으로 맞는 주문을 골라 날짜를 문의 시각에 맞춰 함께 앞당김 (주문·결제·배송·반품 간격은 그대로)
            o = _pick_order(db, by_title[title], now, used_orders, rng)
            if o is not None:
                _shift_order(o, plan[idx] - now)
        if o is not None:
            reserved[idx] = o
            used_orders.add(o.id)
    for idx, created in enumerate(plan):
        sc: Scenario = by_title[forced[idx]] if idx in reserved else rng.choices(scenarios, weights=weights)[0]
        order = reserved.get(idx) or (_pick_order(db, sc, created, used_orders, rng) if sc.order_status else None)
        while sc.order_status and order is None:  # 맞는 주문이 없으면 다른 시나리오로
            sc = rng.choices(scenarios, weights=weights)[0]
            order = _pick_order(db, sc, created, used_orders, rng) if sc.order_status else None
        if order:
            used_orders.add(order.id)
        customer = order.customer if order else rng.choice(customers)
        day_key = created.astimezone(KST).strftime("%Y%m%d")
        seq[day_key] = seq.get(day_key, 0) + 1
        age = now - created

        inquiry = Inquiry(
            inquiry_number=f"INQ-{day_key}-{seq[day_key]:04d}", customer_name=customer.name,
            customer_email=customer.email, lookup_password_hash=password_hash,
            order_number=order.order_number if order else None, title=sc.title,
            content=sc.text_for(order) + (f" (주문번호 {order.order_number})" if order else ""),
            privacy_agreed_at=created, created_at=created, updated_at=created, status="접수",
        )
        db.add(inquiry)
        db.flush()
        _scenario_details(db, sc, order, customer, created, detail_rng)

        # ---- AI 분석·판단 ----
        # 긴급도는 서버와 같은 규칙으로 계산 (시나리오에 적어 두면 규칙이 바뀔 때 어긋남, 2026-11-30 재점검)
        urgency = get_urgency(sc.category, sc.sentiment, inquiry.content)
        llm = sc.decided_by == "LLM"
        latency = rng.randint(5200, 11500) if llm else rng.randint(20, 60)
        decided_at = created + timedelta(milliseconds=latency)
        sent_conf = round(rng.uniform(0.82, 0.98), 4)
        conf = sc.confidence if sc.confidence < 0.8 else round(rng.uniform(0.86, 0.99), 4)
        db.add(AnalysisResult(
            inquiry_id=inquiry.id, category=sc.category, confidence=conf,
            sentiment=sc.sentiment, sentiment_confidence=sent_conf, urgency=urgency, route=get_route(sc.category),
            decision=sc.decision, decided_by=sc.decided_by, decision_reason=sc.reason, model_version=model_version,
            scores={"category": {sc.category: conf}, "sentiment": {sc.sentiment: sent_conf}}, created_at=created,
        ))
        tool_output = ({"faq_ids": sc.faqs} if sc.tool == "FAQ 검색" else shipping_summary(order) if sc.tool == "배송 조회" and order
                       else {"ticket_type": sc.ticket} if sc.ticket else {"message": "상담원 확인 필요"})
        ai_text = sc.answer if sc.decision != "담당자 연결" else None
        db.add(AgentLog(
            inquiry_id=inquiry.id, category=sc.category, confidence=conf, decision=sc.decision,
            decided_by=sc.decided_by, selected_tool=sc.tool, tool_success=True, tool_output=tool_output,
            retrieved_faqs=[[f, round(rng.uniform(0.62, 0.83), 4)] for f in sc.faqs], used_faq_ids=sc.faqs,
            reason=sc.reason, response_text=ai_text, llm_model=LLM_LABEL if llm else None,
            tokens={"input": rng.randint(1500, 2300), "output": rng.randint(150, 380), "calls": 2} if llm else {"calls": 0},
            latency_ms=latency, created_at=decided_at, steps=_steps(sc),
        ))

        if sc.decision == "자동 답변":
            inquiry.status = "자동 처리"
            r = Response(inquiry_id=inquiry.id, draft_text=sc.answer, generated_by="llm", used_faq_ids=sc.faqs,
                         grounded=True, status="발송", approved_at=decided_at, created_at=decided_at)
            _rate(r, now, decided_at, rng)
            db.add(r)
            _notify(db, inquiry, decided_at)
            inquiry.updated_at = decided_at
            continue

        # ---- 사람이 볼 문의: 배정 ----
        inquiry.status = "검토 대기" if sc.decision == "답변 초안" else "담당자 처리"
        agent, rule, load = pick_assignee(db, sc.category)
        if agent:
            inquiry.assigned_to = agent.id
            db.add(AdminAuditLog(admin_id=None, action="auto_assign", target_type="inquiry", target_id=inquiry.id,
                                 created_at=decided_at, detail={"assigned_to": agent.id, "category": sc.category,
                                                                "rule": rule, "load": load}))
        draft = None
        if sc.decision == "답변 초안":
            draft = Response(inquiry_id=inquiry.id, draft_text=sc.answer, generated_by="llm", used_faq_ids=sc.faqs,
                             grounded=True, status="초안", created_at=decided_at)
            db.add(draft)
        ticket = None
        if sc.ticket:
            ticket = Ticket(inquiry_id=inquiry.id, order_id=order.id if order else None, ticket_type=sc.ticket,
                            reason=sc.reason, status="접수", created_at=decided_at)
            db.add(ticket)

        # 처리 여부: 하루 넘은 문의는 대부분 완료, 반나절 안쪽은 미처리 (일부는 기한 초과로 남김)
        p_done = 0.95 if age > timedelta(days=1) else 0.5 if age > timedelta(hours=5) else 0.0
        if agent and notes < 3 and sc.title in NOTES and rng.random() < 0.4:
            db.add(InquiryNote(inquiry_id=inquiry.id, author_id=agent.id, text=NOTES[sc.title],
                               created_at=decided_at + timedelta(minutes=rng.randint(20, 90))))
            notes += 1
        done = rng.random() < p_done and idx not in forced   # LIVE 문의는 미처리로 남김
        if not agent and done and admin:
            # 담당 상담원이 없는 유형(기타 등)은 관리자가 직접 맡아 처리한 것으로
            at = decided_at + timedelta(minutes=rng.randint(30, 180))
            before = {"assigned_to": None, "status": inquiry.status}
            inquiry.assigned_to = admin.id
            db.add(AdminAuditLog(admin_id=admin.id, action="assign", target_type="inquiry", target_id=inquiry.id,
                                 created_at=at, detail={"before": before,
                                                        "after": {"assigned_to": admin.id, "status": inquiry.status}}))
            agent = admin
        if not agent or not done:
            inquiry.updated_at = decided_at
            continue

        limit = 4 if urgency == "높음" else 20
        sent_at = created + timedelta(hours=rng.uniform(0.5, limit), minutes=rng.randint(0, 59))
        sent_at = min(sent_at, now - timedelta(minutes=5))
        if draft:  # AI 초안을 승인: 그대로 보낸 것과 상담원이 고친 것이 섞이게 (초안 수정 분석 시연)
            final = sc.answer
            if sc.edits:   # 고침 → 그대로 → 고침 … 고칠 때는 고친 문장을 첫 번째부터 차례로 (첫 번째가 대부분 '많이 고침')
                if edit_turn % 2 == 0:
                    final = sc.edits[edits_done % len(sc.edits)]
                    edits_done += 1
                edit_turn += 1
            if sc.edits and rng.random() < 0.15:  # 가끔 [AI 초안 만들기]에 요청을 넣어 다시 만든 기록
                db.add(AdminAuditLog(admin_id=agent.id, action="draft_generate", target_type="inquiry",
                                     target_id=inquiry.id, created_at=sent_at - timedelta(minutes=3),
                                     detail={"response_id": draft.id, "replaced": False,
                                             "instruction": rng.choice(REDRAFT_ASKS), "llm_model": LLM_LABEL}))
            draft.final_text = final
            draft.status, draft.approved_by, draft.approved_at = "발송", agent.id, sent_at
            draft.is_edited = final != draft.draft_text
            response = draft
        else:  # 상담원이 직접 작성
            response = Response(inquiry_id=inquiry.id, draft_text=sc.answer, final_text=sc.answer,
                                generated_by="agent_user", used_faq_ids=[], status="발송", approved_by=agent.id,
                                approved_at=sent_at, created_at=sent_at - timedelta(minutes=2))
            db.add(response)
            db.flush()
            db.add(AdminAuditLog(admin_id=agent.id, action="response_create", target_type="inquiry",
                                 target_id=inquiry.id, created_at=sent_at - timedelta(minutes=2),
                                 detail={"response_id": response.id}))
        db.flush()
        db.add(AdminAuditLog(admin_id=agent.id, action="response_approve", target_type="inquiry", target_id=inquiry.id,
                             created_at=sent_at, detail={"response_id": response.id, "generated_by": response.generated_by,
                                                         "is_edited": response.is_edited, "after": "완료"}))
        if ticket:
            ticket.status, ticket.handled_by, ticket.handled_at = "승인", agent.id, sent_at
        _apply_done(db, sc, order, sent_at)   # 보낸 답변대로 주문·결제에도 반영 (취소·환불이 주문에 남지 않던 문제)
        _rate(response, now, sent_at, rng)
        _notify(db, inquiry, sent_at)
        if sc.title == "결제가 두 번 됐어요" and order:   # 상담원이 중복 승인 1건을 취소한 결과
            db.add(Payment(order_id=order.id, kind="승인 취소", method=order.payment_method, amount=order.amount,
                           at=sent_at - timedelta(minutes=5), memo="중복 승인 1건 취소"))
        inquiry.status, inquiry.updated_at = "완료", sent_at

        # 답변을 보고 다시 물어본 고객 (다시 담당자 처리로)
        if follow_ups < len(FOLLOW_UPS) and age > timedelta(days=2) and rng.random() < 0.15:
            at = sent_at + timedelta(hours=rng.randint(2, 20))
            db.add(CustomerMessage(inquiry_id=inquiry.id, content=FOLLOW_UPS[follow_ups], created_at=at))
            inquiry.status, inquiry.updated_at, inquiry.sla_started_at = "담당자 처리", at, at
            follow_ups += 1

    db.flush()
    _live_touches(db, now)
    return len(plan)


def _live_touches(db: Session, now: datetime) -> None:
    """실행 시각 기준의 최근 일: 고객 추가 문의 1건, 고객 👎 1건, 상담원 '알림 본 시각' (🔔 시연용)"""
    done = db.scalars(select(Response).join(Inquiry, Response.inquiry_id == Inquiry.id)
                      .join(AdminUser, Response.approved_by == AdminUser.id)
                      .where(Response.status == "발송", Inquiry.status == "완료", AdminUser.role == "agent")
                      .order_by(Response.approved_at.desc())).all()
    if done:   # 가장 최근에 상담원이 답한 문의에 고객이 다시 물어봄 → 담당자 처리로
        r = done[0]
        text, minutes = LIVE_FOLLOW_UP
        at = now - timedelta(minutes=minutes)
        db.add(CustomerMessage(inquiry_id=r.inquiry_id, content=text, created_at=at))
        r.inquiry.status, r.inquiry.updated_at, r.inquiry.sla_started_at = "담당자 처리", at, at
    if len(done) > 1:  # 그다음 답변에 고객이 '도움 안 됨'
        r = done[1]
        r.rating, r.rated_at = -1, now - timedelta(minutes=LIVE_BAD_RATING_MIN)
    used = {r.inquiry_id for r in done[:2]}
    # 시연 상담원(agent1 김하늘)의 문의를 먼저 (시연 부록 C)
    agent1 = db.scalar(select(AdminUser.id).where(AdminUser.username == "agent1"))
    picks = sorted((r for r in done if r.inquiry.title in LIVE_RECHECK and r.inquiry_id not in used),
                   key=lambda r: r.approved_by != agent1)   # 같은 상담원이면 가장 최근에 답한 문의 (done 은 최신순)
    target = picks[0] if picks else None
    if target:   # 보낸 답변을 '확인 후 안내' 답변으로 바꾸고 다시 안내 표시
        note, interim = LIVE_RECHECK[target.inquiry.title]
        minutes = LIVE_RECHECK_MIN
        target.draft_text = target.final_text = interim
        target.is_edited = target.generated_by == "llm"
        target.rating = target.rated_at = None
        inquiry = target.inquiry
        inquiry.recheck_note, inquiry.recheck_due_at = note, now + timedelta(minutes=minutes)
        inquiry.recheck_by, inquiry.recheck_at = target.approved_by, target.approved_at
        when = (as_utc(inquiry.recheck_due_at) + timedelta(hours=9)).strftime("%m/%d %H:%M")
        db.add(AdminAuditLog(admin_id=target.approved_by, action="recheck_set", target_type="inquiry", target_id=inquiry.id,
                             created_at=target.approved_at, detail={"before": None, "after": {"note": note, "due_at": when},
                                                                    "summary": f"{note} (기한 {when})"}))
    for user in db.scalars(select(AdminUser)):
        user.notifications_seen_at = now - timedelta(hours=SEEN_HOURS)
    db.flush()


def rule_decides(sc: Scenario, text: str) -> bool:
    """서버 규칙(prompts.decide_by_rule)이 LLM 없이 담당자 연결로 보내는 문의인지 (시연 데이터가 규칙과 맞는지 확인용)"""
    conf = sc.confidence if sc.confidence < CONFIDENCE_THRESHOLD else 0.95
    return (conf < CONFIDENCE_THRESHOLD or get_urgency(sc.category, sc.sentiment, text) == "높음"
            or get_route(sc.category) == "이관형")


def _apply_done(db: Session, sc: Scenario, order: Order | None, at: datetime) -> None:
    """처리 완료된 문의: 상담원이 보낸 답변 내용대로 주문·결제 상태를 맞춤 (실제 바로 처리·티켓 승인과 같은 결과)"""
    if order is None:
        return
    db.flush()   # 앞에서 db.add 한 결제(중복 승인·환불 예정)까지 아래 조회에 보이게
    payments = db.scalars(select(Payment).where(Payment.order_id == order.id).order_by(Payment.at, Payment.id)).all()
    if sc.title in ("주문 취소해 주세요", "무통장 입금한 주문 취소"):
        order.order_status, order.shipping_status = "취소", None
        db.add(Payment(order_id=order.id, kind="승인 취소", method=order.payment_method, amount=order.amount, at=at,
                       memo="주문 취소 (티켓 승인)"))
    elif sc.title == "수량 일부만 취소하고 싶어요" and (order.quantity or 1) >= 2:
        refund, fee, left = partial_refund(order.amount, order.quantity, 1)
        db.add(Payment(order_id=order.id, kind="승인 취소", method=order.payment_method, amount=refund, at=at,
                       memo="부분 취소 1개" + (f" · 3만원 미만이 되어 배송비 {fee:,}원 차감" if fee else "")))
        order.quantity, order.amount = order.quantity - 1, left
    elif sc.title == "환불이 아직 안 들어왔어요":
        for p in payments:
            if p.kind == "환불" and p.status == "예정":
                p.status, p.at, p.memo = "완료", at, "검수 지연 확인 후 환불 처리"
    elif sc.title == "결제가 두 번 됐어요":
        dup = [p for p in payments if p.kind == "승인"][-1:]
        for p in dup:
            db.add(Payment(order_id=order.id, kind="승인 취소", method=p.method, amount=p.amount, at=at,
                           memo=f"중복 승인 1건 취소 (승인번호 {p.approval_no})"))


def _scenario_details(db: Session, sc: Scenario, order: Order | None, customer: Customer, created: datetime,
                      rng: random.Random) -> None:
    """문의 내용과 맞도록 주문·고객 상세를 덧붙임: 상담원이 주문 정보 카드에서 근거를 바로 확인할 수 있게"""
    if sc.title == "결제가 두 번 됐어요" and order:   # 같은 금액 승인이 40초 간격으로 두 번
        first = as_utc(order.paid_at) or as_utc(order.ordered_at)
        db.add(Payment(order_id=order.id, kind="승인", method=order.payment_method, amount=order.amount,
                       approval_no=approval_no(rng), at=first + timedelta(seconds=40)))
    elif sc.title in ("환불이 아직 안 들어왔어요", "환불 금액이 적게 들어왔어요") and order:
        delivered = as_utc(order.delivered_at) or created - timedelta(days=10)
        late = sc.title == "환불이 아직 안 들어왔어요"
        order.return_requested_at = max(delivered + timedelta(days=1), created - timedelta(days=9 if late else 5))
        order.picked_up_at = order.return_requested_at + timedelta(days=1, hours=rng.randint(1, 8))
        if late:   # 회수는 끝났는데 환불 예정일이 지남 (검수 지연)
            db.add(Payment(order_id=order.id, kind="환불", status="예정", method=order.payment_method, amount=order.amount,
                           at=order.picked_up_at + timedelta(days=3), memo="물류센터 검수 대기 중"))
        else:      # 단순 변심 반품 → 왕복 배송비 차감 (docs/shop_policy.md)
            db.add(Payment(order_id=order.id, kind="환불", method=order.payment_method, amount=order.amount - 6000,
                           at=created - timedelta(days=1), memo="단순 변심 반품 왕복 배송비 6,000원 차감"))
    elif sc.title == "무통장 입금한 주문 취소" and order:   # 무통장입금 결제 (입금 확인은 주문 몇 시간 뒤)
        order.payment_method = "무통장입금"
        order.paid_at = as_utc(order.ordered_at) + timedelta(hours=rng.randint(2, 8))
        for p in order.payments:
            p.method, p.at = "무통장입금", order.paid_at
    elif sc.title == "수량 일부만 취소하고 싶어요" and order and order.quantity < 2:
        unit = order.amount
        order.quantity, order.amount = 2, unit * 2
        for p in order.payments:
            if p.kind == "승인":
                p.amount = order.amount
    elif sc.title == "적립금이 사라졌어요":   # 1년 전 적립금 5천원이 어제 유효기간 만료로 소멸
        earned = created - timedelta(days=366)
        db.add(PointHistory(customer_id=customer.id, amount=5000, reason="이벤트 적립", at=earned,
                            expires_at=created - timedelta(days=1)))
        db.add(PointHistory(customer_id=customer.id, amount=-5000, reason="유효기간 만료 (1년)", at=created - timedelta(days=1)))
    elif sc.title == "적립금 언제 들어오나요" and order:   # 구매 확정 전이라 적립 예정
        db.add(PointHistory(customer_id=customer.id, amount=int(order.amount * 0.01), reason="구매 적립 (구매 확정 후)",
                            status="예정", at=created, order_number=order.order_number))


def _steps(sc: Scenario) -> list[str]:
    """에이전트 그래프(graph.py)에서 이 시나리오가 지나가는 노드 이름"""
    steps = ["FAQ 검색", "규칙 판단"] + (["LLM 판단"] if sc.decided_by == "LLM" else []) + ["주문 본인 확인"]
    if sc.decision == "자동 답변":
        return steps + ["FAQ 답변", "답변 검사"]
    return steps + [{"FAQ 검색": "FAQ 기록"}.get(sc.tool, sc.tool)]


def _rate(response: Response, now: datetime, sent_at: datetime, rng: random.Random) -> None:
    """하루 지난 답변의 60%에 고객 평가 (80%는 도움됨)"""
    if now - sent_at > timedelta(days=1) and rng.random() < 0.6:
        response.rating = 1 if rng.random() < 0.8 else -1
        response.rated_at = sent_at + timedelta(hours=rng.randint(1, 20))


def _notify(db: Session, inquiry: Inquiry, at: datetime) -> None:
    db.add(Notification(inquiry_id=inquiry.id, channel="email", recipient=inquiry.customer_email,
                        subject="[InquAI 쇼핑] 문의하신 내용에 답변이 등록되었습니다",
                        body=f"{inquiry.customer_name}님, 문의({inquiry.inquiry_number})에 답변이 등록되었습니다.",
                        status="기록", created_at=at))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="시연용 DB 만들기 (개발 DB를 비우고 다시 채움)")
    p.add_argument("--reset", action="store_true", help="이 옵션이 있어야 실행합니다 (지금 DB를 비움)")
    args = p.parse_args()
    if not args.reset:
        raise SystemExit("지금 개발 DB를 비우고 시연 데이터로 다시 채웁니다. 계속하려면 --reset 을 붙여 실행하세요.")

    seed_admin.check_passwords()
    stamp = datetime.now(KST).strftime("%Y%m%d-%H%M%S")
    saved = backup(stamp)
    if saved:
        print(f"[백업] {saved.relative_to(ROOT)}")

    Base.metadata.drop_all(engine)
    init_db()
    with SessionLocal() as db:
        seed_admin.seed_accounts(db)
        seed_data.seed_faqs(db)
        seed_data.seed_orders(db, reset=False)
        db.flush()
        seed_admin.seed_customer_passwords(db)
        n = seed_inquiries(db)
        db.commit()
    print(f"[시연 문의] 최근 {DAYS}일 {n}건 · 조회 비밀번호 {DEMO_LOOKUP_PASSWORD} (고객 이메일 customerNN@example.com)")
    print("서버가 켜져 있다면 다시 켜 주세요 (FAQ 검색이 새 DB를 읽도록).")


if __name__ == "__main__":
    main()
