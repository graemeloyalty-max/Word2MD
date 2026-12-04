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
    ok = json.dumps({"type": "result", "is_error": False, "result": "SAP looks fairly valued [yfinance, 2026-12-04].",
                     "num_turns": 5, "total_cost_usd": 0.12})
    r = cc.research("Value SAP", runner=_runner(ok))
    assert r.answer.startswith("SAP") and r.turns == 5 and r.cost_usd == 0.12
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

    monkeypatch.setattr(cc, "research", lambda q: cc.ClaudeAnswer("answer", 1.0, 2))
    assert srv.ask_claude("q")["answer"] == "answer"
    monkeypatch.setattr(cc, "research", lambda q: (_ for _ in ()).throw(cc.ClaudeCodeError("not signed in")))
    assert srv.ask_claude("q") == {"error": "not signed in"}
    assert srv.build() is not None
