"""환불 계좌: 무통장입금 주문을 취소·반품할 때 돈을 돌려받을 계좌 (정책 F29: 환불 계좌로 1~2영업일).

- 고객은 문의하기·추가 문의의 '환불 계좌' 칸(은행 / 예금주 / 계좌번호)으로 보냄. 문의 글에 계좌번호를 적지 않게 안내.
- 문의 글과 따로 저장(inquiries.refund_*)하고 **AI 분석·초안에는 넘기지 않음** (문의 글은 OpenAI로 보내지기 때문).
  AI 초안 입력에는 '받음 / 아직 없음'만 들어감.
- 고객 화면에는 가려서(국민은행 ****9012 · 홍*동), 상담원 화면도 가려서 보이고 [번호 보기]를 누를 때만 전체 번호 →
  그때마다 작업 기록(refund_account_view)에 남김.
- **예금주·계좌번호는 암호화해서 저장** (Fernet = AES-128-CBC + HMAC-SHA256, cryptography 패키지).
  DB 파일이 새어 나가도 번호를 읽을 수 없음. 은행 이름만 그대로 (그것만으로는 개인을 알 수 없음).
  열쇠는 .env 의 REFUND_ACCOUNT_KEY, 비어 있으면 JWT_SECRET_KEY 에서 만들어 씀.
- **열쇠 바꾸기**: 새 열쇠를 REFUND_ACCOUNT_KEY 에, 예전 열쇠를 REFUND_ACCOUNT_OLD_KEYS(쉼표로 여러 개)에 넣고 서버를 켜면
  reencrypt() 가 예전 열쇠로 잠긴 계좌를 새 열쇠로 다시 잠금 → 그다음부터 예전 열쇠는 지워도 됨.
  JWT_SECRET_KEY 에서 만든 열쇠는 늘 '예전 열쇠'로 함께 써서, 전용 열쇠로 옮겨도 그동안 받은 계좌를 읽을 수 있음.
- 암호화 전에 평문으로 저장된 값도 서버가 켜질 때 reencrypt() 가 암호화해 바꿈.
"""

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.database.models import Inquiry, utcnow
from backend.services.inquiry_context import order_card

BANKS = ("국민은행", "신한은행", "우리은행", "하나은행", "농협은행", "기업은행", "SC제일은행", "카카오뱅크", "토스뱅크", "케이뱅크",
         "새마을금고", "우체국", "수협은행", "부산은행", "대구은행", "광주은행", "경남은행", "전북은행", "씨티은행")
NEEDS_CATEGORIES = ("주문 취소", "반품·환불")


TOKEN_PREFIX = "gAAAAA"   # Fernet 암호문은 늘 이렇게 시작 (평문 계좌번호·이름과 구별)
UNREADABLE = "(열 수 없음)"   # 열쇠가 바뀌어 풀 수 없을 때


def _jwt_key(jwt_secret: str) -> str | None:
    """JWT 열쇠에서 만든 환불 계좌용 열쇠 (같은 값을 그대로 쓰지 않게 앞에 용도 이름을 붙임)"""
    if len(jwt_secret) < 32:
        return None
    return base64.urlsafe_b64encode(hashlib.sha256(b"inquai-refund-account:" + jwt_secret.encode()).digest()).decode()


def build_keys(current: str, old: str, jwt_secret: str) -> tuple[Fernet, MultiFernet]:
    """(새로 잠글 열쇠, 풀 때 써 볼 열쇠들: 새 열쇠 → 예전 열쇠 → JWT에서 만든 열쇠)"""
    derived = _jwt_key(jwt_secret)
    names = [k.strip() for k in [current, *old.split(",")] if k.strip()]
    if derived and derived not in names:
        names.append(derived)
    if not names:
        raise RuntimeError(".env 의 REFUND_ACCOUNT_KEY(또는 JWT_SECRET_KEY)를 넣어 주세요.")
    try:
        keys = [Fernet(k.encode()) for k in names]
    except ValueError as e:
        raise RuntimeError("REFUND_ACCOUNT_KEY·REFUND_ACCOUNT_OLD_KEYS 값이 Fernet 열쇠 형식이 아닙니다 (.env.example 의 만드는 명령 참고).") from e
    return keys[0], MultiFernet(keys)


@lru_cache
def _keys() -> tuple[Fernet, MultiFernet]:
    s = get_settings()
    return build_keys(s.refund_account_key, s.refund_account_old_keys, s.jwt_secret_key)


