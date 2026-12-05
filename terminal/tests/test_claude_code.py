import json
import subprocess

import pytest

from gterm.ai import claude_code as cc


def test_command_is_locked_down():
    cmd = cc.build_command("Value SAP.DE", "/bin/claude", "sonnet")
    i = cmd.index("--tools")
    assert cmd[i + 1] == ""  # no built-in tools (files, shell)
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--allowedTools") + 1] == "mcp__equity-terminal"
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    cfg = json.loads(cmd[cmd.index("--mcp-config") + 1])
    assert cfg["mcpServers"]["equity-terminal"]["args"] == ["-m", "gterm.mcp_server"]
    assert cmd[cmd.index("--model") + 1] == "sonnet" and cmd[1:3] == ["-p", "Value SAP.DE"]
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd


def test_api_key_removed_so_subscription_is_used(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert "ANTHROPIC_API_KEY" not in cc.clean_env()


def _runner(stdout, code=0):
    def run(cmd, **kw):
        assert kw["env"].get("ANTHROPIC_API_KEY") is None and kw["cwd"].endswith("terminal")
        return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")
    return run


def test_research_success_and_errors(monkeypatch):
    monkeypatch.setattr(cc, "find_claude", lambda: "/bin/claude")
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me value it."},
                                                      {"type": "tool_use", "id": "t1", "name": "mcp__equity-terminal__run_dcf",
                                                       "input": {"symbol": "SAP.DE"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                                  "content": [{"type": "text", "text": json.dumps({"value_per_share": 210.5, "source": "yfinance statements", "as_of": "2026-12-04 10:00 UTC"})}]}]}},
        {"type": "result", "is_error": False, "result": "SAP looks fairly valued [yfinance, 2026-12-04].", "num_turns": 5,
         "total_cost_usd": 0.12, "usage": {"input_tokens": 100, "cache_read_input_tokens": 900, "output_tokens": 300},
         "modelUsage": {"claude-opus-test": {}}},
    ]
    ok = "\n".join(json.dumps(e) for e in events)
    r = cc.research("Value SAP", runner=_runner(ok))
    assert r.answer.startswith("SAP") and r.turns == 5 and r.cost_usd == 0.12
    assert r.steps == [{"agent": "Claude", "tool": "run_dcf", "args": {"symbol": "SAP.DE"},
                        "result": {"value_per_share": 210.5, "source": "yfinance statements", "as_of": "2026-12-04 10:00 UTC"}}]
    assert r.input_tokens == 1000 and r.output_tokens == 300 and r.model == "claude-opus-test"
    single = json.dumps({"type": "result", "is_error": False, "result": "plain json still works", "num_turns": 1})
    assert cc.research("x", runner=_runner(single)).answer == "plain json still works"
    nolog = json.dumps({"is_error": True, "result": "Not logged in · Please run /login"})
    with pytest.raises(cc.ClaudeCodeError, match="isn't signed in"):
        cc.research("x", runner=_runner(nolog, 1))
    with pytest.raises(cc.ClaudeCodeError, match="returned nothing"):
        cc.research("x", runner=_runner("", 1))
    monkeypatch.setattr(cc, "find_claude", lambda: None)
    with pytest.raises(cc.ClaudeCodeError, match="isn't installed"):
        cc.research("x")


def test_mcp_server_exposes_ask_claude(monkeypatch):
    from gterm import claude_mcp_server as srv

    monkeypatch.setattr(cc, "research", lambda q, **kw: cc.ClaudeAnswer("answer", 1.0, 2))
    monkeypatch.setattr(cc, "save_report", lambda q, a, via="": __import__("pathlib").Path("x.json"))
    out = srv.ask_claude("q")
    assert out["answer"] == "answer" and out["saved_report"] == "x.json"
    monkeypatch.setattr(cc, "research", lambda q, **kw: (_ for _ in ()).throw(cc.ClaudeCodeError("not signed in")))
    assert srv.ask_claude("q") == {"error": "not signed in"}
    assert srv.build() is not None


def test_claude_answer_saved_as_report_with_sources(tmp_path, monkeypatch):
    from gterm import reports
    from gterm.core import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    ans = cc.ClaudeAnswer("## Summary\nSAP is fairly valued.", 30.0, 4,
                          steps=[{"agent": "Claude", "tool": "get_quote", "args": {"symbol": "SAP.DE"},
                                  "result": {"price": 200, "source": "yfinance", "as_of": "2026-12-04"}}],
                          model="claude-test", input_tokens=1200, output_tokens=400)
    path = cc.save_report("Value SAP", ans)
    lib = reports.list_reports()
    assert lib[0]["kind"] == "claude" and lib[0]["title"] == "Value SAP"
    rep = reports.load(path)
    md = reports.to_markdown(rep)
    assert "SAP is fairly valued" in md and "get_quote" in md and "yfinance" in md and "Claude Code (your subscription)" not in md.split("Models used")[0]
    assert reports.to_docx(rep)[:2] == b"PK" and reports.to_pdf(rep)[:4] == b"%PDF"
