"""시연 데이터(seed_demo)가 화면이 쓰는 API에서 그대로 보이는지 확인"""

from datetime import timedelta

from sqlalchemy import func, select

from backend.database import seed_data
from backend.database.models import AdminUser, Inquiry, Response
from backend.database.models import Order, as_utc, utcnow
from backend.database.seed_data import PRODUCTS
from backend.database.seed_demo import DEMO_LOOKUP_PASSWORD, product_kind, seed_inquiries, short_name
from backend.services import sla
from backend.tests.conftest import TEST_PASSWORD


def login(client, username="admin"):
    r = client.post("/api/auth/login", json={"username": username, "password": TEST_PASSWORD})
    assert r.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies.get("csrf_token")


def seeded(db, now=None):
    seed_data.seed_faqs(db)
    seed_data.seed_orders(db, reset=False, now=now)
    db.flush()
    n = seed_inquiries(db, now=now)
    db.commit()
    return n


def last_tuesday_11am():
    """가장 최근 화요일 오전 11시(한국 시간, 지금보다 앞): 시연 데이터 수가 실행한 날·시각에 따라 달라지지 않게 고정할 때.
    seed_demo 는 '지금'부터 14일 치를 만들어 요일·시각에 따라 보낸 초안 수가 6~15건으로 바뀜 (목요일 오전이 가장 적음)"""
    kst_now = utcnow().astimezone(sla.KST)
    day = kst_now.replace(hour=11, minute=0, second=0, microsecond=0) - timedelta(days=(kst_now.weekday() - 1) % 7)
    if day > kst_now:
        day -= timedelta(days=7)
    return day


def test_seed_is_repeatable_and_consistent(db):
    n = seeded(db)
    assert n == db.scalar(select(func.count()).select_from(Inquiry)) > 30
    numbers = db.scalars(select(Inquiry.inquiry_number)).all()
    assert len(set(numbers)) == len(numbers)                     # 문의 번호 중복 없음
    statuses = set(db.scalars(select(Inquiry.status)))
    assert {"자동 처리", "완료"} <= statuses and statuses & {"검토 대기", "담당자 처리"}   # 처리된 것과 미처리가 섞임
    agent = db.scalar(select(AdminUser).where(AdminUser.username == "agent1"))
    open_rows = db.scalars(select(Inquiry).where(Inquiry.status.in_(("검토 대기", "담당자 처리")))).all()
    assert all(i.assigned_to == agent.id for i in open_rows if i.assigned_to)   # 사람이 볼 문의는 상담원에게
    sent = db.scalars(select(Response).where(Response.status == "발송")).all()
    assert any(r.rating == 1 for r in sent)                     # 고객 평가가 일부 있음
    assert all(r.approved_at >= r.inquiry.created_at for r in sent)
    assert all(i.updated_at >= i.created_at - timedelta(seconds=1) for i in db.scalars(select(Inquiry)))


def test_dashboard_and_lookup_show_demo_data(client, db):
    seeded(db)
    login(client)
    s = client.get("/api/stats/summary").json()
    assert s["kpi"]["total"] > s["previous"]["total"] > 0      # 지난주 대비 증감이 보임
    assert s["previous"]["auto_rate"] is not None
    assert s["now"]["open"] > 0
    assert s["ratings"]["ai"]["up"] + s["ratings"]["agent"]["up"] > 0
    assert len(client.get("/api/stats/activity").json()) == 8

    done = db.scalar(select(Inquiry).where(Inquiry.status == "완료"))
    detail = client.get(f"/api/inquiries/{done.id}").json()
    kinds = [h["kind"] for h in detail["history"]]
    assert kinds[0] == "received" and "sent" in kinds

    r = client.post("/api/inquiries/lookup", json={"customer_email": done.customer_email, "password": DEMO_LOOKUP_PASSWORD})
    assert r.status_code == 200
    assert done.inquiry_number in [i["inquiry_number"] for i in r.json()["items"]]


def test_inquiry_text_matches_ordered_product(db):
    assert all(product_kind(name) for name, _ in PRODUCTS)           # 모든 모의 상품에 종류가 있음
    seeded(db)
    with_order = db.scalars(select(Inquiry).where(Inquiry.order_number.is_not(None))).all()
    assert with_order
    for i in with_order:
        order = db.scalar(select(Order).where(Order.order_number == i.order_number))
        assert order.customer.email == i.customer_email              # 본인 주문
        assert short_name(order.product_name) in i.content, (i.content, order.product_name)
        assert as_utc(order.ordered_at) < as_utc(i.created_at)            # 주문한 뒤에 문의함
        if order.delivered_at:
            assert as_utc(order.delivered_at) < as_utc(i.created_at)
    broken = [i.content for i in with_order if "불량" in i.title or "불량 같" in i.content]
    assert not any("전원" in t and "이어폰" not in t for t in broken)  # 이불에 "전원이 안 켜져요" 같은 문장 없음


