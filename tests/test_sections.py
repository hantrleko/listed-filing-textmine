from filingtext.clean import drop_repeated_pages, is_table_noise
from filingtext.samples import SAMPLE_DOCS
from filingtext.sections import split_sections


def _doc(name: str) -> str:
    return next(doc["text"] for doc in SAMPLE_DOCS if doc["filename"] == name)


def test_cn_body_not_toc_and_not_governance():
    sections = split_sections(_doc("000001_2022_annual.txt"), "CN")
    mda = sections["mda"].text
    assert "营业收入保持增长" in mda
    assert "该句应仍留在管理层讨论中" in mda
    assert "本段不应进入管理层讨论" not in mda
    assert ".......... 3" not in mda


def test_soft_title_does_not_drop_following_sentence():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健，环保投入继续提升。
社会责任
后续这句仍然属于管理层讨论，不应该被小节标题截断。
第四节 公司治理
治理结构稳定并且这段不应进入管理层讨论正文。
"""
    mda = split_sections(text, "CN")["mda"].text
    assert "不应该被小节标题截断" in mda
    assert "治理结构稳定" not in mda


def test_us_10k_items_stop_at_next_item():
    sections = split_sections(_doc("NWND_2023_10K.txt"), "US", form="10-K")
    assert "inventory impairment" in sections["mda"].text
    assert "must not enter the MD&A" not in sections["mda"].text
    assert "entity list" in sections["risk"].text
    assert "inventory impairment" not in sections["risk"].text


def test_us_10q_item2_is_mda():
    text = """FORM 10-Q
ITEM 1. FINANCIAL STATEMENTS
Balance sheet only and nothing about operations.
ITEM 2. MANAGEMENT'S DISCUSSION AND ANALYSIS
Revenue was strong and profitability improved in the quarter under review.
ITEM 3. QUANTITATIVE AND QUALITATIVE DISCLOSURES ABOUT MARKET RISK
Interest rate risk is described here and not in the discussion.
"""
    sections = split_sections(text, "US", form="10-Q")
    assert "profitability improved" in sections["mda"].text
    assert "Balance sheet" not in sections["mda"].text
    assert "Interest rate risk" not in sections["mda"].text


def test_repeated_page_header_removed():
    pages = [
        ["示例公司年度报告", "正文一讨论营业收入增长"],
        ["示例公司年度报告", "正文二讨论节能减排"],
        ["示例公司年度报告", "正文三讨论地缘政治"],
    ]
    text = drop_repeated_pages(pages)
    assert "示例公司年度报告" not in text
    assert "正文一" in text and "正文三" in text


def test_numbered_discussion_heading():
    text = (
        "4讨论与分析 ................................................................................................ 14\n"
        "7董事会报告 ................................................................................................ 40\n"
        "4 讨论与分析\n"
        "报告期内公司营业收入保持增长，盈利能力稳健，并推进绿色金融。董事会认为经营正常。\n"
        "7 董事会报告\n"
        "治理结构稳定规范运作，这段不应进入管理层讨论正文内容。\n"
    )
    mda = split_sections(text, "CN")["mda"].text
    assert "绿色金融" in mda
    assert "治理结构稳定" not in mda
    text = (
        "第三章管理层讨论与分析 ................................................................................................ 22\n"
        "第四章公司治理 ............................................................................................................ 40\n"
        "第三章管理层讨论与分析\n"
        "报告期内公司营业收入保持增长，并推进数字化转型与绿色金融，董事会认为经营正常。\n"
        "第四章公司治理\n"
        "治理结构稳定规范运作，这段不应进入管理层讨论正文内容。\n"
    )
    mda = split_sections(text, "CN")["mda"].text
    assert "数字化转型" in mda
    assert "治理结构稳定" not in mda
    assert "...." not in mda


def test_glued_header_keeps_following_sentence():
    text = (
        "第三节管理层讨论与分析报告期内公司营业收入保持增长，盈利能力稳健良好，董事会认为经营状况正常。\n"
        "第四节 公司治理\n"
        "治理结构稳定规范运作，这段不应进入管理层讨论正文内容。\n"
    )
    mda = split_sections(text, "CN")["mda"].text
    assert "营业收入保持增长" in mda
    assert "治理结构稳定" not in mda


def test_us_header_and_body_on_one_line():
    text = (
        "ITEM 1A. RISK FACTORS  4\n"
        "ITEM 7. MANAGEMENT DISCUSSION AND ANALYSIS Revenue increased and profitability improved "
        "after the artificial intelligence investment in cloud computing systems this year.\n"
        "ITEM 8. FINANCIAL STATEMENTS\n"
        "Balance sheet omitted from the statement section.\n"
    )
    mda = split_sections(text, "US", form="10-K")["mda"].text
    assert "artificial intelligence" in mda
    assert "Balance sheet" not in mda


def test_note_heading_does_not_replace_embedded_risk():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健，董事会认为经营正常。
3.11 风险管理
出口管制使部分跨境业务承压，相关风险需要持续跟踪并披露应对措施。
第四节 公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
第五节 财务报告
58. 风险管理
金融资产的信用风险敞口和预期信用损失计量说明，这段是附注不是经营讨论。
"""
    sections = split_sections(text, "CN")
    assert "出口管制" in sections["mda"].text
    assert "出口管制" in sections["risk"].text
    assert "信用风险敞口" not in sections["risk"].text
    assert "治理结构稳定" not in sections["mda"].text


