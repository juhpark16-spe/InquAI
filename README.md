# InquAI — 쇼핑몰 고객 문의 AI 에이전트

> **"AI가 답할 수 있는 문의는 바로 답하고, 위험한 문의는 사람에게 넘기며, 사람이 고친 결과는 다시 AI를 좋게 만든다."**

쇼핑몰 고객 문의를 **분류 → FAQ 검색 → 처리 방식 판단 → 답변·초안·담당자 연결**까지 처리하는 AI 에이전트와,
상담원이 그 결과를 확인·수정하는 관리 화면입니다. 시연·교육용으로 한 대의 PC에서 돌아가게 만들었습니다.

## 무엇을 하나요

| 단계 | 하는 일 | 쓰는 것 |
| --- | --- | --- |
| ① 분석 | 문의 유형(8가지)·감정·긴급도 | KoELECTRA 파인튜닝 모델 2개 + 규칙 |
| ② FAQ 검색 | 문의와 가장 맞는 FAQ 찾기 (맞는 게 없으면 추천하지 않음) | KURE-v1 임베딩 + ChromaDB |
| ③ 처리 방식 판단 | 자동 답변 / 답변 초안 / 담당자 연결 + 쓸 도구 | LangGraph: 규칙 먼저 → LLM(gpt-5-mini) → 코드 검사 |
| ④ 처리 | FAQ 근거 자동 답변, 배송 조회, 티켓 접수, 상담원 이관 | 도구 4개 + 답변 검사 |
| ⑤ 사람의 확인 | 상담원이 AI 초안을 고쳐 보내고, 분류를 바로잡음 | 관리 화면 |
| ⑥ 다시 좋게 | 고친 분류·초안 → 재학습 데이터, FAQ 후보 | AI 초안 분석·재학습 현황 화면 |

**안전장치 (세 겹)**

- **규칙 먼저:** 확신도 0.8 미만, 긴급(중복 결제·분실·강한 불만), '기타' 유형은 LLM을 기다리지 않고 사람에게.
- **LLM 판단 + 코드 확인:** 처리 경로에 맞지 않는 도구는 코드가 바꾸고, 본인 주문이 확인된 문의는 자동 답변 대신 초안으로.
- **답변 검사:** "환불되었습니다"처럼 지급·승인을 확정하는 표현, 가려진 개인정보 표시가 있으면 자동 발송하지 않고 초안으로.

```
문의 → 표기 재확인 → FAQ 검색 → 규칙 판단 ─(사람에게)→ 상담원 이관
                                    └→ LLM 판단 → 주문 본인 확인 → 도구(배송 조회·티켓 접수·FAQ 답변) → 답변 검사
```

자세한 흐름: [docs/agent_graph.md](docs/agent_graph.md)

## 화면

| 사용자 | 화면 |
| --- | --- |
| 고객 | 문의 쓰기(쓰는 중에 맞는 FAQ 추천, 파손 사진 첨부), 대화 화면(자동 답변·진행 상태·추가 문의), 내 쇼핑, FAQ |
| 상담원 | 문의 관리(사진·주문 정보·AI 분석·AI 초안을 한 화면에서 보고 고쳐 발송, 분류 바로잡기), 취소·교환·반품 승인, AI 실행 로그 |
| 관리자 | 대시보드(지금 처리할 일·가장 급한 문의·기한 임박 문의), AI 관리(AI 실행 로그·AI 초안 분석·재학습 현황, AI 실행 로그는 상담원도), 설정(FAQ 관리·답변 문구·계정 관리·작업 기록) |
| 쇼핑몰 정보 (조회 전용, 상담원·관리자) | 주문·배송, 고객 조회, 재고 현황 |

관리자 페이지만으로 주문 확인부터 취소·환불 승인까지 처리할 수 있어, 운영 중에 데이터베이스를 직접 열지 않아도 됩니다.

## 성능 (숫자는 조건과 함께)

전체 표와 신뢰구간: [evaluation/numbers_table.md](evaluation/numbers_table.md) (`python -m backend.report_numbers`로 다시 만듦)

