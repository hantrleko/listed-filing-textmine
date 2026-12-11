"""文本变量的稳健性检验表。

python scripts/run_robustness.py --panel data/output/panel_factor.parquet --outcomes outcomes.csv --y roa --x mda_tone_net --controls size,lev

outcomes.csv 需要 ticker（或 stkcd）和 fiscal_year 两列，再加因变量和控制变量。
输出四个口径：基准（年份+板块固定效应）、剔除风险小节缺失、控制风险缺失哑元、年份×板块固定效应，
标准误按公司聚类。只用 mda_comparable=1 的公司—年度。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from filingtext.robustness import add_research_columns, robustness_table


def _read(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix == ".dta":
        return pd.read_stata(path)
    return pd.read_csv(path, dtype={"ticker": str, "stkcd": str})


def _key(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if "ticker" not in out and "stkcd" in out:
        out["ticker"] = out["stkcd"]
    ticker = out["ticker"].astype(str).str.strip()
    out["ticker"] = ticker.where(~ticker.str.isdigit(), ticker.str.zfill(6))
    out["fiscal_year"] = pd.to_numeric(out["fiscal_year"], errors="coerce").astype("Int64")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="年份和板块固定效应下的文本变量稳健性检验")
    parser.add_argument("--panel", required=True, help="panel_factor.parquet / .dta / .csv")
    parser.add_argument("--outcomes", help="含因变量和控制变量的表；不给时从面板里取")
    parser.add_argument("--y", required=True)
    parser.add_argument("--x", required=True, help="文本变量，逗号分隔，如 mda_tone_net")
    parser.add_argument("--controls", default="")
    parser.add_argument("--view", choices=["initial", "latest", "all"], default="initial",
                        help="同一年有修订稿时取首次披露版，避免用到后来的信息")
    parser.add_argument("--out", default="data/output/robustness.csv")
    args = parser.parse_args()
    panel = _key(_read(Path(args.panel)))
    if args.view != "all":
        order = [c for c in ("ticker", "fiscal_year", "available_date") if c in panel]
        keep = "first" if args.view == "initial" else "last"
        panel = panel.sort_values(order, kind="stable").drop_duplicates(["ticker", "fiscal_year"], keep=keep)
    panel = add_research_columns(panel)
    if args.outcomes:
        outcomes = _key(_read(Path(args.outcomes)))
        overlap = [c for c in outcomes.columns if c in panel.columns and c not in ("ticker", "fiscal_year")]
        panel = panel.merge(outcomes.drop(columns=overlap), on=["ticker", "fiscal_year"], how="inner")
    x = [name.strip() for name in args.x.split(",") if name.strip()]
    controls = [name.strip() for name in args.controls.split(",") if name.strip()]
    missing = [name for name in [args.y, *x, *controls] if name not in panel.columns]
    if missing:
        raise SystemExit("找不到列：" + "、".join(missing))
    table = robustness_table(panel, args.y, x, controls)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False, encoding="utf-8-sig")
    with pd.option_context("display.width", 160, "display.max_columns", 20):
        print(table.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(out)


if __name__ == "__main__":
    main()
