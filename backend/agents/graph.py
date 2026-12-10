"""에이전트 처리 흐름 (LangGraph, 3주차). 고객이 기다리는 부분만 그래프로 돌리고, 답변 초안은 응답 뒤에 씁니다.

    START → 표기 재확인 → FAQ 검색 → 규칙 판단 ─┬─(정해짐)──────────────┐
                                  └─(아님)→ LLM 판단 ──────┤
                                                           ▼
                                                     주문 본인 확인
              ┌──────────────┬──────────────┬──────────────┼──────────────┐
          FAQ 답변 →     배송 조회      티켓 접수     상담원 이관    FAQ 기록(초안 대상)
          답변 검사          │              │              │              │
              └──────────────┴──────────────┴──────────────┴──────────────┴→ END

- 표기 재확인: 상품 페이지 표기 오류 신호가 있는 문의만 LLM이 유형을 다시 정함 (backend/ai/page_check.py)
- 노드는 상태(AgentState)의 바뀐 부분만 돌려줍니다. DB 세션·문의·검색·LLM·마감 시각은 실행 정보(AgentDeps)로 받습니다.
- 그림: docs/agent_graph.md (python -m backend.agents.graph 로 다시 그림)
- 답변 초안은 이 그래프 밖에서 고객 응답 뒤에 씀 (backend/services/drafts.py, 응답 시간·20초 제한 문제 때문)
"""

import operator
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.orm import Session

from backend.ai import page_check
from backend.core.pii import has_masked_token, mask_text
from backend.ai.prompts import (ANSWER_PROMPT, ANSWER_SCHEMA, DECISIONS, ROUTE_PROMPT, ROUTE_SCHEMA, check_tool, decide_by_rule,
                                find_promises, format_answer_input, format_route_input)
from backend.database.models import Inquiry, Order
from backend.rag.category_boost import search_with_category
from backend.tools.orders import find_customer_order, shipping_summary
from backend.tools.tickets import CATEGORY_TICKET_TYPE, create_ticket

ORDER_TOOLS = {"배송 조회", "티켓 접수"}


def _add_tokens(a: dict, b: dict) -> dict:
    """LLM을 부른 노드마다 토큰을 더함 (LangGraph 리듀서)"""
    return {k: a.get(k, 0) + b.get(k, 0) for k in {"input", "output", "calls"}}


class AgentState(TypedDict, total=False):
    text: str
    analysis: dict
    retrieved: list[dict]             # 검색된 FAQ (점수 포함)
    plan: dict                        # {decision, tool, faq_ids, reason}
    decided_by: str                   # 규칙 / LLM
    order_id: int | None              # 본인 확인된 주문
    decision: str
    reason: str
    selected_tool: str | None
    tool_success: bool | None
    tool_output: dict | None
    answer: str | None                # 자동 답변 (근거 부족·확정 표현이면 초안으로 내림)
    grounded: bool | None
    used_faq_ids: list[str]
    check_points: list[str]
    llm_model: str | None
    tokens: Annotated[dict, _add_tokens]
    steps: Annotated[list[str], operator.add]   # 지나간 노드 (실행 기록·디버깅용)


@dataclass
class AgentDeps:
    db: Session
    inquiry: Inquiry
    faq_search: Any
    llm: Any
    deadline: float                   # time.monotonic() 기준 마감 시각
    # 지금까지 쓴 LLM 토큰 (중간에 실패해도 비용 집계에서 빠지지 않게, 2026-11-30 점검)
    spent: dict = field(default_factory=lambda: {"input": 0, "output": 0, "calls": 0})

    def ask_llm(self, system: str, user: str, schema: dict, name: str,
                limit: float | None = None) -> tuple[dict, dict]:
        """limit: 이 호출에 쓸 최대 시간(초). 없으면 마감까지 남은 시간 전부"""
        if self.llm is None:
            raise RuntimeError("LLM을 쓸 수 없습니다 (OPENAI_API_KEY 없음).")
        remaining = self.deadline - time.monotonic()
        if remaining <= 1:
            raise TimeoutError("에이전트 처리 시간 초과")
        data, usage = self.llm.json(system, user, schema, name, timeout=min(remaining, limit) if limit else remaining)
        tokens = {"input": usage.get("input", 0), "output": usage.get("output", 0), "calls": 1}
        for k, v in tokens.items():
            self.spent[k] += v
        return data, tokens


