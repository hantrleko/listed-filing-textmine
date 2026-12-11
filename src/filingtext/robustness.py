"""研究用的稳健性检验：年份和板块固定效应、风险小节缺失样本的处理。

切分质量随板块和年代变化（旧版「董事会报告」、创业板的「重大风险提示」等），
年份和板块固定效应把这类格式差异带来的水平差吸收掉。
风险小节在旧版年报里漏得最多，所以主变量用管理层讨论，风险缺失的样本另做一遍。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from filingtext.sampling import board_for_code

DEFAULT_FE = ("fiscal_year", "board")


def board_of(market, ticker) -> str:
    if str(market).upper() != "CN":
        return str(market).upper() or "OTHER"
    code = str(ticker).strip()
    if code.isdigit():
        code = code.zfill(6)
    return board_for_code(code)


def add_research_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """补上 board 和 risk_missing。

    risk_missing=1 表示管理层讨论找到了、解析过风险小节但没找到；没有解析风险小节时为 0。
    """
    out = frame.copy()
    market = out["market"] if "market" in out else pd.Series("CN", index=out.index)
    out["board"] = [board_of(m, t) for m, t in zip(market, out["ticker"], strict=True)]
    mda = pd.to_numeric(out["mda_found"], errors="coerce") if "mda_found" in out else pd.Series(0, index=out.index)
    risk = pd.to_numeric(out["risk_found"], errors="coerce") if "risk_found" in out else pd.Series(np.nan, index=out.index)
    out["risk_missing"] = ((mda == 1) & risk.notna() & (risk != 1)).astype(int)
    return out


def fe_ols(
    frame: pd.DataFrame,
    y: str,
    x: list[str],
    controls: list[str] | tuple[str, ...] = (),
    fe: list[str] | tuple[str, ...] = DEFAULT_FE,
    cluster: str = "ticker",
) -> dict:
    """带固定效应哑元的 OLS，按公司聚类的稳健标准误（CR1）。fe 里写 "fiscal_year*board" 表示交互固定效应。"""
    data = frame.copy()
    if "board" not in data and any("board" in name for name in fe):
        data = add_research_columns(data)
    fe_cols = []
    for name in fe:
        if "*" in name:
            left, right = name.split("*", 1)
            data[name] = data[left].astype(str) + "|" + data[right].astype(str)
        fe_cols.append(name)
    regressors = [*x, *controls]
    needed = [y, *regressors, *fe_cols, cluster]
    data = data[needed].copy()
    for column in [y, *regressors]:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna()
    n = len(data)
    if n == 0:
        return {"n": 0, "coef": {}, "se": {}, "t": {}, "p": {}, "n_clusters": 0, "r2": float("nan")}
    blocks = [np.ones((n, 1)), data[regressors].to_numpy(float)]
    for name in fe_cols:
        levels = data[name].astype(str)
        dummies = pd.get_dummies(levels, drop_first=True, dtype=float)
        if dummies.shape[1]:
            blocks.append(dummies.to_numpy())
    design = np.column_stack(blocks)
    target = data[y].to_numpy(float)
    xtx_inv = np.linalg.pinv(design.T @ design)
    beta = xtx_inv @ design.T @ target
    resid = target - design @ beta
    groups = data[cluster].astype(str).to_numpy()
    meat = np.zeros((design.shape[1], design.shape[1]))
    for group in np.unique(groups):
        idx = groups == group
        score = design[idx].T @ resid[idx]
        meat += np.outer(score, score)
    n_clusters = len(np.unique(groups))
    k = np.linalg.matrix_rank(design)
    scale = (n_clusters / max(n_clusters - 1, 1)) * ((n - 1) / max(n - k, 1))
    vcov = scale * xtx_inv @ meat @ xtx_inv
    se = np.sqrt(np.clip(np.diag(vcov), 0, None))
    tss = float(((target - target.mean()) ** 2).sum())
    r2 = 1 - float((resid**2).sum()) / tss if tss else float("nan")
    from scipy import stats

    out = {"n": n, "n_clusters": n_clusters, "r2": r2, "coef": {}, "se": {}, "t": {}, "p": {}}
    dof = max(n_clusters - 1, 1)
    for i, name in enumerate(regressors, start=1):
        t_value = beta[i] / se[i] if se[i] > 0 else float("nan")
        out["coef"][name] = float(beta[i])
        out["se"][name] = float(se[i])
        out["t"][name] = float(t_value)
        out["p"][name] = float(2 * stats.t.sf(abs(t_value), dof)) if np.isfinite(t_value) else float("nan")
    return out


def robustness_table(
    frame: pd.DataFrame,
    y: str,
    x: list[str],
    controls: list[str] | tuple[str, ...] = (),
    cluster: str = "ticker",
) -> pd.DataFrame:
    """四个口径：基准（年份+板块固定效应）、剔除风险缺失、控制风险缺失哑元、年份×板块固定效应。

    只保留 mda_comparable=1 的公司—年度：管理层讨论是切分最可靠的一节。
    """
    data = add_research_columns(frame) if "board" not in frame or "risk_missing" not in frame else frame.copy()
    if "mda_comparable" in data:
        data = data[pd.to_numeric(data["mda_comparable"], errors="coerce") == 1]
    specs = [
        ("基准：年份+板块固定效应", data, list(controls), DEFAULT_FE),
        ("剔除风险小节缺失", data[data["risk_missing"] == 0], list(controls), DEFAULT_FE),
        ("控制风险缺失哑元", data, [*controls, "risk_missing"], DEFAULT_FE),
        ("年份×板块固定效应", data, list(controls), ("fiscal_year*board",)),
    ]
    rows = []
    for label, part, ctrl, fe in specs:
        fit = fe_ols(part, y, x, ctrl, fe=fe, cluster=cluster)
        for name in x:
            rows.append(
                {
                    "spec": label,
                    "variable": name,
                    "coef": fit["coef"].get(name, np.nan),
                    "se": fit["se"].get(name, np.nan),
                    "t": fit["t"].get(name, np.nan),
                    "p": fit["p"].get(name, np.nan),
                    "n": fit["n"],
                    "n_clusters": fit["n_clusters"],
                    "r2": fit["r2"],
                    "fixed_effects": " + ".join(fe),
                }
            )
    return pd.DataFrame(rows)
