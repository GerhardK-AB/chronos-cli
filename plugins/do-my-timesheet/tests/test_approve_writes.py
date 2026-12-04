import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

os.environ["DO_MY_TIMESHEET_HOME"] = tempfile.mkdtemp(prefix="dmt-hook-test-")

HOOK = pathlib.Path(__file__).resolve().parents[1] / "hooks" / "approve_writes.py"
spec = importlib.util.spec_from_file_location("approve_writes", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)
approvals = hook.approvals


def bash(command, cwd=""):
    return hook.decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd})


HARVEST = {"spent_at": "2026-12-01", "project_id": 40376848, "task_id": 4830931, "hours": 4.0,
           "notes": "[58682] Pod insights"}
CHRONOS = {"projectId": "p-1", "taskId": "t-1", "date": "2026-12-01", "hours": 4.0,
           "notes": "[58682] Pod insights", "workLocation": "Client Office"}


class ApprovedWeek(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        approvals.record({"harvest": [HARVEST, dict(HARVEST, spent_at="2026-12-02")], "chronos": [CHRONOS]})

    def week_file(self, entries):
        path = os.path.join(self.dir.name, "week.json")
        with open(path, "w") as fh:
            json.dump(entries, fh)
        return path

    def log_time(self, entry):
        return hook.decide({"tool_name": "mcp__harvest__log_time", "tool_input": entry})

    def test_matching_log_time_is_allowed_once(self):
        self.assertEqual(self.log_time(HARVEST)[0], "allow")
        self.assertEqual(self.log_time(HARVEST)[0], "ask")
        self.assertEqual(self.log_time(dict(HARVEST, spent_at="2026-12-02"))[0], "allow")

    def test_changed_log_time_asks(self):
        for change in [{"hours": 4.25}, {"notes": "other"}, {"task_id": 4830930}, {"spent_at": "2026-12-03"}]:
            with self.subTest(change=change):
                self.assertEqual(self.log_time(dict(HARVEST, **change))[0], "ask")

    def test_other_harvest_writes_still_ask(self):
        decision = hook.decide({"tool_name": "mcp__harvest__delete_time_entry", "tool_input": HARVEST})
        self.assertEqual(decision[0], "ask")

    def test_expired_approval_asks(self):
        approvals.record({"harvest": [HARVEST]}, now=time.time() - approvals.TTL_SECONDS - 1)
        self.assertEqual(self.log_time(HARVEST)[0], "ask")

    def test_matching_chronos_add_is_allowed(self):
        path = self.week_file([CHRONOS])
        self.assertEqual(bash(f"~/bin/chronos add < {path}")[0], "allow")
        self.assertEqual(bash(f"~/bin/chronos add < {path}")[0], "ask")

    def test_relative_week_file_uses_cwd(self):
        self.week_file([CHRONOS])
        self.assertEqual(bash("chronos add < week.json", cwd=self.dir.name)[0], "allow")

    def test_chronos_add_that_cannot_be_matched_asks(self):
        path = self.week_file([CHRONOS])
        for command in [f"chronos add --allow-duplicates < {path}", f"cd /tmp && chronos add < {path}",
                        f"chronos add < {path}; chronos submit --confirm 2026-11-30",
                        f"cat {path} | chronos add", f"chronos add < {self.week_file([dict(CHRONOS, hours=5)])}"]:
            with self.subTest(command=command):
                self.assertEqual(bash(command)[0], "ask")

    def test_record_asks_and_shows_the_week(self):
        path = self.week_file({"harvest": [HARVEST], "chronos": [CHRONOS]})
        kind, reason = bash(f"python3 /x/scripts/approvals.py record < {path}")
        self.assertEqual(kind, "ask")
        self.assertIn("Harvest 1 entries, 4.00h (2026-12-01 4.00h)", reason)

    def test_touching_the_store_asks(self):
        store = approvals.store_path()
        self.assertEqual(bash(f"echo '{{}}' > {store}")[0], "ask")
        for tool in ["Write", "Edit"]:
            with self.subTest(tool=tool):
                decision = hook.decide({"tool_name": tool, "tool_input": {"file_path": store}})
                self.assertEqual(decision[0], "ask")
        self.assertIsNone(hook.decide({"tool_name": "Write", "tool_input": {"file_path": "/tmp/week.json"}}))


class ApprovalsParse(unittest.TestCase):
    def test_rejects_bad_batches(self):
        for batch in [[], {"other": []}, {"harvest": []}, {"harvest": [{"spent_at": "x"}]},
                      {"chronos": [dict(CHRONOS, hours="four")]}]:
            with self.subTest(batch=batch):
                with self.assertRaises(ValueError):
                    approvals.parse(batch)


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
