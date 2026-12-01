"""보관 기간 정리(backend/services/retention.py)와 사진 위치 정보 지우기(uploads.strip_metadata) (2026-11-30)"""

from datetime import timedelta

from sqlalchemy import select

from backend.database.models import AnalysisResult, Attachment, CustomerMessage, Inquiry, Response, utcnow
from backend.services import retention, uploads


def _jpeg_with_exif() -> bytes:
    exif = b"Exif\x00\x00GPS-37.5665N126.9780E"
    app1 = b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif
    dqt = b"\xff\xdb\x00\x04\x00\x00"
    return b"\xff\xd8" + app1 + dqt + b"\xff\xda\x00\x02" + b"IMAGEDATA" + b"\xff\xd9"


def test_strip_jpeg_exif_keeps_image():
    data = _jpeg_with_exif()
    out = uploads.strip_metadata(data, "image/jpeg")
    assert b"GPS" not in out and b"Exif" not in out
    assert out.startswith(b"\xff\xd8") and b"\xff\xdb" in out and out.endswith(b"IMAGEDATA\xff\xd9")


def test_strip_png_text_chunks():
    def chunk(kind, body=b""):
        return len(body).to_bytes(4, "big") + kind + body + b"\x00\x00\x00\x00"
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"x" * 13) + chunk(b"eXIf", b"GPS") + chunk(b"tEXt", b"Location") + chunk(b"IEND")
    out = uploads.strip_metadata(png, "image/png")
    assert b"GPS" not in out and b"Location" not in out and b"IHDR" in out and b"IEND" in out


def test_broken_file_is_left_as_is():
    bad = b"\xff\xd8\xff\xe1\xff\xff"
    assert uploads.strip_metadata(bad, "image/jpeg") == bad


def test_upload_removes_location(client):
    r = client.post("/api/inquiries/uploads", files={"file": ("p.jpg", _jpeg_with_exif(), "image/jpeg")})
    assert r.status_code == 201


def _inquiry(db, n, status, days_ago):
    at = utcnow() - timedelta(days=days_ago)
    i = Inquiry(inquiry_number=f"INQ-R-{n}", customer_name="고객", customer_email=f"r{n}@example.com", title="t",
                content="내용", status=status, created_at=at, updated_at=at)
    db.add(i)
    db.flush()
    db.add_all([CustomerMessage(inquiry_id=i.id, content="추가"), Response(inquiry_id=i.id, draft_text="답", status="발송"),
                AnalysisResult(inquiry_id=i.id, category="배송", confidence=0.9, sentiment="중립", sentiment_confidence=0.9,
                               urgency="낮음", route="조회형", decision="자동 답변", decided_by="LLM", model_version="t", scores={})])
    return i


def test_purge_only_finished_inquiries_past_retention(db):
    old_done = _inquiry(db, 1, "완료", 365 * 3 + 10)
    old_open = _inquiry(db, 2, "담당자 처리", 365 * 3 + 10)     # 진행 중이면 오래돼도 남김
    recent = _inquiry(db, 3, "자동 처리", 30)
    db.commit()
    targets = retention.expired_inquiries(db)
    assert [i.id for i in targets] == [old_done.id]
    assert retention.purge_inquiries(db, targets) == 1
    db.commit()
    left = {i.inquiry_number for i in db.scalars(select(Inquiry))}
    assert left >= {"INQ-R-2", "INQ-R-3"} and "INQ-R-1" not in left
    assert db.scalar(select(CustomerMessage).where(CustomerMessage.inquiry_id == old_done.id)) is None
    assert db.scalar(select(Attachment).where(Attachment.inquiry_id == old_done.id)) is None
    assert old_open.id and recent.id


def test_old_backups(tmp_path):
    import os
    import time
    old = tmp_path / "inquai-old.db"
    old.write_text("x")
    os.utime(old, (time.time() - 40 * 86400,) * 2)
    (tmp_path / "inquai-new.db").write_text("x")
    assert retention.old_backups(30, tmp_path) == [old]