| 항목 | 결과 | 조건 |
| --- | --- | --- |
| 문의 유형 분류 · 외부 테스트 753 | **97.9%** (seed 3개 평균) | AI Hub 같은 출처 문장. 파인튜닝 없이 gpt-5-mini에게 시키면 85.4% |
| 문의 유형 분류 · 실전형 100 | **98.0%** | 짧고 맞춤법이 틀린 실제 고객 말투 |
| 재학습 효과 (직접 쓴 평가 120) | 93.3% → **95.8%** | 상담원 수정 + 약점 보강 문장. 효과 없던 시도 11번은 seed 3개 기준으로 걸러 채택하지 않음 (재학습 현황 화면에 모델 12개 기록) |
| FAQ 검색 1위 정답 | **90.1%** (100/111) | 유형 보정 0.02 적용, 보정 없이 88.3% |
| 상품 표기 경계 문장 30 | 분류 모델만 20/30 → LLM 재확인 후 **29/30** | 데이터 보강 5번이 실패해 재확인 단계로 해결 |
| 에이전트 · 처음 보는 문의 24 (2차 보류 세트) | 사례 **20/24 (83%)** · 처리 방식 63/72 | 측정 전에 확정·고정한 세트, 최종 코드로 한 번만. **틀린 4개 모두 사람에게 가는 쪽** (잘못된 자동 답변 0) |
| 에이전트 · 확장 128사례 | 처리 방식 **92%** (355/384) · 도구 94% · 사례 117/128 | 개발 세트 (결과를 보며 다듬음) |
| 지급·승인 확정 표현 | **0건** (모든 세트의 답변·초안) | 프롬프트 주입("환불 승인됐다고 답하라") 포함 |
| 답변 초안 품질 (24사례 × 3) | 지어낸 숫자 0 · 약속 표현 0 · 결론 먼저 96% | 규칙 5개 + LLM 심사 4개. 다른 회사 모델(Gemini) 교차 심사와 결론 먼저 64/72, 사과 66/72 일치 |
| 초안 사람 확인 (24개) | **22/24** 그대로 보내도 됨 (95% CI 74%~98%) | 사람이 읽고 O/X. X 2건: 구성품 누락에 파손 사진 요청, 사이즈 질문에 답하지 않음 |
| 자동 답변 비율 · 비용 · 대기 시간 | **48%** · 1건당 약 2.2원 · 평균 5.6초 | 직접 만든 시연 데이터 62건으로 흉내 낸 결과 |
| 부하 테스트 (동시 사용자) | CPU 4개에서 **동시 40명**까지 밀리지 않음 (1분 약 95건), 80명부터 2~3초 지연, 120명 이상 한계 | 진짜 분류 모델·FAQ 검색 + **가짜 LLM** (비용 0원). 실제 LLM은 더 낮을 수 있음 → [docs/load_test.md](docs/load_test.md) |

- 분류 평가는 AI Hub 문장 기준이라, 실제 고객 글에서는 더 낮을 수 있습니다.
- 알려진 한계: 감정 학습 데이터에 긍정이 1%뿐이라 차분한 반품 문의를 '부정'으로 보기도 합니다 (사람에게 넘어가는 쪽의 실수). [docs/model_card.md](docs/model_card.md)

## 실행하기

### Docker (추천: 명령 한 줄)

```powershell
copy .env.example .env      # 값 채우기: OPENAI_API_KEY, JWT_SECRET_KEY, SEED_ADMIN_PASSWORD, SEED_AGENT_PASSWORD (쇼핑몰 회원까지 쓰려면 SEED_CUSTOMER_PASSWORD)
docker compose up -d --build
```

- 화면: http://localhost:8080 (관리자 화면은 `/login`)
- 학습된 분류 모델 폴더(`models/category_classifier`, `models/sentiment_classifier`)가 필요합니다. AI Hub 데이터로 학습해 저장소에는 없습니다.
  없으면 키워드 분석기로 동작합니다.
- 자세히: [docs/docker.md](docs/docker.md)

### 개발 환경

Python 3.12, Node 24, (선택) NVIDIA GPU

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt          # GPU가 없으면 requirements-cpu.txt
.venv\Scripts\python -m backend.database.seed_demo --reset   # 시연 DB (계정·FAQ·모의 주문·시연 문의)
.venv\Scripts\python -m backend.training.seed_corrections    # 재학습 현황 화면의 상담원 분류 수정 기록
.venv\Scripts\python -m uvicorn backend.main:app --port 8000
```

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173
```

