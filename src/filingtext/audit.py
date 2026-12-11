"""词典审计的抽样和计分。精确率只在有人工标签时计算。"""

from __future__ import annotations

import json
import random
import re
import hashlib
import math
from pathlib import Path

TOPIC_LABELS = {"esg": "ESG / 绿色", "digital": "数智化", "geopol": "地缘政治"}

_NEAR_CUES = {
    "esg": re.compile(r"环境|社会|碳|排放|绿色|节能|气候|污染|生态|环保|能耗"),
    "digital": re.compile(r"数字|智能|自动|信息|网络|平台|算法|机器人|软件|线上|信息化"),
    "geopol": re.compile(r"国际|海外|出口|进口|关税|制裁|贸易|战争|冲突|地缘|管制|断供"),
}
_NEAR_CUES_EN = {
    "esg": re.compile(r"environment|sustainab|carbon|emission|climate|social|governance", re.I),
    "digital": re.compile(r"information|software|automat|digital|intelligen|data|robot", re.I),
    "geopol": re.compile(r"international|export|import|tariff|sanction|trade|war|conflict", re.I),
}


def audit_scores(rows: list[dict]) -> dict:
    """label 取 relevant 或 irrelevant。hit 为 1 表示词典命中句，0 表示未命中句。"""
    labeled = [row for row in rows if str(row.get("label") or "").strip() in {"relevant", "irrelevant"}]
    if not labeled:
        return {"n_labeled": 0, "precision": None, "recall": None}
    tp = sum(1 for row in labeled if str(row.get("hit")) == "1" and row["label"] == "relevant")
    fp = sum(1 for row in labeled if str(row.get("hit")) == "1" and row["label"] == "irrelevant")
    fn = sum(1 for row in labeled if str(row.get("hit")) == "0" and row["label"] == "relevant")
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    tn = sum(1 for row in labeled if str(row.get("hit")) == "0" and row["label"] == "irrelevant")
    return {
        "n_labeled": len(labeled),
        "n_hit": tp + fp,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "precision_ci95": _wilson(tp, tp + fp),
        "recall_scope": "sample_frame_only",
    }


def _wilson(success: int, n: int) -> list[float] | None:
    if not n:
        return None
    z = 1.959963984540054
    p = success / n
    center = (p + z * z / (2 * n)) / (1 + z * z / n)
    radius = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [center - radius, center + radius]


def split_audit_sentences(text: str, lang: str = "zh") -> list[str]:
    """先把年报里被换行拆开的句子接回去，再按句号切开。"""
    if lang == "en":
        return [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text)) if len(sentence.strip()) >= 12]
    buffer = ""
    pieces: list[str] = []
    for line in (text or "").replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            continue
        buffer += line
        if re.search(r"[。！？；;]$", buffer):
            pieces.append(buffer)
            buffer = ""
    if buffer:
        pieces.append(buffer)
    sentences: list[str] = []
    for piece in pieces:
        for part in re.split(r"[。！？]+", piece):
            part = re.sub(r"\s+", "", part).strip("；;，,、")
            if len(part) >= 12:
                sentences.append(part)
    return sentences


def sentence_is_hit(sentence: str, lexicon: str, lang: str = "zh") -> bool:
    from filingtext.features import _count_geopol, count_active_terms
    from filingtext.lexicon import topic_lexicons

    terms = topic_lexicons()[lang].get(lexicon, [])
    if lexicon == "geopol":
        return sum(_count_geopol(sentence, terms, lang).values()) > 0
    return sum(count_active_terms(sentence, terms, lang).values()) > 0


