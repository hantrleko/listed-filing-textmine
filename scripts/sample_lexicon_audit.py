"""从验收集已清洗的管理层讨论里抽主题词审计句。正文不进入 git。"""

from __future__ import annotations

import sys
import argparse
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from filingtext.audit import sample_topic_sentences

TEXT_DIR = ROOT / "data" / "validation" / "text"
OUT = TEXT_DIR / "lexicon_audit_sample.csv"


def _documents() -> list[dict]:
    rows = []
    for path in sorted(TEXT_DIR.glob("CN_*")):
        if path.suffix != ".txt" or ".raw." in path.name or not re.search(r"_mda(?:_|\.txt)", path.name):
            continue
        name = path.name
        ticker = name.split("_")[1]
        year = name.split("_")[2]
        rows.append({"ticker": ticker, "fiscal_year": year, "text": path.read_text(encoding="utf-8")})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel", type=Path, help="读取面板里的 text_path，可跨市场与行业")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--seed", type=int, default=20261110)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.out.exists() and not args.force:
        raise SystemExit("输出已存在；为避免覆盖人工标签，请更换 --out 或显式使用 --force。")
    if args.panel:
        panel = pd.read_parquet(args.panel)
        documents = []
        for row in panel[panel["section"].eq("mda") & panel["found"].eq(1)].to_dict("records"):
            path = Path(row["text_path"])
            if path.is_file():
                documents.append({**row, "text": path.read_text(encoding="utf-8")})
    else:
        documents = _documents()
    if not documents:
        raise SystemExit(f"没有找到清洗后的管理层讨论：{TEXT_DIR}")
    chosen = []
    for lexicon in ("esg", "digital", "geopol"):
        chosen.extend(sample_topic_sentences(documents, lexicon, seed=args.seed))
    frame = pd.DataFrame(chosen)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(args.out, index=False, encoding="utf-8-sig")
    print(args.out)
    print(frame.groupby(["lexicon", "hit"]).size().to_string())


if __name__ == "__main__":
    main()
