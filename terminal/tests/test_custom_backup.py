import io
import json
import zipfile

import pandas as pd
import pytest

from gterm import backup, custom_data as cd, workspace as ws
from gterm.ai import tools
from gterm.core import watchlists

CSV = b"Date;House price index;Note\n2024-01-31;100,5;a\n2024-02-29;101.2;b\nbad-date;5;c\n2024-02-29;101.4;dup\n"
JSON = json.dumps({"data": {"observations": [{"d": "2025-01-01", "v": "3.5%"}, {"d": "2025-02-01", "v": "3.7%"}]}}).encode()


def test_csv_sniffing_and_mapping():
    t = cd.to_table(CSV, "csv_file")
    assert list(t.columns) == ["Date", "House price index", "Note"]  # ; separator detected
    df = cd.apply_mapping(t, "Date", ["House price index"])
    assert len(df) == 2 and df.iloc[-1, 0] == 101.4  # bad date dropped, duplicate date keeps the last
    with pytest.raises(cd.CustomDataError, match="Date column"):
        cd.apply_mapping(t, "When", ["House price index"])
    with pytest.raises(cd.CustomDataError, match="not found"):
        cd.apply_mapping(t, "Date", ["Nope"])


def test_json_path_and_percent_values():
    t = cd.to_table(JSON, "json_url", "data.observations")
    df = cd.apply_mapping(t, "d", ["v"])
    assert list(df["v"]) == [3.5, 3.7]
    with pytest.raises(cd.CustomDataError, match="not found"):
        cd.to_table(JSON, "json_url", "data.missing")
    assert len(cd.to_table(json.dumps({"2025-01-01": 1, "2025-02-01": 2}).encode(), "json_url")) == 2  # dict-of-dates form


def test_file_source_end_to_end_and_ai_tool():
    stored = ws.save_file("hpi.csv", CSV).name
    src = cd.CustomSource("sa_hpi", "csv_file", stored, "Date", ["House price index"])
    cd.save_sources([src])
    assert cd.is_due(src)
    df = cd.load("sa_hpi")
    assert len(df) == 2 and not cd.is_due(cd.get_source("sa_hpi"))
    out = tools.execute("get_custom_series", {"name": "sa_hpi"})
    assert out["values"]["2024-02-29"]["House price index"] == 101.4 and "custom source" in out["source"]
    assert "error" in tools.execute("get_custom_series", {"name": "nope"})
    assert [r[1] for r in cd.refresh_due()] == ["up to date"]


def test_url_rules():
    with pytest.raises(cd.CustomDataError, match="http"):
        cd.fetch_url("file:///etc/passwd")
    with pytest.raises(cd.CustomDataError):
        cd.slug("  ")


def test_alpaca_positions_to_holdings():
    pos = pd.DataFrame({"symbol": ["AAPL"], "qty": [3.0], "avg_entry_price": [350.0]})
    assert cd.holdings_from_alpaca(pos) == [{"symbol": "AAPL", "quantity": 3.0, "cost_price": 350.0}]
    assert cd.holdings_from_alpaca(pd.DataFrame()) == []


def test_backup_zip_excludes_keys():
    watchlists.seed_defaults()
    watchlists.seed_portfolio()
    ws.save_note(ws.Note("", "n1", "body"))
    from gterm.core import config
    config.ENV_FILE.write_text("GROQ_API_KEY=secret123\n")
    data, names = backup.build(include_files=False)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert "csv/portfolios.csv" in names and "csv/watchlists.csv" in names and any(n.startswith("notes/") for n in names)
    assert not any(".env" in n or "users.json" in n for n in names)
    assert all(b"secret123" not in z.read(n) for n in z.namelist())
    assert "Sample global portfolio" in z.read("csv/portfolios.csv").decode()
