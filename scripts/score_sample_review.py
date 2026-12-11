"""给人工核对后的抽样表计分：按板块和时期报告准确率与 95% 置信区间。

用法：python scripts/score_sample_review.py data/validation/sample_v1/review_sheet.csv
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd

from filingtext.sampling import score_review
from filingtext.storage import atomic_json


def main() -> None:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "validation" / "sample_v1" / "review_sheet.csv"
    result = score_review(pd.read_csv(source, dtype=str))
    dest = source.with_name("review_score.json")
    atomic_json(dest, result)
    print(json.dumps(result["overall"], ensure_ascii=False))
    if not result["overall"]["n_reviewed"]:
        print("核对表还没有填写 true_mda_start/true_mda_end 或 mda_correct。")
    print(dest)


if __name__ == "__main__":
    main()
