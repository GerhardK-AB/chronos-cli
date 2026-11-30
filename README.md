# chronos

A small command-line client for [Chronos](https://chronos.agilebridge.co.za), the Agile Bridge timesheet system. It lets you, or an AI agent that you run, read and write your own timesheet entries until Chronos has an official API or MCP server.

To have Claude Code fill in your timesheet in Harvest and Chronos, install the **do-my-timesheet** plugin from this repo:

```
/plugin install do-my-timesheet --marketplace GerhardK-AB/chronos-cli
```

See [plugins/do-my-timesheet](plugins/do-my-timesheet/README.md) for what it needs and how it protects you.

> **Not an official Agile Bridge tool.** It uses the same private API as the Chronos web app, as the signed-in user, with that user's permissions. A Chronos release can change that API and break this tool without notice.

## Requirements

- macOS or Linux. Windows is not supported.
- Google Chrome (or Chromium on Linux).
- Go 1.27 or newer, to install from source.
- A Chronos account that signs in with the Agile Bridge Microsoft account.

## Install

```bash
go install github.com/GerhardK-AB/chronos-cli/cmd/chronos@latest
chronos --version
```

The Go checksum database verifies the download. The binary goes to `$(go env GOPATH)/bin`.

## Sign in

```bash
chronos login
```

A small Chrome window opens on the Chronos sign-in. Click the Microsoft button and sign in as usual, with MFA if Microsoft asks for it. The window closes when Chronos accepts the sign-in.

Chronos has no API tokens, and the Microsoft sign-in completes on the Chronos server. Thus the tool must use a real browser and keep the Chronos session cookie. See [Security](#security) for where it keeps what.

When the session expires, the next command signs in again without a window, through the same Chrome profile. If Microsoft asks for MFA again, the command fails with exit code `3`. Then run `chronos login` again.

## Use

```bash
chronos status                      # the signed-in user
chronos projects                    # projects you can book to, with their IDs
chronos tasks                       # tasks, with their project IDs
chronos entries --week 2026-11-30   # Monday to Sunday of the week that holds the date
chronos add --dry-run < week.json   # check entries, send nothing (works offline)
chronos add < week.json             # create entries
chronos update <entry-id> < patch.json
chronos rm <entry-id>
chronos week 2026-11-30             # the week and its status
chronos submit --confirm 2026-11-30 # submit the week for approval
chronos ghosts --week 2026-11-30    # calendar meeting suggestions
chronos api GET /settings           # any other route below /api/v1 (writes need --write)
chronos --env uat status            # the UAT site (or CHRONOS_ENV=uat)
chronos logout                      # end the session and delete everything stored
```

`add` reads one JSON object or an array:

```json
[{"projectId": "…", "taskId": "…", "date": "2026-11-30", "hours": 1.5,
  "notes": "Daily Stand-Up", "workLocation": "Client Office"}]
```

- `notes` and `workLocation` are required. `workLocation` is `AB Office`, `Client Office` or `Home Office`.
- Give `hours` or `durationSeconds`, not both.
- `add` skips an entry when an entry with the same date, project, task, duration and notes is already in Chronos, so running the same file again does not double-book. `--allow-duplicates` turns this check off.
- `add` refuses entries dated after today (`--allow-future` to book ahead, for example leave) and days that would have more than 16 hours with the entries already in Chronos (`--allow-long-day`).
- `add` stops at the first failed entry and prints which entries it sent. Fix that entry and send only the rest.

Output is JSON on stdout, errors are JSON on stderr. Exit codes: `0` ok, `1` error, `2` usage, `3` sign-in needed.

## Use with an AI agent

The tool is made for agents: JSON output, clear exit codes, and a dry run. Before you give it to an agent, know this:

- The agent acts as you, with all your Chronos permissions. `chronos api` can call any route that the web app can, but needs `--write` for anything other than `GET`.
- Have the agent show you the entries and run `add --dry-run` before it writes, and approve the write yourself.
- `submit` needs `--confirm`. Do not let an agent submit without your approval: a submitted week needs an approver to send it back.
- With Claude Code, use the [do-my-timesheet](plugins/do-my-timesheet/README.md) plugin. Its hook makes Claude Code ask you before every write to Chronos or Harvest, also in auto mode.

## Security

What the tool stores, and where:

| What | Where | Protection |
|---|---|---|
| Chronos session cookie (`__Host-Chronos.Auth`) | Keychain item, service `chronos-cli`, account `live` / `uat` (Linux: Secret Service) | Encrypted by the login keychain |
| Microsoft sign-in of the tool's Chrome profile | `~/Library/Application Support/chronos-cli/browser-<env>` (Linux: `~/.config/chronos-cli/browser-<env>`), mode `0700` | Encrypted by Chrome with its own Keychain key, like your normal Chrome profile |

What it does not do:

- It never sees or stores your Microsoft password or MFA codes. You type them into Microsoft's own page.
- It sends the cookie only to the Chronos host of the chosen environment, over HTTPS, and it does not follow redirects.
- It sends no telemetry and talks to no other service.

Limits you should know:

- The Keychain item is written through `/usr/bin/security`, so macOS lets any program that runs as you read it without a prompt. The Chrome profile has the same exposure: a program that runs as you can start Chrome with it. The protection boundary is your user account. Do not run untrusted programs as the user that uses this tool.
- The Chrome profile keeps you signed in to Microsoft for that profile only. `chronos logout` deletes it.

To remove everything:

```bash
chronos logout                   # live
chronos --env uat logout         # UAT, if you used it
rm "$(go env GOPATH)/bin/chronos"
```

`logout` ends the session on the Chronos server, deletes the Keychain item and deletes the Chrome profile.

Found a security problem? See [SECURITY.md](SECURITY.md).

## Development

```bash
go test -race ./...
go build -o chronos ./cmd/chronos
```

Plugin tests: `python3 -m unittest discover -s plugins/do-my-timesheet/tests`.

`main` is protected: changes go through a pull request, and CI (tests on macOS and Linux, `govulncheck`, builds for darwin and linux on arm64 and amd64, and the plugin tests) must pass.