Ctx = Runtime[AgentDeps]


# ---- 노드 -------------------------------------------------------------------
def page_recheck(state: AgentState, runtime: Ctx) -> dict:
    """표기 오류 신호가 있으면 LLM이 결정 질문으로 유형을 다시 정함. 실패하면 분류 모델 결과 그대로"""
    deps = runtime.context
    if deps.llm is None or not page_check.has_page_signal(state["text"]):
        return {"steps": []}
    tokens = None
    try:
        out, tokens = deps.ask_llm(page_check.SYSTEM, mask_text(state["text"], keep_order=True), page_check.SCHEMA, "category",
                                   limit=page_check.TIME_LIMIT)
        if out.get("category") not in page_check.CATEGORIES:
            raise ValueError(f"알 수 없는 유형: {out.get('category')}")
        analysis = page_check.apply_recheck(state["analysis"], state["text"], out["category"])
    except Exception as e:  # noqa: BLE001
        return {"analysis": page_check.failed(state["analysis"], f"{type(e).__name__}: {e}"),
                **({"tokens": tokens} if tokens else {}), "steps": ["표기 재확인(실패)"]}   # 답은 받았으면 토큰은 셈
    return {"analysis": analysis, "tokens": tokens, "steps": ["표기 재확인"]}


def search_faq(state: AgentState, runtime: Ctx) -> dict:
    a = state.get("analysis") or {}   # 분류 모델이 확신하는 유형의 FAQ를 조금 앞으로 (backend/rag/category_boost.py)
    hits = search_with_category(runtime.context.faq_search, state["text"], a.get("category"), a.get("confidence"))
    return {"retrieved": hits, "steps": ["FAQ 검색"]}


def rule_check(state: AgentState, runtime: Ctx) -> dict:
    a = state["analysis"]
    plan = decide_by_rule(a["route"], a["urgency"], a["confidence"])
    return {"plan": plan, "decided_by": "규칙", "steps": ["규칙 판단"]} if plan else {"steps": ["규칙 판단"]}


def llm_route(state: AgentState, runtime: Ctx) -> dict:
    deps = runtime.context
    plan, tokens = deps.ask_llm(ROUTE_PROMPT, format_route_input(state["text"], state["analysis"], state["retrieved"]),
                                ROUTE_SCHEMA, "route")
    # LLM 답 검증: 형식을 강제하지 못하는 모델(Gemini 등)이 "답변초안" 같은 값을 주면 서버 오류(500)가 났음 (2026-11-30 점검)
    # → 예외로 올려 '에이전트 처리 실패 → 상담원 검토'로 (pipeline.run_agent)
    if plan.get("decision") not in DECISIONS:
        raise ValueError(f"알 수 없는 처리 방식: {plan.get('decision')!r}")
    plan = {"decision": plan["decision"], "tool": plan.get("tool"), "reason": str(plan.get("reason") or ""),
            "faq_ids": [i for i in (plan.get("faq_ids") or []) if isinstance(i, str)]}
    checked = check_tool(plan, state["analysis"]["route"])   # 고른 도구가 처리 경로에 맞는지 (기획서 2-2의 4번)
    steps = ["LLM 판단"] + (["도구 확인"] if checked is not plan else [])
    return {"plan": checked, "decided_by": "LLM", "tokens": tokens, "llm_model": deps.llm.label, "steps": steps}


