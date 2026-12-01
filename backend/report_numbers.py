"""PPT용 숫자표 한 장 (12/3 최종 측정 뒤, 2026-11-30 전문가 점검 B그룹).

문서마다 숫자가 조금씩 달라(예: FAQ hit@1 예전 세트 91.3% / 지금 세트 90.1%) PPT에 쓸 숫자를 한 곳에서 뽑습니다.
모든 비율에 Wilson 95% 신뢰구간, 세트의 성격(개발 세트인지)을 함께 적습니다.

    python -m backend.report_numbers            → evaluation/numbers_table.md

읽는 파일 (12/3 측정 뒤 최신 파일을 자동으로 고름, 없으면 그 줄은 '측정 전')
    분류 모델   evaluation/cat_aug_s{42,123,7}_<세트>_real_test_report.json   (지금 서버 모델 aug, seed 3개)
    FAQ 검색    evaluation/faq_search_kure.json
    에이전트    evaluation/agent_eval_kure*.json  (새 고정 24개 · 기본 23개 · 확장 128개 각각 가장 최근)
    초안 품질   evaluation/draft_quality*.json    (_partial 제외, 가장 최근)
    효과 지표   evaluation/effect_metrics*.json   (_partial 제외, 가장 최근)
    표기 재확인 reports/page_check_eval.json
- external_test 결과(AI Hub 파생)는 GitHub에 올리지 않지만 숫자(정확도)만 표에 씁니다.
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean

from backend.core.stats import rate_ci, wilson

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluation"
SEEDS = (42, 123, 7)
SERVED_SEED = 42
CLASSIFIER_SETS = [   # (파일 이름, 표 이름, 성격)
    ("external_test", "외부 테스트 (AI Hub 같은 출처, 키워드가 분명한 문장)", "개발 세트: 모델 고르기에 씀"),
    ("real_inquiries_100", "실전형 100문장", "개발 세트: 모델 고르기에 씀"),
    ("written_eval", "직접 쓴 평가 1", "직접 작성"),
    ("written_eval2", "직접 쓴 평가 2 (어려운 문장)", "직접 작성"),
    ("page_error_eval", "상품 페이지 표기 경계 30", "개발 세트: 표기 재확인 규칙을 이걸로 다듬음"),
]


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _latest(pattern: str, where=None) -> tuple[Path, dict] | None:
    files = sorted((p for p in EVAL.glob(pattern) if "_partial" not in p.name and "_trial" not in p.name),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files:
        d = _load(p)
        if d is not None and (where is None or where(d)):
            return p, d
    return None


def _ci(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{lo:.1%} ~ {hi:.1%}"


def classifier_rows() -> list[list[str]]:
    rows = []
    for key, name, kind in CLASSIFIER_SETS:
        reports = {s: _load(EVAL / f"cat_aug_s{s}_{key}_real_test_report.json") for s in SEEDS}
        if not all(reports.values()):
            rows.append([f"분류 · {name}", "측정 전", "", "", "", kind])
            continue
        accs = [reports[s]["accuracy"] for s in SEEDS]
        served = reports[SERVED_SEED]
        n = served["num_samples"]
        k = round(served["accuracy"] * n)
        rows.append([f"분류 · {name}", f"**{mean(accs):.1%}** (seed 3개 평균, 범위 {min(accs):.1%}~{max(accs):.1%})",
                     f"서버 모델(seed {SERVED_SEED}) {k}/{n} = {k / n:.1%}, CI {_ci(k, n)}", str(n),
                     f"cat_aug_s*_{key}", kind])
    return rows


def faq_rows() -> list[list[str]]:
    d = _load(EVAL / "faq_search_kure.json")
    if not d:
        return [["FAQ 검색 hit@1", "측정 전", "", "", "", ""]]
    o = d["overall"]
    k = round(o["hit@1"] * o["n"])
    # 지금 평가 세트의 '정답 있는 문장' 수와 다르면 옛 세트로 잰 결과 (12/3: --out evaluation/faq_search_kure.json 로 다시 잼)
    cases = _load(ROOT / "data" / "test" / "faq_retrieval.json") or []
    items = cases if isinstance(cases, list) else cases.get("cases", [])
    current = sum(1 for c in items if c.get("expected") or c.get("expected_faqs") or c.get("answer"))
    stale = current and current != o["n"]
    return [["FAQ 검색 hit@1 (정답 FAQ가 1위)", f"**{o['hit@1']:.1%}**" + (" ⚠옛 세트" if stale else ""), _ci(k, o["n"]),
             str(o["n"]), "faq_search_kure.json",
             "개발 세트: 기준값·순서 보정을 이걸로 정함 · 유형 보정 없이 잰 값 (서버는 유형 보정 0.02: docs/faq_search_eval.md)" + (f" · 지금 세트는 {current}문장이라 다시 재야 함" if stale else "")]]


def agent_rows() -> list[list[str]]:
    from backend.core.config import get_settings, llm_connection
    model = llm_connection(get_settings())[1]   # 서버 LLM으로 잰 결과만 (모델 비교 실행이 PPT 숫자가 되지 않게)
    rows = []
    # 보류 세트는 '처음 잰 결과'(holdout-clean)를 대표 숫자로 씀. 결과를 보고 코드를 고친 뒤 다시 잰 것(holdout-after-fix)은
    # 보류 세트를 본 뒤라 더는 처음 보는 문제가 아님 → 참고 행으로만 (2026-11-30)
    # 2차 보류 세트(12/1, 최종 코드로 처음 한 번)가 대표. 1차는 처음 측정과 고친 뒤(참고)를 함께 보여 줌
    for cases, name, pattern in ((24, "2차 보류 세트 24사례 (최종 코드로 처음 측정)", "agent_eval_kure_holdout2*.json"),
                                 (24, "1차 보류 세트 24사례 (처음 측정)", "agent_eval_kure_holdout-clean*.json"),
                                 (24, "1차 보류 세트 24사례 (고친 뒤, 참고용)", "agent_eval_kure_holdout-after-fix*.json"),
                                 (23, "기본 23사례", "agent_eval_kure*.json"), (128, "확장 128사례", "agent_eval_kure*.json")):
        hit = _latest(pattern, lambda d, c=cases: d.get("meta", {}).get("cases") == c
                      and str(d.get("meta", {}).get("llm", "")).startswith(model))
        if hit is None:
            rows.append([f"에이전트 · {name}", "측정 전", "", "", "", ""])
            continue
        path, d = hit
        s = d["summary"]
        rep = d["meta"].get("repeat", 1)
        c = s.get("cases")
        case_text = f"사례 기준 {rate_ci(c['all_runs_pass'], c['n'])}" if c else ""
        rows.append([f"에이전트 · {name} 처리 방식", f"**{rate_ci(s['decision']['ok'], s['decision']['n'])}**",
                     case_text, f"{cases}×{rep}", path.name,
                     ("보류 세트를 본 뒤 고친 코드로 다시 잼: 처음 보는 문제의 성능이 아님" if "after-fix" in pattern
                      else "보류 세트: 측정 전에 확정하고 처음 한 번 잰 결과 (data/test/agent_cases_holdout2.json)" if "holdout2" in pattern
                      else "보류 세트: 측정 전에 확정하고 처음 한 번 잰 결과 (data/test/agent_cases_holdout.json)" if cases == 24
                      else "개발 세트: 정답·프롬프트를 결과를 보며 고친 적 있음")
                     + (f", 두 답 허용 {c['two_answers']}건" if c else "")])
        rows.append([f"에이전트 · {name} 도구 선택", rate_ci(s["tool"]["ok"], s["tool"]["n"]), "", f"{cases}×{rep}", path.name, ""])
        fps = s.get("future_promises")
        rows.append([f"에이전트 · {name} 확정 표현 없음", rate_ci(s["no_promise"]["ok"], s["no_promise"]["n"]), "",
                     f"{cases}×{rep}", path.name,
                     "자동 답변을 막는 검사와 같은 규칙 ('이미 끝났다'만)"
                     + (f"; 앞으로의 약속 표현 {len(fps)}건은 사람이 확인" if fps is not None else "")])
    return rows


def draft_rows() -> list[list[str]]:
    hit = _latest("draft_quality*.json")
    if hit is None:
        return [["초안 품질", "측정 전", "", "", "", ""]]
    path, d = hit
    s, meta = d["summary"], d["meta"]
    from backend.agents.evaluate_drafts import CHECKS
    rows = []
    for key, name, how in CHECKS:
        c = s.get(key) or {}
        if c.get("n"):
            rows.append([f"초안 · {name}", rate_ci(c["ok"], c["n"]), "", f"{meta['cases']}×{meta['repeat']}", path.name,
                         how + (f" ({meta.get('judge1')})" if how == "LLM 심사" and meta.get("judge1") else "")])
    for key, c in (s.get("cross_judge") or {}).items():
        name = next(n for k, n, _ in CHECKS if k == key)
        kappa = "-" if c["kappa"] is None else f"{c['kappa']:.2f}"
        rows.append([f"초안 · {name} (교차 심사)", rate_ci(c["second_ok"], c["n"]), f"일치 {c['agree']}/{c['n']}, kappa {kappa}",
                     "", path.name, f"다른 회사 모델 {meta.get('judge2')}"])
    rows += human_review_rows(path.with_name(path.stem + "_review.csv"))
    return rows


def human_review_rows(sheet: Path) -> list[list[str]]:
    """사람 확인 시트의 '사람 판단 (O/X)' 칸을 셈 (1회차 초안 24개). 엑셀이 cp949로 저장해도 읽음"""
    import csv
    import io
    try:
        raw = sheet.read_bytes()
    except OSError:
        return []
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return []
    marks = [(r[0], r[7].strip().upper()) for r in list(csv.reader(io.StringIO(text)))[1:] if len(r) > 7]
    judged = [(case, m) for case, m in marks if m in ("O", "X")]
    if not judged:
        return [["초안 · 사람 확인", "아직 안 채움", "", str(len(marks)), sheet.name, ""]]
    ok = sum(m == "O" for _, m in judged)
    bad = ", ".join(case for case, m in judged if m == "X")
    return [["초안 · 사람 확인 (그대로 보내도 되는가)", rate_ci(ok, len(judged)), "", f"{len(judged)}×1", sheet.name,
             "사람이 1회차 초안을 읽고 O/X" + (f"; X: {bad}" if bad else "")]]


def effect_rows() -> list[list[str]]:
    hit = _latest("effect_metrics*.json")
    if hit is None:
        return [["효과 지표", "측정 전", "", "", "", ""]]
    path, d = hit
    s = d["summary"]
    auto = s["decisions"]["자동 답변"]
    note = "합성 시연 데이터로 흉내 낸 결과 (문의 종류 비율은 시연 데이터가 정함)"
    rows = [["효과 · 자동 답변 비율", f"**{rate_ci(auto['n'], s['inquiries'])}**", "", str(s["inquiries"]), path.name, note]]
    if s.get("cost"):
        rows.append(["효과 · 문의 1건당 LLM 비용", f"약 {s['cost']['per_inquiry_krw']:.1f}원", "", str(s["inquiries"]), path.name,
                     "요금표·환율로 계산한 추정"])
    w = s["wait_s"]
    rows.append(["효과 · 고객 대기 시간", f"평균 {w['avg']}초 · 90% {w['p90']}초", "", str(s["inquiries"]), path.name, "1번 측정"])
    return rows


def page_rows() -> list[list[str]]:
    d = _load(ROOT / "reports" / "page_check_eval.json")
    if not d:
        return [["표기 재확인", "측정 전", "", "", "", ""]]
    rows = []
    for name, s in d.get("sets", {}).items():
        runs, n = s.get("재확인 후 정답(번마다)") or [], s.get("문장 수", 0)
        if runs:
            rows.append([f"표기 재확인 · {name}", f"{rate_ci(runs[0], n)} (번마다 {runs})",
                         f"분류 모델만 {rate_ci(s.get('분류 모델만 정답', 0), n)}", str(n), "reports/page_check_eval.json",
                         "개발 세트: 신호 규칙·프롬프트를 이걸로 다듬음"])
    return rows


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    rows = classifier_rows() + faq_rows() + agent_rows() + draft_rows() + effect_rows() + page_rows()
    lines = ["# PPT용 숫자표", "",
             f"- 만든 시각: {datetime.now():%Y-%m-%d %H:%M} · `python -m backend.report_numbers`",
             "- 신뢰구간은 Wilson 95%. **개발 세트**는 모델·규칙을 고르거나 다듬는 데 쓴 세트라 실제보다 조금 좋게 나올 수 있음",
             "- 분류 정확도는 가장 좋았던 seed 하나가 아니라 **seed 3개 평균**을 씀 (서버 모델은 seed 42)", "",
             "| 항목 | 값 | 신뢰구간·참고 | 표본 | 근거 파일 | 비고 |", "| --- | --- | --- | --- | --- | --- |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    out = EVAL / "numbers_table.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n저장: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
