from types import SimpleNamespace

import pytest

from filingtext import features
from filingtext.audit import compare_annotations, sample_topic_sentences


def test_finbert_uses_all_tokens_and_full_probabilities(monkeypatch):
    chunks = []
    tokenizer = SimpleNamespace(
        encode=lambda text, **kwargs: list(text),
        decode=lambda tokens, **kwargs: "".join(tokens),
        model_max_length=8,
        num_special_tokens_to_add=lambda **kwargs: 2,
    )

    def classify(text, **kwargs):
        chunks.append(text)
        p = 0.8 if text.endswith("z") else 0.2
        return [{"label": "Positive", "score": p}, {"label": "Negative", "score": 0.1}, {"label": "Neutral", "score": 0.9 - p}]

    clf = SimpleNamespace(tokenizer=tokenizer, model=SimpleNamespace(config=SimpleNamespace(max_position_embeddings=8)))
    class Model:
        tokenizer = clf.tokenizer
        model = clf.model

        def __call__(self, text, **kwargs):
            return classify(text, **kwargs)

    monkeypatch.setattr(features, "_finbert_pipeline", lambda name: Model())
    text = "a" * 8004 + "z"
    result = features.finbert_tone(text)
    assert "".join(chunks) == text
    assert max(map(len, chunks)) <= 6
    assert result["finbert_coverage"] == 1
    assert result["finbert_pos"] + result["finbert_neg"] + result["finbert_neu"] == pytest.approx(1)
    assert result["finbert_pos"] > 0.2
    limited = features.finbert_tone(text, max_chars=8000)
    assert limited["finbert_coverage"] == pytest.approx(8000 / len(text))


def test_finbert_pipeline_is_reused(monkeypatch):
    import sys

    calls = []
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(pipeline=lambda *args, **kwargs: calls.append(kwargs) or object()))
    features._finbert_pipeline.cache_clear()
    try:
        assert features._finbert_pipeline("test") is features._finbert_pipeline("test")
        assert len(calls) == 1 and calls[0]["top_k"] is None
    finally:
        features._finbert_pipeline.cache_clear()


def test_annotation_disagreements_require_explicit_adjudication():
    a = [
        {"sentence_id": "1", "sentence": "A", "lexicon": "esg", "hit": "1", "split": "holdout", "label": "relevant"},
        {"sentence_id": "2", "sentence": "B", "lexicon": "esg", "hit": "0", "split": "development", "label": "relevant"},
    ]
    b = [dict(a[0]), {**a[1], "label": "irrelevant"}]
    result = compare_annotations(a, b)
    assert result["agreement"] == 0.5
    assert result["n_resolved"] == 1
    assert result["disagreements"][0]["adjudicated"] == ""
    result = compare_annotations(a, b, [{"sentence_id": "2", "label": "relevant"}])
    assert result["n_resolved"] == 2
    assert result["splits"]["development"]["classes"]["esg"]["fn"] == 1
    with pytest.raises(ValueError, match="内容不一致"):
        compare_annotations(a, [{**b[0], "hit": "0"}, b[1]])


def test_audit_firm_split_is_stable_across_years_and_topics():
    documents = [{"ticker": "TEST", "fiscal_year": year, "market": "US", "text": f"In {year} digital transformation and carbon emissions shaped our operations."} for year in (2023, 2024)]
    digital = sample_topic_sentences(documents, "digital")
    esg = sample_topic_sentences(documents, "esg")
    assert len(digital) == 2
    assert len({r["split"] for r in digital + esg}) == 1
    assert {r["sentence_id"] for r in digital} == {r["sentence_id"] for r in sample_topic_sentences(documents, "digital")}
    assert all(r["label"] == "" for r in digital)
