#!/usr/bin/env python3
"""PreToolUse hook: ask the person before any write to Chronos or Harvest.

Writes that match a week the person approved through `approvals.py record` go through.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "skills" / "do-my-timesheet" / "scripts"))
import approvals  # noqa: E402

CHRONOS_WRITES = {"add", "update", "rm", "submit"}
HARVEST_WRITES = re.compile(
    r"(log_time|create_time_entry|update_time_entry|delete_time_entry|start_timer|stop_timer|restart_timer|submit\w*)$"
)
OPERATORS = {";", "&&", "||", "|", "&", "(", ")", "\n", "|&", ";;"}
CHRONOS_GLOBAL_FLAGS = {"--env"}
NO_PROMPT_MODES = {"bypassPermissions", "dontAsk"}
FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
STORE_MARK = approvals.STORE_NAME.split(".")[0]
ASK, ALLOW = "ask", "allow"


def is_chronos(token: str) -> bool:
    return os.path.basename(token) == "chronos" or token.endswith("/cmd/chronos")


def chronos_command(args: list[str]) -> tuple[str, list[str]] | None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        flag = args[i]
        i += 1
        if flag in CHRONOS_GLOBAL_FLAGS:
            i += 1
    return (args[i], args[i + 1:]) if i < len(args) else None


def chronos_write(args: list[str]) -> str | None:
    found = chronos_command(args)
    if not found:
        return None
    cmd, rest = found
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


def single_command_with_stdin(command: str, cwd: str) -> tuple[list[str], str] | None:
    """Words and stdin file of `words... < file`, when the command is nothing more."""
    toks = tokens(command)
    if not toks or len(toks) < 3 or toks[-2] != "<":
        return None
    words = toks[:-2]
    if any(set(word) <= set("<>&|;()") for word in words):
        return None
    return words, os.path.join(cwd, os.path.expanduser(toks[-1]))


def read_json(path: str) -> object:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def is_record(words: list[str]) -> bool:
    return any(os.path.basename(w) == "approvals.py" and words[i + 1:i + 2] == ["record"]
               for i, w in enumerate(words))


def record_reason(command: str, cwd: str) -> str:
    base = "approvals.py record lets the matching Harvest and Chronos writes go through without more prompts"
    found = single_command_with_stdin(command, cwd)
    if found and is_record(found[0]):
        try:
            return f"{base}. Week to approve: {approvals.summary(approvals.parse(read_json(found[1])))}"
        except ValueError:
            pass
    return base


def approved_chronos_add(command: str, cwd: str) -> bool:
    found = single_command_with_stdin(command, cwd)
    if not found or not found[0] or not is_chronos(found[0][0]):
        return False
    parsed = chronos_command(found[0][1:])
    if not parsed or parsed[0] != "add" or any(arg.startswith("--allow") for arg in parsed[1]):
        return False
    entries = read_json(found[1])
    return isinstance(entries, list) and approvals.consume("chronos", entries)


def decide(event: dict) -> tuple[str, str] | None:
    tool = event.get("tool_name") or ""
    tool_input = event.get("tool_input") or {}
    cwd = str(event.get("cwd") or "")
    if tool == "Bash":
        command = str(tool_input.get("command") or "")
        if STORE_MARK in command or ("approvals.py" in command and "record" in command):
            return ASK, record_reason(command, cwd)
        reason = bash_reason(command)
        if not reason:
            return None
        if reason.startswith("chronos add") and approved_chronos_add(command, cwd):
            return ALLOW, "chronos add matches the week you approved"
        return ASK, reason
    if tool in FILE_TOOLS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        if os.path.basename(path).startswith(STORE_MARK):
            return ASK, "this edits the record of the week you approved"
        return None
    if tool.startswith("mcp__") and "harvest" in tool.lower() and HARVEST_WRITES.search(tool):
        name = tool.rsplit("__", 1)[-1]
        if name == "log_time" and approvals.consume("harvest", [tool_input]):
            return ALLOW, "log_time matches the week you approved"
        return ASK, f"{name} changes your Harvest timesheet"
    return None


def verdict(kind: str, reason: str, mode: str) -> dict:
    if kind == ALLOW:
        decision, text = "allow", f"do-my-timesheet: {reason}."
    elif mode in NO_PROMPT_MODES:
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


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    found = decide(event)
    if found:
        json.dump(verdict(*found, event.get("permission_mode") or ""), sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
