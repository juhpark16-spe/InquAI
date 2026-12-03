"""부하 테스트용 백엔드 서버 (docs/load_test.md).

진짜 분류 모델 2개·KURE FAQ 검색·DB·API는 그대로 쓰고, LLM만 '실제처럼 기다렸다 같은 답을 주는' 가짜로 바꿉니다.
→ OpenAI 비용 0원, OpenAI 한도와 상관없이 '서버 자체'가 몇 명까지 버티는지 잼 (1단계).

- 시연 DB(data/inquai.db)를 임시 폴더에 복사해 씀 → 가짜 문의 수백 건이 시연 DB에 쌓이지 않음
- FAQ 벡터(ChromaDB)도 임시 폴더에 (data/chroma 를 건드리지 않음)
- 부하 테스트는 한 PC(한 IP)에서 보내므로 IP별 요청 제한을 끔 (이 서버에서만)
- LangSmith 추적·메일·시작 때 초안 다시 쓰기는 끔
- 가짜 LLM 기다림(초): 판단 3.0, 자동 답변 3.5, 초안 8.0 (12/1 효과 지표: 자동 답변 대기 평균 8.0초, 초안 평균 8.2초)
  환경 변수 LOAD_ROUTE_SEC / LOAD_ANSWER_SEC / LOAD_DRAFT_SEC 로 바꿀 수 있음

실행 (프로젝트 루트에서)
    .venv\\Scripts\\python -m loadtest.load_server --port 8002            # GPU가 있으면 GPU
    set CUDA_VISIBLE_DEVICES=& .venv\\Scripts\\python -m loadtest.load_server --port 8002 --cpu   # 배포 서버처럼 CPU만
"""

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_tmp = Path(tempfile.mkdtemp(prefix="inquai_load_"))
shutil.copy2(ROOT / "data" / "inquai.db", _tmp / "load.db")

if "--cpu" in sys.argv:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""   # torch를 불러오기 전에 정해야 GPU를 안 씀

# backend 를 불러오기 전에 정해야 설정에 반영됩니다 (.env 보다 우선)
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_tmp / 'load.db').as_posix()}",
    "LOAD_MODELS": "true",
    "LANGSMITH_TRACING": "false",
    "MAIL_ENABLED": "false",
    "LLM_DAILY_CALL_LIMIT": "1000000",
})

from contextlib import asynccontextmanager  # noqa: E402

import uvicorn  # noqa: E402

from backend.core import rate_limit  # noqa: E402
from backend.main import app  # noqa: E402
from backend.rag import embedding_search  # noqa: E402
from backend.services import uploads  # noqa: E402

uploads.UPLOAD_DIR = _tmp / "uploads"
shutil.copytree(ROOT / "data" / "chroma", _tmp / "chroma")
_from_db = embedding_search.KureFaqSearch.from_db.__func__
embedding_search.KureFaqSearch.from_db = classmethod(lambda cls, db, model, **kw: _from_db(cls, db, model, persist_dir=_tmp / "chroma", **kw))

ROUTE_SEC = float(os.environ.get("LOAD_ROUTE_SEC", 3.0))
ANSWER_SEC = float(os.environ.get("LOAD_ANSWER_SEC", 3.5))
DRAFT_SEC = float(os.environ.get("LOAD_DRAFT_SEC", 8.0))
PAGE_SEC = 2.0


class SlowFakeLLM:
    """LLM 대신: 실제 응답 시간만큼 기다린 뒤 정해진 답. 문의 글로 정해서(같은 글 → 같은 판단) 절반은 자동 답변, 절반은 초안"""
    label = "load-fake-llm"

    def json(self, system, user, schema, name, timeout):
        usage = {"input": 0, "output": 0}
        if name == "route":
            time.sleep(min(ROUTE_SEC, timeout))
            faq_ids = re.findall(r"\[(F\d+)\]", user)[:1]
            auto = int(hashlib.md5(user.encode()).hexdigest(), 16) % 2 == 0
            if auto and faq_ids:
                return {"decision": "자동 답변", "tool": "FAQ 검색", "faq_ids": faq_ids, "reason": "부하 테스트 (자동 답변)"}, usage
            return {"decision": "답변 초안", "tool": "FAQ 검색", "faq_ids": faq_ids, "reason": "부하 테스트 (초안)"}, usage
        if name == "answer":
            time.sleep(min(ANSWER_SEC, timeout))
            ids = re.findall(r"\[(F\d+)\]", user)[:1]
            return {"answer": "안녕하세요, 고객님. FAQ 안내에 따라 답변드립니다. (부하 테스트)", "used_faq_ids": ids,
                    "grounded": True}, usage
        if name == "draft":
            time.sleep(min(DRAFT_SEC, timeout))
            return {"answer": "안녕하세요, 고객님. 확인 후 안내드리겠습니다. (부하 테스트 초안)", "used_faq_ids": [],
                    "grounded": False, "check_points": []}, usage
        if name == "category":   # 표기 재확인 (신호가 있는 문의만)
            time.sleep(min(PAGE_SEC, timeout))
            return {"category": "상품"}, usage
        time.sleep(1.0)
        return {}, usage


_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(a):
    async with _lifespan(a):
        a.state.llm = SlowFakeLLM()
        yield


app.router.lifespan_context = lifespan


class _NoHits(dict):
    """요청 기록을 쌓지 않는 표: 제한 검사가 늘 '0번'으로 보게 함 (요청마다 지우는 방식은 동시 요청 사이에 429가 남)"""

    def __getitem__(self, key):
        from collections import deque
        return deque()


# 한 PC에서 수십 명을 흉내 내므로 IP별 요청 제한을 모두 끔 (이 부하 테스트 서버에서만)
rate_limit._hits = _NoHits()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="부하 테스트용 백엔드 (진짜 모델 + 가짜 LLM)")
    p.add_argument("--port", type=int, default=8002)
    p.add_argument("--cpu", action="store_true", help="GPU를 쓰지 않음 (배포 서버처럼)")
    args = p.parse_args()
    print(f"[load] 임시 DB: {_tmp} · 장치: {'CPU' if args.cpu else 'GPU가 있으면 GPU'} · "
          f"가짜 LLM 판단 {ROUTE_SEC}s / 답변 {ANSWER_SEC}s / 초안 {DRAFT_SEC}s", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
