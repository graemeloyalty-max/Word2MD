"""MCP server "claude-research": one tool, ask_claude, that hands a research question to Claude via Claude Code.

Plain English: add this on the MCP Connections page (command shown there) and the terminal's own AI (Gemini/Groq) can delegate
a hard question to Claude, which researches it with the terminal's tools and returns a cited answer. It runs on your Claude
subscription through Claude Code (installed and logged in on this machine); no API key. See gterm/ai/claude_code.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from gterm.ai import claude_code  # noqa: E402


def ask_claude(question: str, data_only: bool = False) -> dict:
    """Ask Claude to research a question with the terminal's tools (quotes, statements, DCF, peers, macro, filings, news).
    Use for complex, multi-step research; takes about 30 s to a few minutes. Returns a cited answer with a number check
    (every figure looked up in the tool results; ⚠ = not found). data_only=true switches the news tool off."""
    from gterm.ai import fact_check

    try:
        r = claude_code.research(question, data_only=data_only)
    except claude_code.ClaudeCodeError as exc:
        return {"error": str(exc)}
    try:
        saved = claude_code.save_report(question, r, via="ask_claude (MCP)").name
    except OSError:
        saved = None
    chk = r.check if r.check is not None else fact_check.check(r.answer, r.steps, question)
    return {"answer": fact_check.annotate(r.answer, chk), "number_check": chk.summary(),
            "unverified_figures": [f.context for f in chk.missing], "seconds": r.seconds, "turns": r.turns, "saved_report": saved,
            "source": "Claude via Claude Code (your subscription), using the terminal's tools"}


def build() -> MCPServer:
    app = MCPServer("claude-research", instructions="Delegates research questions to Claude (via Claude Code). Answers cite sources.")
    app.add_tool(ask_claude, name="ask_claude", description=ask_claude.__doc__)
    return app


if __name__ == "__main__":
    build().run("stdio")
