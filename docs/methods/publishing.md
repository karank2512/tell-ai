# Method: publishing (tell-data, site, static API, Slack, CSV, weekly, health)

Spec: `docs/SPEC.md` section 9 (outputs), section 12 ("Run-health in production", the
Publish test family), section 11 (the daily `tell-data` commit), section 14 (Pages limits).
Code: `tell/publish/`. Tests: `tests/test_publish.py`, `tests/publish/`. Decisions beyond
the spec's wording: `docs/decisions/0022-public-watchlists.md`,
`docs/decisions/0023-publishing-interpretations.md`,
`docs/decisions/0042-rounds-filed-not-announced.md` (the Form D cohort),
`docs/decisions/0044-public-site-form-d-digest-and-opt-out.md` (the Form D filings page, the
opt-out).

## 1. Layout of `tell-data`

```
tell-data/
  events/2026/10/06.jsonl                                    # append-only, system of record
  postings/snapshots/2026-10-06/{vendor}-{identifier}.json   # 90-day retention
  site/                                                      # GitHub Pages root
    index.html  health.html  style.css
    form-d-filings.html                                      # the current edition's Form D filings (5a)
    companies/{domain}.html
    weekly/{ISO-week}.html
    api/v0/companies/{domain}.json
    api/v0/weekly/latest.json
    api/v0/form-d-filings.json                               # the same list as JSON (5a)
    api/v0/watchlists/{slug}.json                            # public watchlists only
    api/v0/health.json
```

`tell publish --out tell-data` (no command) runs `data` then `site`; the ingest workflow
then commits and pushes the tree. That daily commit is what keeps the scheduled
workflows alive past GitHub's 60-day inactivity cutoff (spec section 11).

## 2. Events: `events/YYYY/MM/DD.jsonl`

- One line per publishable `events` row **observed** on that UTC day; keys are every column in DDL
  order (`event_id, company_id, source, type, occurred_at, observed_at, magnitude, url,
  payload, raw_ref, run_id`), datetimes ISO 8601 UTC.
- Append-only: a run appends only the `event_id`s the file lacks, never rewrites, reorders
  or removes a line. `data` writes yesterday and today, so the last run of a day and the
  first of the next both land. A truncated last line stops the writer (nothing is
  silently repaired).
- `raw_ref` is the line's own address, `events/2026/10/06.jsonl#L12`; it is also copied
  to `events.raw_ref` when that column was empty.
- **Held rows never reach these files.** `tell-data` is public, so both writers ask the
  source policy first (`tell/ops/source_eligibility.py`, `classify_event`). A row it does not
  call eligible (Google News, a company feed without a permit, a news row with missing or
  conflicting provenance, an unrecognized source) gets no line and no `raw_ref`, and prune
  never deletes it. `score_crossed_threshold` rows are held too until their lineage check is
  wired ([design](../review/source-exclusion-retention-design.md)). `tell publish data` counts
  the day's held rows as `held`. Lines written before this rule are still in the files.
