"""상담원이 문의 상세에서 바로 처리하는 일 (조건 검사 + 처리 + 기록).

| 처리 | 조건 | 결과 |
| --- | --- | --- |
| address 배송지 변경 | 출고 전 | 주문 배송지 변경 |
| option 옵션 변경 | 출고 전 + 같은 상품의 다른 옵션, 재고가 주문 수량 이상 | 상품명의 옵션(괄호) 변경, 가격 같음, 재고 이동 (새 옵션 -수량, 원래 옵션 +수량) |
| partial_cancel 부분 취소 | 출고 전 + 수량 2개 이상, 남기는 수량 1개 이상 | 수량·금액 줄임 + 결제 내역 '승인 취소'(부분, 3만원 미만이 되면 배송비 3,000원 차감) + 열린 취소 티켓은 승인 처리 + 재고 +취소 수량 |
| duplicate_cancel 중복 승인 취소 | 중복 결제 의심 (같은 금액 승인 10분 안에 두 번) | 결제 내역 '승인 취소' 1건 |
| points 보상 적립금 | 쇼핑몰 고객 + 한도 (상담원 3,000원, 관리자 50,000원) | 적립금 내역 +금액 |
| coupon 사과 쿠폰 | 쇼핑몰 고객 + 쿠폰 종류별 권한 | 쿠폰 발급 (30일) |
| return 반품 회수 접수 | 배송 완료 + 기한 안 (단순 변심 7일, 불량·오배송 30일) + 아직 접수 전 | 반품 접수 시각, 회수 예정 안내 |
| exchange_fee 교환 배송비 받기 | 배송 완료 + 단순 변심 교환 기한(7일) 안 + 아직 받지 않음 | 적립금 -6,000원(잔액 있을 때) 또는 결제 요청 (services/exchange_fee.py) |

주문 처리는 **문의에 적힌 주문이고 문의 이메일과 주문자 이메일이 같을 때만** 합니다 (본인 확인).
모든 처리는 작업 기록(order_action)에 바뀌기 전·후와 함께 남고, 문의 처리 이력·AI 초안의 처리 기록에 들어갑니다.
"""

from datetime import timedelta

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.errors import AppError
from backend.database.models import (AdminUser, Coupon, Customer, Inquiry, Order, Payment, PointHistory, Ticket,
                                     as_utc, utcnow)
from backend.services import exchange_fee, inventory
from backend.services.audit import add_audit
from backend.services.inventory import split_product

from backend.services.policy import (CANCELLABLE, DEFECT_RETURN_DAYS, FREE_SHIPPING_MIN, RETURN_DAYS, RETURN_FEE,  # noqa: F401
                                     SHIPPING_FEE, partial_refund)
POINT_LIMIT = {"agent": 3000, "admin": 50000}     # 1회 보상 적립금 한도
DUPLICATE_WINDOW = timedelta(minutes=10)

# 상품 옵션·재고는 product_options 표 (backend/services/inventory.py)

# 사과 쿠폰: 이름 → (혜택, 최소 주문 금액, 상담원도 발급 가능)
COUPONS = {
    "사과 쿠폰 3,000원": ("3,000원 할인", 20000, True),
    "무료배송 쿠폰": ("배송비 무료", 0, True),
    "사과 쿠폰 5,000원": ("5,000원 할인", 30000, False),
}


