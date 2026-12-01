"""InquAI FastAPI 서버.

실행 (프로젝트 루트에서)
    uvicorn backend.main:app --reload
API 문서: http://localhost:8000/docs
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import (agent_logs, audit_logs, auth, customers, faqs_admin, faqs_public, health, inquiries, inquiry_admin, notifications,
                         order_actions, reply_templates as reply_templates_api, responses,
                         retraining, shop, staff, stats, tickets)
from backend.core import tracing
from backend.core.config import get_settings, llm_connection
from backend.core.errors import register_error_handlers
from backend.core.security_headers import add_security_headers
from backend.database.session import SessionLocal, init_db
from backend.rag.faq_search import FaqSearch
from backend.services import inventory, refund_account, reply_templates, uploads

settings = get_settings()
# 로그: 시각·단계·이름과 함께 (예전엔 설정이 없어 logger.info 가 버려지고 경고만 시각 없이 찍혔음, 2026-11-30)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("inquai")


def load_faq_search(db):
    """FAQ 검색 준비: KURE-v1 + ChromaDB (기본). 모델을 쓰지 않는 설정이거나 불러오지 못하면 TF-IDF"""
    if settings.load_models and settings.faq_search_engine == "kure":
        try:
            from backend.rag.embedding_search import KureFaqSearch, load_model

            return KureFaqSearch.from_db(db, load_model())
        except Exception:  # noqa: BLE001  모델 다운로드 실패 등 → 서비스는 계속
            logger.exception("KURE FAQ 검색을 준비하지 못해 TF-IDF 검색으로 동작합니다.")
    return FaqSearch.from_db(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    tracing.setup(settings)  # LangSmith (켜져 있을 때만, 개인정보 가림)
    init_db()  # 테이블이 없으면 만듦
    with SessionLocal() as db:
        app.state.faq_search = load_faq_search(db)
        added = reply_templates.ensure_defaults(db)   # 답변 문구 표가 비어 있으면 기본 문구 (예전 DB도 바로 쓰이게)
        added += inventory.ensure_catalog(db)        # 상품 옵션·재고 표에 없는 옵션 채움
        added += uploads.purge_unclaimed(db)         # 문의에 연결되지 않은 오래된 사진 지움
        added += refund_account.reencrypt(db)        # 환불 계좌: 평문은 암호화, 예전 열쇠로 잠긴 것은 새 열쇠로
        if added:
            db.commit()

    app.state.analyzer = None
    if settings.load_models:
        try:
            from backend.ai.classifier import Analyzer  # torch를 불러오는 데 시간이 걸려 필요할 때만

            app.state.analyzer = Analyzer(settings)  # 분류 모델 2개를 한 번만 불러와 메모리에 둠
        except Exception as e:  # noqa: BLE001  모델 파일이 없거나 깨짐 (GitHub에는 모델을 올리지 않음)
            logger.warning("분류 모델을 불러오지 못해 키워드 분석기로 동작합니다 (%s: %s). models/ 를 확인하세요.",
                           type(e).__name__, e)
    if app.state.analyzer is None:
        from backend.ai.fallback import KeywordAnalyzer

        app.state.analyzer = KeywordAnalyzer()   # 모델 없이도 문의를 받고 규칙·FAQ·LLM·상담원 흐름은 그대로

    app.state.llm = None
    if llm_connection(settings)[0]:
        from backend.ai.llm import LLM

        app.state.llm = LLM(settings)
    else:
        logger.warning("LLM API 키가 없어 LLM 판단 없이 동작합니다 (규칙에 걸리지 않는 문의는 검토 대기).")
    if app.state.llm is not None and settings.load_models:
        # 재시작 전에 쓰던 답변 초안 다시 쓰기 (서버 시작은 막지 않게 따로, 2026-11-30)
        import threading

        from backend.services.drafts import resume_missing

        threading.Thread(target=resume_missing, args=(app.state.faq_search, app.state.llm, settings.agent_timeout_seconds),
                         daemon=True, name="resume-drafts").start()
    yield
    tracing.flush()  # 남은 추적 기록을 보내고 종료


app = FastAPI(title=f"{settings.app_name} API", version="0.2.0", lifespan=lifespan,
              description="쇼핑몰 고객 문의 자동 분석·처리 AI 에이전트",
              # 배포에서는 .env 의 API_DOCS=false 로 문서를 닫음
              docs_url="/docs" if settings.api_docs else None, redoc_url=None,
              openapi_url="/openapi.json" if settings.api_docs else None)
add_security_headers(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,
    allow_credentials=True,  # 로그인 쿠키를 주고받기 위해 필요
    allow_methods=["*"],
    allow_headers=["*"],
)
register_error_handlers(app)

app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(inquiries.router, prefix="/api")
app.include_router(shop.router, prefix="/api")
app.include_router(inquiry_admin.router, prefix="/api")
app.include_router(responses.router, prefix="/api")
app.include_router(staff.router, prefix="/api")
app.include_router(faqs_public.router, prefix="/api")
app.include_router(faqs_admin.router, prefix="/api")
app.include_router(stats.router, prefix="/api")
app.include_router(agent_logs.router, prefix="/api")
app.include_router(retraining.router, prefix="/api")
app.include_router(tickets.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(reply_templates_api.router, prefix="/api")
app.include_router(audit_logs.router, prefix="/api")
app.include_router(order_actions.router, prefix="/api")
app.include_router(customers.router, prefix="/api")
