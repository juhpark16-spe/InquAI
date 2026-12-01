"""보관 기간이 지난 개인정보 지우기 (2026-11-30, 문의하기 화면 안내 "문의 처리 후 3년 보관"을 실제로 지키게).

    python -m backend.services.retention --dry-run    # 지울 대상만 셈 (아무것도 지우지 않음)
    python -m backend.services.retention              # 지움 (매일 한 번 돌리면 됨: 작업 스케줄러·cron)

지우는 것
- 처리가 끝난(완료·자동 처리) 지 3년이 지난 문의와 거기 딸린 것 전부: 고객 추가 문의·첨부 사진(파일 포함)·상담원 메모·
  AI 분석·답변·AI 실행 기록·티켓·알림 기록·분류 수정 기록
- data/backups/ 의 오래된 DB·사진 백업 (기본 30일): 시연 데이터 초기화(seed_demo --reset) 때 만든 백업에도 고객 정보가 있음
남기는 것
- 주문·고객 계정(쇼핑몰 쪽 정보, 이 서비스가 지울 대상이 아님), 관리 작업 기록(누가 무엇을 했는지, 감사용)
- 진행 중인 문의는 오래돼도 지우지 않음 (처리가 끝난 뒤부터 셈)
"""

import argparse
import shutil
import sys
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.database.models import (AgentLog, AnalysisResult, Attachment, CustomerMessage, Inquiry, InquiryNote,
                                     LabelCorrection, Notification, Response, Ticket, as_utc, utcnow)

RETENTION_YEARS = 3
BACKUP_DAYS = 30
DONE = ("완료", "자동 처리")
CHILDREN = (Attachment, CustomerMessage, InquiryNote, AnalysisResult, Response, AgentLog, Ticket, Notification, LabelCorrection)
BACKUP_DIR = Path(__file__).resolve().parents[2] / "data" / "backups"


def expired_inquiries(db: Session, now=None, years: int = RETENTION_YEARS) -> list[Inquiry]:
    """처리가 끝난 지(마지막 변경 기준) 보관 기간이 지난 문의"""
    cutoff = (now or utcnow()) - timedelta(days=365 * years)
    rows = db.scalars(select(Inquiry).where(Inquiry.status.in_(DONE))).all()
    return [i for i in rows if as_utc(i.updated_at or i.created_at) < cutoff]


def purge_inquiries(db: Session, inquiries: list[Inquiry]) -> int:
    """문의와 딸린 기록·사진 파일을 지움. 커밋은 부르는 쪽에서"""
    from backend.services import uploads

    ids = [i.id for i in inquiries]
    if not ids:
        return 0
    for a in db.scalars(select(Attachment).where(Attachment.inquiry_id.in_(ids))):
        try:
            uploads.file_path(a).unlink(missing_ok=True)
        except OSError:
            pass
    for model in CHILDREN:   # 사진(메시지를 가리킴)부터, 문의를 가리키는 것들을 먼저 지움
        db.execute(delete(model).where(model.inquiry_id.in_(ids)))
    db.execute(delete(Inquiry).where(Inquiry.id.in_(ids)))
    return len(ids)


def old_backups(days: int = BACKUP_DAYS, folder: Path = BACKUP_DIR) -> list[Path]:
    if not folder.exists():
        return []
    cutoff = time.time() - days * 86400
    return [p for p in folder.iterdir() if p.stat().st_mtime < cutoff]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="보관 기간이 지난 문의·백업 지우기")
    p.add_argument("--dry-run", action="store_true", help="지울 대상만 셈")
    p.add_argument("--years", type=int, default=RETENTION_YEARS)
    p.add_argument("--backup-days", type=int, default=BACKUP_DAYS)
    args = p.parse_args()
    from backend.database.session import SessionLocal

    with SessionLocal() as db:
        targets = expired_inquiries(db, years=args.years)
        backups = old_backups(args.backup_days)
        print(f"보관 기간({args.years}년)이 지난 처리 끝난 문의 {len(targets)}건 · {args.backup_days}일 지난 백업 {len(backups)}개")
        if args.dry_run:
            return
        n = purge_inquiries(db, targets)
        db.commit()
    for b in backups:
        shutil.rmtree(b, ignore_errors=True) if b.is_dir() else b.unlink(missing_ok=True)
    print(f"[지움] 문의 {n}건 · 백업 {len(backups)}개")


if __name__ == "__main__":
    main()