def duplicates(order: Order) -> list[Payment]:
    """아직 정리되지 않은 중복 승인: 같은 금액 승인이 10분 안에 두 번 있었고, 승인 합계 - 승인 취소 합계가
    지금 내야 할 금액(주문 금액, 취소된 주문은 0)보다 많을 때 → 뒤 승인 1건.
    (금액으로 따지므로 부분 취소 → 중복 승인 취소 → 전체 취소 순서여도 정리된 경고가 다시 뜨지 않음)"""
    approvals = [p for p in order.payments if p.kind == "승인"]
    dup = [b for a, b in zip(approvals, approvals[1:])
           if a.amount == b.amount and as_utc(b.at) - as_utc(a.at) <= DUPLICATE_WINDOW]
    if not dup:
        return []
    # 교환 배송비(추가 결제)를 돌려준 승인 취소는 주문 결제와 무관 → 빼고 셈
    paid = sum(p.amount for p in approvals) - sum(p.amount for p in order.payments
                                                  if p.kind == "승인 취소" and not (p.memo or "").startswith("교환 반려"))
    # 부분 취소로 3만원 미만이 되어 뺀 배송비는 고객이 내야 할 돈 (order.amount 에는 없음). 빼먹으면 3,000원만큼
    # '더 냈다'로 보여 중복 승인 취소를 또 할 수 있었음 (2026-11-30 점검: 100,000원 받고 122,000원 환불)
    kept_fee = sum(SHIPPING_FEE for p in order.payments
                   if p.kind == "승인 취소" and (p.memo or "").startswith("부분 취소") and "배송비" in (p.memo or ""))
    owed = 0 if order.order_status == "취소" else order.amount + kept_fee
    return dup[-1:] if paid > owed else []


def won(n: int) -> str:
    return f"{n:,}원"


def _order(db: Session, inquiry: Inquiry) -> Order:
    if not inquiry.order_number:
        raise AppError(409, "문의에 주문번호가 없어 처리할 수 없습니다. 고객에게 주문번호를 먼저 받아 주세요.", "NO_ORDER")
    row = db.execute(select(Order, Customer).join(Customer).where(Order.order_number == inquiry.order_number)).first()
    if row is None:
        raise AppError(404, "주문을 찾을 수 없습니다.", "NOT_FOUND")
    order, customer = row
    if customer.email.lower() != inquiry.customer_email.lower():
        raise AppError(409, "문의 이메일과 주문자 이메일이 달라 처리할 수 없습니다. 본인 확인 후 진행해 주세요.", "NOT_OWNER")
    return order


def _customer(db: Session, inquiry: Inquiry) -> Customer:
    c = db.scalar(select(Customer).where(func.lower(Customer.email) == inquiry.customer_email.lower()))
    if c is None:
        raise AppError(404, "쇼핑몰 고객 정보가 없어 적립금·쿠폰을 줄 수 없습니다 (비회원).", "NOT_MEMBER")
    return c


def _before_shipping(order: Order) -> None:
    if order.order_status not in CANCELLABLE:
        raise AppError(409, f"이미 '{order.order_status}' 상태라 바꿀 수 없습니다 (출고 전에만 가능).", "INVALID_STATE")