def verify_order(state: AgentState, runtime: Ctx) -> dict:
    """주문번호가 있으면 문의 이메일과 맞는지 확인. 배송 조회·티켓 접수인데 맞지 않으면 담당자에게.
    본인 주문이 확인된 문의는 자동 답변 대신 답변 초안 (상담원이 그 주문을 보고 보냄, 2026-11-30)"""
    inquiry, plan, out = runtime.context.inquiry, state["plan"], {}
    order = None
    if inquiry.order_number:
        order = find_customer_order(runtime.context.db, inquiry.order_number, inquiry.customer_email)
        if order is None and plan["tool"] in ORDER_TOOLS:
            plan = {"decision": "담당자 연결", "tool": "상담원 이관", "faq_ids": [],
                    "reason": "주문번호와 이메일이 일치하지 않음"}
            out["decided_by"] = "규칙"
        elif order is not None and plan["decision"] == "자동 답변":
            # 보류 세트(처음 보는 문의) 평가에서 찾은 문제: "운송장 조회가 안 돼요", "결제 금액이 3천 원 많아요"처럼
            # 본인 주문이 걸린 문의를 FAQ로 자동 답변해 그 주문의 실제 상황을 보지 않았음 → 일반 안내로 끝내지 않고 초안
            route = state["analysis"]["route"]
            plan = check_tool({**plan, "decision": "답변 초안",
                               "reason": plan["reason"] + " / 본인 주문이 확인된 문의라 자동 답변 대신 초안 (규칙)"}, route)
            if route == "조회형" and plan["tool"] == "FAQ 검색":
                # 배송 문의면 그 주문의 배송 상태를 조회해 초안에 넣음 (2026-12-01, 보류 세트 H14: 운송장 조회가 안 된다는
                # 문의인데 FAQ 검색만 해서 실제 배송 상태를 보지 않았음). 접수형은 고객이 요청하지 않은 티켓이 생기지 않게 그대로
                plan = {**plan, "tool": "배송 조회", "reason": plan["reason"] + " / 배송 문의라 그 주문의 배송 조회"}
    return {**out, "plan": plan, "order_id": order.id if order else None, "decision": plan["decision"],
            "reason": plan["reason"], "selected_tool": plan["tool"], "steps": ["주문 본인 확인"]}


def faq_answer(state: AgentState, runtime: Ctx) -> dict:
    deps = runtime.context
    chosen = [f for f in state["retrieved"] if f["id"] in state["plan"]["faq_ids"]] or state["retrieved"]
    order = _order(state, runtime)   # 본인 확인된 주문 → 상품 이름만 답변에 언급 (상태·날짜·금액은 FAQ 근거가 아님)
    product = order.product_name if order else None
    ans, tokens = deps.ask_llm(ANSWER_PROMPT, format_answer_input(state["text"], chosen, product), ANSWER_SCHEMA, "answer")
    if not isinstance(ans.get("answer"), str) or not ans["answer"].strip():
        raise ValueError("답변이 비어 있음")
    output = {"faq_ids": [f["id"] for f in chosen], **({"order_product": product} if product else {})}
    known = {f["id"] for f in chosen}
    # grounded 는 진짜 true 만 (문자열 "false"가 참으로 읽혀 자동 발송되지 않게), FAQ 번호는 넘긴 것만 (지어낸 번호 버림)
    return {"selected_tool": "FAQ 검색", "answer": ans["answer"], "grounded": ans.get("grounded") is True,
            "used_faq_ids": [i for i in (ans.get("used_faq_ids") or []) if i in known], "tool_success": True,
            "tool_output": output, "tokens": tokens, "llm_model": deps.llm.label,
            "steps": ["FAQ 답변"]}


