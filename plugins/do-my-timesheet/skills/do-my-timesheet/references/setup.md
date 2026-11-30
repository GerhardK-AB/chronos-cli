# First-run setup

Run this when `config.py check` reports no config or problems. It builds the person's own
`~/.config/do-my-timesheet/config.json`. Tell the person what you are doing at each step,
show the finished mapping, and write the file only after they approve it. Never copy ids from
another person's config or from the examples: every id comes from the person's own Harvest
and Chronos.

## 1. The Chronos CLI

```bash
command -v chronos || ls "$(go env GOPATH)/bin/chronos"
```

If it is missing, ask before you install it:

```bash
go install github.com/GerhardK-AB/chronos-cli/cmd/chronos@latest
```

It needs Go 1.27 or newer and Google Chrome. Use the full path of the binary as
`chronos.cli` when `chronos` is not on `PATH`.

```bash
<cli> status
```

Exit code 3 means signed out: ask the person to run `! <cli> login` and sign in with Microsoft
in the window that opens. `status` gives `displayName`, `email` and `weeklyTargetSeconds`.

## 2. Harvest

Call `list_time_entries` for the last 120 days. From the entries, collect:

- every `project_id` → `project_name` the person logged to (`harvest.projects`);
- the task ids named `Development`, `Meetings` and `DevOps` (`harvest.tasks`);
- the leave project and the task ids named `Normal leave`, `Sick leave` and `Public holiday`
  (`harvest.leave`).

When a task or leave type never appears in the history, find it with `list_projects` and
`list_project_assignments(project_id, assignment_type: "tasks")`. Ask the person to remove
projects that ended.

## 3. Chronos

```bash
<cli> projects      # each project has id, code, name and tasks[{id, name}]
```

For each Harvest project, find the Chronos project with the same code, else the same name.
Take its `Development`, `Meetings` and `DevOps` task ids (`DevOps` may not exist). Show the
person every pair, and ask about each project you could not match. Find the leave tasks
(`Normal leave`, `Sick leave`, `Public holiday`) in the Chronos operations project.

## 4. Evidence sources

- `git.author_emails`: `git config --global user.email`, the Chronos email, and any other
  address the person commits with. Check with
  `git -C <repo> log -20 --format=%ae` in a few of their repos.
- `git.scan_roots`: the folders that hold their work repos (for example `~/Development`).
  Ask; do not scan the whole home folder.
- `ado`: when their repos have `dev.azure.com/<org>/` remotes, propose
  `{"org": "<org>", "work_item_project": "<project>"}`. Leave the section out when they do not
  use Azure DevOps.
- `meetings.subject_project_map`: from the Harvest history, take each Meetings entry's note and
  project, and propose short subject keywords → project. Keep it short; the skill asks about
  subjects that match nothing.

## 5. Habits

Ask with one `AskUserQuestion` call:

- Where they work on most days (`chronos.usual_location`).
- Any weekday that often differs (`chronos.ask_separately`, for example `["Friday"]`).
- Their week: propose `target_hours` from `weeklyTargetSeconds / 3600`, a day range around
  `target_hours / 5` (for example 7.5–8.5 for 40h), and confirm.

## 6. Write and check

Start from `references/example-config.json`, fill in the values, write the file, then:

```bash
chmod 700 ~/.config/do-my-timesheet && chmod 600 ~/.config/do-my-timesheet/config.json
python3 <skill dir>/scripts/config.py check
```

Fix every problem it lists. Optionally copy 8–12 good notes from the person's Harvest history
into `~/.config/do-my-timesheet/notes-style.md` as their own examples.