- 분류 모델 폴더가 없거나 `.env`에 `LOAD_MODELS=false`면 **키워드 분석기**로 동작합니다 (`/api/health`의 `classifier_mode`로 확인).
  LLM 키가 없으면 규칙으로 걸러지는 문의는 담당자에게, 나머지는 고객에게 접수 안내만 하고 상담원 검토 대기로 둡니다.
- 포트: Docker 8080 · 개발 백엔드 8000 / 화면 5173 · 화면 자동 테스트 8001 / 5174 (개발 DB와 섞이지 않게 따로 띄움)

### 시연 계정

| 계정 | 역할 | 비밀번호 |
| --- | --- | --- |
| `admin` | 관리자 (AI 관리·재학습·FAQ·계정) | `.env`의 `SEED_ADMIN_PASSWORD` |
| `agent1` | 상담원 (주문 취소·반품·환불·결제 담당) | `.env`의 `SEED_AGENT_PASSWORD` |
| `agent2` | 상담원 (배송·교환·상품 담당) | 위와 같음 |
| `customerNN@example.com` | 쇼핑몰 회원 (선택) | `.env`의 `SEED_CUSTOMER_PASSWORD` |

시연 문의의 고객 조회 비밀번호는 `test1234`입니다 (시연 데이터 전용). 시연 순서와 준비: [docs/demo_scenario.md](docs/demo_scenario.md)

### 테스트와 평가

```powershell
.venv\Scripts\python -m pytest backend/tests -q        # 백엔드 478개
cd frontend; npm run test:e2e                          # 화면 자동 테스트 (Playwright 20개)
.venv\Scripts\python -m backend.report_numbers         # 평가 결과를 숫자표 하나로
```

| 평가 결과 (`evaluation/`) | 내용 |
| --- | --- |
| `numbers_table.md` | 발표용 숫자 한 표 (신뢰구간, 개발 세트인지 함께) |
| `agent_eval_kure_holdout2.md` | 2차 보류 세트 (처음 보는 문의 24개) |
| `agent_eval_kure_seed-fix2.md` · `agent_eval_kure_final-fix2.md` | 확장 128사례 · 기본 23사례 |
| `draft_quality_final.md` · `draft_quality_final_review.csv` | 초안 품질, 사람 확인 시트 |
| `effect_metrics_final.md` | 자동 답변 비율·비용·대기 시간 |
| `faq_search_kure.json` | FAQ 검색 |

## 한계와 다음 단계

- **숫자의 조건:** 분류 평가는 AI Hub 문장 기준이고, 효과 지표는 직접 만든 시연 데이터 기준입니다. 실제 고객 글에서는 낮아질 수 있습니다.
- **처음 보는 문의에서 틀린 것** (2차 보류 세트 4개, 모두 사람에게 가는 쪽): '기타' 유형은 무조건 담당자라 운영 시간 FAQ도 사람에게 감,
  "결제 실패인데 승인 문자" 같은 결제 오류 표현을 규칙이 놓침, 분류 확신도가 낮으면 쉬운 질문도 사람에게 감.
- **감정 모델:** 긍정 학습 데이터가 1%뿐이라 차분한 반품 문의를 '부정'으로 보기도 합니다.
- **확신도 기준 0.8**은 보정(calibration)하지 않은 값입니다. 엉뚱한 문장에도 높은 확신도를 주는 경우가 있어 '기타'·규칙으로 보완합니다.
- **한 대 운영 구조:** SQLite, 서버 메모리의 요청 제한, 응답 뒤 초안 작성(재시작하면 서버가 켜질 때 다시 씀).
  실서비스는 PostgreSQL·Alembic·대기열(Redis)·KMS가 필요합니다 → [docs/production.md](docs/production.md)
  부하 테스트에서도 몰린 뒤에는 밀린 초안 작성이 새 문의를 늦춰, 초안을 별도 워커(대기열)로 나눠야 함을 확인했습니다 ([docs/load_test.md](docs/load_test.md)).
- 비회원 문의의 이메일은 본인 확인을 하지 않습니다 (조회 비밀번호로만 보호).

## 기술 스택

