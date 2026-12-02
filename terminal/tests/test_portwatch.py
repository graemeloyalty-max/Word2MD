import json

import numpy as np
import pandas as pd
import pytest

from gterm.data import portwatch as pw


def test_summarise_7day_vs_year_and_flags():
    idx = pd.date_range("2025-10-01", "2026-11-29", freq="D")
    normal = pd.DataFrame({"date": idx, "portname": "A", "n_total": 100})
    drop = pd.DataFrame({"date": idx, "portname": "B", "n_total": np.where(idx > idx[-8], 10, 100)})
    s = pw.summarise(pd.concat([normal, drop]), "portname", "n_total").set_index("portname")
    assert s.loc["A", "vs 1y avg"] == pytest.approx(0) and s.loc["B", "last 7d avg"] == pytest.approx(10)
    assert s.loc["B", "vs 1y avg"] == pytest.approx(-0.9) and s.loc["B", "vs same week last year"] == pytest.approx(-0.9)
    assert [pw.flag(x) for x in (-0.9, -0.3, 0.0, 0.25, float("nan"))] == ["severe drop", "below normal", "normal", "above normal", ""]


def test_missing_days_count_as_zero():
    idx = pd.date_range("2026-01-01", periods=30, freq="D")
    df = pd.DataFrame({"date": idx[::2], "portname": "C", "n_total": 2})  # every other day reported
    s = pw.summarise(df, "portname", "n_total").iloc[0]
    assert s["last 7d avg"] == pytest.approx(8 / 7, rel=0.2)


def test_query_paging_and_errors(monkeypatch):
    pages = [{"features": [{"attributes": {"x": 1}}, {"attributes": {"x": 2}}], "exceededTransferLimit": True},
             {"features": [{"attributes": {"x": 3}}]}]
    seen = []

    def fake_get(url, ttl):
        seen.append(url)
        return json.dumps(pages[len(seen) - 1]).encode()

    monkeypatch.setattr(pw, "_get", fake_get)
    df = pw._query("Daily_Chokepoints_Data", page=2)
    assert list(df["x"]) == [1, 2, 3] and "resultOffset=2" in seen[1]
    monkeypatch.setattr(pw, "_get", lambda url, ttl: json.dumps({"error": {"message": "bad where"}}).encode())
    with pytest.raises(pw.DataSourceError, match="bad where"):
        pw._query("X")


def test_sql_quoting():
    assert pw._sql_list(["port1", "o'brien"]) == "'port1','o''brien'"
