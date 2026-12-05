"""Claude research through Claude Code (your Claude Pro/Max plan, no API key).

Plain English: Claude Code, the command-line app you signed in to, has a "headless" mode (`claude -p "question"`) that answers
one question and hands the answer back to another program. This module runs it for you:
- Claude gets **only the terminal's research tools** (quotes, statements, DCF, peers, macro, policy rates, filings, shipping,
  news…) through the terminal's own MCP server. Its built-in tools (reading/editing files, running commands) are switched off,
  and anything not allowed is refused automatically, so it can't change anything on your machine.
- It runs on your Claude subscription login. Any ANTHROPIC_API_KEY is removed from the environment for this call, otherwise
  Claude Code would bill that API key instead.
- Usage counts against your plan's limits; a long question uses more.
- Every answer gets an automatic **number check** (gterm/ai/fact_check.py): each figure is looked up in the tool results, and
  any it can't find is marked ⚠. Claude is also told to label its own calculations "(calculated: …)" and background knowledge
  "(background, not from your data)". "Data tools only" switches the news tool off for a question.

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
          "(Markdown headings and short tables). End with: 'Research, not investment advice.'\n"
          "Labelling rules (an automatic check compares every number you write with the tool results): "
          "(1) Every figure must come from a tool result in this conversation; never state a number from memory as fact. "
          "(2) If you derive a figure from tool numbers, write '(calculated: <formula>)' right after it, e.g. "
          "'upside 12% (calculated: 71.73 / 64.00 - 1)'. "
          "(3) Any statement from your own background knowledge rather than a tool (history, strategy, industry context, "
          "events) must end with '(background, not from your data)'. "
          "(4) Headlines from search_news are news, not data: never use them as the source of a financial figure.")
DATA_ONLY_NOTE = ("News is switched off for this question (data tools only): answer from filings, statements, market data, "
                  "screeners and macro tools. If they can't answer something, say so rather than guessing.")
NEWS_TOOL = f"mcp__{SERVER_NAME}__search_news"


class ClaudeCodeError(Exception):
    pass


@dataclass
class ClaudeAnswer:
    answer: str
    seconds: float
    turns: int | None = None
    cost_usd: float | None = None  # what the same usage would cost on the API: informational on a subscription
    steps: list = field(default_factory=list)  # every tool call: {"agent", "tool", "args", "result"} (for the Sources table)
    check: object = None  # fact_check.CheckResult: every figure in the answer looked up in the tool results
    data_only: bool = False  # news tool switched off
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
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


def build_command(question: str, claude: str, model: str | None = None, data_only: bool = False) -> list[str]:
    cmd = [claude, "-p", question, "--output-format", "stream-json", "--verbose",  # step-by-step: records every tool call
           "--mcp-config", json.dumps(mcp_config()), "--strict-mcp-config",  # only the terminal's tools, nothing else configured
           "--tools", "",                                                     # no built-in tools: no files, no shell
           "--allowedTools", f"mcp__{SERVER_NAME}",                           # all research tools of the terminal's server
           "--permission-mode", "dontAsk",                                    # anything else is refused, never prompted
           "--append-system-prompt", SYSTEM + ("\n" + DATA_ONLY_NOTE if data_only else ""), "--no-session-persistence"]
    if data_only:
        cmd += ["--disallowedTools", NEWS_TOOL]  # a deny rule beats the allow rule above: the news tool is refused
    if model:
        cmd += ["--model", model]
    return cmd


def clean_env() -> dict:
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)  # use the subscription login, not an API key
    return env


def _tool_result_payload(content) -> dict:
    """A tool result's content (text blocks holding the terminal's JSON) -> dict."""
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    try:
        obj = json.loads(content) if isinstance(content, str) else content
        return obj if isinstance(obj, dict) else {"value": obj}
    except (json.JSONDecodeError, TypeError):
        return {"text": str(content)[:500]}


def parse_stream(stdout: str) -> tuple[dict, list]:
    """Claude Code output -> (final result object, tool steps). Handles stream-json (one event per line) and plain json."""
    result, calls, order = {}, {}, []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result" or "result" in ev and "is_error" in ev:
            result = ev
            continue
        msg = ev.get("message") or {}
        for block in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                calls[block.get("id")] = {"agent": "Claude", "tool": str(block.get("name", "")).split("__")[-1],
                                          "args": block.get("input") or {}, "result": {}}
                order.append(block.get("id"))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                calls[block["tool_use_id"]]["result"] = _tool_result_payload(block.get("content"))
    if not result:
        try:  # a single JSON object (older Claude Code, or --output-format json)
            result = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise ClaudeCodeError(f"Unexpected output from Claude Code: {stdout[:300]}") from exc
    return result, [calls[i] for i in order]


def parse_output(stdout: str) -> dict:
    return parse_stream(stdout)[0]


def to_report(question: str, ans: "ClaudeAnswer", via: str = "AI Research → Claude") -> dict:
    """The research-team report format, so Claude's answers appear in AI Research → Reports with a Sources table."""
    from datetime import datetime, timezone

    from . import fact_check

    note = ans.answer
    if ans.check is not None:
        note = fact_check.annotate(ans.answer, ans.check) + "\n\n" + ans.check.to_markdown()
    if ans.data_only:
        via += " · data tools only (news off)"
    return {"question": question, "note": note, "steps": ans.steps, "kind": "claude", "via": via,
            "number_check": fact_check.to_dict(ans.check) if ans.check is not None else None,
            "usage": {"Claude": [ans.input_tokens, ans.output_tokens, "Claude Code (your subscription)", ans.model or "Claude"]},
            "created": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "plan": {}, "errors": {}}


