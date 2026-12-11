"""可读性、词典强度、语气和跨年相似度。"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from itertools import groupby

from filingtext.identity import available_key, enrich_identity, iso_date, section_key, series_key
from filingtext.lexicon import formal_tone_available, register_jieba, tone_lexicons, topic_lexicons

ZH_STOP = {
    "的", "了", "和", "与", "及", "或", "在", "对", "为", "是", "公司", "本公司", "我们",
    "其", "并", "等", "以及", "通过", "进行", "实现", "相关", "主要", "报告期内", "本集团",
    "一个", "没有", "已", "将", "被", "把", "从", "到", "中", "上", "下", "及", "等",
    "本", "该", "这", "那", "及", "或", "而", "但", "并", "以", "对", "于", "也", "都",
    "年", "月", "日", "元", "万元", "亿元",
}
EN_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "as", "by",
    "at", "from", "that", "this", "these", "those", "is", "are", "was", "were", "be",
    "been", "being", "it", "its", "we", "our", "company", "year", "fiscal", "ended",
    "not", "no", "than", "which", "into", "over", "under", "such", "other", "may",
    "would", "could", "should", "has", "have", "had", "their", "they", "our",
}

_SENT_ZH = re.compile(r"[。！？!?；;]")
_WORD_EN = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")


def language_for_market(market: str) -> str:
    return "zh" if market.upper() == "CN" else "en"


def tokenize(text: str, lang: str) -> list[str]:
    register_jieba()
    if lang == "zh":
        import jieba

        out = []
        for token in jieba.lcut(text, cut_all=False):
            token = token.strip()
            if re.search(r"[\u4e00-\u9fffA-Za-z]", token):
                out.append(token.lower() if token.isascii() else token)
        return out
    return _WORD_EN.findall(text.lower())


def find_spans(text: str, terms: list[str], lang: str) -> list[tuple[int, int, str]]:
    terms = [t for t in terms if t]
    if not text or not terms:
        return []
    if lang == "en":
        inner = "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True))
        pattern = re.compile(rf"(?<![A-Za-z])(?:{inner})(?![A-Za-z])", re.I)
        return [(m.start(), m.end(), m.group(0).lower()) for m in pattern.finditer(text)]
    inner = "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True))
    pattern = re.compile(inner)
    return [(m.start(), m.end(), m.group(0)) for m in pattern.finditer(text)]


def count_terms(text: str, terms: list[str], lang: str) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for _, _, term in find_spans(text, terms, lang):
        counts[term] += 1
    return dict(counts)


def highlight_spans(text: str, groups: list[tuple[str, list[str]]], lang: str) -> list[tuple[int, int, str]]:
    """跨词表去重叠，长词优先。返回 (start, end, label)。"""
    candidates: list[tuple[int, int, str]] = []
    for label, terms in groups:
        for start, end, _term in find_spans(text, terms, lang):
            candidates.append((start, end, label))
    candidates.sort(key=lambda item: (-(item[1] - item[0]), item[0]))
    occupied = [False] * len(text)
    chosen: list[tuple[int, int, str]] = []
    for start, end, label in candidates:
        if any(occupied[start:end]):
            continue
        for pos in range(start, end):
            occupied[pos] = True
        chosen.append((start, end, label))
    chosen.sort(key=lambda item: item[0])
    return chosen


def _syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups)
    if w.endswith("e") and n > 1:
        n -= 1
    return max(1, n)


def readability(text: str, tokens: list[str], lang: str) -> dict:
    if lang == "en":
        words = _WORD_EN.findall(text)
        sentences = [s for s in re.split(r"[.!?]+", text) if re.search(r"[A-Za-z]", s)]
        n_sent = max(1, len(sentences))
        n_word = max(1, len(words))
        complex_n = sum(1 for w in words if _syllables(w) >= 3)
        fog = 0.4 * ((len(words) / n_sent) + 100.0 * complex_n / n_word)
        return {
            "fog_index": fog,
            "avg_sentence_len": len(words) / n_sent,
            "complex_word_ratio": complex_n / n_word,
            "fog_method": "gunning_fog",
            "n_sentences": len(sentences),
        }
    sentences = [s for s in _SENT_ZH.split(text) if s.strip()]
    n_sent = max(1, len(sentences))
    words = [t for t in tokens if re.search(r"[\u4e00-\u9fff]", t)]
    n_word = max(1, len(words))
    complex_n = sum(1 for w in words if len(w) >= 4)
    fog = 0.4 * ((len(words) / n_sent) + 100.0 * complex_n / n_word)
    chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    return {
        "fog_index": fog,
        "avg_sentence_len": chars / n_sent,
        "complex_word_ratio": complex_n / n_word,
        "fog_method": "zh_fog_analog",
        "n_sentences": len(sentences),
    }


_CLAUSE_BOUNDARY = re.compile(r"[，,；;。！？!?：:]")
_ZH_NEG_CUE = re.compile(r"没有|并非|难以|尚未|并未|不存在|不是|不再|不能|不可|无法|未能|未(?!来)")
_ZH_BARE_BU = re.compile(r"不(?![良利断过仅但只同论妨时一])")
_EN_NEGATION = re.compile(r"\b(?:no|not|never|without|neither|nor)\b", re.I)


def _clause_prefix(text: str, start: int) -> str:
    """命中词所在分句里、该词之前的文字。顿号不断句，避免并列项被前一项的否定带走。"""
    head = text[:start]
    parts = _CLAUSE_BOUNDARY.split(head)
    clause = parts[-1] if parts else head
    if re.search(r"而是|但是|然而", clause):
        clause = re.split(r"而是|但是|然而", clause)[-1]
    return clause


def _negated(text: str, start: int, lang: str) -> bool:
    clause = _clause_prefix(text, start)
    if lang == "zh":
        return bool(_ZH_NEG_CUE.search(clause) or _ZH_BARE_BU.search(clause))
    return bool(_EN_NEGATION.search(clause))


def _tone_counts(text: str, tones: dict[str, list[str]], lang: str) -> dict[str, int]:
    """分句内的否定会翻转积极/消极。`没有改善` 不再计为积极，逗号前的否定不影响后半句。"""
    pos = neg = 0
    if lang == "zh":
        pos_set = set(tones.get("pos", []))
        neg_set = set(tones.get("neg", []))
        for term, start, _end in _zh_token_spans(text):
            if term in pos_set:
                if _negated(text, start, lang):
                    neg += 1
                else:
                    pos += 1
            elif term in neg_set:
                if _negated(text, start, lang):
                    pos += 1
                else:
                    neg += 1
    else:
        for start, _end, _term in find_spans(text, tones.get("pos", []), lang):
            if _negated(text, start, lang):
                neg += 1
            else:
                pos += 1
        for start, _end, _term in find_spans(text, tones.get("neg", []), lang):
            if _negated(text, start, lang):
                pos += 1
            else:
                neg += 1
    return {
        "pos": pos,
        "neg": neg,
        "unc": sum(count_terms(text, tones.get("unc", []), lang).values()),
        "lit": sum(count_terms(text, tones.get("lit", []), lang).values()),
    }


def _zh_token_spans(text: str):
    import jieba

    for term, start, end in jieba.tokenize(text):
        term = term.strip()
        if term:
            yield term, start, end


def _geopol_block_reason(text: str, start: int, term: str) -> str | None:
    """合规语境里的「制裁」不计入地缘风险，并给出排除原因。"""
    if term != "制裁":
        return None
    end = start + len(term)
    prefix = text[max(0, start - 8) : end]
    if re.search(r"(法律|纪律|内部|行政|合规|刑事)制裁", prefix):
        return "法律制裁"
    if text[end : end + 2] == "合规":
        return "制裁合规"
    if text[max(0, start - 2) : start] in {"强化", "提升", "加强", "完善"}:
        return "提升制裁"
    return None


def _blocked_geopol(text: str, start: int, term: str) -> bool:
    return _geopol_block_reason(text, start, term) is not None


def _count_geopol(text: str, terms: list[str], lang: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for start, _end, term in find_spans(text, terms, lang):
        if _topic_negated(text, start, lang) or _blocked_geopol(text, start, term):
            continue
        counts[term] = counts.get(term, 0) + 1
    return counts


def _topic_negated(text: str, start: int, lang: str) -> bool:
    return _negated(text, start, lang)


def count_active_terms(text: str, terms: list[str], lang: str) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for start, _end, term in find_spans(text, terms, lang):
        if _topic_negated(text, start, lang):
            continue
        counts[term] += 1
    return dict(counts)


def _per_k(count: int, n_tokens: int) -> float | None:
    if n_tokens <= 0:
        return None
    return 1000.0 * count / n_tokens


def _share(count: int, n_tokens: int) -> float | None:
    if n_tokens <= 0:
        return None
    return count / n_tokens


def score_document(
    text: str,
    market: str,
    tone_override: dict[str, list[str]] | None = None,
) -> dict:
    lang = language_for_market(market)
    tokens = tokenize(text, lang)
    n_tokens = len(tokens)
    topics = topic_lexicons()[lang]
    tones = tone_override if tone_override is not None else tone_lexicons()[lang]
    term_hits: dict[str, dict[str, int]] = {}
    metrics: dict = {
        "n_chars": len(text),
        "n_tokens": n_tokens,
        "token_counts": dict(Counter(tokens)),
    }
    metrics.update(readability(text, tokens, lang))
    for name in ("esg", "digital", "geopol"):
        if name == "geopol":
            hits = _count_geopol(text, topics[name], lang)
        else:
            hits = count_active_terms(text, topics[name], lang)
        term_hits[name] = hits
        total = sum(hits.values())
        metrics[f"{name}_count"] = total
        metrics[f"{name}_per_k"] = _per_k(total, n_tokens)
        metrics[f"{name}_per_char_k"] = (1000.0 * total / metrics["n_chars"]) if metrics["n_chars"] else None
        metrics[f"{name}_tfidf"] = None
    tone_counts = _tone_counts(text, tones, lang)
    metrics["tone_pos"] = _share(tone_counts["pos"], n_tokens)
    metrics["tone_neg"] = _share(tone_counts["neg"], n_tokens)
    metrics["tone_unc"] = _share(tone_counts["unc"], n_tokens)
    metrics["tone_lit"] = _share(tone_counts["lit"], n_tokens)
    if n_tokens:
        metrics["tone_net"] = (tone_counts["pos"] - tone_counts["neg"]) / n_tokens
    else:
        metrics["tone_net"] = None
    if tone_override is not None:
        base_method = "loughran_mcdonald"
    elif lang == "zh":
        base_method = "yao2021_formal" if formal_tone_available() else "seed_dictionary"
    else:
        base_method = "seed_dictionary"
    metrics["tone_method"] = base_method + "+clause_negation"
    metrics["finbert_pos"] = None
    metrics["finbert_neg"] = None
    metrics["finbert_neu"] = None
    metrics["term_hits"] = term_hits
    return metrics


def apply_corpus(records: list[dict], mode: str = "historical") -> list[dict]:
    """historical 只用当时可见语料；descriptive 使用全样本。"""
    if mode not in {"historical", "descriptive"}:
        raise ValueError("未知 corpus mode")
    for row in records:
        row.update(enrich_identity(row))
        row["corpus_mode"] = mode
    scored = [r for r in records if r.get("found") and r.get("token_counts") and r.get("comparable", 1)]
    identifiable = [r for r in scored if r.get("ticker") and r.get("fiscal_year")]
    _mark_duplicates(identifiable)
    unique = [r for r in identifiable if not r.get("is_duplicate")]
    groups: dict[tuple, list[dict]] = {}
    for row in unique or scored:
        dated = bool(iso_date(row.get("available_date")) or iso_date(row.get("filing_date")))
        key = (row.get("market"), row.get("section"), row["report_family"], row["fiscal_quarter"], dated if mode == "historical" else None)
        groups.setdefault(key, []).append(row)
    for rows in groups.values():
        ordered = sorted(rows, key=lambda r: (available_key(r), r["filing_role"], r["accession"], r["version_id"]))
        population: dict[str, dict] = {}
        previous: dict[tuple, dict] = {}
        df: Counter = Counter()
        lex_df = {name: Counter() for name in ("esg", "digital", "geopol")}

        def include(row):
            old = population.get(row["report_id"])
            for item, delta in ((old, -1), (row, 1)):
                if item is None:
                    continue
                df.update({term: delta for term in item["token_counts"]})
                for name in lex_df:
                    lex_df[name].update({term: delta for term, count in item.get("term_hits", {}).get(name, {}).items() if count})
            population[row["report_id"]] = row
            previous[(*series_key(row), int(row["fiscal_year"]))] = row

        if mode == "descriptive":
            for row in ordered:
                include(row)
        for _day, batch in groupby(ordered, key=available_key):
            batch = list(batch)
            if mode == "historical":
                for row in batch:
                    include(row)
            n_docs = len(population)
            for row in batch:
                n_tokens = row.get("n_tokens") or 0
                for name in lex_df:
                    row[f"{name}_tfidf"] = sum(
                        count / n_tokens * (math.log((n_docs + 1) / (lex_df[name][term] + 1)) + 1)
                        for term, count in row.get("term_hits", {}).get(name, {}).items()
                    ) if n_tokens else None
                prev = previous.get((*series_key(row), int(row["fiscal_year"]) - 1))
                if prev is None:
                    continue
                terms = row["token_counts"].keys() | prev["token_counts"].keys()
                idf = {term: math.log((n_docs + 1) / (df[term] + 1)) + 1 for term in terms}
                lang = language_for_market(row["market"])
                sim = cosine_tfidf(row["token_counts"], prev["token_counts"], idf, lang)
                row["yoy_similarity"] = sim
                row["yoy_jaccard"] = jaccard_tokens(row["token_counts"], prev["token_counts"], lang)
                row["disclosure_drift"] = None if sim is None else 1.0 - sim
                row["new_sentence_share"] = new_sentence_share(prev.get("section_text") or "", row.get("section_text") or "", row["market"])
    for row in records:
        row.pop("token_counts", None)
        row.pop("term_hits", None)
        row.setdefault("yoy_similarity", None)
        row.setdefault("yoy_jaccard", None)
        row.setdefault("disclosure_drift", None)
        row.setdefault("new_sentence_share", None)
        row.setdefault("is_duplicate", 0)
        for lex in ("esg", "digital", "geopol"):
            row.setdefault(f"{lex}_tfidf", None)
    return records


def _mark_duplicates(rows: list[dict]) -> None:
    best: dict[tuple, dict] = {}
    for row in rows:
        key = section_key(row)
        row["is_duplicate"] = 0
        current = best.get(key)
        if current is None or (row.get("n_chars") or 0) > (current.get("n_chars") or 0):
            if current is not None:
                current["is_duplicate"] = 1
            best[key] = row
        else:
            row["is_duplicate"] = 1


def cosine_tfidf(c1: dict, c2: dict, idf: dict[str, float], lang: str) -> float | None:
    stop = ZH_STOP if lang == "zh" else EN_STOP
    keys = set(c1) | set(c2)
    dot = n1 = n2 = 0.0
    for term in keys:
        if term in stop or len(term) <= 1:
            continue
        weight = idf.get(term, 0.0)
        a = c1.get(term, 0) * weight
        b = c2.get(term, 0) * weight
        dot += a * b
        n1 += a * a
        n2 += b * b
    if n1 <= 0 or n2 <= 0:
        return None
    return dot / math.sqrt(n1 * n2)


def jaccard_tokens(c1: dict, c2: dict, lang: str) -> float | None:
    """内容词集合的 Jaccard。停用词和单字不进入集合。"""
    stop = ZH_STOP if lang == "zh" else EN_STOP

    def keep(term: str) -> bool:
        return term not in stop and len(term) > 1

    left = {term for term in c1 if keep(term)}
    right = {term for term in c2 if keep(term)}
    if not left and not right:
        return None
    union = left | right
    if not union:
        return None
    return len(left & right) / len(union)


def new_sentence_share(previous: str, current: str, market: str) -> float | None:
    """本年句子里，对不上上年句子的占比。没有上一年或任一侧没有句子时为空。"""
    import difflib

    lang = language_for_market(market)
    old = _sentences(previous or "", lang)
    new = _sentences(current or "", lang)
    if not old or not new:
        return None
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    added = 0
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in {"insert", "replace"}:
            added += j2 - j1
    return added / len(new)


def _sentences(text: str, lang: str) -> list[str]:
    if lang == "zh":
        parts = re.split(r"[。！？\n]+", text)
    else:
        parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [part.strip() for part in parts if len(part.strip()) >= 12]


def disclosure_diff(previous: str, current: str, market: str, limit: int = 6) -> dict:
    """比较两年同一章节。只有一年时调用方应直接说明没有基期，不要把单年分数写成趋势。"""
    import difflib

    lang = language_for_market(market)
    old = _sentences(previous or "", lang)
    new = _sentences(current or "", lang)
    added: list[str] = []
    removed: list[str] = []
    replaced: list[dict] = []
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            added.extend(new[j1:j2])
        elif tag == "delete":
            removed.extend(old[i1:i2])
        elif tag == "replace":
            for left, right in zip(old[i1:i2], new[j1:j2]):
                replaced.append({"before": left, "after": right})
            if i2 - i1 > j2 - j1:
                removed.extend(old[i1 + (j2 - j1) : i2])
            elif j2 - j1 > i2 - i1:
                added.extend(new[j1 + (i2 - i1) : j2])
    topics = topic_lexicons()[lang]
    deltas = []
    for name, terms in topics.items():
        before = count_terms(previous or "", terms, lang)
        after = count_terms(current or "", terms, lang)
        for term in set(before) | set(after):
            change = after.get(term, 0) - before.get(term, 0)
            if change:
                deltas.append({"lexicon": name, "term": term, "change": change})
    deltas.sort(key=lambda item: abs(item["change"]), reverse=True)
    return {
        "added": added[:limit],
        "removed": removed[:limit],
        "replaced": replaced[:limit],
        "topic_changes": deltas[:limit],
    }


def _sentence_bounds(text: str) -> list[int]:
    bounds = [0]
    for match in re.finditer(r"[。！？!?\n]", text):
        bounds.append(match.end())
    if bounds[-1] != len(text):
        bounds.append(len(text))
    return bounds


def _sentence_at(text: str, start: int, end: int, bounds: list[int]) -> str:
    left = max(item for item in bounds if item <= start)
    right = min(item for item in bounds if item >= end)
    return text[left:right].strip()


def evidence_sentences(cleaned: str, raw: str, terms: list[str], lang: str, limit: int = 6) -> list[dict]:
    """把词典命中收成句子，并尽量标出原文里的页码。"""
    spans = find_spans(cleaned, terms, lang)
    if not spans:
        return []
    bounds = _sentence_bounds(cleaned)
    rows = []
    seen = set()
    for start, end, term in spans:
        sentence = _sentence_at(cleaned, start, end, bounds)
        if not sentence or sentence in seen:
            continue
        seen.add(sentence)
        rows.append({"sentence": sentence, "term": term, "page": _page_of_snippet(raw, sentence)})
        if len(rows) >= limit:
            break
    return rows


def term_decisions(cleaned: str, raw: str, terms: list[str], lang: str, geopol: bool = False) -> list[dict]:
    """每一处命中都保留。排除行写明原因，不设条数上限。"""
    spans = find_spans(cleaned, terms, lang)
    if not spans:
        return []
    bounds = _sentence_bounds(cleaned)
    rows = []
    for start, end, term in spans:
        sentence = _sentence_at(cleaned, start, end, bounds)
        if not sentence:
            continue
        block = _geopol_block_reason(cleaned, start, term) if geopol else None
        if _topic_negated(cleaned, start, lang):
            status, reason = "排除", "否定"
        elif block:
            status, reason = "排除", block
        else:
            status, reason = "计入", ""
        rows.append(
            {
                "term": term,
                "sentence": sentence,
                "page": _page_of_snippet(raw, sentence),
                "status": status,
                "reason": reason,
            }
        )
    return rows


def _page_of_snippet(raw: str, sentence: str) -> int | None:
    probe = sentence[:24]
    index = raw.find(probe) if probe else -1
    if index < 0:
        return None
    marks = list(re.finditer(r"\[\[PAGE:(\d+)\]\]", raw[:index]))
    return int(marks[-1].group(1)) if marks else None


@lru_cache(maxsize=2)
def _finbert_pipeline(model_name: str):
    from transformers import pipeline

    return pipeline("sentiment-analysis", model=model_name, truncation=True, top_k=None)


def finbert_tone(text: str, model_name: str = "yiyanghkust/finbert-tone", max_chars: int | None = None) -> dict | None:
    try:
        clf = _finbert_pipeline(model_name)
    except ImportError:
        return None
    snippet = text[:max_chars] if max_chars is not None else text
    if not snippet.strip():
        return None
    tokenizer = clf.tokenizer
    tokens = tokenizer.encode(snippet, add_special_tokens=False)
    model_limit = getattr(clf.model.config, "max_position_embeddings", 512)
    token_limit = min(getattr(tokenizer, "model_max_length", 512), model_limit, 512)
    size = max(1, token_limit - tokenizer.num_special_tokens_to_add(pair=False))
    acc = {"positive": 0.0, "negative": 0.0, "neutral": 0.0}
    used = 0
    for offset in range(0, len(tokens), size):
        chunk = tokens[offset:offset + size]
        predictions = clf(tokenizer.decode(chunk, skip_special_tokens=True), top_k=None)
        if predictions and isinstance(predictions[0], list):
            predictions = predictions[0]
        scores = {str(pred["label"]).lower(): float(pred["score"]) for pred in predictions}
        if not set(acc) <= scores.keys():
            raise ValueError(f"FinBERT 返回了未知标签：{sorted(scores)}")
        for label in acc:
            acc[label] += scores[label] * len(chunk)
        used += len(chunk)
    if used == 0:
        return None
    return {
        "finbert_pos": acc["positive"] / used,
        "finbert_neg": acc["negative"] / used,
        "finbert_neu": acc["neutral"] / used,
        "finbert_coverage": len(snippet) / len(text),
    }
