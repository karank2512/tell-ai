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
   `health.json`, whatever the age of the files. A start date without a pause is a configuration
   error, so a leftover variable cannot sit unnoticed.
2. **Age is evaluated where the reading happens.** `tell-mcp` compares `generated_at` in
   `health.json` with its own clock on every call. On a page, an inline script does the same.
   Both use the health page's existing threshold: older than 24 hours is stale, exactly 24 hours
   is not.
3. **The words are safe without either.** With scripts off and no pause declared, each page names
   the absolute time it was generated and says it does not update itself. Sentences about a
   window name the window's end.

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
archive, and each one is headed by its own dates. The next normal publish overwrites every stamped
file.

**`tell-mcp` results become envelopes.** `docs/SPEC.md` section 10 gives `in_market` as a bare
list of rows. A bare list cannot say when it is from, and an empty one reads as "nobody is in
market". `in_market` now returns `{watchlist, as_of, snapshot, filters, accounts,
not_in_market}` and `coverage` returns `{snapshot, domains}`. The rows inside keep every key they
had; `in_market` rows gain `as_of` and `coverage` rows gain `missing`. `not_in_market` lists
every account on the watchlist that was left out, with the reason. `explain` and `events` gain a
`snapshot` key. The tool names, the prompt and every input schema are unchanged.

## Consequences

- An agent or script that iterated over the `in_market` or `coverage` result directly must read
  `accounts` or `domains` instead. `tell-mcp` is at 0.x and the change is in the changelog.
- An archived weekly edition keeps its status block, so a reader sees the stale warning on it even
  while collection runs. That is accurate for an archive.
- A page rendered while paused carries no script. Stamping it `active` restores the words but not
  the script; the next publish restores both.
- `tell-mcp` reads one more small file per call. When that file is missing or unreadable the tool
  still answers and falls back to the data's own `as_of` date, calling it current only on that day.
- The FastAPI service, when deployed, computes company data on request while `health.json` stays
  static, so `snapshot` would describe the static site. That needs revisiting before deployment.
