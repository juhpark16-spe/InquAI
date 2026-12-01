"""평가 숫자 도구: Wilson 신뢰구간, 앞으로의 약속 표현, 일치도, PPT 숫자표 (2026-11-30 전문가 점검 B그룹)"""

import json

from backend import report_numbers
from backend.core.stats import cohen_kappa, future_promises, rate_ci, wilson


def test_wilson_matches_known_values():
    lo, hi = wilson(98, 100)
    assert round(lo, 3) == 0.930 and round(hi, 3) == 0.994
    assert wilson(23, 23)[1] == 1.0 and wilson(0, 0) == (0.0, 1.0)
    assert rate_ci(29, 30) == "29/30 (97%, 95% CI 83%~99%)"


def test_future_promises_flag_unconditional_ones():
    assert [f["conditional"] for f in future_promises("확인 후 환불해 드리겠습니다.")] == [True]
    assert [f["conditional"] for f in future_promises("견적서를 보내 드리겠습니다.")] == [False]
    assert future_promises("확인 후 안내드리겠습니다. 회수 일정을 확인해 드리겠습니다.") == []   # 약속이 아님
    assert future_promises("새 상품으로 바로 교환해 드리고, 내일 출고합니다.")


def test_cohen_kappa():
    assert cohen_kappa([1, 1, 0, 1], [1, 0, 0, 1]) == 0.5
    assert cohen_kappa([True, False], [True, False]) == 1.0
    assert cohen_kappa([None], [True]) is None


def test_numbers_table_marks_missing_and_uses_seed_mean(tmp_path, monkeypatch):
    monkeypatch.setattr(report_numbers, "EVAL", tmp_path)
    for seed, acc in ((42, 0.98), (123, 0.97), (7, 0.99)):
        (tmp_path / f"cat_aug_s{seed}_real_inquiries_100_real_test_report.json").write_text(
            json.dumps({"accuracy": acc, "num_samples": 100}), encoding="utf-8")
    rows = {r[0]: r for r in report_numbers.classifier_rows()}
    assert rows["분류 · 실전형 100문장"][1].startswith("**98.0%** (seed 3개 평균")
    assert rows["분류 · 직접 쓴 평가 1"][1] == "측정 전"
    assert report_numbers.draft_rows()[0][1] == "측정 전"


def test_numbers_table_flags_old_faq_set_and_ignores_other_models(tmp_path, monkeypatch):
    """FAQ 결과가 지금 평가 세트보다 작은 옛 세트면 표시, 다른 LLM으로 잰 에이전트 결과는 쓰지 않음 (2026-11-30 재점검)"""
    monkeypatch.setattr(report_numbers, "EVAL", tmp_path)
    (tmp_path / "faq_search_kure.json").write_text(json.dumps({"overall": {"n": 3, "hit@1": 1.0}}), encoding="utf-8")
    assert "옛 세트" in report_numbers.faq_rows()[0][1]
    other = {"meta": {"cases": 23, "llm": "some-other-model", "repeat": 1}, "summary": {}}
    (tmp_path / "agent_eval_kure_other.json").write_text(json.dumps(other), encoding="utf-8")
    assert report_numbers.agent_rows()[1][1] == "측정 전"
