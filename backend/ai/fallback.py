"""분류 모델이 없을 때 대신 쓰는 키워드 분석기 (2026-11-30 전문가 점검).

분류 모델 파일(models/)은 AI Hub 데이터로 학습해 GitHub에 올리지 않습니다. 그래서 저장소를 새로 받은 사람은
모델이 없어 예전에는 서버가 켜지다 멈추거나(LOAD_MODELS=true) 문의를 하나도 받지 못했습니다(LOAD_MODELS=false → 503).
→ 모델을 불러오지 못하면 이 분석기로 동작: 규칙·FAQ 검색·LLM 판단·상담원 화면은 그대로 쓸 수 있고,
  유형·감정 정확도만 낮습니다. 키워드가 없으면 확신도 0.5 → 규칙(0.8 미만)으로 바로 사람에게,
  키워드가 있으면 0.82 → LLM이 고객 글을 직접 읽고 처리 방식을 정함 (유형은 참고만, FAQ 근거가 부족하면 초안으로).
  그래서 이 모드의 자동 답변 비율·정확도는 분류 모델이 있을 때와 다름 (README·PPT에서 '대체 모드'로 구분).
/api/health 의 ai.classifier_mode 가 "keyword-fallback" 이면 이 상태입니다.
"""

from backend.ai.rules import get_route, get_urgency

MODEL_VERSION = "keyword-fallback"

KEYWORDS = [   # 위에서부터 먼저 맞는 유형 (e2e 시험 서버도 같은 목록을 씀)
    ("주문 취소", ("취소",)), ("교환", ("교환", "바꿔")), ("반품·환불", ("반품", "환불")),
    ("결제", ("결제", "카드", "입금")), ("쿠폰·적립금·회원", ("쿠폰", "적립금", "포인트", "회원")),
    ("배송", ("배송", "택배", "도착", "안 와")), ("상품", ("사이즈", "재입고", "소재", "색상")),
]
NEGATIVE = ("화나", "짜증", "불만", "실망", "속상", "어이없", "최악", "왜 이렇게", "!!")


class KeywordAnalyzer:
    """분류 모델(Analyzer)과 같은 결과 모양. 정확도가 낮아 확신도를 낮게 줌"""

    def __init__(self, confidence_hit: float = 0.82, confidence_miss: float = 0.5, model_version: str = MODEL_VERSION):
        self.confidence_hit, self.confidence_miss, self.model_version = confidence_hit, confidence_miss, model_version

    def analyze(self, text: str) -> dict:
        category = next((c for c, words in KEYWORDS if any(w in text for w in words)), None)
        confidence = self.confidence_hit if category else self.confidence_miss
        category = category or "기타"
        sentiment = "부정" if any(w in text for w in NEGATIVE) else "중립"
        return {"category": category, "confidence": confidence, "sentiment": sentiment, "sentiment_confidence": 0.6,
                "route": get_route(category), "urgency": get_urgency(category, sentiment, text),
                "scores": {}, "model_version": self.model_version}