def check_answer(state: AgentState, runtime: Ctx) -> dict:
    """자동 답변 검사: FAQ 근거가 부족하거나 지급·승인을 확정하는 말이 있으면 보내지 않고 초안으로"""
    if not state["grounded"]:
        return {"decision": "답변 초안", "reason": state["reason"] + " / FAQ 근거 부족으로 초안 전환", "steps": ["답변 검사"]}
    if tokens := has_masked_token(state["answer"]):   # 가린 자리 표시(<전화번호> 등)가 답에 남음 → 고객에게 보내지 않음
        return {"decision": "답변 초안", "grounded": False, "steps": ["답변 검사"],
                "reason": state["reason"] + " / 가린 개인정보 표시가 답에 남아 초안 전환",
                "check_points": [f"가린 개인정보 표시가 남아 있습니다: {', '.join(tokens)} (고객에게 맞는 말로 고치세요)"]}
    if promises := find_promises(state["answer"]):
        return {"decision": "답변 초안", "grounded": False, "steps": ["답변 검사"],
                "reason": state["reason"] + " / 지급·승인을 확정하는 표현이 있어 초안 전환",
                "check_points": [f"지급·승인을 확정하는 표현이 있습니다: '{p}' (사실인지 확인 후 고치세요)" for p in promises]}
    return {"steps": ["답변 검사"]}


def _order(state: AgentState, runtime: Ctx) -> Order | None:
    return runtime.context.db.get(Order, state["order_id"]) if state.get("order_id") else None


def lookup_shipping(state: AgentState, runtime: Ctx) -> dict:
    order = _order(state, runtime)
    if order is None:
        return {"tool_success": False, "tool_output": {"message": "주문번호 없음 (상담원이 고객에게 확인)"},
                "steps": ["배송 조회"]}
    return {"tool_success": True, "tool_output": shipping_summary(order), "steps": ["배송 조회"]}


def open_ticket(state: AgentState, runtime: Ctx) -> dict:
    deps, order = runtime.context, _order(state, runtime)
    ticket_type = CATEGORY_TICKET_TYPE.get(state["analysis"]["category"])
    if order is None or ticket_type is None:
        return {"tool_success": False, "steps": ["티켓 접수"],
                "tool_output": {"message": "주문번호 없음 (상담원이 고객에게 확인)" if order is None
                                else f"{state['analysis']['category']} 유형은 티켓 종류가 정해지지 않음"}}
    ticket = create_ticket(deps.db, deps.inquiry, ticket_type, reason=state["text"], order=order)
    return {"tool_success": True, "tool_output": {"ticket_id": ticket.id, "ticket_type": ticket_type, **shipping_summary(order)},
            "steps": ["티켓 접수"]}


def escalate(state: AgentState, runtime: Ctx) -> dict:
    ticket = create_ticket(runtime.context.db, runtime.context.inquiry, "이관", reason=state["plan"]["reason"])
    return {"tool_success": True, "tool_output": {"ticket_id": ticket.id}, "steps": ["상담원 이관"]}


def record_faqs(state: AgentState, runtime: Ctx) -> dict:
    """답변 초안 + FAQ 검색 (FAQ형): 검색 결과만 기록. 초안은 응답 뒤에 씀"""
    ids = state["plan"]["faq_ids"] or [f["id"] for f in state["retrieved"]]
    return {"tool_success": True, "tool_output": {"faq_ids": ids}, "steps": ["FAQ 기록"]}


# ---- 갈림길 -----------------------------------------------------------------
def after_rule(state: AgentState) -> str:
    return "verify_order" if state.get("plan") else "llm_route"


def pick_tool(state: AgentState) -> str:
    plan = state["plan"]
    if plan["decision"] == "자동 답변":
        return "faq_answer"
    return {"배송 조회": "lookup_shipping", "티켓 접수": "open_ticket", "상담원 이관": "escalate"}.get(plan["tool"],
                                                                                               "record_faqs")