- The 180-day prune (Phase 9) calls `archive_events_report(session, out_dir, older_than)`,
  which writes old events to their observed-day files, `fsync`s, and reports the ids now on
  disk. A row is deleted only if it is one of those **and** its line is in the last pushed
  commit: `tell/ops/archive_receipt.py` reads the day files at the checkout's remote-tracking
  ref (the branch's upstream, else `origin/<branch>`) and never fetches. `data` normally wrote
  and pushed the line 180 days earlier, so the row goes at once. A row that prune itself
  archives first waits for the next run after the push, counted as `events_unverified`.
  Outside such a checkout (a plain directory, a detached HEAD, no remote-tracking ref)
  nothing is deleted from `events`.

## 3. Snapshots: `postings/snapshots/`

One file per active, polled board per day: the open postings with `external_id`, `title`,
`role_family`, `location`, `posted_at`, `url`. No descriptions. Day directories older than
90 days are removed by `prune_snapshots` on every `data` run.

## 4. The site and the static API

- **Published companies**: every company with a signal starting in the last 180 days
  (the section 14 size budget) that has not opted out of the public site (4a). Files of
  companies that drop out are deleted; weekly pages are kept as the archive, without the
  rows of a company that opted out (4a). At 25,000 account pages the site stays well under
  200 MB.
- **Account page**: score (raw sum, one decimal), one bar per contribution with its decayed
  value and its receipt link, the counted postings under a velocity bar, long-open roles in
  grey, the "why not higher" footer (signals that decayed to zero in the last 30 days) and a
  thumbs row per contribution linking to the feedback form prefilled with `signal_id`
  (`TELL_FEEDBACK_FORM_URL`; `{signal_id}`, `{domain}`, `{verdict}` are substituted) or,
  without a form, to a prefilled GitHub issue. The "Feedback on this page" link at the
  bottom is not a signal verdict, so it is always a prefilled GitHub issue draft, form or
  no form. Heat appears only for public watchlists that include the company. The footer
  carries the opt-out line (4a).
- **Index**: the 10 largest score increases over 7 days, an excerpt of the weekly lists,
  methods links, the repo and the health page.
- **Numbers add up**: contributions are rounded to tenths by largest remainder so they sum
  to the displayed score exactly.
- **Validation**: every JSON object is validated before it is written, and the whole
  `api/v0` tree again at the end; the first failure stops the run (nothing invalid is
  pushed). Templates render with `StrictUndefined`, so an unresolved variable fails the
  run too.
- **Determinism**: same data, `as_of`, `now` and commit → byte-identical files.

### 4a. Opt-out

ADR 0044. Code: `tell/publish/opt_out.py`, `scrub_archive` in `tell/publish/site.py`; tests
`tests/publish/test_opt_out.py`.

- **Asking.** Every account page and the Form D filings page end with: "A company that would
  rather not appear on this site can ask to be removed: open a GitHub issue on
  karank2512/tell-ai titled 'Opt out: \<domain>'. A maintainer checks the request,
  and the first publish after that removes the company from this site. Publishing runs only
  while collection is active." The link opens
  `.github/ISSUE_TEMPLATE/opt-out.md` (prefilled with the domain on an account page), which
  asks for the domain and for anything that shows the request comes from the company. No
  email address is given anywhere; the issue is the whole record of the request.
- **Recording.** After checking the request, the operator runs
  `tell publish opt-out add DOMAIN`, which sets `companies.public_opt_out` and
  `public_opted_out_at` (migration 0014). `tell publish opt-out remove DOMAIN` takes it back
  and `tell publish opt-out list` prints who opted out; each prints one JSON line, and `add`
  or `remove` of a domain no company has exits 1.
- **What the next publish leaves out.** No account page and no
  `api/v0/companies/{domain}.json` (the files earlier publishes wrote are deleted like those
  of a company leaving the size budget); no row in the weekly top lists (the weekly page,
  `api/v0/weekly/latest.json`, the index), in the Form D filings (5a), among the top movers or
  in a public watchlist's JSON (heat is then a percentile among the members shown). Archived
  weekly pages, which are never rendered again, lose the rows that name the company; the rest
  of each page is kept.
- **What it does not change.** The Slack nudges and digests, the HubSpot push and the CSV
  export (private to the customer whose watchlist holds the company), the keyed v1 API,
  collection and scoring, and the counts that name no company (weekly coverage, run health,
  the methods reports), which still include the company because tell still reads its sources.
  The append-only `events/*.jsonl` and the git history of `tell-data` keep what they hold.

## 5. Weekly page

One edition per ISO week (Monday 00:00 UTC to the next). The site renders the current
edition, the most recent **complete** week, and `api/v0/weekly/latest.json` mirrors it.
Contents: top 25 companies by sales-hiring velocity (sum of `hiring_velocity` magnitudes for
role family `sales` in the week, each with its receipts), top 25 new Form D filings by
offering amount among monitored companies (an active board or a CIK), the "what changed in
the method" line (the newest `CHANGELOG.md` bullet mentioning scoring, velocity or
resolution), coverage numbers (companies monitored, boards polled, filings read) and the
repo link. Both top lists leave out companies that opted out of the public site (4a); the
coverage numbers still count them. Between the Form D list and the method line sits "Form D
filings" (5a), which is published on its own as well and is not part of `latest.json`.

### 5a. Form D filings

