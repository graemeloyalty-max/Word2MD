"""Claude research through Claude Code (your Claude Pro/Max plan, no API key).

Plain English: Claude Code, the command-line app you signed in to, has a "headless" mode (`claude -p "question"`) that answers
one question and hands the answer back to another program. This module runs it for you:
- Claude gets **only the terminal's research tools** (quotes, statements, DCF, peers, macro, policy rates, filings, shipping,
  news…) through the terminal's own MCP server. Its built-in tools (reading/editing files, running commands) are switched off,
  and anything not allowed is refused automatically, so it can't change anything on your machine.
- It runs on your Claude subscription login. Any ANTHROPIC_API_KEY is removed from the environment for this call, otherwise
  Claude Code would bill that API key instead.
- Usage counts against your plan's limits; a long question uses more.

Used by: the AI Research page (Claude tab) and the `claude-research` MCP server (gterm/claude_mcp_server.py).
Requires Claude Code installed and logged in on the same machine (`claude`, then /login).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

TERMINAL_DIR = Path(__file__).resolve().parents[2]
SERVER_NAME = "equity-terminal"
SYSTEM = ("You are the research analyst for a personal global equity terminal. Use the equity-terminal tools for every figure; "
          "never invent numbers. Cite each figure's source and date from the tool result, e.g. [yfinance, 2026-12-04]. "
          "State the key assumptions behind any valuation. If a tool fails or data is missing, say so. Be concise and structured "
          "(Markdown headings and short tables). End with: 'Research, not investment advice.'")


class ClaudeCodeError(Exception):
    pass


@dataclass
class ClaudeAnswer:
    answer: str
    seconds: float
    turns: int | None = None
    cost_usd: float | None = None  # what the same usage would cost on the API: informational on a subscription
    raw: dict = field(default_factory=dict)


def find_claude() -> str | None:
    """Path to the claude command (PATH, then the installer's default ~/.local/bin)."""
    p = shutil.which("claude")
    if p:
        return p
    home = Path.home() / ".local" / "bin" / "claude"
    return str(home) if home.exists() else None


def mcp_config() -> dict:
    """Claude gets the terminal's MCP server, run with the same Python as this app (so it finds the packages)."""
    return {"mcpServers": {SERVER_NAME: {"command": sys.executable, "args": ["-m", "gterm.mcp_server"], "cwd": str(TERMINAL_DIR)}}}


def build_command(question: str, claude: str, model: str | None = None) -> list[str]:
    cmd = [claude, "-p", question, "--output-format", "json",
           "--mcp-config", json.dumps(mcp_config()), "--strict-mcp-config",  # only the terminal's tools, nothing else configured
           "--tools", "",                                                     # no built-in tools: no files, no shell
           "--allowedTools", f"mcp__{SERVER_NAME}",                           # all research tools of the terminal's server
           "--permission-mode", "dontAsk",                                    # anything else is refused, never prompted
           "--append-system-prompt", SYSTEM, "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    return cmd


def clean_env() -> dict:
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)  # use the subscription login, not an API key
    return env


def parse_output(stdout: str) -> dict:
    """The JSON result object (the last JSON line if there are several)."""
    for line in reversed([l for l in stdout.strip().splitlines() if l.strip()]):
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ClaudeCodeError(f"Unexpected output from Claude Code: {stdout[:300]}") from exc


def research(question: str, model: str | None = None, timeout: int = 600, runner=subprocess.run) -> ClaudeAnswer:
    """Ask Claude (via Claude Code) a research question; it may call the terminal's tools several times before answering."""
    if not question.strip():
        raise ClaudeCodeError("Ask a question first.")
    claude = find_claude()
    if not claude:
        raise ClaudeCodeError("Claude Code isn't installed on this machine. Install it with "
                              "'curl -fsSL https://claude.ai/install.sh | bash', then run 'claude' once and /login.")
    t0 = time.time()
    try:
        proc = runner(build_command(question, claude, model), capture_output=True, text=True, timeout=timeout,
                      cwd=str(TERMINAL_DIR), env=clean_env())
    except subprocess.TimeoutExpired as exc:
        raise ClaudeCodeError(f"Claude took longer than {timeout // 60} minutes; try a narrower question.") from exc
    out = (proc.stdout or "").strip()
    if not out:
        raise ClaudeCodeError(f"Claude Code returned nothing (exit {proc.returncode}): {(proc.stderr or '')[:300]}")
    data = parse_output(out)
    text = str(data.get("result") or "")
    if data.get("is_error") or proc.returncode != 0:
        low = text.lower()
        if "not logged in" in low or "/login" in low or "invalid api key" in low:
            raise ClaudeCodeError("Claude Code isn't signed in: run 'claude' in a terminal and use /login "
                                  "(choose your Claude subscription account).")
        if "limit" in low and ("usage" in low or "rate" in low):
            raise ClaudeCodeError(f"Your Claude plan's usage limit was reached: {text[:200]}")
        raise ClaudeCodeError(f"Claude Code error: {text[:300] or (proc.stderr or '')[:300]}")
    return ClaudeAnswer(answer=text, seconds=round(time.time() - t0, 1), turns=data.get("num_turns"),
                        cost_usd=data.get("total_cost_usd"), raw=data)