def build_graph():
    g = StateGraph(AgentState, context_schema=AgentDeps)
    for name, fn in [("page_recheck", page_recheck), ("search_faq", search_faq), ("rule_check", rule_check), ("llm_route", llm_route),
                     ("verify_order", verify_order), ("faq_answer", faq_answer), ("check_answer", check_answer),
                     ("lookup_shipping", lookup_shipping), ("open_ticket", open_ticket), ("escalate", escalate),
                     ("record_faqs", record_faqs)]:
        g.add_node(name, fn)
    g.add_edge(START, "page_recheck")
    g.add_edge("page_recheck", "search_faq")
    g.add_edge("search_faq", "rule_check")
    g.add_conditional_edges("rule_check", after_rule, ["verify_order", "llm_route"])
    g.add_edge("llm_route", "verify_order")
    g.add_conditional_edges("verify_order", pick_tool,
                            ["faq_answer", "lookup_shipping", "open_ticket", "escalate", "record_faqs"])
    g.add_edge("faq_answer", "check_answer")
    for end in ("check_answer", "lookup_shipping", "open_ticket", "escalate", "record_faqs"):
        g.add_edge(end, END)
    return g.compile()


AGENT_GRAPH = build_graph()


NODE_LABELS = {  # 노드 이름 → 화면·문서에 쓰는 이름과 하는 일
    "page_recheck": ("표기 재확인", "상품 페이지 표기 오류 신호가 있는 문의만 LLM이 결정 질문으로 유형을 다시 정함 (실패하면 분류 모델 결과)"),
    "search_faq": ("FAQ 검색", "KURE + ChromaDB로 비슷한 FAQ 3개 (분류 유형과 같은 FAQ는 점수가 붙어 있을 때 조금 앞으로)"),
    "rule_check": ("규칙 판단", "확신도 0.8 미만·긴급도 높음·기타 유형이면 LLM 없이 담당자 연결"),
    "llm_route": ("LLM 판단", "처리 방식(자동 답변/답변 초안/담당자 연결)과 도구 선택. 처리 경로에 맞지 않는 도구는 코드가 표대로 바꿈"),
    "verify_order": ("주문 본인 확인", "배송 조회·티켓 접수인데 주문번호와 문의 이메일이 다르면 담당자 연결. "
                                    "본인 주문이 확인되면 자동 답변 대신 답변 초안 (배송 문의면 그 주문의 배송 조회)"),
    "faq_answer": ("FAQ 답변", "검색된 FAQ만 근거로 자동 답변 작성"),
    "check_answer": ("답변 검사", "근거 부족·가린 개인정보 표시·지급/승인 확정 표현이 있으면 보내지 않고 초안으로"),
    "lookup_shipping": ("배송 조회", "본인 주문의 배송 상태"),
    "open_ticket": ("티켓 접수", "취소·교환·환불 티켓"),
    "escalate": ("상담원 이관", "이관 티켓"),
    "record_faqs": ("FAQ 기록", "답변 초안 대상: 검색 결과만 기록 (초안은 고객 응답 뒤)"),
}


if __name__ == "__main__":  # 그림 다시 그리기: docs/agent_graph.md
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "docs" / "agent_graph.md"
    rows = "\n".join(f"| `{k}` | {v[0]} | {v[1]} |" for k, v in NODE_LABELS.items())
    path.write_text(
        "# 에이전트 처리 흐름 (LangGraph)\n\n"
        "`backend/agents/graph.py`에서 자동으로 그린 그림입니다 (`python -m backend.agents.graph`). "
        "점선은 상태에 따라 갈라지는 길(조건 분기)입니다.\n\n"
        "그래프에 들어오기 전에 분류 모델(KoELECTRA)과 규칙이 문의의 유형·감정·긴급도·확신도를 먼저 분석해 "
        "`analysis`로 넘깁니다 (`backend/services/inquiries.py`).\n"
        "답변 초안은 이 그래프 밖에서, 고객에게 응답한 뒤 씁니다 (`backend/services/drafts.py`).\n\n"
        "```mermaid\n" + AGENT_GRAPH.get_graph().draw_mermaid() + "```\n\n"
        "| 노드 | 이름 | 하는 일 |\n| --- | --- | --- |\n" + rows + "\n", encoding="utf-8")
    print(f"저장: {path}")
