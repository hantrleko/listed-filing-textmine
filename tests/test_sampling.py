import pandas as pd

from filingtext.sampling import _tables_only_gap, board_for_code, candidate_order, cells, locate_mda, prose_pages, score_review


def _doc(pages):
    return "\n".join(f"[[PAGE:{n}]]\n" + "\n".join(lines) for n, lines in pages)


def test_board_and_cells_respect_board_start():
    assert [board_for_code(c) for c in ("600519", "688001", "300750", "000001", "830799", "920001")] == [
        "沪主板", "科创板", "创业板", "深主板", "北交所", "北交所"]
    found = cells(2010, 2024)
    assert ("科创板", 2019, 2019) in found and ("北交所", 2021, 2024) in found
    assert not any(board == "北交所" and lo < 2021 for board, lo, _ in found)


def test_candidate_order_is_reproducible():
    frame = pd.DataFrame({"code": ["600001", "600002", "000001"], "board": ["沪主板", "沪主板", "深主板"]})
    first = candidate_order(frame, "沪主板", 2020, 2022, seed=7)
    assert first == candidate_order(frame, "沪主板", 2020, 2022, seed=7)
    assert len(first) == 6 and {code for code, _ in first} == {"600001", "600002"}
    assert first != candidate_order(frame, "沪主板", 2020, 2022, seed=8)


def test_locate_mda_skips_toc_and_finds_next_section():
    toc = ["第一节 重要提示", "第二节 公司简介", "第三节 管理层讨论与分析", "第四节 公司治理"]
    text = _doc([(2, toc), (5, ["第三节 管理层讨论与分析", "正文"]), (6, ["正文"]), (9, ["第四节 公司治理"])])
    found = locate_mda(text)
    assert (found["check_start"], found["check_end"], found["check_method"]) == (5, 9, "mda_heading")


def test_locate_mda_old_format_board_report():
    text = _doc([(11, ["六、公司治理结构"]), (18, ["八、董事会报告", "（一）管理层讨论与分析"]), (29, ["九、监事会报告"])])
    found = locate_mda(text)
    assert (found["check_start"], found["check_end"], found["check_method"]) == (18, 29, "old_heading")


def test_score_review_uses_pages_or_flag():
    sheet = pd.DataFrame([
        {"sample_id": "a", "board": "沪主板", "period": "2020-2024", "parser_mda_start": "10", "parser_mda_end": "30",
         "true_mda_start": "11", "true_mda_end": "30", "mda_correct": "", "agree": "1"},
        {"sample_id": "b", "board": "沪主板", "period": "2020-2024", "parser_mda_start": "10", "parser_mda_end": "30",
         "true_mda_start": "10", "true_mda_end": "37", "mda_correct": "", "agree": "0"},
        {"sample_id": "c", "board": "深主板", "period": "2010-2014", "parser_mda_start": "", "parser_mda_end": "",
         "true_mda_start": "", "true_mda_end": "", "mda_correct": "yes", "agree": ""},
        {"sample_id": "d", "board": "深主板", "period": "2010-2014", "parser_mda_start": "1", "parser_mda_end": "2",
         "true_mda_start": "", "true_mda_end": "", "mda_correct": "", "agree": "1"},
    ])
    result = score_review(sheet)
    assert result["overall"]["n_reviewed"] == 3 and result["overall"]["n_correct"] == 2
    assert [row["sample_id"] for row in result["errors"]] == ["b"]
    assert result["by_heading_check"]["disagree"]["n_correct"] == 0


def test_table_only_pages_do_not_count_against_end_page():
    prose = "公司将继续推进主营业务发展并加强风险管理能力建设"
    text = _doc([(35, [prose]), (36, ["[[TABLE]]接待时间 | 接待方式 | 调研机构名称"]), (37, ["[[TABLE]]2021年 | 实地调研 | 机构"]),
                 (38, ["第四节 公司治理", prose])])
    pages = prose_pages(text)
    assert pages == {35, 38}
    assert _tables_only_gap(35, 38, pages)
    assert not _tables_only_gap(33, 38, pages | {34})