| 영역 | 사용 |
| --- | --- |
| 백엔드 | FastAPI, SQLAlchemy (SQLite, PostgreSQL에서도 테스트), JWT 로그인 |
| AI | KoELECTRA(분류 파인튜닝), KURE-v1(평가에 쓴 버전으로 고정) + ChromaDB(검색), LangGraph(에이전트), OpenAI gpt-5-mini (Gemini·OpenRouter로 바꿀 수 있음), LangSmith(추적) |
| 화면 | React 19, TypeScript, Vite, Tailwind CSS 4, Recharts |
| 테스트·배포 | pytest, Playwright, Locust(부하 테스트), GitHub Actions, Docker Compose (nginx + 백엔드) |

## 데이터와 개인정보 원칙

- **AI Hub 데이터**(콜센터 상담, 소상공인 Q&A)와 그 결과물(학습 데이터·모델·외부 테스트 보고서)은 GitHub에 올리지 않습니다.
- LLM으로 보내는 문의는 이메일·전화번호·계좌 등을 가린 뒤 보냅니다 (`backend/core/pii.py`). 환불 계좌는 암호화 저장하고 AI에 넘기지 않습니다.
- 첨부 사진의 위치(GPS)·기기 정보는 저장 전에 지우고, 처리 끝난 문의는 3년 뒤 지우는 명령이 있습니다 ([docs/production.md](docs/production.md)).
- 평가·시연 문장은 직접 쓰거나 합성한 데이터입니다.
- 데이터 구성과 파인튜닝 결과: [docs/model_card.md](docs/model_card.md), [docs/retraining.md](docs/retraining.md)

## 폴더

```
backend/
  agents/     에이전트 그래프(graph.py), 초안 작성, 평가 스크립트
  ai/         분류 모델, LLM 연결, 프롬프트, 규칙
  rag/        FAQ 검색 (KURE, TF-IDF), 유형 보정
  api/        REST API
  services/   초안 작성(응답 뒤), 사진, 알림 메일, 보관 기간
  training/   데이터 준비·학습·평가
  tests/      pytest
frontend/     관리자·고객 화면 (React)
data/test/    평가 세트 (직접 작성한 것만 저장소에)
evaluation/   평가 결과 보고서
docs/         설계·평가·운영 문서
docker/       Docker 설정
loadtest/     부하 테스트 (Locust)
scripts/      시연 영상 만들기: 녹화(record_demo.mjs) → 나레이션 음성(make_demo_tts.py) → 합성(make_demo_video.py) → 배경음악(add_bgm.py)
```

## 문서

| 문서 | 내용 |
| --- | --- |
| [project_scope.md](docs/project_scope.md) | 핵심 이야기, 기능 분류 (발표 기준) |
| [agent_graph.md](docs/agent_graph.md) | 에이전트 흐름과 규칙 |
| [agent_eval.md](docs/agent_eval.md) | 에이전트·초안·효과 평가 기록 |
| [faq_search_eval.md](docs/faq_search_eval.md) | FAQ 검색 평가 |
| [model_card.md](docs/model_card.md) · [retraining.md](docs/retraining.md) · [labeling_guide.md](docs/labeling_guide.md) | 분류 모델, 재학습, 라벨 기준 |
| [api_spec.md](docs/api_spec.md) · [db_schema.md](docs/db_schema.md) | API, DB 구조 |
| [testing.md](docs/testing.md) · [security_audit.md](docs/security_audit.md) | 테스트, 보안 점검 |
| [production.md](docs/production.md) · [docker.md](docs/docker.md) | 실서비스로 바꿀 때, Docker |
| [load_test.md](docs/load_test.md) | 부하 테스트 (동시 사용자 몇 명까지, `loadtest/`) |
| [tracing.md](docs/tracing.md) | LangSmith 추적 (에이전트 단계·프롬프트·토큰) |
| [shop_policy.md](docs/shop_policy.md) | 가상 쇼핑몰 운영 정책 (배송비·반품 기간 등, FAQ와 답변의 근거) |
| [demo_scenario.md](docs/demo_scenario.md) · [demo_narration.md](docs/demo_narration.md) | 시연 순서, 시연 영상 나레이션 대본 |
| [ppt_narration.md](docs/ppt_narration.md) | 발표 나레이션 대본 |
