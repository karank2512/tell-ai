# tell-mcp: buying signals in Claude Desktop and Cursor

`tell-mcp` is a small [Model Context Protocol](https://modelcontextprotocol.io) server that
lets an AI agent ask tell which accounts are in market and why, with a receipt URL behind
every claim. It runs locally over stdio, reads tell's public static JSON API
(`docs/api/README.md`) and needs no key, no account and no server.

Spec: `docs/SPEC.md` section 10 ("MCP server"). Code: `packages/tell-mcp/` (a separate
distribution in the uv workspace, ADR 0012; only `tell-mcp` goes to PyPI, ADR 0010).

## Quickstart

```sh
uvx tell-mcp --help      # installs and runs the server's CLI; no clone needed
```

The agent app starts the server for you; you only add it to its config.

**Claude Desktop** (`claude_desktop_config.json`, Settings > Developer > Edit Config):

```json
{
  "mcpServers": {
    "tell": {
      "command": "uvx",
      "args": ["tell-mcp"],
      "env": { "TELL_BASE_URL": "https://karank2512.github.io/tell-data" }
    }
  }
}
```

**Cursor** (`~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project):

```json
{
  "mcpServers": {
    "tell": {
      "command": "uvx",
      "args": ["tell-mcp"],
      "env": { "TELL_BASE_URL": "https://karank2512.github.io/tell-data" }
    }
  }
}
```

Restart the app, then ask: *"Which of these ten domains are in market and why?"* The answer
should cite a URL for every signal it mentions.

From a checkout: `uv sync`, then `uv run tell-mcp` (or point the config's `command` at
`uv` with `args: ["run", "--directory", "<checkout>", "tell-mcp"]`).

## Demo mode: synthetic data, offline

`tell-mcp --demo` serves three invented accounts on the watchlist `demo` instead of the public
site. It reads files packaged with the server, opens no connection and ignores the other
variables below (ADR 0048). From a checkout:

```json
{
  "mcpServers": {
    "tell-demo": {
      "command": "uv",
      "args": ["run", "--directory", "<checkout>", "tell-mcp", "--demo"]
    }
  }
}
```

Ask: *"Who is in market on the demo watchlist, and why not the others?"* There are two snapshots:
`--demo` is 2026-10-20, where one account is in market, and `--demo 2026-10-06` is two weeks
earlier, where none is. Every read tool result has `snapshot.status` `demo`, `watch_accounts` has
`status` `demo` and offers no form, and the `why_now_email` prompt asks for no draft. The demo is
not in release 0.1.0.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `TELL_BASE_URL` | `https://karank2512.github.io/tell-data` | Root of the static site (a fork's own Pages URL works too). |
| `TELL_API_KEY` | unset | Bearer key for the FastAPI service (v1, not deployed yet). |
| `TELL_API_URL` | unset | Base URL of the FastAPI service. Used only together with `TELL_API_KEY`. |
| `TELL_INTAKE_FORM_URL` | unset | Watchlist intake form; `{domains}` / `{watchlist}` placeholders are filled in. Without it, `watch_accounts` links the repo's "Watch these domains" issue form. |
| `TELL_DEMO` | unset | `latest` (or `1`, `true`) or a demo date: the same as `--demo`. Any other value is an error, never real data. |

HTTP: 20 s timeout, `User-Agent: tell-mcp/0.1 (+https://github.com/karank2512/tell-ai)`.

## Tools

Every tool description tells the agent to cite the `url` of any contribution it mentions
and to call `explain` before writing outreach copy. Domains are normalised first
(`https://www.Acme.com/careers` becomes `acme.com`).

| Tool | Input | Output |
| --- | --- | --- |
| `watch_accounts` | `domains: [string]`, `watchlist: string` | v0: the intake link prefilled with the domains (max 50 per request) and a `message` that says what happens next. Nothing is written: a maintainer accepts requests by hand, with no promised pickup time. The default form is a public GitHub issue, so anyone can see the domains submitted there. |
| `in_market` | `watchlist: string`, `since_days: int = 7`, `min_score: number = 6.0`, `families: [string]` (optional) | `{watchlist, as_of, snapshot, filters, accounts, not_in_market}`. `accounts` is `[{domain, name, score, heat, as_of, top_contributions[:3]}]`, score descending. Kept when `score >= min_score` and the top contribution happened within `since_days` of the watchlist's `as_of`. `families` (for example `sales`, `engineering`) keeps accounts whose top `hiring_velocity` contribution in those role families is recent. `not_in_market` is every other account on the watchlist, `[{domain, name, score, reason, coverage_note?}]`. |
| `explain` | `domain: string` | The full company object: every contribution with its receipt `url` (velocity with its counted postings), `why_not_higher` (signals that decayed to zero in the 30 days before `as_of`), `sources`, plus `account_page` and `snapshot`. Unknown domain: `monitored: false`, with `snapshot`. |
| `events` | `domain: string`, `since: date` (optional), `types: [string]` (optional) | `{domain, monitored, as_of, snapshot, events, truncated, note}`. `events` is the contributions and counted postings, newest first, at most 200, each with `url`; `types` matches a signal type or the kind `posting`. |
| `coverage` | `domains: [string]` | `{snapshot, domains}`. One row per domain: `has_board` (`sources.ats`), `has_cik`, `has_feed` (`sources.news`), `missing` (`[{signal, reason}]`), `coverage_note` when the file has one, and a plain-language `note` on what tell cannot see; `status: "not monitored"` when tell has no file for it. |

Prompt: `why_now_email(domain)` fetches the company and returns a prompt with its top two
contributions inlined (type, date, summary, receipt URL), asking for exactly two sentences,
each ending with its receipt. With no data it tells the model to say so instead of
inventing a reason. When the snapshot is not current, the prompt first tells the model to warn
the user and to put the date in every sentence.

### `snapshot`: is this data current?

tell serves a published snapshot, not live data. Every read tool (`in_market`, `explain`,
`events`, `coverage`) also fetches `api/v0/health.json` and returns a `snapshot` object, evaluated
against the clock of the machine `tell-mcp` runs on (ADR 0047). `watch_accounts` reads no data, so
it has no `snapshot`, only its own top-level `status`:

```json
{
  "status": "stale",
  "as_of": "2026-10-06",
  "generated_at": "2026-10-06T12:00:00+00:00",
  "age_days": 88,
  "checked_at": "2027-01-02",
  "paused_since": null,
  "stale_sources": [],
  "notice": "Data as of 2026-10-06, 88 days old. tell's published snapshot has not been rebuilt for more than 24 hours, so scheduled collection may be paused. Treat every score and signal as historical and say the date."
}
```

| `status` | When |
| --- | --- |
| `demo` | The data is synthetic (demo mode). |
| `paused` | `health.json` says collection is paused, whatever the age. `paused_since` is the declared start, when there is one. |
| `stale` | `health.json` was generated more than 24 hours ago, or the `as_of` day (UTC) ended 24 hours ago or earlier. |
| `current` | `health.json` was generated no more than 24 hours ago, and `as_of` is not too old. |
| `unknown` | Neither a generation time nor a data date could be read. |

The first matching row applies. `health.json` can be published on its own, so a recent
`generated_at` never makes old data `current`. Data as of 2026-10-06 is `stale` from 2026-10-08
00:00 UTC at the latest; when the health report is the newer of the two, the notice says so. Until
then a build from late on 2026-10-06 stays `current` for its full 24 hours, across midnight.

When `health.json` is missing or unreadable the tool still answers: only data dated today (UTC)
is then `current`, anything older is `stale`. `age_days`
counts from `as_of` to `checked_at`. `coverage` takes `as_of` from its oldest row. An answer about
domains tell does not monitor has no data date: `as_of` is null and `status` describes
`health.json` alone. `notice` is text the agent can repeat to the user.

### Why an account is not in the answer

`in_market` never returns an unexplained empty list. Each `not_in_market` entry has one `reason`:

- `score 2.7 is below min_score 6.0`
- `top signal dated 2026-10-01 is older than since_days=3 before 2026-10-06`
- `no hiring_velocity contribution in the requested families`
- `no dated contribution`

When the account has a job board tell does not read (`unsupported:workday`, `dead:...` or
`paused:...`), the entry carries `coverage_note` and the reason adds that hiring is unknown for
the account, not zero. `coverage` gives the same facts per signal in `missing`:
`hiring_velocity` with `no_board_found`, `unsupported_board:<vendor>` or
`board_unreadable:<note>`; `funding` with `no_sec_cik`; `news` with
`no_feed_or_news_event_on_record`.

`tell-mcp` 0.1.0 predates `snapshot` and both envelopes: there `in_market` and `coverage` return
bare lists.

Errors: an unreachable site, a timeout or an HTTP 5xx comes back as a tool error with a
one-line message (the server keeps running). A 404 is not an error: it means "not
monitored", and the tools say so.

## v0 limitations

- **Read-only.** `watch_accounts` cannot create a watchlist; it returns a prefilled form
  link. Nothing changes until a maintainer accepts the request by hand, and nothing is picked up
  while collection is paused.
- **Public watchlists only.** `in_market` reads `api/v0/watchlists/{slug}.json`, which
  exists only for lists marked public (ADR 0022). For anything else, call `explain` or
  `coverage` per domain.
- **No raw event endpoint.** `events` returns the scored contributions and the counted
  postings behind them, not every event tell ingested; decayed signals are listed by
  `explain` under `why_not_higher`.
- **Freshness.** The data is a published snapshot, rebuilt only while scheduled collection
  runs. Check `snapshot.status` before calling anything current. GitHub Pages also caches files
  for about 10 minutes.
- **Quiet domains look unknown.** A domain with no signal for 180 days has no file, so it
  reads as "not monitored" (the size budget, `docs/methods/publishing.md`).

## Later: the API

When the FastAPI service (`GET /v1/companies/{domain}`, `GET /v1/in-market`, Bearer keys
`tell_...`) is deployed, set both `TELL_API_KEY` and `TELL_API_URL`. `explain`, `events`,
`coverage`, the prompt and `in_market` then read from the service (company and watchlist
reads, with `Authorization: Bearer <key>`); weekly and health stay on the static files.
With only one of the two set, the server keeps using the static JSON, so nothing breaks
before the service exists. v1 will let `watch_accounts` create the watchlist through
`POST /v1/watchlists` instead of returning a link.

## Listing in the MCP Registry

The [official MCP Registry](https://modelcontextprotocol.io/registry/about) is the public
catalogue that MCP marketplaces pull server metadata from. It hosts metadata only (the code
stays on PyPI) and is still labelled "preview", so its API can change or be reset (checked
2026-10-19). `tell-mcp` is listed there as `io.github.karank2512/tell-mcp`: the
`tell-mcp-v0.1.0` tag published version 0.1.0 to PyPI and to the registry on 2026-10-20.
Merging the files below publishes nothing: the listing happens only when a `tell-mcp-v*` tag
runs `publish-mcp.yml`.

| File | Role |
| --- | --- |
| `packages/tell-mcp/server.json` | The registry entry (schema `2025-12-11`): name, description, repository, and the PyPI package `tell-mcp` at the current version over stdio, started with `uvx`. It documents `TELL_BASE_URL` (default `https://karank2512.github.io/tell-data`) and the optional `TELL_API_URL` / `TELL_API_KEY` (the v1 API, see "Later: the API"). |
| `packages/tell-mcp/README.md` | Ends with `<!-- mcp-name: io.github.karank2512/tell-mcp -->`. PyPI serves the README as the package description, and the registry refuses an entry unless the description of the exact version named in `server.json` contains that line (one space after the colon). It is a comment, so it does not render. |
| `.github/workflows/publish-mcp.yml` | The `registry` job described below. |
| `tests/mcp/test_registry_metadata.py` | Fails when the versions in `server.json`, `pyproject.toml` and `tell_mcp/__init__.py` differ, when the README loses the line above, or when `server.json` drifts from the code's defaults and this page. |

**How a tag triggers it.** Pushing `tell-mcp-vX.Y.Z` runs `publish-mcp.yml`: `build` checks
the tag against the package version and builds, `publish` uploads to PyPI by trusted
publishing, then the `registry` job downloads the registry's `mcp-publisher` binary and runs
`mcp-publisher login github-oidc` and `mcp-publisher publish packages/tell-mcp/server.json`.
The login uses the workflow's own GitHub OIDC token (`id-token: write`), so no secret is
stored, and it can publish only under `io.github.karank2512/`. The job is separate on purpose:
it starts after the PyPI upload succeeded (the registry reads the release from PyPI), and a
registry outage or rejection leaves the run red but the PyPI release untouched. "Re-run failed
jobs" retries just the listing; for a brand-new release the registry's own error says to wait
and retry, because PyPI can take a moment to serve it.

**Releasing a new version.** Change the version in `packages/tell-mcp/pyproject.toml`,
`tell_mcp/__init__.py` and both `version` fields of `server.json` (the server's and the
package's), then tag. The registry treats a published version as immutable, so a metadata fix
needs a new version string; the test above fails until the four values agree.

| Version | State | Feed licence credit (`attribution`) |
| --- | --- | --- |
| 0.1.0 | On PyPI and in the registry since 2026-10-20 | Missing: `in_market` and `events` leave it out of their rows, and `why_now_email` does not name the source. `explain` passes the company object through, credit included. |
| 0.2.0 | In this repository only, not published | Kept in `in_market`, `explain` and `events`, and written out in `why_now_email`. |

`uvx tell-mcp` and `pip install tell-mcp` install 0.1.0 until 0.2.0 is released. Releasing it
is the `tell-mcp-v0.2.0` tag push described above, which is the repository owner's step.

**Verify.** After the run:

```sh
curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.karank2512/tell-mcp"
```

A listed server comes back as `{"servers":[{ ... "name":"io.github.karank2512/tell-mcp" ... }]}`;
an empty `servers` list means it is not listed (the search can take several seconds).

**Claude Connectors Directory.** That directory is a different thing and takes remote servers
only: its [submission page](https://claude.com/docs/connectors/building/submission) asks for an
`https://` URL and says a local server cannot be submitted on its own (it points local servers
to plugins). `tell-mcp` runs locally over stdio, so it is not a connector submission; that
would need a remote HTTPS deployment of the server.

## Development

```sh
export UV_PROJECT_ENVIRONMENT=$HOME/.venvs/tell   # ADR 0011
uv run pytest tests/mcp -q                        # respx-served fixtures, no network
uv run ruff check packages/tell-mcp tests/mcp
uv run mypy --strict packages/tell-mcp/tell_mcp tests/mcp
make mcp-wheel                                    # build the wheel, compare it with the source
```

The tests live in `tests/mcp/` so the root `pytest` run collects them; their fixtures
(`packages/tell-mcp/tests/fixtures/api/v0/`) were rendered from the publish scenario plus
one hand-written company, and a test validates every one against the published schemas.

Those tests import the source tree, not the package people install. `make mcp-wheel`, and the
same step in CI, builds the wheel and runs `scripts/check_mcp_wheel.py` on it: matching
versions, every package file byte for byte, the same tool descriptions and results as the
source (the feed credit included), and a short session over stdio. It publishes nothing.