def test_cn_risk_subsection_stays_inside_mda():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健，环保投入继续提升，董事会认为经营正常。
三、可能面对的风险
出口管制和关税使部分业务承压，供应链中断需要持续跟踪。
第四节 公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
"""
    sections = split_sections(text, "CN")
    assert "出口管制" in sections["mda"].text
    assert "出口管制" in sections["risk"].text
    assert "治理结构稳定" not in sections["mda"].text


def test_table_noise():
    assert is_table_noise("12.1 13.2 14.3 15.4 16.5 17.6")
    assert not is_table_noise("公司营业收入保持增长，盈利能力稳健。")
    assert is_table_noise("减：手续费及佣金支出 18,534 16,493 2,041 12.4")


def test_decimal_subsections_merge_until_next_chapter():
    text = """8.1 讨论与分析
2022 年全球通胀仍处于历史高位，主要发达经济体持续加息，公司经营环境复杂。
8.2 财务报表分析
营业收入保持增长，盈利能力稳健，董事会认为经营正常，主业继续稳步推进。
9.1 公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
"""
    mda = split_sections(text, "CN")["mda"].text
    assert "全球通胀" in mda
    assert "营业收入保持增长" in mda
    assert "治理结构稳定" not in mda


def test_toc_page_offset_finds_body_when_cover_shifts_pages():
    body = "报告期内公司营业收入保持增长，盈利能力稳健，并推进绿色金融与数字化转型，董事会认为经营正常。" * 8
    text = (
        "[[PAGE:2]]\n"
        "19 第三章管理层讨论与分析\n"
        "40 第四章公司治理\n"
        "[[PAGE:20]]\n"
        "3.1 总体经营情况\n"
        f"{body}\n"
        "[[PAGE:41]]\n"
        "第四章 公司治理\n"
        "治理结构稳定规范运作，这段不应进入管理层讨论正文内容。\n"
    )
    mda = split_sections(text, "CN")["mda"]
    assert mda.match_method == "toc"
    assert "绿色金融" in mda.text
    assert "治理结构稳定" not in mda.text


def test_internal_enumerated_heading_is_not_a_boundary_leak():
    from filingtext.sections import leaks_sibling_heading

    body = "一、环境与展望\n经营环境复杂但主业稳定。\n二、财务报表分析\n营业收入保持增长。\n"
    assert leaks_sibling_heading(body, 1) is False
    leaked = "第四节 公司治理\n治理结构稳定。\n"
    assert leaks_sibling_heading(leaked, 1) is True


def test_risk_management_after_mda_is_not_the_risk_section():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健，董事会认为经营正常。
第四节 公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
风险管理
信用风险、市场风险和操作风险由专门委员会按季监测，并形成书面报告提交董事会。
"""
    sections = split_sections(text, "CN")
    assert "risk" not in sections
    assert "信用风险" not in sections["mda"].text


