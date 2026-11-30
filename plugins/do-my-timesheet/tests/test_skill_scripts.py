import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SKILL = pathlib.Path(__file__).resolve().parents[1] / "skills" / "do-my-timesheet"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
import config  # noqa: E402


def example(root: str) -> dict:
    cfg = json.loads((SKILL / "references" / "example-config.json").read_text())
    cfg["chronos"]["cli"] = sys.executable
    cfg["git"]["scan_roots"] = [root]
    return cfg


class ConfigCheck(unittest.TestCase):
    def test_example_is_valid(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(config.problems(example(root)), [])

    def test_reports_unmapped_project_and_bad_location(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = example(root)
            del cfg["chronos"]["projects"]["3000002"]
            cfg["chronos"]["usual_location"] = "Beach"
            found = config.problems(cfg)
        self.assertTrue(any("Harvest project 3000002" in p for p in found), found)
        self.assertTrue(any("usual_location" in p for p in found), found)

    def test_home_follows_environment(self):
        old = os.environ.get("DO_MY_TIMESHEET_HOME")
        os.environ["DO_MY_TIMESHEET_HOME"] = "/tmp/dmt-test"
        try:
            self.assertEqual(config.paths()["config"], "/tmp/dmt-test/config.json")
        finally:
            if old is None:
                del os.environ["DO_MY_TIMESHEET_HOME"]
            else:
                os.environ["DO_MY_TIMESHEET_HOME"] = old


class Collector(unittest.TestCase):
    def test_runs_without_ado_on_an_empty_root(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as root:
            cfg = example(root)
            del cfg["ado"]
            pathlib.Path(home, "config.json").write_text(json.dumps(cfg))
            env = {**os.environ, "DO_MY_TIMESHEET_HOME": home}
            out = subprocess.run(
                [sys.executable, str(SCRIPTS / "collect-week.py"), "--from", "2026-11-23", "--to", "2026-11-27"],
                capture_output=True, text=True, env=env, check=True,
            )
        data = json.loads(out.stdout)
        self.assertEqual(data["ado"]["status"], "off")
        self.assertEqual(len(data["days"]), 5)
        self.assertEqual(data["repos_scanned"], 0)


if __name__ == "__main__":
    unittest.main()