def sample_topic_sentences(
    documents: list[dict],
    lexicon: str,
    *,
    n_hit: int = 100,
    n_near: int = 50,
    n_random: int = 50,
    seed: int = 20261110,
    holdout_fraction: float = 0.25,
) -> list[dict]:
    """从已清洗的管理层讨论里抽句子。documents 每项含 ticker、fiscal_year、text。

    命中句用来看精确率。未命中句分成近邻句和随机句，用来看有没有被词典漏掉。
    """
    hits: list[dict] = []
    near: list[dict] = []
    rest: list[dict] = []
    if not 0 < holdout_fraction < 1:
        raise ValueError("holdout_fraction 必须在 0 和 1 之间")
    seen: set[str] = set()
    for doc in documents:
        lang = "en" if doc.get("market") == "US" else "zh"
        cue = (_NEAR_CUES_EN if lang == "en" else _NEAR_CUES)[lexicon]
        for sentence in split_audit_sentences(str(doc.get("text") or ""), lang):
            if sentence in seen:
                continue
            seen.add(sentence)
            row = {
                "lexicon": lexicon,
                "ticker": str(doc.get("ticker") or ""),
                "fiscal_year": doc.get("fiscal_year") or "",
                "sentence": sentence,
                "hit": "1" if sentence_is_hit(sentence, lexicon, lang) else "0",
                "label": "",
                "market": doc.get("market") or "CN",
                "industry": doc.get("industry") or "",
                "exchange": doc.get("exchange") or "",
            }
            group = f"{seed}|{row['market']}|{row['ticker']}"
            fraction = int(hashlib.sha256(group.encode()).hexdigest()[:8], 16) / 2**32
            row["split"] = "holdout" if fraction < holdout_fraction else "development"
            if row["hit"] == "1":
                hits.append(row)
            elif cue.search(sentence):
                near.append(row)
            else:
                rest.append(row)
    rng = random.Random(seed)
    rng.shuffle(hits)
    rng.shuffle(near)
    rng.shuffle(rest)
    chosen = hits[:n_hit] + near[:n_near] + rest[:n_random]
    for row in chosen:
        key = f"{lexicon}|{row['market']}|{row['ticker']}|{row['fiscal_year']}|{row['sentence']}"
        row["sentence_id"] = hashlib.sha256(key.encode()).hexdigest()[:24]
    return chosen


def summarize_labels(rows: list[dict]) -> dict:
    by_lex: dict[str, list[dict]] = {}
    for row in rows:
        by_lex.setdefault(str(row.get("lexicon") or ""), []).append(row)
    classes = {}
    for lexicon, group in by_lex.items():
        scored = audit_scores(group)
        scored["label"] = TOPIC_LABELS.get(lexicon, lexicon)
        classes[lexicon] = scored
    return {"classes": classes}


def load_audit_summary() -> dict | None:
    path = Path(__file__).with_name("lexicon_audit_summary.json")
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def compare_annotations(left: list[dict], right: list[dict], adjudications: list[dict] | None = None) -> dict:
    def indexed(rows):
        result = {}
        for row in rows:
            key = row.get("sentence_id")
            if not key or key in result:
                raise ValueError("sentence_id 缺失或重复")
            if row.get("label") not in {"", None, "relevant", "irrelevant"}:
                raise ValueError("label 只能为空、relevant 或 irrelevant")
            result[key] = row
        return result

    a, b = indexed(left), indexed(right)
    if a.keys() != b.keys():
        raise ValueError("两份标注必须覆盖相同的 sentence_id")
    decisions = indexed(adjudications or [])
    if decisions.keys() - a.keys():
        raise ValueError("裁决含有未知 sentence_id")
    pairs, resolved, disagreements = [], [], []
    for key in a:
        one, two = a[key], b[key]
        if any(str(one.get(field) or "") != str(two.get(field) or "") for field in ("sentence", "lexicon", "hit", "split")):
            raise ValueError(f"样本内容不一致：{key}")
        if one.get("label") not in {"relevant", "irrelevant"} or two.get("label") not in {"relevant", "irrelevant"}:
            continue
        pairs.append((one["label"], two["label"]))
        label = one["label"] if one["label"] == two["label"] else decisions.get(key, {}).get("label")
        if one["label"] != two["label"]:
            disagreements.append({"sentence_id": key, "left": one["label"], "right": two["label"], "adjudicated": label or ""})
        if label:
            resolved.append({**one, "label": label})
    n = len(pairs)
    observed = sum(x == y for x, y in pairs) / n if n else None
    expected = sum(sum(x == label for x, _ in pairs) * sum(y == label for _, y in pairs) for label in ("relevant", "irrelevant")) / n**2 if n else None
    kappa = (observed - expected) / (1 - expected) if expected is not None and expected < 1 else None
    splits = {split: summarize_labels([row for row in resolved if row.get("split", "development") == split])
              for split in ("development", "holdout")}
    return {
        "n_samples": len(a), "n_paired": n, "agreement": observed, "cohen_kappa": kappa,
        "n_resolved": len(resolved), "disagreements": disagreements, "splits": splits,
        "note": "只对双人一致或已裁决的样本计分。召回率仅描述抽样框，不能推广到全市场；保留样本不得用于扩词。",
    }
