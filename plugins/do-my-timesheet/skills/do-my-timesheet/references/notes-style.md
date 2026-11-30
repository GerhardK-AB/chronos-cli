# Note style

The same note goes to Harvest and Chronos. A client reads it in a report, so it must say what
was built or done, in a way they recognise. The examples below are invented. When the person
has their own examples in `~/.config/do-my-timesheet/notes-style.md`, follow those instead.

## Shape

```
[<workItemId>] <what changed>; <secondary detail>; <pull requests or environment merges>
```

- Start with the work item in square brackets. Put several items on one entry only when they
  belong together; otherwise make separate entries.
- Separate parts with `;` or an em dash `—`.
- About 80–180 characters. One line. No full stop at the end.
- Name the real thing: entity, endpoint, migration, component, setting.
- Give pull request numbers when the day promoted or merged work:
  `dev/staging PRs 501/502`, `dev/uat/prod merges (PRs 610/611/612)`.
- No filler: never "worked on", "various", "general development", "continued with".
- Plain text: no Markdown, no bullets.
- Work with no work item drops the bracket prefix.

## Examples

```
[1234] Invoice export — CSV writer with paging and a 10k row cap; export endpoint + permission check; dev/staging PRs 501/502
[1240] Rate limiting on the public API — per-client token bucket, 429 with Retry-After; load test against staging
[1251] Fix duplicate order emails — idempotency key on the order-created consumer; replayed the failed queue on uat
[1262] Customer search 504 — covering index on (tenant, last_name), query split into two round trips; migration prepared
[1270] Production release — merged to main 17:40, smoke tests and log checks until 20:15 (PR 640)
Data fix for 37 orphaned invoices on production — script, dry run, run and verification with finance
```

## From evidence to a note

Commit subjects are raw material. Synthesise.

Evidence for one day, work item 1234:

```
[1234] feat(export): CSV writer for invoices                   (+640/-3)
[1234] feat(export): paging + 10k cap                          (+120/-20)
[1234] fix(auth): export needs invoices.read                   (+12/-2)
PR 501 opened/closed -> development
PR 502 opened/closed -> staging
work item 1234 = "Finance can export invoices" (User Story)
```

Becomes:

```
[1234] Invoice export — CSV writer with paging and a 10k row cap; export endpoint + permission check; dev/staging PRs 501/502
```

Not a commit dump:

```
feat(export): CSV writer for invoices, feat(export): paging + 10k cap, fix(auth): export needs invoices.read
```

Drop conventional-commit prefixes (`feat:`, `fix(scope):`). Keep the substance.

## Promotion copies

A commit marked `x3` by the collector is one change promoted across three branches. It is one
piece of work: mention the promotion, do not count it three times.
