# do-my-timesheet

A Claude Code plugin for Agile Bridge employees. It drafts your week's timesheet from your own
work, shows you the draft, and after you approve it logs the same entries to Harvest and to
Chronos.

> Not an official Agile Bridge tool. It acts as you, with your Harvest and Chronos permissions.

## What it does

1. Reads the evidence of your week: git commits in your work repos, Azure DevOps pull requests
   and work items (optional), Outlook meetings (optional), and your Claude Code session history.
2. Reads what Harvest and Chronos already have, and leaves logged days alone.
3. Drafts the week: entries per day with project, task, hours, a note and, for Chronos, the work
   location that you choose.
4. Logs the approved entries to Harvest, then Chronos, and prints the verified totals of both.
5. Submits the Chronos week only when you ask for it.

## Requirements

- Claude Code.
- The `chronos` CLI from this repo (see the [main README](../../README.md)): Go 1.27+, Google
  Chrome, macOS or Linux.
- The Harvest MCP server:
  ```bash
  claude mcp add --transport http --scope user harvest https://api.harvestapp.com/mcp
  ```
  Then run `/mcp` in Claude Code and sign in to Harvest.
- Optional: the claude.ai Microsoft 365 connector, for meetings. Without it, the skill asks you
  for the week's meetings.
- Optional: Azure DevOps access through `az login` or a git credential for `dev.azure.com`, for
  work item titles and pull requests.

## Install

In Claude Code:

```
/plugin install do-my-timesheet --marketplace GerhardK-AB/chronos-cli
```

On Claude Code older than 2.1.275, use two steps:

```
/plugin marketplace add GerhardK-AB/chronos-cli
/plugin install do-my-timesheet@chronos-cli
```

Then ask: "do my timesheet for last week", or run `/do-my-timesheet:do-my-timesheet last`.

The first run sets you up: it finds your Harvest and Chronos projects, matches them, asks
where you usually work and which folders hold your repos, and saves the result to
`~/.config/do-my-timesheet/config.json` after you approve it.

## Checks that protect you

| Check | Where |
|---|---|
| Nothing is logged before you approve the draft | the skill |
| After you approve the draft, one prompt shows the whole week with per-day totals. Harvest `log_time` and `chronos add` calls that match it go through for 3 hours; each approved entry is used once | the plugin's `PreToolUse` hook and `approvals.py` |
| Every other write asks you first, also in auto mode: changed entries, `chronos add` with `--allow-*` or inside a longer command, `update`, `rm`, `submit`, `api` writes, and Harvest `update_time_entry`, `delete_time_entry` and timers | the hook |
| A change to the approval record (`approved-writes.json`) asks you first | the hook |
| In `bypassPermissions` or `dontAsk` mode, where no prompt can appear, those writes are refused | the hook |
| `chronos add` skips entries that are already in Chronos | the CLI |
| `chronos add` refuses dates after today and days over 16 hours, unless you allow them | the CLI |
| `chronos submit` needs `--confirm`; `chronos api` needs `--write` for anything but `GET` | the CLI |
| A day that already has entries is never changed | the skill |

The hook protects you from mistakes by the agent. It does not protect you from a program that
you run yourself: see the security section of the main README.

## What it reads and stores

- Reads: your git history under the folders you choose, `~/.claude/history.jsonl`, your Harvest
  and Chronos entries, your calendar (through the connector), and Azure DevOps (when set up).
- Sends: only the approved entries, to Harvest and Chronos. Nothing else leaves your machine.
- Stores: `~/.config/do-my-timesheet/config.json` (your project mapping and habits),
  `workitem-projects.json` (work item → project answers), `approved-writes.json` (the week you
  last approved, valid for 3 hours) and, if you want, `notes-style.md` (your own example notes).

## Update and remove

Updates arrive with `/plugin marketplace update chronos-cli`, or turn on auto-update for the
marketplace in `/plugin`.

```
/plugin uninstall do-my-timesheet@chronos-cli
```

Then delete `~/.config/do-my-timesheet/`, and run `chronos logout` to remove the Chronos session.