ADR 0042 (the cohort) and ADR 0044 (the neutral digest that replaced "Rounds filed, not
announced"). Code: `form_d_filings` in `tell/publish/weekly.py`; schema
`FILINGS_SCHEMA` in `tell/publish/json_api.py`; tests `tests/publish/test_form_d_filings.py`.

- **Rows.** Every original Form D (`form_d_filed` from EDGAR with `is_amendment` false:
  never an amendment, never a pooled fund by the guard (e) test of ADR 0034) filed in the 14
  days that end with the edition's week (for 2026-W42: 2026-10-05 to 2026-10-18), linked to
  its company by a link the speed-vs-press cohort trusts (rules R0-R4 with no guard failure,
  a reviewer's link, or a CIK with a trusted `cik_source` or carried by such a link). News is
  not read: a filing is listed whether or not a funding headline exists, and nothing on the
  page or in the JSON says which.
- **Which companies.** Only companies with a published account page (section 4), never one
  with `companies.source = 'manual'` (intake lists, review verdicts, domains added by hand),
  so no one's private list can be read from the page, and never one that opted out (4a).
  Watchlists are not read; no person's name appears.
- **Columns.** Company (linked to its account page), domain, filing date, offering amount
  and amount sold as the payload stores them (a column appears only when some row states
  it; an indefinite offering reads "indefinite", a missing amount "undisclosed") and the
  receipt, the filing on `www.sec.gov`. Newest filing first, then domain. Under the table
  one sentence of method (filing window, cohort, order, the day the list was read); no
  percentage or other statistic. The page's footer carries the opt-out line (4a).
- **Where and when.** The section in `weekly/{ISO-week}.html`, the page
  `form-d-filings.html` and `api/v0/form-d-filings.json`, written by `tell weekly` on Monday
  and by every `tell publish` after an ingest, so links made and opt-outs recorded during the
  week after the edition show on the next render. A filing stays listed for two editions. Writing the list also handles the files of the
  retired "Rounds filed, not announced" output: `rounds-not-announced.html` is rewritten as a
  redirect stub to `form-d-filings.html` (an instant meta refresh and a canonical link, so the
  old URL answers instead of 404ing) and `api/v0/rounds-not-announced.json` is deleted.

## 6. Run-health

Per source (registered collectors, then the `resolve`, `score`, `publish` jobs):
`last_ok_at`, `success_rate_7d` (ok / finished runs started in 7 days), `fetched_24h`,
`inserted_24h`, `freshness_p95_h` (95th percentile of tell's lag over the source's events
observed in the last 24 hours: from the earliest moment tell could have seen an event to the
moment it recorded it, with first looks, first-seen-only events and backfills left out;
ADR 0043, defined in [README.md](README.md#freshness-p95-134-spec-section-12)), `stale` (has
run, but no success in 24 hours) and `status` (`ok` / `stale` / `never_run`). Any stale
source turns the health page's banner red and adds a red line at the top of the Slack
digest.

Every window on the page ends at the report's `generated_at`, and the page says so: the banner
reads "At 2026-10-06 12:00 UTC: every source that runs had succeeded in the 24 hours before
that", never "in the last 24 hours".

### 6a. Snapshot status

ADR 0047. Code: `tell/publish/status.py`, `snapshot_status.html` and the script at the end of
`base.html`; tests `tests/publish/test_snapshot_status.py`.

- **On every page**, under the header: when it was generated, that it does not update itself, and
  that it is historical once that time is more than 24 hours ago. An inline script compares the
  recorded time (kept to the millisecond) with the reader's clock and turns the line into a red
  "Stale snapshot" banner once it is more than 24 hours old. With scripts off the line stays true as
  written.
- **A declared pause.** `TELL_COLLECTION_STATUS=paused`, optionally with
  `TELL_COLLECTION_PAUSED_SINCE=YYYY-MM-DD`, replaces the line with "Collection is paused" on every
  page and sets `collection` in `health.json`, whatever the age of the build. The weekly page is the
  exception: it reads "Historical weekly snapshot generated T. Collection was paused when this page
  was labelled (since D); nothing on this page is current.", without the operator's note.
- **What clears it.** A normal active publish overwrites `index.html`, `health.html`,
  `form-d-filings.html`, `companies/*.html` and the current week's page, so a pause label on any of
  those goes with it. Archived weekly editions are never rendered again (only the rows of a company
  that opted out are removed, 4a). One that was labelled during a pause keeps its label after
  collection resumes, which is why that label is in the past tense and dated.
- **Labelling a tree that is already published.** When the publisher is off, nothing renders, so
  the setting alone changes nothing. Run the stamp on a `tell-data` checkout, then commit and push
  it:

  ```sh
  tell publish stamp --out ../tell-data --status paused --since YYYY-MM-DD --note "One sentence."
  ```

  It reads and writes files only: no database, no `runs` row. It rewrites `collection` in
  `api/v0/health.json` (every other value is kept), renders `health.html` from that file, replaces
  the status block on `index.html`, `form-d-filings.html`, the account pages and the weekly page
  `latest.json` names (or adds one before `<main>` on a page that has none), and copies
  `style.css`. Weekly pages archived before the stamp are not touched. Running it twice changes
  nothing more, and `--status active` lifts the label again, on the weekly page only while it is
  still the one `latest.json` names. A tree without a valid `health.json` is refused with exit code 1
  and left as it was.
- **A site published before this change.** The stamp inserts the pause banner at the top of each page
  and does not rewrite the copy below it, so an old page can still say "This week's top movers" under
  the banner. That copy is replaced when the page is next rendered by an active publish; on a weekly
  page that is by then an archive it stays. `health.html` is the exception: it is rendered again from
  `health.json`, so its wording is new at once.
- **When an old page was generated is not known.** Such a page does not record its generation time,
  and `health.json` cannot supply it: `tell publish health` rewrites that file without the pages.
  The banner therefore reads "This page is a historical snapshot; its generation time was not
  recorded (health report generated T). Nothing on it is current.", and on the weekly page
  "Historical weekly snapshot. Its generation time was not recorded (health report generated T).",
  followed by the same past-tense pause. A page that records its own time keeps it, whatever
  `health.json` says.

## 7. Slack digest timing

`tell publish notify --slack` runs after every ingest. It sends only on the **first run at
or after `TELL_SLACK_DIGEST_HOUR` (default 7) local time (`TELL_SLACK_TZ`, default
`America/Los_Angeles`) on a local day with no digest sent yet**; each send is a `runs` row
with source `slack_digest`, and a run whose every message failed is recorded `failed` so
the next run retries. With the `17 2,8,14,20` UTC cron that is the 07:17 run in Pacific
summer time and the 12:17 run in winter. One message per watchlist, sent sequentially
with a 1.1 s pause (incoming webhooks allow about one per second). `--force` sends now.

Crossed accounts are `score_crossed_threshold` events observed in the last 24 hours for the
watchlist's profile and companies, at most 10 per message, highest score first, each with
one bullet per contribution (receipt linked) and a "Why now" sentence from the top two.

**Routing (ADR 0036).** A watchlist whose `tell-private/watchlists/<slug>.yaml` record has a
`slack_webhook_url` gets its digest on that webhook (`--private-dir`, default
`../tell-private`; the workflow passes the read-only checkout); every other watchlist goes
to `SLACK_WEBHOOK_URL`; a watchlist with neither is skipped and counted
(`runs.skipped`, `without_webhook` in the JSON line).

### 7a. Per-event nudges

`tell notify --slack` also runs the nudges (`tell/publish/nudge.py`) on **every** call,
before the digest. For each watchlist with a private webhook, every
`score_crossed_threshold` of the last 24 hours that has no `nudges` row with status `ok` for
that watchlist becomes one message to that webhook, paced 1.1 s apart:

- `*{name}* ({domain}) · score {score} · crossed {threshold}`, then one receipt bullet per
  contribution (same 2900-character budget as the digest), `Why now:` from the top two, and
  the enrichment gate's verdict (`tell/signals/gate.py`, ADR 0038): `Worth enriching: yes ·
  {family a} + {family b}`, `skip · one signal family`, `skip · a credit went to this
  company in the last 90 days`, `hold · board unreadable (dead:lever:acme)` or `hold · this
  month's credit budget is spent`. The verdict is decided once per (crossing, watchlist),
  written to `enrichment_verdicts` (migration 0011) before the POST, and read back on a
  resend; the watchlist's budget is `credit_budget_monthly` in its `tell-private` record,
  default 100 a month; with `hubspot_private_app_token` in that record the gate's rule 3
  reads the partner's HubSpot and an `enrich` verdict is pushed there first (company,
  `tell_*` properties, receipt note, task; ADR 0040), adding a `HubSpot: added · note +
  task` / `updated · note + task` / `already current` / `push failed (401)` line;
- a context line with the account page and, when `TELL_FEEDBACK_FORM_URL` is set and the
  top contribution has a signal id, prefilled `useful` / `not useful` links for that
  signal, carrying the watchlist slug in the form's `{watchlist}` placeholder (an account
  with no contribution gets the account page link only: the form requires a signal id and
  the reader rejects a response without one); the nightly `tell intake feedback-sync`
  turns the responses into `feedback` rows (ADR 0039, `docs/intake/feedback-form.md`).

The `nudges` table (migration 0010) holds one row per (event, watchlist): `ok` once a 2xx
came back, `failed` with the HTTP status (or `NULL` on a transport error) otherwise; a
failed row is updated and retried on the next run while the event is inside the window, and
after 24 hours a crossing is never nudged. A run with at least one candidate is recorded as
`runs.source = slack_nudge` (`fetched` candidates, `inserted` sent, `errors`, the verdict
counts in `notes.verdicts` and the HubSpot push counts in `notes.crm`), not a dead-man
source. The global webhook never
receives nudges.

## 8. CSV with receipts

`tell publish csv --watchlist NAME --out FILE` writes exactly the spec's columns:
`domain, name, score, heat, top_signal_1, top_signal_1_date, top_signal_1_url,
top_signal_2, top_signal_2_date, top_signal_2_url, new_roles_7d_sales, new_roles_7d_eng,
new_roles_7d_other, funding_last_180d_usd, funding_url, open_postings, long_open_roles,
ats, coverage_note, account_page, rate_this_row`. `heat` is the percentile within the
exported list; `coverage_note` is `greenhouse:acme`, `no_board`, `unsupported:workday` or
`dead:lever:acme`, so gaps are explicit; `rate_this_row` is the prefilled feedback link
when `TELL_FEEDBACK_FORM_URL` is set and the row has a top signal (the form requires a
signal id), else empty.
