# chronos

A small command-line client for [Chronos](https://chronos.agilebridge.co.za), the Agile Bridge timesheet system. It exists so that an agent can read and write timesheet entries until Chronos has an official MCP server.

## Sign-in

Chronos has no API tokens. The browser authenticates with a session cookie, and the Microsoft sign-in completes on the Chronos server. `chronos login` therefore opens a Chrome window with a profile that only this tool uses (`~/Library/Application Support/chronos-cli/profile-<env>`). You sign in with Microsoft one time. The tool keeps the Chronos cookies in the macOS Keychain (service `chronos-cli`, account `live` or `uat`).

When the API returns `401`, the tool opens the same profile again with no window. Microsoft still knows the profile, so the tool gets a new cookie without your help. If Microsoft asks for MFA again, the silent sign-in fails with exit code `3`. Then run `chronos login` again.

Google Chrome must be installed.

## Use

```bash
go build -o chronos .
./chronos login                       # one time
./chronos status                      # the signed-in user
./chronos projects                    # projects and their IDs
./chronos tasks
./chronos entries --week 2026-11-30   # Monday to Sunday of that week
echo '[{"projectId":"…","taskId":"…","date":"2026-11-30","hours":1.5,"notes":"Daily Stand-Up","workLocation":"…"}]' \
  | ./chronos add --dry-run           # check the payload, send nothing
./chronos rm <entry-id>
./chronos week 2026-11-30             # the week and its status
./chronos submit 2026-11-30           # submit the week
./chronos ghosts --week 2026-11-30    # calendar meeting suggestions
./chronos api GET /settings           # any other route below /api/v1
./chronos --env uat status            # the UAT site
```

Output is JSON on stdout, errors are JSON on stderr. Exit codes: `0` ok, `1` error, `2` usage, `3` sign-in needed.

`add` reads one object or an array. It stops at the first failed entry and reports which entries it sent. Each write carries an `Idempotency-Key`, as the web app does.