def test_live_set_is_relative_to_now(client, db):
    """시연 녹화 시각에도 화면이 살아 있게: 실행 시각 기준 미처리 문의 · 추가 문의 · 👎 · 새 알림"""
    from backend.database.seed_demo import LIVE, LIVE_RECHECK

    seeded(db)
    live_titles = {title for _, title in LIVE}
    open_titles = set(db.scalars(select(Inquiry.title).where(Inquiry.status.in_(("검토 대기", "담당자 처리")))))
    assert live_titles <= open_titles                                   # LIVE 문의는 모두 미처리

    login(client)
    due = [x["title"] for x in client.get("/api/stats/priorities").json()["due_soon"]]
    assert "출고가 너무 늦어요" in due                                   # 기한 35분 남은 문의가 임박 목록에
    p = client.get("/api/stats/priorities").json()
    assert p["recheck_total"] == 1 and p["rechecks"][0]["title"] in LIVE_RECHECK   # 확인 후 다시 안내 (기한 40분)

    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    login(client, "agent1")
    r = client.get("/api/notifications").json()
    kinds = {x["kind"] for x in r["items"] if x["unread"]}
    expected = {"followup", "bad_rating", "recheck"} | (set() if sla.is_weekend(utcnow()) else {"due_soon"})
    assert expected <= kinds    # 최근 일이 새 알림으로 (주말에는 답변 기한이 멈춰 '기한 임박' 알림이 없음)
    assert 0 < r["unread"] < len(r["items"])                             # 3시간보다 오래된 알림은 읽은 상태


def test_live_scenes_for_new_features(db):
    """새 기능 시연 장면: 무통장입금 취소 → 환불 계좌 필요 / 반품 신청 → 회수 접수 전이라 요청 카드에서 회수 접수부터"""
    from backend.services import refund_account
    seeded(db)
    bank = db.scalar(select(Inquiry).where(Inquiry.title == "무통장 입금한 주문 취소", Inquiry.status.in_(("검토 대기", "담당자 처리")))
                     .order_by(Inquiry.created_at.desc()).limit(1))
    order = db.scalar(select(Order).where(Order.order_number == bank.order_number))
    assert order.payment_method == "무통장입금" and all(p.method == "무통장입금" for p in order.payments)
    assert refund_account.needed(db, bank) and [t.ticket_type for t in bank.tickets] == ["취소"]

    ret = db.scalar(select(Inquiry).where(Inquiry.title == "반품 신청할게요", Inquiry.status.in_(("검토 대기", "담당자 처리")))
                    .order_by(Inquiry.created_at.desc()).limit(1))
    order = db.scalar(select(Order).where(Order.order_number == ret.order_number))
    assert order.order_status == "배송 완료" and order.return_requested_at is None              # 상담원이 회수 접수부터
    assert [(t.ticket_type, t.status) for t in ret.tickets] == [("환불", "접수")]


def test_scenarios_match_current_rules():
    """시연 시나리오가 지금 규칙과 맞음: 규칙이 담당자 연결로 보내는 문의는 '규칙·담당자 연결', 아니면 LLM 판단
    (2026-11-30 재점검: '아직도'가 든 출고 지연 문의를 LLM 초안으로, 규칙이 없는 '파손 → 규칙'을 넣어 두었었음)"""
    from backend.database.seed_demo import SCENARIOS, rule_decides
    for sc, _ in SCENARIOS:
        texts = list(sc.content.values()) if isinstance(sc.content, dict) else [sc.content]
        for text in texts:
            rule = rule_decides(sc, text.format(p="상품"))
            assert rule == (sc.decided_by == "규칙"), (sc.title, text)
            if rule:
                assert sc.decision == "담당자 연결", sc.title


def test_done_tickets_are_applied_to_orders(db):
    """처리 완료된 취소·환불·중복 승인은 보낸 답변대로 주문·결제에도 반영 (주문이 '출고 전'으로 남지 않게)"""
    from backend.database.models import Payment, Ticket
    seeded(db, now=last_tuesday_11am())
    for t in db.scalars(select(Ticket).where(Ticket.status == "승인", Ticket.ticket_type == "취소")):
        o = db.get(Order, t.order_id)
        cancels = db.scalars(select(Payment).where(Payment.order_id == o.id, Payment.kind == "승인 취소")).all()
        assert cancels, t.inquiry.title
        if t.inquiry.title == "주문 취소해 주세요":
            assert o.order_status == "취소"
    late = db.scalars(select(Payment).where(Payment.kind == "환불", Payment.status == "예정")).all()
    done_titles = {i.inquiry_number for i in db.scalars(select(Inquiry).where(Inquiry.status == "완료",
                                                                                Inquiry.title == "환불이 아직 안 들어왔어요"))}
    assert not [p for p in late if any(i.order_number == db.get(Order, p.order_id).order_number
                                       for i in db.scalars(select(Inquiry).where(Inquiry.inquiry_number.in_(done_titles))))]
