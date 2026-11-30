"""LLM 호출 (JSON 스키마로 답을 받음). 에이전트의 처리 방식 판단·FAQ 답변·초안·표기 재확인에서 씁니다.

OpenAI와 Gemini 모두 OpenAI 라이브러리로 부릅니다 (Gemini는 OpenAI 호환 주소, .env 의 LLM_PROVIDER=gemini).
"""

import json
import threading
from datetime import datetime, timedelta, timezone

from openai import OpenAI

from backend.core.config import Settings, llm_connection


class LLM:
    def __init__(self, settings: Settings, patient: bool = False):
        """patient: 평가·학습 스크립트용. 요청 수 제한(429)·일시 오류면 OpenAI 라이브러리가 기다렸다가 다시 보냄 (최대 6번).
        서버는 다시 보내지 않음 (문의 1건 20초 제한 안에서 끝나지 않으면 상담원 검토가 나음)"""
        key, model, base_url = llm_connection(settings)
        if not key:
            raise RuntimeError(f"{settings.llm_provider} API 키가 없습니다 (.env).")
        # 재시도는 하지 않음: 제한 시간(20초) 안에 끝나지 않으면 상담원 검토로 넘기는 편이 낫다
        # wrap_openai: LangSmith 추적이 켜진 곳(tracing.trace 안)에서만 프롬프트·응답·토큰을 기록, 아니면 그냥 통과
        from langsmith.wrappers import wrap_openai

        self.client = wrap_openai(OpenAI(api_key=key, base_url=base_url, max_retries=6 if patient else 0))
        self.model = model
        # 추론 강도는 추론 모델(gpt-5 계열 등)에만 보냄. gpt-4o-mini처럼 지원하지 않는 모델은 LLM_REASONING_EFFORT= (비움)
        self.effort = settings.llm_reasoning_effort
        # 하루 호출 상한: 서버(patient=False)에만. 스크립트는 평가 중에 멈추면 안 되어 끔
        self.daily_limit = 0 if patient else settings.llm_daily_call_limit
        self._day, self._calls = None, 0
        self._lock = threading.Lock()
        self.label = f"{self.model} (reasoning_effort={self.effort})" if self.effort else self.model

    def json(self, system: str, user: str, schema: dict, name: str, timeout: float) -> tuple[dict, dict]:
        """(결과, 토큰 수). 시간 초과·API 오류·하루 상한 초과는 예외로 올라갑니다 (부르는 쪽은 상담원 검토로)."""
        self._count_call()
        extra = {"reasoning_effort": self.effort} if self.effort else {}
        resp = self.client.chat.completions.create(
            model=self.model, timeout=timeout, **extra,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        )
        usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens} if resp.usage else {}
        return json.loads(resp.choices[0].message.content), usage

    def _count_call(self) -> None:
        if not self.daily_limit:
            return
        today = datetime.now(timezone(timedelta(hours=9))).date()
        with self._lock:
            if self._day != today:
                self._day, self._calls = today, 0
            if self._calls >= self.daily_limit:
                raise LLMLimitError(f"오늘 LLM 호출 상한({self.daily_limit}회)에 닿아 LLM 없이 처리합니다.")
            self._calls += 1


class LLMLimitError(RuntimeError):
    """하루 LLM 호출 상한 초과"""
