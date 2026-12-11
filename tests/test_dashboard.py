import pandas as pd

from app.ui import charts


def test_market_chart_keeps_metric_column_after_labeling(monkeypatch):
    seen = []
    monkeypatch.setattr(charts.st, "altair_chart", lambda chart, **kwargs: seen.append(chart.to_dict()))
    charts.render_market_trend(pd.DataFrame({
        "market": ["US", "US"], "fiscal_year": [2023, 2024], "digital_per_k": [1.0, 2.0],
    }), "digital_per_k")
    assert seen[0]["encoding"]["y"]["field"] == "digital_per_k"
    assert seen[0]["encoding"]["y"]["title"] == charts.METRIC_LABELS["digital_per_k"]


def test_market_chart_without_market_keeps_metric(monkeypatch):
    seen = []
    monkeypatch.setattr(charts.st, "altair_chart", lambda chart, **kwargs: seen.append(chart.to_dict()))
    charts.render_market_trend(pd.DataFrame({"fiscal_year": [2023, 2024], "digital_per_k": [1.0, 2.0]}), "digital_per_k")
    assert seen and seen[0]["encoding"]["y"]["field"] == "值"
