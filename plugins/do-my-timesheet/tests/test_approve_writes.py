import importlib.util
import json
import pathlib
import subprocess
import sys
import unittest

HOOK = pathlib.Path(__file__).resolve().parents[1] / "hooks" / "approve_writes.py"
spec = importlib.util.spec_from_file_location("approve_writes", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


def bash(command):
    return hook.decide({"tool_name": "Bash", "tool_input": {"command": command}})


class ChronosCommands(unittest.TestCase):
    def test_writes_ask(self):
        for command in [
            "chronos add < week.json",
            "~/go/bin/chronos add --allow-duplicates < w.json",
            "/Users/x/Development/dev/chronos-cli/chronos add < w.json",
            "chronos --env uat add < w.json",
            "chronos --env=uat rm 123",
            "chronos update abc < patch.json",
            "chronos submit --confirm 2026-11-30",
            "chronos submit 2026-11-30",
            "chronos api POST /entries --data '{}' --write",
            "chronos api delete /entries/1 --write",
            "cd /tmp && chronos add < w.json",
            "chronos status; chronos add < w.json",
            "chronos entries | jq . && chronos rm 1",
            "CHRONOS_ENV=uat chronos add < w.json",
            "env CHRONOS_ENV=uat chronos add < w.json",
            "C=~/Development/dev/chronos-cli/chronos; $C add < w.json",
            'C=~/bin/chronos\n"$C" submit --confirm',
            "C=/x/chronos; ${C} rm 1",
            "sh -c 'chronos add < w.json'",
            "bash -lc \"cd /tmp && chronos submit --confirm\"",
            "go run ./cmd/chronos add < w.json",
        ]:
            with self.subTest(command=command):
                self.assertIsNotNone(bash(command))

    def test_reads_pass(self):
        for command in [
            "chronos status",
            "chronos entries --from 2026-11-23 --to 2026-11-29",
            "chronos add --dry-run < week.json",
            "chronos --env uat add --dry-run < week.json",
            "chronos week 2026-11-30",
            "chronos api GET /settings",
            "chronos projects | jq '.[].name'",
            "chronos login",
            "go test ./... && go build -o chronos ./cmd/chronos",
            "cat ~/Development/dev/chronos-cli/README.md",
            "git commit -m 'chronos add: refuse future dates'",
            "ls ~/Development/dev/chronos-cli",
        ]:
            with self.subTest(command=command):
                self.assertIsNone(bash(command))

    def test_unbalanced_quotes_fall_back_to_ask(self):
        self.assertIsNotNone(bash("chronos add < 'w.json"))


class HarvestTools(unittest.TestCase):
    def test_writes_ask(self):
        for tool in ["mcp__harvest__log_time", "mcp__claude_ai_Harvest__update_time_entry",
                     "mcp__harvest__delete_time_entry", "mcp__harvest__start_timer",
                     "mcp__harvest__stop_timer"]:
            with self.subTest(tool=tool):
                self.assertIsNotNone(hook.decide({"tool_name": tool, "tool_input": {}}))

    def test_reads_pass(self):
        for tool in ["mcp__harvest__list_time_entries", "mcp__harvest__list_project_assignments",
                     "mcp__harvest__get_account_settings", "mcp__other__log_time", "Read"]:
            with self.subTest(tool=tool):
                self.assertIsNone(hook.decide({"tool_name": tool, "tool_input": {}}))


class Process(unittest.TestCase):
    def run_hook(self, stdin):
        return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, check=True)

    def test_ask_output(self):
        out = self.run_hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "chronos add < w.json"}}))
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["hookEventName"], "PreToolUse")
        self.assertEqual(decision["permissionDecision"], "ask")

    def test_deny_when_no_prompt_is_possible(self):
        for mode in ["bypassPermissions", "dontAsk"]:
            event = {"tool_name": "mcp__harvest__log_time", "tool_input": {}, "permission_mode": mode}
            decision = json.loads(self.run_hook(json.dumps(event)).stdout)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "deny", mode)
        event = {"tool_name": "mcp__harvest__log_time", "tool_input": {}, "permission_mode": "auto"}
        self.assertEqual(json.loads(self.run_hook(json.dumps(event)).stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_silent_for_reads_and_bad_input(self):
        self.assertEqual(self.run_hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "chronos status"}})).stdout, "")
        self.assertEqual(self.run_hook("not json").stdout, "")


if __name__ == "__main__":
    unittest.main()
