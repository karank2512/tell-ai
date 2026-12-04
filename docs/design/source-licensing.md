# Design: licence-clean source plan

Status: design document only. Nothing here changes a collector, a schedule or a stored
field. It consolidates, per source, the licence or terms that permit the read, the rate
limits (published and self-imposed), the fields Tell may use, and whether storing them is
allowed. The per-source engineering pages under `docs/sources/` stay the normative detail;
this document is the licence-and-fields view across all of them. These are engineering
summaries of what each provider publishes, not legal advice.

Rules this plan honours (repo conventions, SPEC section 1 and section 3 preamble): every
source is a documented public endpoint or a public-domain government file; no paid
dependency, no hosted service, no credit card; no personal data anywhere (no person's
name, email or phone in a column, fixture, log line or payload); fixtures stay under 50 KB
and synthetic or recorded-then-scrubbed.

## Storage rules that apply to every source

1. Posting and article text is never stored: descriptions are stripped to plain text,
   hashed into `postings.content_hash` or dropped, then discarded. Only `content_hash`
   persists, so a posting can be diffed without keeping its text.
2. No personal data: no recruiter, creator, author, officer or director field is read,
   let alone stored (`tests/test_pii_guard.py` enforces this over models, fixtures and
   collector code). Form D `relatedPersonsList` is never parsed. Leadership headlines are
   stored with the person redacted (ADR 0016).
3. What persists per source is listed under "fields stored" below; anything not listed is
   parsed and dropped, or never requested.
4. "Storing allowed" answers whether the licence or terms, as far as the reviewed notes
   establish, permit keeping the listed fields. Where a source's terms leave the question
   open, the row says so and the status column marks it an open item for the owner.

## Source plan

