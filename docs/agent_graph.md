# 에이전트 처리 흐름 (LangGraph)

`backend/agents/graph.py`에서 자동으로 그린 그림입니다 (`python -m backend.agents.graph`). 점선은 상태에 따라 갈라지는 길(조건 분기)입니다.

그래프에 들어오기 전에 분류 모델(KoELECTRA)과 규칙이 문의의 유형·감정·긴급도·확신도를 먼저 분석해 `analysis`로 넘깁니다 (`backend/services/inquiries.py`).
답변 초안은 이 그래프 밖에서, 고객에게 응답한 뒤 씁니다 (`backend/services/drafts.py`).

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	page_recheck(page_recheck)
	search_faq(search_faq)
	rule_check(rule_check)
	llm_route(llm_route)
	verify_order(verify_order)
	faq_answer(faq_answer)
	check_answer(check_answer)
	lookup_shipping(lookup_shipping)
	open_ticket(open_ticket)
	escalate(escalate)
	record_faqs(record_faqs)
	__end__([<p>__end__</p>]):::last
	__start__ --> page_recheck;
	faq_answer --> check_answer;
	llm_route --> verify_order;
	page_recheck --> search_faq;
	rule_check -.-> llm_route;
	rule_check -.-> verify_order;
	search_faq --> rule_check;
	verify_order -.-> escalate;
	verify_order -.-> faq_answer;
	verify_order -.-> lookup_shipping;
	verify_order -.-> open_ticket;
	verify_order -.-> record_faqs;
	check_answer --> __end__;
	escalate --> __end__;
	lookup_shipping --> __end__;
	open_ticket --> __end__;
	record_faqs --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

| 노드 | 이름 | 하는 일 |
| --- | --- | --- |
| `page_recheck` | 표기 재확인 | 상품 페이지 표기 오류 신호가 있는 문의만 LLM이 결정 질문으로 유형을 다시 정함 (실패하면 분류 모델 결과) |
| `search_faq` | FAQ 검색 | KURE + ChromaDB로 비슷한 FAQ 3개 (분류 유형과 같은 FAQ는 점수가 붙어 있을 때 조금 앞으로) |
| `rule_check` | 규칙 판단 | 확신도 0.8 미만·긴급도 높음·기타 유형이면 LLM 없이 담당자 연결 |
| `llm_route` | LLM 판단 | 처리 방식(자동 답변/답변 초안/담당자 연결)과 도구 선택. 처리 경로에 맞지 않는 도구는 코드가 표대로 바꿈 |
| `verify_order` | 주문 본인 확인 | 배송 조회·티켓 접수인데 주문번호와 문의 이메일이 다르면 담당자 연결. 본인 주문이 확인되면 자동 답변 대신 답변 초안 (배송 문의면 그 주문의 배송 조회) |
| `faq_answer` | FAQ 답변 | 검색된 FAQ만 근거로 자동 답변 작성 |
| `check_answer` | 답변 검사 | 근거 부족·가린 개인정보 표시·지급/승인 확정 표현이 있으면 보내지 않고 초안으로 |
| `lookup_shipping` | 배송 조회 | 본인 주문의 배송 상태 |
| `open_ticket` | 티켓 접수 | 취소·교환·환불 티켓 |
| `escalate` | 상담원 이관 | 이관 티켓 |
| `record_faqs` | FAQ 기록 | 답변 초안 대상: 검색 결과만 기록 (초안은 고객 응답 뒤) |
