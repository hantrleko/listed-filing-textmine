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


def test_demo_only_hides_workspace():
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    code = (
        "from streamlit.testing.v1 import AppTest\n"
        f"at = AppTest.from_file(r'{root / 'app' / 'dashboard.py'}', default_timeout=120).run()\n"
        "assert not at.exception, [e.message for e in at.exception]\n"
        "print(at.sidebar.radio[0].options)\n"
    )
    env = {**os.environ, "FILINGTEXT_DEMO_ONLY": "1"}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, encoding="utf-8", timeout=240)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "我的面板" not in done.stdout and "样本案例" in done.stdout