| Source | Licence / terms basis | Published rate limit | Tell's self-imposed limit | Fields Tell may use | Storing allowed? |
| --- | --- | --- | --- | --- | --- |
| SEC EDGAR (daily index, Form D `primary_doc.xml`, submissions, ticker map, quarterly Form D data sets) | US government work, public domain (17 USC 105); SEC fair-access policy requires a declared User-Agent with a contact address | 10 requests/sec | 5 req/s shared `www.sec.gov` + `data.sec.gov`; one listing per quarter per run; known filings never re-fetched | Filing metadata (accession, CIK, form, date, file number); Form D `primaryIssuer` name, city/state/zip, jurisdiction, entity type, year of incorporation, previous names; offering amounts, industry group, exemptions, investor count; 8-K items for monitored CIKs; S-1 filer names | Yes. Never stored: `relatedPersonsList`, street lines, phone numbers, signature blocks, sales-compensation recipients. |
| Greenhouse Job Board API | Greenhouse states the data is public and read access needs no authentication; the only automated-access clause found binds job-seeker accounts, not the feed (SPEC 3.1) | none published | 8 req/s per host, each board at most every 6 h, 8 boards in parallel | `id`, `title`, `location.name`, `absolute_url`, `first_published`, `updated_at`, `departments[].name`, `offices[].name`, the `Workplace Type` metadata entry only; `content` hashed then discarded | Yes, for the listed fields. Description text: not stored (hash only). Other `metadata[]` entries: never kept (boards put arbitrary values there). |
| Lever Postings API | Docs say published postings are publicly viewable and may be scraped by third parties; site terms forbid scraping the app, which Tell never touches (SPEC 3.2) | none published | 8 req/s per host (EU host gets its own bucket), 6 h poll, 8 in parallel | `id`, `text`, `categories` (department/team, location, commitment, allLocations), `workplaceType`, `country`, `createdAt`, `hostedUrl`, `salaryRange`; `descriptionPlain` hashed then discarded | Yes, for the listed fields. `lists`, `additional`, `opening`, `description*`: never copied. |
| Ashby Job Posting API | Documented public API, no authentication, serves the same postings as `jobs.ashbyhq.com`; the SPEC gives no legal note, so a reviewed note is an open item for the owner | none published | 8 req/s for `api.ashbyhq.com`, 6 h poll, 8 in parallel | `id`, `title`, `department`, `team`, `employmentType`, `location`, `secondaryLocations[].location`, `workplaceType`, `isRemote`, `publishedAt`, `isListed`, `jobUrl`, `applyUrl`, compensation summary fields; `descriptionPlain` hashed then discarded | Yes, for the listed fields (terms question open). `descriptionHtml`, `address`, compensation tiers: never kept. |
| SmartRecruiters Posting API | Documented public, unauthenticated API for published job ads; candidate and customer-account endpoints are never touched. The SPEC has no legal-note row for it, so a reviewed note is an open item for the owner | none published | 8 req/s shared across list and detail calls, 6 h poll, detail call only for unseen postings | list item `id`, `name`, `releasedDate`, `location` (city/region/country/remote/hybrid/fullLocation), `department`/`function`/`typeOfEmployment`/`experienceLevel`/`industry` labels, `ref`, `refNumber`; detail `jobAd.sections.jobDescription.text` hashed then discarded | Yes, for the listed fields (terms question open). Never kept: `creator` (a person's name), street address, postal code, coordinates, posting text. |
| Google News RSS search | Undocumented feed; the channel `<copyright>` restricts it to rendering in a personal feed reader for personal, non-commercial use. **Off**: the news collector sends no Google News request (`news_fetch_plan()` returns `google_news=False` from code constants, never settings); turning it back on needs an owner decision (SPEC 17 style) and a code change | none published; 429/503 treated as a block: the run stops at once, never sleeps on a rate-limit answer | None sent while off. The code's caps if it were turned back on: 1 req/s, one company at a time, 600 requests and 25 minutes per run | none while off (the code would read `title` minus the ` - {publisher}` tail, `link` as the Google redirect URL, `pubDate`, `source.title`; leadership headlines redacted) | Nothing new is fetched or stored. Events stored by earlier Google News runs are not removed by the fetch policy (`docs/sources/news.md`, Source policy). |
| Company blog / news feeds (RSS, Atom) | A feed being public or advertised for syndication is not treated as permission. A feed is fetched only when its exact URL has a `FeedPermit` in `tell.ops.source_eligibility.PERMITS` (https only, never a Google host, with an `evidence_ref` file under `docs/`); feed discovery is off, so the feed must already be a stored `company_feeds` row | none published | 1 req/s per host, 6 h feed cache, conditional GET (ETag / Last-Modified), permitted URLs only | `title`, `link`, `published`/`updated`, feed `<title>` as publisher | Only from a permitted feed: headline, URL, date, publisher. Leadership headlines redacted as above. |
| GitHub REST (org repos, releases) | Documented public API under the GitHub Terms of Service (API terms, section H); reads stay within published limits and best-practice guidance | 5,000 req/h with token (Actions `GITHUB_TOKEN`: 1,000/h/repo), 60 req/h unauthenticated; conditional 304s are free | serial requests, releases for at most 5 repos per org, ETag on every first page, hard stop below 50 remaining | repo `id`, `name`, `full_name`, `html_url`, `fork`, `created_at`, `stargazers_count`, `pushed_at`, `language`, `archived`; release `id`, `tag_name`, `html_url`, `draft`, `prerelease`, `created_at`, `published_at`, `name` | Yes, org-level public data only. Never read or stored: `owner`, repo `description`, release `body` and `author`, `assets`, asset `uploader`, user profiles, commit authors. |
| YC company directory (yc-oss mirror of the public Algolia index) | The mirror declares no licence (checked 2026-10-05); it is unofficial and built from YC's public index; YC's site terms govern the underlying data. The mirror's file is never redistributed; only derived company rows are kept | none published (GitHub Pages) | one GET per seed run | `name`, `website` (registrable domain), `all_locations` (first US-shaped entry into `hq_city`/`hq_state`/`hq_country`), `batch` (parsed, not stored) | Yes, for the four facts above, no personal data. Founder names, descriptions, application answers, logos: never read. Platform-hosted websites seed nothing (ADR 0033). |
| Company sites of Form D issuers (issuer-first discovery) | Pages read like a visitor: `robots.txt` honoured per origin (RFC 9309; a 401/403 or unreachable robots.txt means keep out); homepage and legal pages only; no login, no search engine, no purchased list | none; self-imposed | 1 req/s per host, at most 1 homepage + 8 legal pages per domain, 12 ATS slug probes + 8 DNS guesses per issuer | the domain, the page path, and the matched legal-name span (`issuer_discovery.evidence = {path, span}`); street addresses compared in memory only | Minimal evidence only: `{path, span}` is stored, never surrounding page text (a legal page can carry an address or a phone number). Off in production until the owner enables it (ADR 0035). |
| Workday, Oracle, Workable career sites | No licence basis established for automated reads | not applicable | never requested | none | Nothing stored from these hosts. Discovery records them `unsupported` so coverage reporting is honest (ADR 0003). |

## Cross-cutting rate budget

| Host family | Cap Tell sets | Published cap |
| --- | --- | --- |
| `*.sec.gov` | 5 req/s | 10 req/s + declared User-Agent |
| ATS vendor APIs (`boards-api.greenhouse.io`, `api.lever.co`, `api.eu.lever.co`, `api.ashbyhq.com`, `api.smartrecruiters.com`) | 8 req/s per host; per board 1 poll / 6 h | none published |
| `news.google.com` | none sent (Google News off); the code's caps if re-enabled: 1 req/s, 600/run | none published |
| `api.github.com` | serial, within the returned `X-RateLimit-*` budget, stop below 50 remaining | 5,000/h token, 60/h unauthenticated |
| Company sites and feeds | 1 req/s per host; the news collector reads only permitted feed URLs and sends no feed-discovery probes | none |

Every request carries the project User-Agent `tell/0.1 (+https://github.com/karank2512/tell-ai)`;
SEC endpoints carry the configured `SEC_USER_AGENT` contact identity instead (403
"Undeclared Automated Tool" without it). Retries follow `tell/http.py` (429/5xx, 1-2-4-8 s
backoff, `Retry-After` honoured); news and GitHub treat rate-limit answers as stops, not
retries.

## Open items for the owner (none blocking synthetic work)

1. Ashby: no legal note in the SPEC; a reviewed note is owed (documented public API, no auth).
2. SmartRecruiters: same; the SPEC row is missing.
3. Google News half of `news`: feed copyright is personal, non-commercial feed-reader use.
   It is off in code (no request is sent); turning it back on is the owner's call and a code
   change. The company-feed half runs only for feed URLs with a recorded permit.
4. Issuer-first discovery: stays off until enabled (ADR 0035 production steps).
5. YC mirror carries no declared licence; the fallback if it disappears is the official
   Algolia index, which needs its own review first.

## Synthetic fixtures

Each source above is exercised by recorded or hand-crafted fixtures under
`tests/fixtures/<source>/`. The 2-week lane adds a fully synthetic companion file per
contract source, `normal_synthetic.json` (and a synthetic YC directory sample), built on
one invented company universe (`tests/fixtures/synthetic/` plus the entity-match case set
`tests/resolve/synthetic_match_cases.json`). The generic contract test already validates
every `normal*.json` against the collector's response model, so the synthetic files get
schema checking for free; `tests/resolve/test_synthetic_gaps.py` replays them through
`CollectorSpec.run_fixture` end to end. Every entity is invented: no real company, person,
domain or CIK.
