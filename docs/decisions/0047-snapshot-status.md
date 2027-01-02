# 0047. Snapshot status on the site and in tell-mcp

- Status: proposed
- Date: 2027-01-02

## Context

The site and the static API are files. They are produced at one moment and read at any later
one. Several sentences were true only at the moment they were written: the health page said
"All sources that run have succeeded in the last 24 hours" with no date attached, the home page
said "This week's top movers", and `tell-mcp` told agents the data refreshes a few times a day.
When scheduled collection stops, nothing rewrites those files, so they keep saying it.

A reader, human or agent, must never have to infer whether the data is current.

## Decision

A page or a tool result produced at time T must still be true when it is read later. Three
layers do this, strongest first.

1. **A declared pause wins.** `TELL_COLLECTION_STATUS=paused` (with an optional
   `TELL_COLLECTION_PAUSED_SINCE`) puts "Collection is paused" on every page and in
   `health.json`, whatever the age of the files. The weekly page says it in the past tense (see
   below). A start date without a pause is a configuration error, so a leftover variable cannot
   sit unnoticed.
2. **Age is evaluated where the reading happens.** `tell-mcp` compares `generated_at` in
   `health.json` with its own clock on every call. On a page, an inline script does the same.
   Both use the health page's existing threshold: older than 24 hours is stale, exactly 24 hours
   is not. Pages record the time to the millisecond, which is what a browser's clock resolves, so
   the script and the Python rule agree at the boundary.
3. **The words are safe without either.** With scripts off and no pause declared, each page names
   the absolute time it was generated and says it does not update itself. Sentences about a
   window name the window's end.

**In `tell-mcp` the older date decides.** `tell publish health` rewrites `health.json` without
touching the account and watchlist files, so a recent `generated_at` says nothing about the data
beside it. A result is therefore `stale` when either the build is more than 24 hours old or the
payload's own `as_of` day is too old. `as_of` is a date, so it counts as covering its whole UTC day:
it is too old when that day ended 24 hours ago or earlier, that is, when `as_of` is before the date
of (now minus 24 hours). Data from 2026-10-06 built at 23:00 UTC is still `current` at 18:00 UTC on
2026-10-07, and is `stale` from 2026-10-08 00:00 UTC whatever `health.json` says. A build whose
`as_of` is its own day is never called stale early by this, because its first 24 hours end before
then. The notice says that the health report is the newer of the two.

**A weekly page is worded for the archive.** Every other page is rendered again by the next
publish, so its "Collection is paused" goes when the pause does. A weekly page is rendered only
while its edition is the current one. After that it is an archive that no publish rewrites, and a
present-tense pause would stay on it for good. Its block reads "Historical weekly snapshot generated
T. Collection was paused when this page was labelled (since D); nothing on this page is current.",
which is as true after collection resumes as before. The operator's note is left off it, because a
free sentence about the pause cannot be relied on to stay true.

Precedence is `demo`, `paused`, `stale`, `current`
(`tell.publish.status.snapshot_state`). `demo` is not a setting; only synthetic data declares it.

**Two optional fields in the v0 contract.** `health.json` gains `collection`
(`{status, since?, note?}`) and the company object gains `sources.coverage_note`, which was
computed but not published: `unsupported:workday` or `dead:lever:acme` used to collapse into
`ats: "no_board"`, which reads as "no hiring" when the truth is "hiring is unknown". Neither is
required, so every file published before this change still validates.

**An inline script on the site.** It is the site's first. A static page cannot know its own age,
and a server that could is ruled out. The script reads two attributes and the clock, makes no
request and writes with `textContent`. With scripts disabled the third layer still holds.

**A stamp command without a database.** `tell publish stamp --out DIR --status paused|active`
labels a tree that is already on disk: `health.json`, `health.html`, `index.html`,
`form-d-filings.html`, the account pages and the current weekly page. It is the only way to label a
published snapshot while the publisher is off. Archived weekly pages are left alone: they are the
archive, and each one is headed by its own dates. The next active publish overwrites
`index.html`, `health.html`, `form-d-filings.html`, the account pages and the current week's page. A
stamped weekly page whose week has passed by then stays as it was labelled, in the past tense.
On a page published before this change the stamp only adds the block at the top: the copy below it
is untouched until the page is next published. Such a page does not record when it was generated,
and `health.json` may have been rewritten since, so the block says that the time was not recorded
and gives the `health.json` time only as the health report's.

**`tell-mcp` results become envelopes.** `docs/SPEC.md` section 10 gives `in_market` as a bare
list of rows. A bare list cannot say when it is from, and an empty one reads as "nobody is in
market". `in_market` now returns `{watchlist, as_of, snapshot, filters, accounts,
not_in_market}` and `coverage` returns `{snapshot, domains}`. The rows inside keep every key they
had; `in_market` rows gain `as_of` and `coverage` rows gain `missing`. `not_in_market` lists
every account on the watchlist that was left out, with the reason. `explain` and `events` gain a
`snapshot` key. So every read tool result (`in_market`, `explain`, `events`, `coverage`) carries
`snapshot`; `watch_accounts` reads no data and keeps only its own top-level `status`. The tool
names, the prompt and every input schema are unchanged.

## Consequences

- An agent or script that iterated over the `in_market` or `coverage` result directly must read
  `accounts` or `domains` instead. `tell-mcp` is at 0.x and the change is in the changelog.
- An archived weekly edition keeps its status block, so a reader sees the stale warning on it even
  while collection runs. That is accurate for an archive.
- A page rendered while paused carries no script. Stamping it `active` restores the words but not
  the script; the next publish restores both.
- A domain tell does not monitor has no file and so no `as_of`. The `snapshot` of that answer can
  only describe `health.json`, and says so by leaving `as_of` null.
- `tell-mcp` reads one more small file per call. When that file is missing or unreadable the tool
  still answers and falls back to the data's own `as_of` date, calling it current only on that day.
- The FastAPI service, when deployed, computes company data on request while `health.json` stays
  static, so `snapshot` would describe the static site. That needs revisiting before deployment.
