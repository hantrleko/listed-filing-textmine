"""合并独立双人标注，报告一致性、未裁决分歧及开发/保留样本分数。"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from filingtext.audit import compare_annotations
from filingtext.storage import atomic_json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--left", type=Path, required=True)
    parser.add_argument("--right", type=Path, required=True)
    parser.add_argument("--adjudications", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    read = lambda path: pd.read_csv(path, dtype=str).fillna("").to_dict("records")
    summary = compare_annotations(read(args.left), read(args.right), read(args.adjudications) if args.adjudications else None)
    atomic_json(args.out, summary)
    print(f"paired={summary['n_paired']}; resolved={summary['n_resolved']}; agreement={summary['agreement']}")
    print(args.out)


if __name__ == "__main__":
    main()