def encrypt(value: str) -> str:
    return _keys()[0].encrypt(value.encode()).decode()


def decrypt(value: str | None) -> str | None:
    """암호문 → 원래 값. 암호화 전 평문이면 그대로, 어느 열쇠로도 못 풀면 UNREADABLE"""
    if not value:
        return value
    if not value.startswith(TOKEN_PREFIX):
        return value
    try:
        return _keys()[1].decrypt(value.encode()).decode()
    except InvalidToken:
        return UNREADABLE


def save(inquiry: Inquiry, bank: str, holder: str, number: str) -> None:
    inquiry.refund_bank = bank
    inquiry.refund_holder = encrypt(holder.strip())
    inquiry.refund_account = encrypt("".join(ch for ch in number if ch.isdigit()))   # 숫자만, 암호화해서
    inquiry.refund_account_at = utcnow()


def reencrypt(db: Session) -> int:
    """서버가 켜질 때: 평문으로 남은 값은 암호화하고, 예전 열쇠로 잠긴 값은 새 열쇠로 다시 잠금. 바꾼 문의 수를 돌려줌
    (어느 열쇠로도 못 푸는 값은 그대로 둠 → 화면에 '(열 수 없음)')"""
    current, every = _keys()
    rows = db.scalars(select(Inquiry).where(or_(Inquiry.refund_account.is_not(None), Inquiry.refund_holder.is_not(None)))).all()
    count = 0
    for inquiry in rows:
        changed = False
        for field in ("refund_account", "refund_holder"):
            value = getattr(inquiry, field)
            if not value:
                continue
            if not value.startswith(TOKEN_PREFIX):
                setattr(inquiry, field, encrypt(value))
                changed = True
                continue
            try:
                current.decrypt(value.encode())            # 이미 새 열쇠
            except InvalidToken:
                try:
                    setattr(inquiry, field, every.rotate(value.encode()).decode())
                    changed = True
                except InvalidToken:
                    pass
        count += changed
    return count


def _mask_name(name: str) -> str:
    return name[0] + "*" * (len(name) - 2) + name[-1] if len(name) > 2 else name[0] + "*"


def masked(inquiry: Inquiry) -> dict | None:
    """가린 계좌 (고객 화면·상담원 화면 기본): 은행 · 끝 4자리 · 예금주 가운데 가림"""
    if not inquiry.refund_account:
        return None
    holder, number = decrypt(inquiry.refund_holder), decrypt(inquiry.refund_account)
    return {"bank": inquiry.refund_bank, "holder": holder if holder == UNREADABLE else _mask_name(holder or "?"),
            "number": number if number == UNREADABLE else f"****{number[-4:]}", "registered_at": inquiry.refund_account_at}


def full(inquiry: Inquiry) -> dict | None:
    """전체 계좌 (상담원이 [번호 보기]를 누를 때만, 부르는 쪽에서 작업 기록을 남김)"""
    if not inquiry.refund_account:
        return None
    return {"bank": inquiry.refund_bank, "holder": decrypt(inquiry.refund_holder), "number": decrypt(inquiry.refund_account),
            "registered_at": inquiry.refund_account_at}


def needed(db: Session, inquiry: Inquiry) -> bool:
    """환불 계좌가 필요한데 아직 없음: 무통장입금 주문 + 취소·반품 문의(또는 그 요청이 반려되지 않음)"""
    if inquiry.refund_account:
        return False
    card = order_card(db, inquiry)
    if not card or not card.get("found") or card.get("payment_method") != "무통장입금" or card.get("email_match") is False:
        return False
    asked = any(t.ticket_type in ("취소", "환불") and t.status != "반려" for t in inquiry.tickets)
    category = inquiry.analysis.category if inquiry.analysis else None
    return asked or category in NEEDS_CATEGORIES


def refund_to_original(db: Session, inquiry: Inquiry) -> bool:
    """본인 주문이 확인됐고 무통장입금이 아님 → 취소·반품 환불은 결제한 수단(카드·간편결제 등)으로 자동 (계좌가 필요 없음).
    문의 조회가 글 속 '환불'이라는 말만 보고 계좌 칸을 띄우지 않게 (2026-11-30, 간편결제 주문에 '무통장으로 환불해 주세요')"""
    card = order_card(db, inquiry)
    return bool(card and card.get("found") and card.get("email_match") is not False
                and card.get("payment_method") and card.get("payment_method") != "무통장입금")