def test_risk_management_after_governance_cut_is_not_the_risk_section():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健，董事会认为经营正常。
一、公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
风险管理
信用风险、市场风险和操作风险由专门委员会按季监测，并形成书面报告提交董事会。
第五节 财务报告
财务报表附注，这段在更后面的硬边界之前。
"""
    sections = split_sections(text, "CN")
    assert "risk" not in sections
    assert "信用风险" not in sections["mda"].text


def test_risk_management_inside_mda_stays():
    text = """第三节 管理层讨论与分析
报告期内公司营业收入保持增长，盈利能力稳健。
风险管理
信用风险、市场风险和操作风险由专门委员会按季监测，并形成书面报告提交董事会。
第四节 公司治理
治理结构稳定规范运作，这段不应进入管理层讨论正文内容。
"""
    sections = split_sections(text, "CN")
    assert "信用风险" in sections["risk"].text
    assert "治理结构稳定" not in sections["risk"].text

def test_old_board_report_takes_whole_chapter():
    text = """第三节 会计数据和业务数据摘要
本期营业收入和净利润均较上年有所增长，具体见下表所列示的主要数据。
第四节 董事会报告
一、管理层讨论与分析
报告期内公司营业收入保持增长，主营业务稳步推进，市场份额继续提升。
二、公司未来发展的展望
公司可能面对的风险包括原材料价格波动风险和市场竞争加剧的风险。
第五节 重要事项
本段属于重要事项，不应进入董事会报告的切分结果。
"""
    mda = split_sections(text, "CN")["mda"].text
    assert "原材料价格波动风险" in mda
    assert "本段属于重要事项" not in mda


def test_bank_numbered_chapter_stops_before_governance():
    text = """5 讨论与分析
5.1 经营环境
报告期内本行营业收入稳定增长，资产质量保持稳定，资本充足率符合监管要求。
5.2 风险管理
本行持续健全全面风险管理体系，信用风险和市场风险整体可控。
6 环境、社会和公司治理信息
6.1 绿色金融
本段属于环境、社会和公司治理信息，不应进入讨论与分析。
"""
    mda = split_sections(text, "CN")["mda"].text
    assert "信用风险和市场风险整体可控" in mda
    assert "不应进入讨论与分析" not in mda


def test_varied_risk_headings_and_same_level_items():
    text = """第四节 董事会报告
一、管理层讨论与分析
报告期内公司营业收入保持增长，主营业务稳步推进，市场份额继续提升。
（五）对公司未来发展战略和经营目标的实现产生不利影响的风险因素分析
（一）原材料价格波动的风险
原材料价格大幅波动会影响公司毛利率水平。
（二）市场竞争加剧的风险
行业新进入者增多导致竞争加剧。
（六）其他
本段不属于风险小节。
第五节 重要事项
重要事项正文。
"""
    risk = split_sections(text, "CN")["risk"].text
    assert "原材料价格大幅波动" in risk and "行业新进入者增多" in risk
    assert "本段不属于风险小节" not in risk


def test_single_risk_item_is_not_a_risk_heading():
    from filingtext.sections import _parse_cn_line

    assert _parse_cn_line("1、新产品开发所面临的风险") is None
    assert _parse_cn_line("（四）2015年面临的风险")[0] == "risk"
    assert _parse_cn_line("公司面临的风险和应对措施。") is None

