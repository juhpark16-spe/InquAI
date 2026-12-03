"""부하 테스트 시나리오 (Locust, docs/load_test.md).

가짜 고객이 하는 일 (비율은 task 숫자):
  3  문의 쓰는 중 비슷한 FAQ 추천 (KURE 검색, 가벼움)
  1  문의 등록 → 분류 → FAQ 검색 → 규칙 / LLM 판단 → 자동 답변 또는 접수 (가장 무거움)
  1  내 문의 조회 (이메일 + 조회 비밀번호)

문의 글은 직접 쓴 시연용 문장만 씀 (AI Hub 데이터 아님). 긴급 규칙에 걸리는 문장(중복 결제)도 섞음.

실행 예 (부하 테스트 서버가 8002에 켜져 있을 때)
    locust -f loadtest/locustfile.py --host http://127.0.0.1:8002 --headless -u 20 -r 5 -t 60s
"""

import random
import uuid

from locust import HttpUser, between, task

TEXTS = [
    ("쿠폰 적용", "신규 가입 쿠폰을 받았는데 결제할 때 적용이 안 돼요. 최소 주문 금액 조건이 있나요?"),
    ("배송 기간", "주문하면 보통 며칠 만에 받을 수 있나요? 제주도도 같은가요?"),
    ("반품 배송비", "단순 변심으로 반품하면 배송비가 얼마나 드나요?"),
    ("적립금", "적립금은 언제 들어오고 유효기간이 있나요?"),
    ("사이즈 문의", "이 바지 허리 사이즈가 실측으로 몇 cm인가요?"),
    ("교환 방법", "사이즈가 안 맞아서 교환하고 싶은데 어떻게 신청하나요?"),
    ("결제 수단", "무통장 입금으로 결제하면 입금 기한이 언제까지인가요?"),
    ("중복 결제", "결제가 두 번 됐어요! 카드 승인 문자가 두 번 왔는데 당장 확인해 주세요."),
    ("회원 등급", "회원 등급은 어떻게 올라가나요? 등급별 혜택이 궁금해요."),
    ("재입고", "품절된 상품 재입고 알림은 어떻게 받을 수 있나요?"),
]
PASSWORD = "load1234"


class Customer(HttpUser):
    wait_time = between(2, 5)   # 행동 사이 2~5초 쉼 (사람이 읽고 쓰는 시간)

    def on_start(self):
        self.email = f"load-{uuid.uuid4().hex[:10]}@example.com"
        self.created = False

    @task(3)
    def suggest_faq(self):
        title, body = random.choice(TEXTS)
        self.client.post("/api/public/faqs/suggest", json={"q": body, "k": 3}, name="FAQ 추천")

    @task(1)
    def create_inquiry(self):
        title, body = random.choice(TEXTS)
        payload = {"customer_name": "부하테스트", "customer_email": self.email, "password": PASSWORD,
                   "title": title, "content": f"{body} ({uuid.uuid4().hex[:6]})", "privacy_agreed": True,
                   "client_request_id": uuid.uuid4().hex}
        with self.client.post("/api/inquiries", json=payload, name="문의 등록", catch_response=True) as r:
            if r.status_code == 201:
                self.created = True
                r.success()
            else:
                r.failure(f"{r.status_code} {r.text[:120]}")

    @task(1)
    def lookup(self):
        if not self.created:
            return
        self.client.post("/api/inquiries/lookup", json={"customer_email": self.email, "password": PASSWORD}, name="내 문의 조회")
