import numpy as np
import pandas as pd

from filingtext.robustness import add_research_columns, board_of, fe_ols, robustness_table


def _panel(seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    codes = [f"{600000 + i:06d}" for i in range(40)] + [f"{300000 + i:06d}" for i in range(40)]
    rows = []
    for code in codes:
        firm = rng.normal()
        for year in range(2015, 2023):
            x = rng.normal() + (0.8 if code.startswith("3") else 0.0)
            board_shift = 3.0 if code.startswith("3") else 0.0
            rows.append({
                "market": "CN", "ticker": code, "fiscal_year": year, "mda_found": 1, "mda_comparable": 1,
                "risk_found": int(rng.random() > 0.2), "mda_tone_net": x,
                "y": 2.0 * x + 0.5 * (year - 2015) + board_shift + firm + rng.normal(scale=0.5),
            })
    return pd.DataFrame(rows)


def test_board_and_risk_missing_columns():
    assert board_of("CN", "1") == "深主板" and board_of("CN", "688001") == "科创板" and board_of("US", "AAPL") == "US"
    frame = add_research_columns(pd.DataFrame({
        "market": ["CN", "CN", "CN"], "ticker": ["600519", "300750", "000001"],
        "mda_found": [1, 1, 1], "risk_found": [1, 0, None]}))
    assert frame["board"].tolist() == ["沪主板", "创业板", "深主板"]
    assert frame["risk_missing"].tolist() == [0, 1, 0]


def test_fixed_effects_recover_slope_and_absorb_board_level():
    data = _panel()
    pooled = fe_ols(data, "y", ["mda_tone_net"], fe=())
    fitted = fe_ols(data, "y", ["mda_tone_net"])
    assert abs(fitted["coef"]["mda_tone_net"] - 2.0) < 0.15
    assert abs(pooled["coef"]["mda_tone_net"] - 2.0) > abs(fitted["coef"]["mda_tone_net"] - 2.0)
    assert fitted["n_clusters"] == 80 and fitted["se"]["mda_tone_net"] > 0


def test_robustness_table_has_four_specs_and_drops_risk_missing():
    data = add_research_columns(_panel())
    table = robustness_table(data, "y", ["mda_tone_net"])
    assert table["spec"].tolist() == ["基准：年份+板块固定效应", "剔除风险小节缺失", "控制风险缺失哑元", "年份×板块固定效应"]
    base, dropped = table.iloc[0], table.iloc[1]
    assert dropped["n"] == base["n"] - int(data["risk_missing"].sum())
    assert (table["coef"].sub(2.0).abs() < 0.2).all()
