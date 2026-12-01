"""사람 확인 시트 세기 (엑셀이 cp949로 다시 저장해도 읽어야 함)"""

from backend.report_numbers import human_review_rows

HEADER = "사례,회차,문의,사과 기대,초안,자동 채점에서 틀린 항목,심사 이유,사람 판단 (O/X),사람 메모\n"


def _sheet(tmp_path, body, encoding):
    p = tmp_path / "draft_quality_x_review.csv"
    p.write_bytes((HEADER + body).encode(encoding))
    return p


def test_counts_o_and_lists_x_cases_from_excel_cp949(tmp_path):
    body = "D01,1,문의,required,초안,,,O,\nD02,1,문의,forbidden,초안,,,x,메모\nD03,1,문의,either,초안,,,o,\n"
    [row] = human_review_rows(_sheet(tmp_path, body, "cp949"))
    assert row[1].startswith("2/3") and "X: D02" in row[5]


def test_empty_sheet_says_not_filled(tmp_path):
    [row] = human_review_rows(_sheet(tmp_path, "D01,1,문의,required,초안,,,,\n", "utf-8-sig"))
    assert row[1] == "아직 안 채움"


def test_missing_sheet_adds_no_row(tmp_path):
    assert human_review_rows(tmp_path / "none.csv") == []