def save_report(question: str, ans: "ClaudeAnswer", via: str = "AI Research → Claude"):
    from .. import reports

    return reports.save(to_report(question, ans, via))


def research(question: str, model: str | None = None, timeout: int = 600, runner=subprocess.run, data_only: bool = False) -> ClaudeAnswer:
    """Ask Claude (via Claude Code) a research question; it may call the terminal's tools several times before answering.
    data_only: switch off the news tool. Every answer gets an automatic number check against the tool results (ans.check)."""
    if not question.strip():
        raise ClaudeCodeError("Ask a question first.")
    claude = find_claude()
    if not claude:
        raise ClaudeCodeError("Claude Code isn't installed on this machine. Install it with "
                              "'curl -fsSL https://claude.ai/install.sh | bash', then run 'claude' once and /login.")
    t0 = time.time()
    try:
        proc = runner(build_command(question, claude, model, data_only), capture_output=True, text=True, timeout=timeout,
                      cwd=str(TERMINAL_DIR), env=clean_env())
    except subprocess.TimeoutExpired as exc:
        raise ClaudeCodeError(f"Claude took longer than {timeout // 60} minutes; try a narrower question.") from exc
    out = (proc.stdout or "").strip()
    if not out:
        raise ClaudeCodeError(f"Claude Code returned nothing (exit {proc.returncode}): {(proc.stderr or '')[:300]}")
    data, steps = parse_stream(out)
    text = str(data.get("result") or "")
    if data.get("is_error") or proc.returncode != 0:
        low = text.lower()
        if "not logged in" in low or "/login" in low or "invalid api key" in low:
            raise ClaudeCodeError("Claude Code isn't signed in: run 'claude' in a terminal and use /login "
                                  "(choose your Claude subscription account).")
        if "limit" in low and ("usage" in low or "rate" in low):
            raise ClaudeCodeError(f"Your Claude plan's usage limit was reached: {text[:200]}")
        raise ClaudeCodeError(f"Claude Code error: {text[:300] or (proc.stderr or '')[:300]}")
    usage = data.get("usage") or {}
    models = list((data.get("modelUsage") or {}).keys())
    from . import fact_check

    if data_only:  # belt and braces: if a news call slipped through, say so
        steps = [dict(s, result={"error": "news tool switched off"}) if s.get("tool") == "search_news" else s for s in steps]
    return ClaudeAnswer(answer=text, check=fact_check.check(text, steps, question), data_only=data_only, seconds=round(time.time() - t0, 1), turns=data.get("num_turns"),
                        cost_usd=data.get("total_cost_usd"), raw=data, steps=steps, model=models[0] if models else (model or ""),
                        input_tokens=int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
                        + int(usage.get("cache_creation_input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0))
