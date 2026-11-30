#!/usr/bin/env python3
"""Find, load and check the personal do-my-timesheet config.

Usage:
  config.py path     print the config, cache and notes paths
  config.py check    validate the config; exit 1 when it has problems
"""

from __future__ import annotations

import json
import os
import shutil
import sys

LOCATIONS = ("AB Office", "Client Office", "Home Office")
LEAVE_KINDS = ("normal_leave", "sick_leave", "public_holiday")


def home() -> str:
    explicit = os.environ.get("DO_MY_TIMESHEET_HOME")
    if explicit:
        return os.path.expanduser(explicit)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "do-my-timesheet")


def paths() -> dict:
    root = home()
    return {
        "home": root,
        "config": os.path.join(root, "config.json"),
        "workitem_cache": os.path.join(root, "workitem-projects.json"),
        "notes_examples": os.path.join(root, "notes-style.md"),
    }


def load() -> dict:
    path = paths()["config"]
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        sys.exit(f"no config at {path}: run the setup in references/setup.md first")


def problems(cfg: dict) -> list[str]:
    out: list[str] = []

    def need(cond: bool, text: str) -> bool:
        if not cond:
            out.append(text)
        return cond

    need(cfg.get("version") == 1, "version must be 1")
    person = cfg.get("person") or {}
    need(bool(person.get("name")), "person.name is missing")
    need(bool(person.get("emails")), "person.emails needs at least one address")

    harvest = cfg.get("harvest") or {}
    h_projects = {str(k): v for k, v in (harvest.get("projects") or {}).items()}
    need(bool(h_projects), "harvest.projects is empty")
    tasks = harvest.get("tasks") or {}
    for name in ("Development", "Meetings"):
        need(isinstance(tasks.get(name), int), f"harvest.tasks.{name} must be a Harvest task id")
    leave = harvest.get("leave") or {}
    need(isinstance(leave.get("project_id"), int), "harvest.leave.project_id must be a Harvest project id")
    for kind in LEAVE_KINDS:
        need(isinstance((leave.get("tasks") or {}).get(kind), int), f"harvest.leave.tasks.{kind} must be a Harvest task id")

    chronos = cfg.get("chronos") or {}
    cli = os.path.expanduser(chronos.get("cli") or "chronos")
    need(bool(shutil.which(cli)), f"chronos.cli {cli!r} is not installed or not executable")
    need(chronos.get("env", "live") in ("live", "uat"), "chronos.env must be live or uat")
    need(chronos.get("usual_location") in LOCATIONS + (None,), f"chronos.usual_location must be one of {LOCATIONS} or null")
    c_projects = {str(k): v for k, v in (chronos.get("projects") or {}).items()}
    for hid, name in h_projects.items():
        target = c_projects.get(hid)
        if not need(isinstance(target, dict), f"no Chronos project for Harvest project {hid} ({name})"):
            continue
        need(bool(target.get("project_id")), f"chronos.projects.{hid}.project_id is missing")
        for task in ("Development", "Meetings"):
            need(bool((target.get("tasks") or {}).get(task)), f"chronos.projects.{hid}.tasks.{task} is missing")
    for hid in c_projects:
        need(hid in h_projects, f"chronos.projects.{hid} is not in harvest.projects")
    for kind in LEAVE_KINDS:
        item = (chronos.get("leave_tasks") or {}).get(kind) or {}
        need(bool(item.get("project_id") and item.get("task_id")), f"chronos.leave_tasks.{kind} needs project_id and task_id")

    git = cfg.get("git") or {}
    need(bool(git.get("author_emails")), "git.author_emails needs at least one address")
    roots = git.get("scan_roots") or []
    need(bool(roots), "git.scan_roots needs at least one folder")
    for root in roots:
        need(os.path.isdir(os.path.expanduser(root)), f"git.scan_roots: {root} is not a folder")

    ado = cfg.get("ado")
    if ado is not None:
        need(bool(ado.get("org")), "ado.org is missing (remove the ado section to turn ADO off)")

    week = cfg.get("week") or {}
    for key in ("target_hours", "min_day_hours", "max_day_hours", "increment_hours", "min_entry_hours", "max_entries_per_day"):
        need(isinstance(week.get(key), (int, float)), f"week.{key} must be a number")

    for i, rule in enumerate((cfg.get("meetings") or {}).get("subject_project_map") or []):
        need(str(rule.get("project_id")) in h_projects, f"meetings.subject_project_map[{i}] points at an unknown project")
    for repo, pid in (cfg.get("repo_project_map") or {}).items():
        need(str(pid) in h_projects, f"repo_project_map.{repo} points at an unknown project")
    return out


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "path":
        print(json.dumps(paths(), indent=1))
        return 0
    if cmd == "check":
        found = problems(load())
        print(json.dumps({"config": paths()["config"], "ok": not found, "problems": found}, indent=1))
        return 1 if found else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
