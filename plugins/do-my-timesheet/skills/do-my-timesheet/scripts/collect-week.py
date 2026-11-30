#!/usr/bin/env python3
"""Collect a week's work evidence for the do-my-timesheet skill. Read-only.

Prints, per day: git commits from every repo under the configured scan roots,
Azure DevOps pull requests and work item titles (when configured), and Claude
Code session activity.

Usage:
  collect-week.py                     # current week, Mon -> today
  collect-week.py --week last         # previous Mon -> Sun
  collect-week.py --week 2026-07-20   # the Mon-Sun week containing that date
  collect-week.py --from A --to B     # explicit inclusive range
  collect-week.py --no-ado            # skip Azure DevOps entirely
  collect-week.py --summary           # human-readable text instead of JSON

Stdlib only. Python 3.9+.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from config import load as load_config

HISTORY_PATH = os.path.expanduser("~/.claude/history.jsonl")

WORK_ITEM_RE = re.compile(r"\[(\d{4,7})\]")
BARE_ITEM_RE = re.compile(r"(?:#|AB#)(\d{4,7})")
MERGED_PR_RE = re.compile(r"Merged PR (\d+)\s*:", re.IGNORECASE)
GIT_URL_RE = re.compile(r"dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/\s]+)")

REC = "\x01"
FLD = "\x1f"


def resolve_range(args) -> tuple[date, date, str]:
    today = date.today()
    if args.from_date and args.to_date:
        return (
            date.fromisoformat(args.from_date),
            date.fromisoformat(args.to_date),
            "explicit range",
        )

    spec = (args.week or "this").strip().lower()
    if spec in ("this", "current", ""):
        monday = today - timedelta(days=today.weekday())
        return monday, today, "current week (Mon -> today)"
    if spec in ("last", "previous", "prev"):
        monday = today - timedelta(days=today.weekday() + 7)
        return monday, monday + timedelta(days=6), "last week (Mon -> Sun)"
    anchor = date.fromisoformat(spec)
    monday = anchor - timedelta(days=anchor.weekday())
    return monday, monday + timedelta(days=6), f"week containing {anchor.isoformat()}"



QUIET_GIT = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def run(cmd: list[str], cwd: str | None = None, timeout: int = 60) -> str:
    try:
        out = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False, env=QUIET_GIT,
        )
        return out.stdout
    except (subprocess.TimeoutExpired, OSError):
        return ""


def find_repos(roots: list[str], depth: int) -> list[str]:
    found, seen = [], set()

    def walk(path: str, level: int) -> None:
        if level > depth:
            return
        try:
            entries = list(os.scandir(path))
        except OSError:
            return
        names = {e.name for e in entries}
        if ".git" in names:
            real = os.path.realpath(path)
            if real not in seen:
                seen.add(real)
                found.append(path)
            return
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                walk(entry.path, level + 1)

    for root in roots:
        walk(os.path.expanduser(root), 0)
    return found


def repo_identity(path: str) -> dict:
    url = run(["git", "config", "--get", "remote.origin.url"], cwd=path).strip()
    match = GIT_URL_RE.search(url)
    if match:
        org, project, repo = match.groups()
        return {
            "name": repo,
            "ado_org": urllib.parse.unquote(org),
            "ado_project": urllib.parse.unquote(project),
            "path": path,
        }
    return {
        "name": os.path.basename(os.path.normpath(path)),
        "ado_org": None,
        "ado_project": None,
        "path": path,
    }


def parse_work_items(text: str) -> list[int]:
    ids = {int(m) for m in WORK_ITEM_RE.findall(text)}
    ids |= {int(m) for m in BARE_ITEM_RE.findall(text)}
    return sorted(ids)


def git_commits(repo: dict, emails: list[str], start: date, end: date) -> list[dict]:
    cmd = ["git", "log", "--branches", "--remotes", "--tags",
           "--date-order", "--no-decorate"]
    for email in emails:
        cmd.append(f"--author={email}")
    cmd += [
        f"--since={(start - timedelta(days=3)).isoformat()}",
        f"--until={(end + timedelta(days=4)).isoformat()}",
        f"--pretty=format:{REC}%H{FLD}%aI{FLD}%s{FLD}%ae",
        "--numstat",
    ]
    raw = run(cmd, cwd=repo["path"], timeout=90)
    if not raw.strip():
        return []

    commits, seen_sha = [], set()
    for chunk in raw.split(REC):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        head, _, stats = chunk.partition("\n")
        parts = head.split(FLD)
        if len(parts) < 4:
            continue
        sha, iso, subject, email = parts[0], parts[1], parts[2], parts[3]
        if sha in seen_sha:
            continue
        seen_sha.add(sha)

        try:
            authored = datetime.fromisoformat(iso).astimezone()
        except ValueError:
            continue
        if not (start <= authored.date() <= end):
            continue
        if email.lower() not in {e.lower() for e in emails}:
            continue

        files = ins = dels = 0
        for line in stats.splitlines():
            cols = line.split("\t")
            if len(cols) != 3:
                continue
            files += 1
            if cols[0].isdigit():
                ins += int(cols[0])
            if cols[1].isdigit():
                dels += int(cols[1])

        pr_match = MERGED_PR_RE.search(subject)
        commits.append(
            {
                "repo": repo["name"],
                "sha": sha[:8],
                "time": authored.strftime("%H:%M"),
                "date": authored.date().isoformat(),
                "subject": subject[:160],
                "work_items": parse_work_items(subject),
                "files": files,
                "insertions": ins,
                "deletions": dels,
                "is_merge_pr": bool(pr_match),
                "pr": int(pr_match.group(1)) if pr_match else None,
            }
        )
    return collapse_cherry_picks(commits)


def collapse_cherry_picks(commits: list[dict]) -> list[dict]:
    """Fold one change promoted across several environment branches into one entry."""
    grouped: dict[tuple[str, str, str], dict] = {}
    for commit in commits:
        key = (commit["date"], commit["repo"], commit["subject"])
        existing = grouped.get(key)
        if existing is None:
            commit["copies"] = 1
            commit["shas"] = [commit["sha"]]
            grouped[key] = commit
            continue
        existing["copies"] += 1
        existing["shas"].append(commit["sha"])
        if commit["time"] < existing["time"]:
            existing["time"] = commit["time"]
    return list(grouped.values())



class Ado:
    """Read-only ADO client: an az token first, then the git credential helper."""

    def __init__(self, cfg: dict):
        self.org = cfg["org"]
        self.wi_project = cfg.get("work_item_project")
        self.cfg = cfg
        self.header: tuple[str, str] | None = None
        self.identity: str | None = None
        self.status = "disabled"
        self.detail = "not attempted"

    def connect(self) -> bool:
        # connectionData answers only on 7.1-preview.1; the stable 7.1 route returns 400.
        probe = (f"https://dev.azure.com/{self.org}/_apis/connectionData"
                 f"?connectOptions=none&api-version=7.1-preview.1")
        for name, header in self._candidates():
            self.header = header
            code, data = self._get(probe)
            if code == 200 and data:
                self.identity = ((data.get("authenticatedUser") or {}).get("id")) or None
                self.status = "ok"
                self.detail = f"authenticated via {name}"
                return True
        self.header, self.status = None, "degraded"
        self.detail = "no working ADO credential (az token and git credential both rejected)"
        return False

    def _candidates(self):
        resource = self.cfg.get("ado_resource_id", "499b84ac-1321-427f-aa17-267ca6975798")
        env = dict(os.environ)
        if self.cfg.get("az_config_dir"):
            env["AZURE_CONFIG_DIR"] = os.path.expanduser(self.cfg["az_config_dir"])
        try:
            proc = subprocess.run(
                ["az", "account", "get-access-token", "--resource", resource,
                 "--query", "accessToken", "-o", "tsv"],
                capture_output=True, text=True, timeout=60, check=False, env=env,
            )
            token = proc.stdout.strip()
            if token and len(token) > 100:
                yield "az access token", ("Authorization", f"Bearer {token}")
        except (subprocess.TimeoutExpired, OSError):
            pass

        query = f"protocol=https\nhost=dev.azure.com\npath={self.org}\n\n"
        try:
            proc = subprocess.run(
                ["git", "credential", "fill"], input=query,
                capture_output=True, text=True, timeout=30, check=False, env=QUIET_GIT,
            )
            secret = ""
            for line in proc.stdout.splitlines():
                if line.startswith("password="):
                    secret = line[len("password="):]
            if secret:
                basic = base64.b64encode(f":{secret}".encode()).decode()
                yield "git credential (basic)", ("Authorization", f"Basic {basic}")
                yield "git credential (bearer)", ("Authorization", f"Bearer {secret}")
        except (subprocess.TimeoutExpired, OSError):
            pass

    def _get(self, url: str) -> tuple[int, dict | None]:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        if self.header:
            req.add_header(*self.header)
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                body = resp.read().decode("utf-8", "replace")
                if not body.strip():
                    return resp.status, None
                return resp.status, json.loads(body)
        except urllib.error.HTTPError as err:
            return err.code, None
        except (urllib.error.URLError, json.JSONDecodeError, OSError):
            return 0, None

    def work_items(self, ids: list[int]) -> dict:
        out: dict[str, dict] = {}
        if not (self.header and ids):
            return out
        fields = "System.Id,System.Title,System.WorkItemType,System.State,System.Parent"
        for i in range(0, len(ids), 150):
            batch = ",".join(str(x) for x in ids[i:i + 150])
            url = (f"https://dev.azure.com/{self.org}/_apis/wit/workitems"
                   f"?ids={batch}&fields={fields}&errorPolicy=omit&api-version=7.1")
            code, data = self._get(url)
            if code != 200 or not data:
                continue
            for item in data.get("value") or []:
                if not item:
                    continue
                fld = item.get("fields") or {}
                out[str(item.get("id"))] = {
                    "title": fld.get("System.Title"),
                    "type": fld.get("System.WorkItemType"),
                    "state": fld.get("System.State"),
                }
        return out

    def pull_requests(self, repos: list[dict], emails: list[str],
                      start: date, end: date) -> list[dict]:
        """PRs the person created or closed inside the window, per touched repo."""
        if not self.header:
            return []
        wanted = {e.lower() for e in emails}
        min_time = start.isoformat()
        max_time = (end + timedelta(days=1)).isoformat()
        found: dict[int, dict] = {}

        for repo in repos:
            if not (repo.get("ado_org") and repo.get("ado_project")):
                continue
            project = urllib.parse.quote(repo["ado_project"])
            name = urllib.parse.quote(repo["name"])
            for range_type, stamp, event in (
                ("created", "creationDate", "opened"),
                ("closed", "closedDate", "closed"),
            ):
                url = (f"https://dev.azure.com/{repo['ado_org']}/{project}/_apis/git/"
                       f"repositories/{name}/pullrequests"
                       f"?searchCriteria.status=all"
                       f"&searchCriteria.queryTimeRangeType={range_type}"
                       f"&searchCriteria.minTime={min_time}"
                       f"&searchCriteria.maxTime={max_time}"
                       f"&$top=100&api-version=7.1")
                if self.identity:
                    url += f"&searchCriteria.creatorId={self.identity}"
                code, data = self._get(url)
                if code != 200 or not data:
                    continue
                for pr in data.get("value") or []:
                    created_by = ((pr.get("createdBy") or {}).get("uniqueName") or "").lower()
                    if not self.identity and created_by not in wanted:
                        continue
                    raw = pr.get(stamp)
                    if not raw:
                        continue
                    try:
                        when = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()
                    except ValueError:
                        continue
                    if not (start <= when.date() <= end):
                        continue
                    pr_id = pr.get("pullRequestId")
                    entry = found.get(pr_id)
                    if entry is None:
                        found[pr_id] = {
                            "id": pr_id,
                            "repo": repo["name"],
                            "title": (pr.get("title") or "")[:160],
                            "target": (pr.get("targetRefName") or "").replace("refs/heads/", ""),
                            "status": pr.get("status"),
                            "events": [event],
                            "date": when.date().isoformat(),
                            "time": when.strftime("%H:%M"),
                            "work_items": parse_work_items(pr.get("title") or ""),
                        }
                    else:
                        if event not in entry["events"]:
                            entry["events"].append(event)
                        if event == "closed":
                            entry["date"] = when.date().isoformat()
                            entry["time"] = when.strftime("%H:%M")
        return list(found.values())



def claude_sessions(start: date, end: date, work_repos: set[str], markers: list[str]) -> dict[str, list[dict]]:
    """Per-day Claude Code activity grouped by project path."""
    if not os.path.exists(HISTORY_PATH):
        return {}

    buckets: dict[tuple[str, str], dict] = {}
    with open(HISTORY_PATH, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            stamp = row.get("timestamp")
            project = row.get("project") or ""
            if not stamp or not project:
                continue
            try:
                when = datetime.fromtimestamp(int(stamp) / 1000)
            except (TypeError, ValueError, OSError):
                continue
            day = when.date()
            if not (start <= day <= end):
                continue

            key = (day.isoformat(), project)
            repo_name = os.path.basename(os.path.normpath(project))
            entry = buckets.setdefault(key, {
                "project": project,
                "repo": repo_name,
                "work_repo": repo_name in work_repos or any(m in project for m in markers),
                "prompts": 0,
                "first": when.strftime("%H:%M"),
                "last": when.strftime("%H:%M"),
                "sessions": set(),
                "samples": [],
            })
            entry["prompts"] += 1
            entry["last"] = when.strftime("%H:%M")
            if row.get("sessionId"):
                entry["sessions"].add(row["sessionId"])

            text = (row.get("display") or "").strip().replace("\n", " ")
            if len(text) >= 30 and not text.startswith("/") and len(entry["samples"]) < 3:
                entry["samples"].append(text[:150])

    per_day: dict[str, list[dict]] = defaultdict(list)
    for (day, _), entry in buckets.items():
        entry["session_count"] = len(entry.pop("sessions"))
        per_day[day].append(entry)
    for day in per_day:
        per_day[day].sort(key=lambda e: e["prompts"], reverse=True)
    return per_day



def day_weight(commits: list[dict], prs: list[dict], sessions: list[dict]) -> float:
    weight = 0.0
    for commit in commits:
        churn = commit["insertions"] + commit["deletions"]
        weight += 1.0 + min(churn / 200.0, 3.0)
    weight += 0.5 * len(prs)
    weight += min(sum(s["prompts"] for s in sessions) * 0.05, 4.0)
    return round(weight, 2)


def build(args) -> dict:
    cfg = load_config()
    start, end, label = resolve_range(args)
    emails = cfg["git"]["author_emails"]

    paths = find_repos(cfg["git"]["scan_roots"], cfg["git"].get("scan_depth", 2))

    def scan(path: str) -> tuple[dict, list[dict]]:
        repo = repo_identity(path)
        return repo, git_commits(repo, emails, start, end)

    with ThreadPoolExecutor(max_workers=12) as pool:
        scanned = list(pool.map(scan, paths))

    repos = [repo for repo, _ in scanned]
    commits_by_day: dict[str, list[dict]] = defaultdict(list)
    touched: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    for repo, commits in scanned:
        for commit in commits:
            key = (commit["repo"], commit["sha"])
            if key in seen:
                continue
            seen.add(key)
            commits_by_day[commit["date"]].append(commit)
            touched.setdefault(repo["name"], repo)

    ado = Ado(cfg["ado"]) if cfg.get("ado") else None
    prs_by_day: dict[str, list[dict]] = defaultdict(list)
    work_items: dict[str, dict] = {}
    if ado is None:
        ado_status = {"status": "off", "detail": "no ado section in the config"}
    elif not args.no_ado:
        ado.connect()
        if ado.status == "ok":
            for pr in ado.pull_requests(list(touched.values()), emails, start, end):
                prs_by_day[pr["date"]].append(pr)
            ids = sorted({
                wid
                for bucket in list(commits_by_day.values()) + list(prs_by_day.values())
                for item in bucket
                for wid in item["work_items"]
            })
            work_items = ado.work_items(ids)
    else:
        ado.detail = "skipped (--no-ado)"
    if ado is not None:
        ado_status = {"status": ado.status, "detail": ado.detail}

    work_repos = set(cfg.get("repo_project_map", {})) | set(touched)
    sessions_by_day = claude_sessions(start, end, work_repos, cfg["git"].get("work_path_markers", []))

    days = []
    cursor = start
    while cursor <= end:
        key = cursor.isoformat()
        commits = sorted(commits_by_day.get(key, []), key=lambda c: c["time"])
        prs = sorted(prs_by_day.get(key, []), key=lambda p: p["time"])
        sessions = sessions_by_day.get(key, [])
        days.append({
            "date": key,
            "weekday": cursor.strftime("%a"),
            "is_weekend": cursor.weekday() >= 5,
            "weight": day_weight(commits, prs, sessions),
            "work_items": sorted({
                wid for item in commits + prs for wid in item["work_items"]
            }),
            "commits": commits,
            "prs": prs,
            "sessions": sessions,
        })
        cursor += timedelta(days=1)

    return {
        "range": {"from": start.isoformat(), "to": end.isoformat(), "label": label},
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "author_emails": emails,
        "repos_scanned": len(repos),
        "repos_touched": sorted(touched),
        "ado": ado_status,
        "work_items": work_items,
        "week_rules": cfg["week"],
        "days": days,
    }


def summarise(data: dict) -> str:
    lines = [
        f"Week {data['range']['from']} -> {data['range']['to']}  ({data['range']['label']})",
        f"ADO: {data['ado']['status']} - {data['ado']['detail']}",
        f"Repos scanned: {data['repos_scanned']}  touched: {', '.join(data['repos_touched']) or '-'}",
        "",
    ]
    for day in data["days"]:
        if day["is_weekend"] and not (day["commits"] or day["prs"] or day["sessions"]):
            continue
        lines.append(
            f"{day['weekday']} {day['date']}  weight={day['weight']}  "
            f"commits={len(day['commits'])} prs={len(day['prs'])} "
            f"items={day['work_items'] or '-'}"
        )
        for commit in day["commits"]:
            copies = f" x{commit['copies']}" if commit.get("copies", 1) > 1 else ""
            lines.append(f"    [{commit['time']}] {commit['repo']}{copies}: {commit['subject']}"
                         f"  (+{commit['insertions']}/-{commit['deletions']})")
        for pr in day["prs"]:
            events = "/".join(pr.get("events") or [])
            lines.append(f"    PR {pr['id']} {events} -> {pr['target']}: {pr['title']}")
        for session in day["sessions"]:
            tag = "" if session.get("work_repo") else " (personal)"
            lines.append(f"    claude {session['repo']}{tag}: {session['prompts']} prompts "
                         f"{session['first']}-{session['last']}")
        if not (day["commits"] or day["prs"] or day["sessions"]):
            lines.append("    NO EVIDENCE")
        lines.append("")
    for wid, item in sorted(data["work_items"].items()):
        lines.append(f"  [{wid}] {item['type']}: {item['title']} ({item['state']})")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week", help="this | last | YYYY-MM-DD")
    parser.add_argument("--from", dest="from_date", help="inclusive start YYYY-MM-DD")
    parser.add_argument("--to", dest="to_date", help="inclusive end YYYY-MM-DD")
    parser.add_argument("--no-ado", action="store_true", help="skip Azure DevOps lookups")
    parser.add_argument("--summary", action="store_true", help="human-readable output")
    args = parser.parse_args()

    data = build(args)
    if args.summary:
        print(summarise(data))
    else:
        json.dump(data, sys.stdout, indent=1)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