def run(db: Session, request: Request, user: AdminUser, inquiry: Inquiry, action: str, body: dict) -> str:
    """처리하고 기록을 남긴 뒤, 화면에 보여 줄 결과 문장을 돌려줌 (커밋은 부르는 쪽에서)"""
    now = utcnow()
    before: dict = {}
    after: dict = {}
    order: Order | None = None

    if action == "address":
        order = _order(db, inquiry)
        _before_shipping(order)
        address = (body.get("address") or "").strip()
        if len(address) < 5:
            raise AppError(422, "새 배송지를 정확히 적어 주세요.", "VALIDATION_ERROR")
        before, after = {"address": order.shipping_address}, {"address": address}
        order.shipping_address = address
        summary = f"배송지 변경: {address}"

    elif action == "option":
        order = _order(db, inquiry)
        _before_shipping(order)
        base, current = split_product(order.product_name)
        new = (body.get("option") or "").strip()
        target = inventory.get(db, base, new)
        if target is None:
            raise AppError(422, "이 상품에 없는 옵션입니다.", "VALIDATION_ERROR")
        if new == current:
            raise AppError(422, "지금과 같은 옵션입니다.", "VALIDATION_ERROR")
        qty = order.quantity or 1
        if target.stock < qty:
            left = "품절" if target.stock <= 0 else f"재고 {target.stock}개뿐"
            raise AppError(409, f"'{new}'은(는) {left}이라 바꿀 수 없습니다 (주문 수량 {qty}개).", "SOLD_OUT")
        before, after = {"option": current, "stock": target.stock}, {"option": new, "stock": target.stock - qty}
        target.stock -= qty
        inventory.restock(db, order.product_name, qty)   # 원래 옵션은 재고로 돌아감
        order.product_name = f"{base} ({new})"
        summary = f"옵션 변경: {current or '옵션 없음'} → {new}"
        # 색상·사이즈를 잘못 골라 들어온 취소 요청은 옵션 변경으로 해결됨 → 열린 취소 요청도 처리 (승인 대기에 남지 않게)
        for t in db.scalars(select(Ticket).where(Ticket.inquiry_id == inquiry.id, Ticket.ticket_type == "취소",
                                                 Ticket.status == "접수")):
            t.status, t.memo, t.handled_by, t.handled_at = "승인", f"취소 대신 옵션 변경({new})으로 처리", user.id, now
            summary += " · 취소 요청은 옵션 변경으로 처리"

    elif action == "partial_cancel":
        order = _order(db, inquiry)
        _before_shipping(order)
        count = int(body.get("count") or 0)
        qty = order.quantity or 1
        if not 1 <= count < qty:
            raise AppError(422, f"1개부터 {qty - 1}개까지 취소할 수 있습니다 (전부 취소는 취소 티켓 승인으로).", "VALIDATION_ERROR")
        # 무료배송이던 주문이 3만원 미만이 되면 처음 배송비 3,000원을 빼고 환불 (정책 F28, 미리 보기와 같은 계산)
        refund, fee, left = partial_refund(order.amount, qty, count)
        before, after = {"quantity": qty, "amount": order.amount}, {"quantity": qty - count, "amount": left, "shipping_fee": fee}
        order.quantity, order.amount = qty - count, left
        inventory.restock(db, order.product_name, count)   # 취소한 수량은 재고로
        db.add(Payment(order_id=order.id, kind="승인 취소", method=order.payment_method, amount=refund, at=now,
                       memo=f"부분 취소 {count}개" + (f" · 3만원 미만이 되어 배송비 {won(fee)} 차감" if fee else "")))
        for t in db.scalars(select(Ticket).where(Ticket.inquiry_id == inquiry.id, Ticket.ticket_type == "취소",
                                                 Ticket.status == "접수",
                                                 (Ticket.order_id == order.id) | Ticket.order_id.is_(None))):
            t.status, t.memo, t.handled_by, t.handled_at = "승인", f"부분 취소 {count}개로 처리", user.id, now
        summary = (f"부분 취소: {qty}개 → {qty - count}개 ({won(refund)} 승인 취소"
                   + (f", 무료배송 기준 3만원 미만이 되어 배송비 {won(fee)} 차감)" if fee else ")"))

    elif action == "duplicate_cancel":
        order = _order(db, inquiry)
        left = duplicates(order)
        if not left:
            raise AppError(409, "정리되지 않은 중복 승인이 없습니다.", "INVALID_STATE")
        target = left[0]
        db.add(Payment(order_id=order.id, kind="승인 취소", method=target.method, amount=target.amount, at=now,
                       memo=f"중복 승인 1건 취소 (승인번호 {target.approval_no})"))
        after = {"approval_no": target.approval_no, "amount": target.amount}
        summary = f"중복 승인 1건 취소: {won(target.amount)} (승인번호 {target.approval_no}, 카드사에 따라 3~5영업일 안에 반영)"

    elif action == "points":
        customer = _customer(db, inquiry)
        amount = int(body.get("amount") or 0)
        limit = POINT_LIMIT.get(user.role, 0)
        if not 100 <= amount <= limit:
            raise AppError(403 if amount > limit else 422,
                           f"보상 적립금은 100원~{won(limit)}까지 줄 수 있습니다" + (" (더 큰 금액은 관리자에게)." if user.role != "admin" else "."),
                           "LIMIT_EXCEEDED" if amount > limit else "VALIDATION_ERROR")
        reason = (body.get("reason") or "").strip()[:50] or "상담 보상"
        db.add(PointHistory(customer_id=customer.id, amount=amount, reason=f"상담 보상: {reason}", at=now,
                            expires_at=now + timedelta(days=365)))
        after = {"amount": amount, "reason": reason}
        summary = f"보상 적립금 {won(amount)} 지급 ({reason})"

    elif action == "coupon":
        customer = _customer(db, inquiry)
        name = body.get("coupon")
        if name not in COUPONS:
            raise AppError(422, "없는 쿠폰입니다.", "VALIDATION_ERROR")
        benefit, min_amount, agent_ok = COUPONS[name]
        if not agent_ok and user.role != "admin":
            raise AppError(403, f"'{name}'은(는) 관리자만 발급할 수 있습니다.", "LIMIT_EXCEEDED")
        db.add(Coupon(customer_id=customer.id, name=name, benefit=benefit, min_amount=min_amount,
                      expires_at=now + timedelta(days=30)))
        after = {"coupon": name}
        summary = f"쿠폰 발급: {name} ({benefit}, 30일)"

    elif action == "return":
        order = _order(db, inquiry)
        if order.order_status != "배송 완료" or not order.delivered_at:
            raise AppError(409, "배송 완료된 주문만 반품 회수를 접수할 수 있습니다.", "INVALID_STATE")
        if order.return_requested_at:
            raise AppError(409, "이미 반품이 접수된 주문입니다.", "INVALID_STATE")
        reason = body.get("reason") if body.get("reason") in ("단순 변심", "불량·오배송") else "단순 변심"
        days = DEFECT_RETURN_DAYS if reason == "불량·오배송" else RETURN_DAYS
        if now > as_utc(order.delivered_at) + timedelta(days=days):
            raise AppError(409, f"{reason} 반품 기한({days}일)이 지났습니다.", "INVALID_STATE")
        order.return_requested_at = now
        after = {"reason": reason}
        fee = "왕복 배송비 6,000원은 환불 금액에서 차감" if reason == "단순 변심" else "배송비는 쇼핑몰 부담"
        summary = f"반품 회수 접수 ({reason}): 1~3영업일 안에 택배 기사 방문, {fee}"

    elif action == "exchange_fee":
        order = _order(db, inquiry)
        if order.order_status != "배송 완료" or not order.delivered_at:
            raise AppError(409, "배송 완료된 주문만 교환 배송비를 받을 수 있습니다.", "INVALID_STATE")
        if now > as_utc(order.delivered_at) + timedelta(days=RETURN_DAYS):
            raise AppError(409, f"단순 변심 교환 기한({RETURN_DAYS}일)이 지났습니다.", "INVALID_STATE")
        how = body.get("method")
        if how == "points":
            from backend.services.inquiry_context import points_and_coupons   # inquiry_context 가 이 파일을 불러와서 여기서
            customer = _customer(db, inquiry)
            balance = points_and_coupons(db, customer)[0]["points_balance"] or 0
            exchange_fee.take_points(db, order, customer, balance)
            after = {"method": "적립금", "amount": RETURN_FEE}
            summary = f"교환 배송비 {won(RETURN_FEE)}을 적립금으로 받음 (잔액 {won(balance)} → {won(balance - RETURN_FEE)}). 회수를 접수해 주세요"
        elif how == "request":
            exchange_fee.request(db, order)
            after = {"method": "결제 요청", "amount": RETURN_FEE}
            summary = (f"교환 배송비 {won(RETURN_FEE)} 결제 요청: 고객 문의 화면(내 쇼핑 > 내 문의·문의 조회)에 "
                       "[교환 배송비 결제] 버튼이 생김. 결제가 확인되면 회수를 접수해 주세요")
        else:
            raise AppError(422, "받는 방법을 골라 주세요 (적립금 / 결제 요청).", "VALIDATION_ERROR")

    else:
        raise AppError(422, "알 수 없는 처리입니다.", "VALIDATION_ERROR")

    add_audit(db, request, "order_action", user, "inquiry", inquiry.id, kind=action, summary=summary,
              order_number=order.order_number if order else None, before=before, after=after)
    return summary
