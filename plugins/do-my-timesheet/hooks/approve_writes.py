#!/usr/bin/env python3
"""PreToolUse hook: ask the person before any write to Chronos or Harvest."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys

CHRONOS_WRITES = {"add", "update", "rm", "submit"}
HARVEST_WRITES = re.compile(
    r"(log_time|create_time_entry|update_time_entry|delete_time_entry|start_timer|stop_timer|restart_timer|submit\w*)$"
)
OPERATORS = {";", "&&", "||", "|", "&", "(", ")", "\n", "|&", ";;"}
CHRONOS_GLOBAL_FLAGS = {"--env"}
NO_PROMPT_MODES = {"bypassPermissions", "dontAsk"}


def is_chronos(token: str) -> bool:
    return os.path.basename(token) == "chronos" or token.endswith("/cmd/chronos")


def chronos_write(args: list[str]) -> str | None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        flag = args[i]
        i += 1
        if flag in CHRONOS_GLOBAL_FLAGS:
            i += 1
    if i >= len(args):
        return None
    cmd, rest = args[i], args[i + 1:]
    if cmd == "add" and "--dry-run" not in rest:
        return "chronos add creates timesheet entries"
    if cmd in CHRONOS_WRITES - {"add"}:
        return f"chronos {cmd} changes your timesheet"
    if cmd == "api" and rest and rest[0].upper() not in ("GET", "HEAD"):
        return f"chronos api {rest[0].upper()} changes data in Chronos"
    return None


def tokens(command: str) -> list[str] | None:
    try:
        lex = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return None


def bash_reason(command: str, depth: int = 0) -> str | None:
    if "chronos" not in command or depth > 3:
        return None
    toks = tokens(command)
    if toks is None:
        if re.search(r"chronos\S*\s+(?:--env\S*\s+\S*\s*)?(add|update|rm|submit|api)\b", command):
            return "this command may change your Chronos timesheet"
        return None
    aliases: set[str] = set()
    segment: list[str] = []
    for tok in toks + [";"]:
        if tok not in OPERATORS and not set(tok) <= set("<>&|;()"):
            segment.append(tok)
            continue
        for j, word in enumerate(segment):
            name, eq, value = word.partition("=")
            if eq and re.fullmatch(r"[A-Za-z_]\w*", name) and is_chronos(value):
                aliases.update({f"${name}", f"${{{name}}}"})
                continue
            if is_chronos(word) or word in aliases:
                reason = chronos_write(segment[j + 1:])
                if reason:
                    return reason
            elif " " in word and "chronos" in word:
                reason = bash_reason(word, depth + 1)
                if reason:
                    return reason
        segment = []
    return None


def decide(event: dict) -> str | None:
    tool = event.get("tool_name") or ""
    tool_input = event.get("tool_input") or {}
    if tool == "Bash":
        return bash_reason(str(tool_input.get("command") or ""))
    if tool.startswith("mcp__") and "harvest" in tool.lower() and HARVEST_WRITES.search(tool):
        return f"{tool.rsplit('__', 1)[-1]} changes your Harvest timesheet"
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    reason = decide(event)
    if reason:
        json.dump(verdict(reason, event.get("permission_mode") or ""), sys.stdout)
    return 0


def verdict(reason: str, mode: str) -> dict:
    if mode in NO_PROMPT_MODES:
        decision, text = "deny", (
            f"do-my-timesheet: {reason}, and permission mode {mode} cannot ask the person first. "
            "Ask them to switch to another permission mode for this step."
        )
    else:
        decision, text = "ask", f"do-my-timesheet: {reason}. Check the entries before you allow it."
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": text,
        }
    }


if __name__ == "__main__":
    sys.exit(main())
