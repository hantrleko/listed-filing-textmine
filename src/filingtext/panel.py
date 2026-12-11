"""面板汇总、诊断统计和时序图。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pandas as pd

from filingtext.config import PANEL_COLUMNS
from filingtext.identity import enrich_identity, select_versions
from filingtext.storage import atomic_copy, atomic_json

METRIC_COLUMNS = [
    "fog_index",
    "tone_net",
    "esg_per_k",
    "digital_per_k",
    "geopol_per_k",
    "esg_tfidf",
    "digital_tfidf",
    "geopol_tfidf",
    "yoy_similarity",
    "yoy_jaccard",
    "disclosure_drift",
    "new_sentence_share",
]


def to_frame(records: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame([enrich_identity(row) for row in records])
    for column in PANEL_COLUMNS:
        if column not in frame.columns:
            frame[column] = pd.NA
    frame = frame[PANEL_COLUMNS].copy()
    for column in ("found", "is_duplicate", "comparable", "pit_ready"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0).astype(int)
    frame["fiscal_year"] = pd.to_numeric(frame["fiscal_year"], errors="coerce")
    for column in METRIC_COLUMNS + [
        "n_chars",
        "n_tokens",
        "n_sentences",
        "page_start",
        "page_end",
        "n_dropped_lines",
        "fiscal_quarter",
        "avg_sentence_len",
        "complex_word_ratio",
        "tone_pos",
        "tone_neg",
        "tone_unc",
        "tone_lit",
        "finbert_pos",
        "finbert_neg",
        "finbert_neu",
        "finbert_coverage",
        "esg_count",
        "esg_per_k",
        "esg_per_char_k",
        "digital_count",
        "digital_per_k",
        "digital_per_char_k",
        "geopol_count",
        "geopol_per_k",
        "geopol_per_char_k",
    ]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    for column in ("doc_id", "market", "ticker", "stkcd", "cik", "firm_name", "report_type", "form", "section", "source_path", "text_path", "raw_text_path", "clean_log_path", "text_sha1", "filing_date", "announce_date", "available_date", "section_title", "match_method", "source_url", "source_sha1", "exchange", "fetched_at", "data_version", "app_version", "quality_flags", "section_status", "fog_method", "tone_method", "error"):
        frame[column] = frame[column].fillna("").astype(str)
    for column in ("report_date", "report_family", "report_id", "version_id", "filing_role", "accession", "corpus_mode", "dictionary_sha256"):
        frame[column] = frame[column].fillna("").astype(str)
    return frame


WIDE_VALUE_COLUMNS = [
    "found",
    "comparable",
    "n_chars",
    "n_tokens",
    "esg_count",
    "digital_count",
    "geopol_count",
    "fog_index",
    "tone_net",
    "tone_pos",
    "tone_neg",
    "esg_per_k",
    "digital_per_k",
    "geopol_per_k",
    "esg_tfidf",
    "digital_tfidf",
    "geopol_tfidf",
    "yoy_similarity",
    "yoy_jaccard",
    "disclosure_drift",
    "new_sentence_share",
]

FACTOR_COLUMNS = [
    "ticker",
    "fiscal_year",
    "fiscal_quarter",
    "available_date",
    "pit_ready",
    "report_date",
    "report_family",
    "report_id",
    "version_id",
    "filing_role",
    "accession",
    "corpus_mode",
    "dictionary_sha256",
    "stkcd",
    "firm_name",
    "market",
    "board",
    "source_url",
    "source_sha1",
    "dictionary_version",
    "app_version",
    "mda_found",
    "mda_comparable",
    "mda_n_tokens",
    "mda_digital_count",
    "mda_esg_count",
    "mda_geopol_count",
    "mda_digital_per_k",
    "mda_esg_per_k",
    "mda_geopol_per_k",
    "mda_tone_net",
    "mda_yoy_similarity",
    "mda_yoy_jaccard",
    "mda_disclosure_drift",
    "mda_new_sentence_share",
    "risk_found",
    "risk_missing",
    "risk_comparable",
    "risk_n_tokens",
    "risk_digital_per_k",
    "risk_esg_per_k",
    "risk_geopol_per_k",
    "risk_tone_net",
    "risk_new_sentence_share",
]


def to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """一行一个报告披露版本，不混合不同季度或修订稿的章节。"""
    data = pd.DataFrame([enrich_identity(row) for row in frame.to_dict("records")]) if len(frame) else frame.copy()
    if "stkcd" not in data.columns:
        data["stkcd"] = ""
    data["stkcd"] = data["stkcd"].fillna("").astype(str)
    data["ticker"] = data["ticker"].fillna("").astype(str)
    for column in ("filing_date", "available_date", "source_url", "source_sha1", "exchange", "fetched_at", "firm_name", "report_type", "data_version", "app_version"):
        if column not in data.columns:
            data[column] = ""
    if "fiscal_quarter" not in data.columns:
        data["fiscal_quarter"] = pd.NA
    if "pit_ready" not in data.columns:
        data["pit_ready"] = 0
    keys = [
        "market",
        "stkcd",
        "ticker",
        "firm_name",
        "fiscal_year",
        "fiscal_quarter",
        "report_type",
        "filing_date",
        "available_date",
        "pit_ready",
        "source_url",
        "source_sha1",
        "exchange",
        "fetched_at",
        "data_version",
        "app_version",
        "report_date",
        "report_family",
        "report_id",
        "version_id",
        "filing_role",
        "accession",
        "corpus_mode",
        "dictionary_sha256",
    ]
    for column in keys:
        if column not in data.columns:
            data[column] = pd.NA
    ordered = data.sort_values(
        ["found", "is_duplicate", "n_chars"],
        ascending=[False, True, False],
        kind="mergesort",
    )
    identity_keys = ["report_id", "version_id"]
    wide = ordered.drop_duplicates(identity_keys)[keys].copy()
    for section in ("mda", "risk"):
        part = ordered[ordered["section"] == section].drop_duplicates(identity_keys)
        rename = {column: f"{section}_{column}" for column in WIDE_VALUE_COLUMNS}
        slim = part[[*identity_keys, *WIDE_VALUE_COLUMNS]].rename(columns=rename)
        wide = wide.merge(slim, on=identity_keys, how="left")
    return wide.sort_values(["market", "ticker", "fiscal_year", "available_date", "version_id"]).reset_index(drop=True)


READINESS_COLUMNS = [
    "market",
    "ticker",
    "fiscal_year",
    "fiscal_quarter",
    "announce_date",
    "available_date",
    "report_id",
    "version_id",
    "report_date",
    "filing_role",
    "mda_section_status",
    "mda_quality_flags",
    "mda_comparable",
    "mda_regression_ready",
    "risk_section_status",
    "risk_quality_flags",
    "risk_comparable",
    "risk_in_mda",
    "risk_regression_ready",
]


def regression_readiness(frame: pd.DataFrame) -> pd.DataFrame:
    """公司—年度能否把每千词放进回归。主键与因子表相同，另保留 market 以免跨市场撞车。

    风险节起始页落在管理层讨论起止页之外时，risk_in_mda 为 0，不能进回归。
    页码缺失时不凭空判成章外。title_shift 留在质量标记里，不单独把该年判成 0。
    """
    if frame is None or frame.empty:
        return pd.DataFrame(columns=READINESS_COLUMNS)
    data = pd.DataFrame([enrich_identity(row) for row in frame.to_dict("records")])
    for column in (
        "market",
        "ticker",
        "fiscal_year",
        "fiscal_quarter",
        "announce_date",
        "available_date",
        "section",
        "section_status",
        "quality_flags",
        "comparable",
        "found",
        "page_start",
        "page_end",
    ):
        if column not in data.columns:
            data[column] = pd.NA
    keys = data[["report_id", "version_id"]].drop_duplicates()
    rows = []
    for key in keys.itertuples(index=False):
        part = data[(data["report_id"] == key.report_id) & (data["version_id"] == key.version_id)]
        mda = _one_section(part, "mda")
        risk = _one_section(part, "risk")
        inside = _risk_in_mda(mda, risk) if part.iloc[0]["market"] == "CN" else pd.NA
        mda_ready = int(mda is not None and _as_int(mda["comparable"]) == 1)
        risk_located = pd.isna(inside) or int(inside) == 1
        risk_ready = int(risk is not None and _as_int(risk["comparable"]) == 1 and risk_located)
        rows.append(
            {
                "market": part.iloc[0]["market"],
                "ticker": part.iloc[0]["ticker"],
                "fiscal_year": part.iloc[0]["fiscal_year"],
                "report_id": key.report_id,
                "version_id": key.version_id,
                "report_date": part.iloc[0]["report_date"],
                "filing_role": part.iloc[0]["filing_role"],
                "fiscal_quarter": _first_value(part["fiscal_quarter"]),
                "announce_date": _first_value(part["announce_date"]),
                "available_date": _first_value(part["available_date"]),
                "mda_section_status": _section_field(mda, "section_status"),
                "mda_quality_flags": _section_field(mda, "quality_flags"),
                "mda_comparable": 0 if mda is None else _as_int(mda["comparable"]),
                "mda_regression_ready": mda_ready,
                "risk_section_status": _section_field(risk, "section_status"),
                "risk_quality_flags": _section_field(risk, "quality_flags"),
                "risk_comparable": 0 if risk is None else _as_int(risk["comparable"]),
                "risk_in_mda": inside,
                "risk_regression_ready": risk_ready,
            }
        )
    ready = pd.DataFrame(rows, columns=READINESS_COLUMNS)
    return ready.sort_values(["market", "ticker", "fiscal_year"]).reset_index(drop=True)


def _one_section(part: pd.DataFrame, section: str) -> pd.Series | None:
    rows = part[part["section"] == section]
    if rows.empty:
        return None
    sort = [name for name in ("found", "n_chars") if name in rows]
    return rows.sort_values(sort, ascending=False, kind="stable").iloc[0] if sort else rows.iloc[0]


def _section_field(row: pd.Series | None, column: str) -> str:
    if row is None:
        return ""
    value = row.get(column)
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value)


def _first_value(series: pd.Series):
    for value in series:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            continue
        text = str(value).strip()
        if text and text.lower() not in {"nan", "none", "<na>"}:
            return value
    return pd.NA


def _as_int(value) -> int:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return 0
    return int(number)


def _risk_in_mda(mda: pd.Series | None, risk: pd.Series | None):
    if risk is None or _as_int(risk.get("found")) != 1:
        return pd.NA
    if mda is None:
        return pd.NA
    mda_end = pd.to_numeric(mda.get("page_end"), errors="coerce")
    risk_start = pd.to_numeric(risk.get("page_start"), errors="coerce")
    if pd.isna(mda_end) or pd.isna(risk_start):
        return pd.NA
    mda_start = pd.to_numeric(mda.get("page_start"), errors="coerce")
    if pd.notna(mda_start) and float(risk_start) < float(mda_start) - 1:
        return 0
    if float(risk_start) > float(mda_end) + 1:
        return 0
    return 1


def to_factor(frame: pd.DataFrame, view: str = "all", as_of: str | None = None) -> pd.DataFrame:
    """因子工作台主键：ticker、fiscal_year、fiscal_quarter、available_date。

    available_date 为公告日 T+1。fiscal_year 只表示报告期，不能单独拿来做时点对齐。
    board 是板块（美股为 US），用于年份和板块固定效应。risk_missing=1 表示管理层讨论找到了、风险小节没找到。
    """
    wide = select_versions(to_wide(frame), view, as_of).rename(columns={"data_version": "dictionary_version"})
    if len(wide):
        from filingtext.robustness import add_research_columns

        wide = add_research_columns(wide)
    for column in FACTOR_COLUMNS:
        if column not in wide.columns:
            wide[column] = pd.NA
    return wide[FACTOR_COLUMNS].copy()


def write_duckdb(frame: pd.DataFrame, path: str | Path, wide: pd.DataFrame | None = None) -> int:
    import duckdb

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    connection = duckdb.connect(str(path))
    try:
        connection.register("panel_df", frame)
        connection.execute("CREATE TABLE filings AS SELECT * FROM panel_df")
        if wide is not None:
            connection.register("wide_df", wide)
            connection.execute("CREATE TABLE filings_wide AS SELECT * FROM wide_df")
        count = connection.execute("SELECT COUNT(*) FROM filings").fetchone()[0]
    finally:
        connection.close()
    return int(count)


def export_panel(frame: pd.DataFrame, out_dir: str | Path, run_id: str | None = None) -> dict[str, Path]:
    root = Path(out_dir)
    run_id = run_id or uuid.uuid4().hex
    if not run_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in run_id):
        raise ValueError("run_id 只能包含字母、数字、连字符和下划线")
    snapshot = root / "runs" / run_id
    if snapshot.exists():
        raise FileExistsError(f"运行快照已存在：{snapshot}")
    paths = _export_panel(frame, snapshot)
    for path in snapshot.iterdir():
        if path.is_file():
            atomic_copy(path, root / path.name)
    atomic_json(root / "CURRENT.json", {"run_id": run_id, "directory": f"runs/{run_id}"})
    return paths


def _export_panel(frame: pd.DataFrame, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    parquet_path = out / "panel.parquet"
    dta_path = out / "panel.dta"
    wide_parquet = out / "panel_wide.parquet"
    wide_dta = out / "panel_wide.dta"
    duckdb_path = out / "panel.duckdb"
    wide = to_wide(frame)
    factor = to_factor(frame)
    readiness = regression_readiness(frame)
    readiness_path = out / "regression_readiness.csv"
    readiness.to_csv(readiness_path, index=False, encoding="utf-8-sig")
    frame.to_parquet(parquet_path, index=False)
    wide.to_parquet(wide_parquet, index=False)
    factor_parquet = out / "panel_factor.parquet"
    factor_dta = out / "panel_factor.dta"
    factor.to_parquet(factor_parquet, index=False)
    for view in ("initial", "latest"):
        to_factor(frame, view=view).to_parquet(out / f"panel_factor_{view}.parquet", index=False)
    _to_stata(frame, dta_path)
    _to_stata(wide, wide_dta)
    _to_stata(factor, factor_dta)
    write_duckdb(frame, duckdb_path, wide)
    summary = summarize(frame)
    (out / "diagnostics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    latest = select_versions(frame, "latest")
    trend = trend_table(latest)
    trend.to_csv(out / "trend_by_year.csv", index=False)
    plot_trends(latest, out / "trends.png")
    return {
        "parquet": parquet_path,
        "dta": dta_path,
        "wide_parquet": wide_parquet,
        "wide_dta": wide_dta,
        "factor_parquet": factor_parquet,
        "factor_dta": factor_dta,
        "readiness": readiness_path,
        "duckdb": duckdb_path,
        "diagnostics": out / "diagnostics.json",
        "trend": out / "trend_by_year.csv",
        "figure": out / "trends.png",
    }


def _to_stata(frame: pd.DataFrame, path: Path) -> None:
    out = frame.copy()
    for column in ("stkcd", "ticker", "cik", "firm_name", "market", "board", "available_date", "source_url", "source_sha1", "dictionary_version", "app_version"):
        if column in out.columns:
            out[column] = out[column].fillna("").astype(str)
    for column in out.columns:
        if pd.api.types.is_integer_dtype(out[column]):
            out[column] = out[column].astype("int32")
        elif out[column].dtype == object and column not in {
            "stkcd",
            "ticker",
            "cik",
            "firm_name",
            "market",
            "board",
            "available_date",
            "source_url",
            "source_sha1",
            "dictionary_version",
            "app_version",
        }:
            converted = pd.to_numeric(out[column], errors="coerce")
            if int(converted.notna().sum()) == int(out[column].notna().sum()):
                out[column] = converted
    out.to_stata(path, write_index=False, version=118)


def summarize(frame: pd.DataFrame) -> dict:
    found = frame[frame["found"] == 1]
    def dist(series: pd.Series) -> dict:
        values = series.dropna()
        if values.empty:
            return {"n": 0}
        return {
            "n": int(values.shape[0]),
            "mean": float(values.mean()),
            "p50": float(values.median()),
            "p90": float(values.quantile(0.9)),
        }

    by_market = {}
    if not found.empty:
        by_market = {str(k): int(v) for k, v in found.groupby("market").size().items()}
    return {
        "n_rows": int(len(frame)),
        "n_found": int(len(found)),
        "n_firms": int(found["ticker"].nunique()) if not found.empty else 0,
        "years": [int(y) for y in sorted(found["fiscal_year"].dropna().unique())] if not found.empty else [],
        "by_market": by_market,
        "missing_section_rate": float(1 - frame["found"].mean()) if len(frame) else None,
        "n_errors": int(frame["error"].fillna("").ne("").sum()) if "error" in frame else 0,
        "metrics": {name: dist(found[name]) for name in METRIC_COLUMNS if name in found.columns},
    }


def trend_table(frame: pd.DataFrame) -> pd.DataFrame:
    found = frame[frame["found"] == 1]
    cols = ["esg_per_k", "digital_per_k", "geopol_per_k", "tone_net", "fog_index", "disclosure_drift"]
    if found.empty:
        return pd.DataFrame(columns=["market", "fiscal_year", *cols])
    grouped = found.groupby(["market", "fiscal_year"], as_index=False)[cols].mean()
    return grouped.sort_values(["market", "fiscal_year"])


def plot_trends(frame: pd.DataFrame, path: str | Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _setup_zh_font()
    found = frame[frame["found"] == 1]
    path = Path(path)
    fig, axes = plt.subplots(2, 2, figsize=(10.5, 7.2))
    specs = [
        ("esg_per_k", "ESG / 绿色转型（每千词）"),
        ("digital_per_k", "数智化 / AI（每千词）"),
        ("tone_net", "语气净值"),
        ("disclosure_drift", "披露漂移 1−余弦"),
    ]
    if found.empty:
        for axis, (_col, title) in zip(axes.ravel(), specs):
            axis.set_title(title)
            axis.text(0.5, 0.5, "无有效章节", ha="center", va="center")
    else:
        for axis, (col, title) in zip(axes.ravel(), specs):
            for market, sub in found.groupby("market"):
                series = sub.groupby("fiscal_year")[col].mean()
                axis.plot(series.index, series.values, marker="o", label=str(market))
            years = sorted(int(year) for year in found["fiscal_year"].dropna().unique())
            axis.set_xticks(years)
            axis.set_xticklabels([str(year) for year in years])
            axis.set_title(title)
            axis.set_xlabel("会计年度")
            axis.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _setup_zh_font() -> None:
    from matplotlib import font_manager
    import matplotlib.pyplot as plt

    candidates = [
        ("Microsoft YaHei", r"C:\Windows\Fonts\msyh.ttc"),
        ("SimHei", r"C:\Windows\Fonts\simhei.ttf"),
    ]
    for name, font_path in candidates:
        if Path(font_path).exists():
            font_manager.fontManager.addfont(font_path)
            plt.rcParams["font.sans-serif"] = [name]
            plt.rcParams["axes.unicode_minus"] = False
            return
