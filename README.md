# tell

> **D5 evidence policy, 13 November 2026:** [Approved policy](docs/methods/d5-evidence-thresholds.md) governs signal-quality and outreach-outcome claims and weight-change proposals, superseding any weaker feedback/reweight bar below. Tier 1: internal counts from the first logged attempt, with unknowns and silence separate. Tier 2: 100 distinct rated signals from 5+ raters before signal-precision claims; separately, 100 tracked attempts across 5 users before any offline baseline comparison. Tier 3: 300 distinct labelled examples per profile plus a held-out set meeting Tier 2 before any weight-change proposal, always through a reviewed PR. Below these bars, report what was logged, never "the signal works"; above them, say "among contacted accounts", not causation. These are prerequisites for review, not automatic claims. The separate Stage 1 outcome prototype remains synthetic-only and rejects real data; real-data enablement needs a separate owner decision and reviewed implementation. Unrelated lead-time and entity-resolver evaluation policies are unchanged.


Push CI: [![push CI](https://github.com/karank2512/tell-ai/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/karank2512/tell-ai/actions/workflows/ci.yml?query=event%3Apush+branch%3Amain)
Weekly dependency audit: [![weekly dependency audit](https://github.com/karank2512/tell-ai/actions/workflows/ci.yml/badge.svg?event=schedule)](https://github.com/karank2512/tell-ai/actions/workflows/ci.yml?query=event%3Aschedule)
[![license: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

**Explainable buying signals from public job boards, SEC filings and news: every score is a list of dated events, each linked to the posting or filing behind it.**

> **Status as of 2 January 2027:** scheduled collection and publishing are paused. The public site, and the data `tell-mcp` reads by default, are a snapshot generated on 15 November 2026. The schedule this README describes is the design, not the current state.

## Why it exists

I built a tool to watch companies' job boards for my own job search. Around week two I had a working hypothesis: hiring velocity may be a buying signal, so a company that opens several sales-engineer roles in a week may be worth a look for someone who sells sales-engineering tools. That is an idea to test, not a finding: a posting records hiring, not a purchase. The postings are public, timestamped and free, and so are the SEC Form D filings a company files when it raises money. tell reads those public sources, resolves them to a company domain, and turns them into scores that decompose into named, dated events with receipts.

## What it does, and what it does not

It does:

- Poll public job-board JSON (Greenhouse, Lever, Ashby, SmartRecruiters), SEC EDGAR filings (Form D, 8-K, S-1) and company feeds that have a recorded permit (Google News is not fetched), once per source at polite rates.
- Resolve every event to a company domain (rules R1-R6, with a review queue for the unsure cases) and classify postings into ten role families.
- Compute hiring velocity (new postings in 7 days against a four-week baseline, with repost and stale-posting handling) and an additive score with per-signal exponential decay.
- Publish static pages, JSON, a Slack digest and a CSV in which every row links to its receipt.
- Send a Slack nudge to a watchlist's own webhook on the ingest run that scores a threshold crossing, with the receipts ([method](docs/methods/publishing.md#7a-per-event-nudges), [ADR 0036](docs/decisions/0036-per-event-slack-nudges.md)). Each nudge says whether the account is worth an enrichment credit: `yes`, `skip` or `hold`, with the reason ([ADR 0038](docs/decisions/0038-enrichment-gate.md)).
- Write the score, a receipt note and an optional task onto the company in the customer's own HubSpot ([docs/crm/hubspot.md](docs/crm/hubspot.md), [ADR 0037](docs/decisions/0037-hubspot-write-back.md)). A watchlist with a HubSpot token in its `tell-private` record gets that push on each `enrich` verdict, before its nudge ([ADR 0040](docs/decisions/0040-hubspot-with-the-nudge.md)).
- Collect ratings: with a feedback form configured, rating links on nudges, account pages and the CSV open it prefilled ([docs/intake/feedback-form.md](docs/intake/feedback-form.md)). A nightly `tell intake feedback-sync` turns the responses into `feedback` labels ([ADR 0039](docs/decisions/0039-feedback-form-reader.md)).
- Publish a weekly digest of Form D filings: every original Form D filed in the last two complete weeks by a company with an account page and a trusted link to the issuer, newest first, with the offering and sold amounts as filed. No customer's private list can be read off it. Each row's receipt is its filing on sec.gov; the linked page is the last edition published ([page](https://karankapur.com/tell-data/form-d-filings.html), `api/v0/form-d-filings.json`, [method](docs/methods/publishing.md#5a-form-d-filings), [ADR 0044](docs/decisions/0044-public-site-form-d-digest-and-opt-out.md)).

It does not:

- Scrape LinkedIn or any logged-in site.
- Store data about people: the company pipeline has no field for a person's name, email or phone number in its database, published files, fixtures or logs, and Form D related-person lists are never read into storage. A news headline is free text that can still name someone; the policy for headlines is below. Watchlist intake is separate: tell writes a requester's name, email and role from the intake form only to the private `tell-private` repository, and the database keeps a random handle ([ADR 0027](docs/decisions/0027-intake-contact-storage.md)).
- Score individuals. Everything is company-level.
- Store job descriptions or article text. A description is hashed and scanned for technology keywords, then discarded; from a news article tell keeps only the headline, URL, date and publisher, alongside its own classification and matching metadata.
- Keep a company on the public site once a request to leave is confirmed. The request is a GitHub issue titled `Opt out: <domain>`; a maintainer checks that it comes from the company and records the opt-out, and the first publish after that removes the company's account page, its JSON and its rows in the public lists. The JSONL system of record and the git history keep what they hold, and a customer's own nudges, HubSpot push and CSV keep the company ([ADR 0044](docs/decisions/0044-public-site-form-d-digest-and-opt-out.md)).

Headline-redaction policy: a leadership-change headline usually names a person, so tell never stores it as published. The stored headline has the person's name redacted (`payload.title_redacted = true`) and the article URL stays as the receipt for the full headline. Funding, launch and expansion headlines are stored unchanged. This policy is accepted ([ADR 0016](docs/decisions/0016-news-headline-redaction.md)).

## Quickstart

### See a decision and a refusal in a minute, offline

```sh
git clone https://github.com/karank2512/tell-ai && cd tell-ai && uv sync
uv run tell demo render --out /tmp/tell-demo   # then open /tmp/tell-demo/index.html
```

Three invented accounts on two dates, scored by the rules in this repository. One moves from `no_action` to `enrich`. One stays below the threshold, and a headline about something else with the same name is excluded. One scores high and is still held, because its job board is on a vendor tell does not read, so its hiring is unknown. The demo needs no database, and after `uv sync` no network. It shows how tell decides, not how well its signals predict anything ([ADR 0048](docs/decisions/0048-synthetic-offline-demo.md)).

The same accounts through an agent: `uv run tell-mcp --demo` is an MCP server over stdio, so put it in your client's config with the path of the checkout, then ask "Who is in market on the demo watchlist, and why not the others?"

```json
{ "mcpServers": { "tell-demo": { "command": "uv",
  "args": ["run", "--directory", "/path/to/tell-ai", "tell-mcp", "--demo"] } } }
```

### In Claude Desktop or Cursor

`tell-mcp` is a small stdio MCP server that reads tell's public static JSON. It needs no key and no account. What it reads is a published snapshot. In releases after 0.1.0 every read tool result (`in_market`, `explain`, `events`, `coverage`) carries `snapshot`, which says whether the data is current. Add this to `claude_desktop_config.json` (or Cursor's `~/.cursor/mcp.json`):

```json
{ "mcpServers": { "tell": { "command": "uvx", "args": ["tell-mcp"],
  "env": { "TELL_BASE_URL": "https://karank2512.github.io/tell-data" } } } }
```

Restart the app and ask: "Which of these ten domains are in market and why?" The answer should cite a receipt URL for every signal. Tools: `watch_accounts`, `in_market`, `explain`, `events`, `coverage`, plus the `why_now_email` prompt. Details: [docs/mcp.md](docs/mcp.md). `uvx tell-mcp`, as in the config above, is the recommended way to run it and needs no checkout: it installs the release from PyPI. `pip install tell-mcp` also works and gives a `tell-mcp` console script. The PyPI release can lag this repository; `tell-mcp --version` prints what is running. The server is listed in the official MCP Registry as `io.github.karank2512/tell-mcp` ([docs/mcp.md](docs/mcp.md#listing-in-the-mcp-registry)).

### From source

```sh
git clone https://github.com/karank2512/tell-ai && cd tell-ai && uv sync
make migrate                                   # creates the schema in your local Postgres
uv run tell discover domain --domain stripe.com   # finds and records the job board for a domain
uv run tell ingest --source greenhouse --domain stripe.com
```

`ingest` polls a board that discovery has already recorded, so run `discover` for the company first; `--domain` picks the board by the company's domain, `--board <token>` by the board token discovery printed. It prints one JSON run line, and running it twice in a row reports `inserted: 0`. (Prefix `uv run` if the environment is not activated.)

Local Postgres: tell needs a PostgreSQL server and reads it from `DATABASE_URL` (point it at your own server and user, for example `postgresql+psycopg://$USER@localhost:5432/tell_dev`; see [CONTRIBUTING.md](CONTRIBUTING.md#database-url)). Without a local server, `make dev` starts Postgres 16 from `docker-compose.yml` on port 5433, then set `DATABASE_URL=postgresql+psycopg://tell:tell@localhost:5433/tell_dev`. Other commands: `tell discover batch`, `tell resolve`, `tell score --all-profiles`, `tell publish --out DIR`, `tell notify`, `tell weekly`, `tell runlog`, `tell deadman`, `tell prune`, `tell backtest`, `tell intake sync`, `tell api`, `tell crm hubspot` (push a score and its receipt onto a HubSpot company; [docs/crm/hubspot.md](docs/crm/hubspot.md)); run `tell --help`.

## Architecture

```mermaid
flowchart TD
  subgraph sources [Public sources]
    GH[Greenhouse API]
    LV[Lever API]
    AS[Ashby API]
    SR[SmartRecruiters API]
    ED[SEC EDGAR]
    NW[Company feeds with a recorded permit]
    GOC[GitHub org API v1.1]
  end
  subgraph ingest [tell package - GitHub Actions cron]
    COL[collectors/* - httpx, fixtures, idempotency keys]
    DISC[discovery/ats.py - domain to board]
    RES[resolve/* - normalize, R1-R6 match rules, review queue]
    SIG[signals/* - taxonomy, fingerprints, velocity, scoring+decay]
  end
  PG[(Postgres - local dev / Neon prod)]
  subgraph outputs [publish/* - nightly]
    DATA[tell-data repo - JSONL events + snapshots]
    SITE[GitHub Pages site - account pages, weekly, health, api/v0 JSON]
    SLK[Slack Block Kit digest]
    CSV[CSV with receipts]
  end
  subgraph consumers [Consumers]
    MCP[tell-mcp - uvx, 5 tools]
    CLAY[Clay HTTP column]
    REP[Humans - pages, digest]
  end
  API[api/app.py FastAPI - coded + tested, not deployed]
  sources --> COL --> PG
  DISC --> PG
  RES --> PG
  PG --> SIG --> PG
  PG --> outputs
  SITE --> MCP
  SITE --> CLAY
  SITE --> REP
  SLK --> REP
  PG -.-> API
```

Data repo: [karank2512/tell-data](https://github.com/karank2512/tell-data) (append-only `events/YYYY/MM/DD.jsonl` is the system of record). The static API is documented in [docs/api/README.md](docs/api/README.md).

Not drawn: per-event Slack nudges and their HubSpot push, sent from the same notify step as the digest. They read each watchlist's webhook and token from `tell-private` at run time; neither is stored in the database ([ADR 0036](docs/decisions/0036-per-event-slack-nudges.md), [ADR 0040](docs/decisions/0040-hubspot-with-the-nudge.md)).

## Data sources

Every source is a documented public endpoint or a public-domain government file. Full pages, with endpoint, rate limit, legal note and sample response, are in [docs/sources/](docs/sources/README.md).

| Source | Page | Legal note, in one line |
| --- | --- | --- |
| Greenhouse Job Board API | [greenhouse.md](docs/sources/greenhouse.md) | Greenhouse states the data is public and read access needs no authentication; its only automated-access clause binds job-seeker accounts, not the feed. |
| Lever Postings API | [lever.md](docs/sources/lever.md) | Lever's docs say published postings are publicly viewable and may be scraped by third parties; its site terms forbid scraping the app, which tell does not touch. |
| Ashby Job Posting API | [ashby.md](docs/sources/ashby.md) | Ashby's documented public posting API, no authentication; a reviewed legal note is still an open item. |
| SmartRecruiters Posting API | [smartrecruiters.md](docs/sources/smartrecruiters.md) | SmartRecruiters' documented public API for published job ads; candidate and customer endpoints are never touched; a reviewed legal note is still an open item. |
| SEC EDGAR (Form D, 8-K, S-1) | [edgar.md](docs/sources/edgar.md) | US government work, public domain; SEC fair-access policy followed (5 requests per second against a 10 limit, declared User-Agent). |
| Company feeds (Google News RSS is not fetched) | [news.md](docs/sources/news.md) | Google News RSS is not fetched, and its stored rows are held out of new scores. A company feed is read only with a recorded permit, and one exists: the OneUptime blog, CC BY 4.0 as stated by the blog repository's README ([permit evidence](docs/sources/oneuptime-blog-feed.md)). From the article itself only the headline (redacted for leadership changes), URL, date and, when the feed names one, publisher are kept, alongside tell's own classification and matching metadata; no article body text is stored. |
| GitHub org repos and releases | [github.md](docs/sources/github.md) | Documented public REST API within published limits; org-level public data only, never user profiles or authors. Coded and tested, config-gated per company. |
| YC public directory (seed list only) | [yc-directory.md](docs/sources/yc-directory.md) | Four public company facts per row (name, website, batch, location), no personal data. |

Workday, Oracle and Workable boards are detected by discovery and recorded as `unsupported` so coverage reporting stays honest ("we cannot see this one"). They are never polled. See [ADR 0003](docs/decisions/0003-drop-workday-oracle-collectors.md).

## Methods and numbers

Method pages (what is measured and how):

- [Entity resolution](docs/methods/entity-resolution.md) and the [gold set](docs/methods/gold-set.md)
- [ATS discovery](docs/methods/discovery.md)
- [Hiring velocity](docs/methods/hiring-velocity.md), [tech keywords](docs/methods/tech-keywords.md)
- [Scoring](docs/methods/scoring.md)
- [Publishing](docs/methods/publishing.md)

Dated measurements. Each is a reading on the date shown, not a current figure:

| Measure | Value | Measured | Caveat |
| --- | --- | --- | --- |
| Entity-resolution precision on production Form D links (hand-checked against SEC filings and company sites) | 0.50 (20 of 40; 1 more unclear) | 2026-10-14 | Measured before the Form D guards (R3 5 of 5 wrong, R2 15 of 35 wrong). Under the guards (ADR 0034) `tell resolve relink-formd` keeps exactly the 20 right links on a copy of that data (in-sample). Held out, on the 2026Q2 SEC data set (16,243 filings the guards were not designed on): the old rules made 21 decided auto-links, 8 right (0.38); the guarded rules made 7 decided, 7 right, plus 1 unclear (N is small: Wilson 95% interval 0.65 to 1.00), and review items fell from 625 to 91. See [docs/methods/entity-resolution.md](docs/methods/entity-resolution.md#production-measurement-2026-10-14). |
| Entity-resolution precision (name rules, 300-company gold set) | 1.0000 | 2026-10-14 | Not production precision: production measured 0.50 (row above), because no gold name is an unrelated company sharing a brand word. Gold set is a draft that a person has not yet spot-checked; the 300-row set is private, a 50-row sample is public (`tests/fixtures/gold_sample.csv`). |
| Entity-resolution recall on SEC-verified legal names (name rules, 36 of the 300) | 0.75 (27/36) | 2026-10-14 | Was 0.78 (28/36) before R3 became review-only for Form D. The all-300 figure (0.9433) is inflated: 290 of the 300 drafted legal names normalise to the brand and match trivially. The misses are issuers filed under a former corporate name (unlinked) and one former R3 link now sent to review. |
| Look-alike decoys auto-linked in the gold-set test (token supersets that fuzzy-score 100, e.g. "Blue Stripe Bakery" vs Stripe) | 0 of 180 | 2026-10-14 | Synthetic decoys only. Production's real look-alikes (Compass vs nCompass, Payload Inc. vs Payload CMS) were linked; see the first row. |
| Same measures on the public 50-row sample | precision 1.0000, recall 0.9200 | 2026-10-14 | Release gate is precision at least 0.97 and recall at least 0.85; both pass. Recall was 1.0000 before R3 became review-only for Form D. |
| Companies monitored (an active job board or a CIK) | 907 | 2026-10-19 | A count at the moment the report ran, not an estimate. Source: [ops-2026-10-19.md](https://github.com/karank2512/tell-data/blob/main/site/methods/ops-2026-10-19.md). |
| Postings tracked (open, `closed_at` is null) | 10,585 | 2026-10-19 | A count at the moment the report ran. Source: [ops-2026-10-19.md](https://github.com/karank2512/tell-data/blob/main/site/methods/ops-2026-10-19.md). |
| Pipeline run success rate, ok / (ok + failed) | 97.8% (N=321) | 2026-10-19 | N is every finished pipeline run since collection started; the intake and feedback readers and the Form D backfill are left out. It counts runs, not boards: one failed vendor leg is one failed run. Source: [ops-2026-10-19.md](https://github.com/karank2512/tell-data/blob/main/site/methods/ops-2026-10-19.md). |

The backtest reports come from `tell backtest refresh`. They were generated weekly while collection ran, into [`tell-data/site/methods/`](https://github.com/karank2512/tell-data/tree/main/site/methods) (speed versus press, hiring velocity as a leading indicator, noise handling, operations; the workflow never commits to this repo, see [ADR 0025](docs/decisions/0025-weekly-reports-published-to-tell-data.md)), and each report there carries its date. This README quotes only the rows above and the two speed claims below. Any other figure, such as the repost share or freshness p95, is to be read in its own dated report, with its N and whether the report marks it quotable. The [2026-10-19 noise report](https://github.com/karank2512/tell-data/blob/main/site/methods/noise-2026-10-19.md) is marked not quotable, and no report written before [ADR 0043](docs/decisions/0043-freshness-is-tells-lag.md) is quoted for freshness. A backtest number with N under 30 is never quoted.

Speed claims: lead-time figures (the days between a Form D and its first press mention, how often the filing came first) are not quoted anywhere until a dated report with N of at least 100 and full 60-day follow-up marks them quotable. Until then tell's only speed claims, each with its N, are: of 331 Form D filings tracked, 44 (13.3%) had verified press within 60 days, and 29.1% of new Delaware-corporation issuers linked to a company at 59 of 59 precision; both from the 2026-10-15 verified report ([ADR 0041](docs/decisions/0041-no-lead-time-claims.md)).

## Run health

[Run-health page](https://karank2512.github.io/tell-data/health.html): last success, 7-day success rate, items fetched and inserted in 24 hours and p95 freshness per source, all as of the time the page was generated. It has a red banner when a scheduled source had been silent for 24 hours by then. A page published by the current code also states that time and marks itself stale in your browser once it is more than 24 hours old. CI status is the badge at the top.

## Writing a collector

A collector is one module, `tell/collectors/<source>.py`, that exposes a module-level `COLLECTOR: CollectorSpec` (the contract is documented at the top of [tell/collectors/base.py](tell/collectors/base.py)). The shared contract and idempotency tests find it automatically, so adding a source never edits a shared test file.

`CollectorSpec` fields:

| Field | Meaning |
| --- | --- |
| `source` | The `events.source` value and the fixture folder name, such as `greenhouse`. |
| `kind` | `ats`, `filings`, `news` or `github`. ATS collectors drive `sync_board_postings`. |
| `response_model` | The pydantic v2 model that parses one raw provider response. It is the contract: a field that disappears must fail validation. |
| `fixture_dir` | `tests/fixtures/<source>`. |
| `drift_missing_field` | The field `drift.json` omits; the contract test asserts it appears in the validation error. |
| `run_fixture(session, case_path, *, run_id, now)` | Replays one fixture through the real parse and write path with no network, returning a `RunResult` (`fetched`, `inserted`, `skipped`, `events`). |

Rules that every collector follows:

- `event_id = sha256(source|external_id|version)`, where `version` is the provider's own change marker; a re-fetch of unchanged data inserts zero rows.
- Payloads hold provider fields only. No names, emails or phone numbers; keys that look like PII are rejected at construction.
- Fixtures live in `tests/fixtures/<source>/`: at least `normal`, `empty_board` (or `empty`) and a `drift` case that omits one field. Hand-trim each below 50 KB and scrub anything personal. Record once with polite rates, then freeze; if a provider's response changes, record a new fixture, update the contract test and say so in the PR.
- Ship `docs/sources/<source>.md`: endpoint, rate limit, legal note, sample response.
- Tests never touch the network (`respx` for httpx, `freezegun` for time).

PR checklist (also in the PR template): one ticket per PR naming the acceptance test it closes; `ruff`, `mypy --strict tell` and `pytest` green; fixture, contract test, idempotency test and source page for a new source; scoring changes ship with the explainability tests passing and a one-line `CHANGELOG.md` entry; no new paid dependency, hosted service or credit card; no secrets committed. Coverage floors: 90 for `collectors/`, `resolve/` and `signals/`, 80 overall. Full steps: [CONTRIBUTING.md](CONTRIBUTING.md#writing-a-collector).

## Limitations

- Coverage is biased toward companies on the four supported ATS vendors. A company on Workday, Oracle, Workable or a home-grown careers page is detected where possible but not read.
- News coverage is minimal by policy: one permitted company feed, and no Google News (see the data sources table). An absence of news signals says nothing about a company.
- A company with no public job board and no SEC filing has no signals; `coverage` says so rather than guessing.
- Reposts and ghost jobs are filtered by heuristics (requisition fingerprints, a 30-day repost window, stale-posting weights), not by ground truth. The ghost-job vote counter is inert until 500 votes.
- The entity-resolution gold set is a draft that a person has not yet spot-checked, and the entity-resolution numbers above were measured on 2026-10-14. Of the backtest numbers, this README quotes only the operations rows and the two speed claims above. The rest are in the dated reports in [`tell-data/site/methods/`](https://github.com/karank2512/tell-data/tree/main/site/methods), each of which says whether it is quotable; the lead-time rule above applies to them too.
- Score weights and half-lives are hand-tuned defaults. Under the [D5 evidence policy](docs/methods/d5-evidence-thresholds.md), no signal-precision claim is made before at least 100 distinct rated signals from five or more raters, and a weight-change proposal needs the policy's Tier 3 bar and a reviewed PR.
- The FastAPI v1 service is written and tested but not deployed; the static JSON on GitHub Pages is the API.

## Roadmap

- Resume scheduled collection, which ran from October to mid-November 2026 and is paused. That waits on the remaining source-eligibility wiring and an owner decision ([design and open choices](docs/review/source-exclusion-retention-design.md)).
- Published backtest reports with real N, then the prospective hiring-velocity study once 60 days of collection exist, with a matched control group.
- GitHub org signals for developer-tool ICPs (v1.1; the collector exists and is config-gated).
- LLM-proposed answers for the review queue, with a human still clicking the button (v1.1).
- Deploy the FastAPI service when a consumer needs keys and quotas.
- CRM write-back beyond HubSpot (Attio, Salesforce); HubSpot shipped first, by command or from the nudge (`tell crm hubspot`, ADR 0037, ADR 0040).
- Government-contract sources (USAspending, SAM.gov) when a public-sector seller asks (v2).

## License and contact

Apache-2.0, see [LICENSE](LICENSE). Questions, bugs and "watch these domains" requests: [GitHub issues](https://github.com/karank2512/tell-ai/issues). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).
