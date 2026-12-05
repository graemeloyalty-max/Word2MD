import json

from gterm.ai import claude_code as cc
from gterm.ai import fact_check as fc

STEPS = [{"tool": "investor_lens", "args": {"symbol": "VOW3.DE"},
          "result": {"pe": 4.8167, "dividend_yield": 0.0796, "market_cap_all_share_classes": 32140000000,
                     "lynch_tests": [{"test": "Margin direction", "value": "3.4% vs 7.1% average of the 3 years before"}],
                     "as_of": "2026-12-04 10:00 UTC"}},
         {"tool": "search_news", "args": {"query": "Volkswagen"}, "result": {"headlines": ["VW to cut 35,000 jobs by 2030"]}}]


def statuses(answer, steps=STEPS, question=""):
    return {f.text: f.status for f in fc.check(answer, steps, question).figures}


def test_rounding_and_units():
    s = statuses("P/E 4.8x, yield 8.0% (8%), market cap €32.1bn or €32,140m; margin 3.4% vs 7.1%.")
    assert s == {"4.8x": "found", "8.0%": "found", "8%": "found", "32.1bn": "found", "32,140m": "found", "3.4%": "found",
                 "7.1%": "found"}


def test_missing_news_calculated_background():
    ans = ("VW plans 35,000 job cuts. Upside 12% (calculated: 71.73 / 64.00 - 1). Its margin peaked at 9.3% in 2019 "
           "(background, not from your data). Revenue is €400bn.")
    s = statuses(ans)
    assert s["35,000"] == "news"
    assert s["12%"] == "calculated"
    assert s["9.3%"] == "background"
    assert s["400bn"] == "missing"
    assert s["71.73"] == "missing"  # the working's inputs are checked too: a calculation can't launder an invented number
    r = fc.check(ans, STEPS)
    out = fc.annotate(ans, r)
    assert "€400bn ⚠" in out and "35,000 📰" in out and "12% ⚠" not in out
    md = r.to_markdown()
    assert "## Number check" in md and "⚠ not in your data" in md and "3 not found" in r.summary()


def test_skips_years_dates_counts_periods_citations_and_question_numbers():
    ans = "In 2025, over the 10-year view, 3 of 5 tests pass [yfinance, 2026-12-04] on 2026-12-04; Q3 was weak. Target 70."
    s = statuses(ans, question="Is VW worth 70 a share?")
    assert s == {}


def test_no_tool_calls_means_nothing_is_from_your_data():
    r = fc.check("The P/E is 14.2x.", [])
    assert r.missing and "none of the terminal's tools" in r.summary()


def test_round_trip_dict():
    r = fc.check("Revenue €400bn.", STEPS)
    assert fc.from_dict(json.loads(json.dumps(fc.to_dict(r)))).summary() == r.summary()


def test_data_only_switch_and_labelling_rules():
    cmd = cc.build_command("q", "/bin/claude", data_only=True)
    assert cmd[cmd.index("--disallowedTools") + 1] == "mcp__equity-terminal__search_news"
    prompt = cmd[cmd.index("--append-system-prompt") + 1]
    assert "News is switched off" in prompt and "(calculated:" in prompt and "(background, not from your data)" in prompt
    assert "--disallowedTools" not in cc.build_command("q", "/bin/claude")


def test_research_runs_the_number_check_and_report_includes_it(monkeypatch):
    monkeypatch.setattr(cc, "find_claude", lambda: "/bin/claude")
    events = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "mcp__equity-terminal__run_dcf",
                                                       "input": {"symbol": "SAP.DE"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                                  "content": [{"type": "text", "text": json.dumps({"value_per_share": 210.5})}]}]}},
        {"type": "result", "is_error": False, "result": "Value 210.50 a share; revenue €40bn.", "usage": {}},
    ]

    class P:
        returncode, stdout, stderr = 0, "\n".join(json.dumps(e) for e in events), ""

    seen = {}

    def runner(cmd, **kw):
        seen["cmd"] = cmd
        return P()

    ans = cc.research("value SAP", runner=runner, data_only=True)
    assert "--disallowedTools" in seen["cmd"]
    assert {f.text: f.status for f in ans.check.figures} == {"210.50": "found", "40bn": "missing"}
    rep = cc.to_report("value SAP", ans)
    assert "€40bn ⚠" in rep["note"] and "## Number check" in rep["note"] and rep["number_check"]["figures"]
    assert "data tools only" in rep["via"]
