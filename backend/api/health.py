"""서버 상태 확인: GET /api/health (공개)."""

from fastapi import APIRouter, Request
from sqlalchemy import func, select, text

from backend.core.config import get_settings
from backend.core.dependencies import DB
from backend.database.models import AdminUser, Faq, Order

router = APIRouter(tags=["상태"])


@router.get("/health", summary="서버·DB·AI 준비 상태")
def health(request: Request, db: DB):
    db.execute(text("SELECT 1"))
    count = lambda model: db.scalar(select(func.count()).select_from(model))  # noqa: E731
    state = request.app.state
    analyzer = getattr(state, "analyzer", None)
    mode = None if analyzer is None else ("keyword-fallback" if getattr(analyzer, "model_version", "") == "keyword-fallback" else "model")
    search = getattr(state, "faq_search", None)
    # AI 일부가 꺼진 채로 돌면 'degraded' (예전엔 늘 'ok'라서 키워드 분석기·TF-IDF 검색으로 시연해도 알아채기 어려웠음, 2026-11-30)
    degraded = mode != "model" or getattr(state, "llm", None) is None or getattr(search, "engine", None) != "kure"
    return {
        "status": "degraded" if degraded else "ok",
        "database": get_settings().resolved_database_url.split(":", 1)[0],
        "seed": {"admin_users": count(AdminUser), "faqs": count(Faq), "orders": count(Order)},
        "ai": {"classifier": analyzer is not None, "classifier_mode": mode,
               "llm": getattr(state, "llm", None) is not None,
               "faqs_indexed": len(getattr(state, "faq_search", None).faqs) if getattr(state, "faq_search", None) else 0,
               "faq_engine": getattr(getattr(state, "faq_search", None), "engine", None)},
    }
