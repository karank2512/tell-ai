# tell-mcp

MCP server for [tell](https://github.com/karank2512/tell-ai), the open-source buying-signals
pipeline. It lets Claude Desktop, Cursor or any MCP client ask which accounts are in market
and why, with a receipt URL behind every signal (a job board, an SEC Form D filing, a news
item). It runs locally over stdio and reads tell's public static JSON: no key, no account.

## Quickstart

```sh
uvx tell-mcp --help
```

Claude Desktop (`claude_desktop_config.json`) or Cursor (`~/.cursor/mcp.json`):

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

Restart the app and ask: *"Which of these ten domains are in market and why?"*

## Tools

| Tool | Input | Output |
| --- | --- | --- |
| `watch_accounts` | `domains`, `watchlist` | v0: a request form link prefilled with the domains. Nothing changes until a maintainer accepts it by hand; the default form is a public GitHub issue |
| `in_market` | `watchlist`, `since_days` (7), `min_score` (6.0), `families` | `{watchlist, as_of, snapshot, filters, accounts, not_in_market}`: `accounts` is `[{domain, name, score, heat, as_of, top_contributions[:3]}]`, highest score first; `not_in_market` gives the reason for every other account |
| `explain` | `domain` | Every contribution with its receipt URL, plus "why not higher" (signals that decayed in the 30 days before `as_of`) and `snapshot` |
| `events` | `domain`, `since`, `types` | Contributions and counted postings, newest first, at most 200, each with a URL, and `snapshot` |
| `coverage` | `domains` | `{snapshot, domains}`, per domain: job board, SEC CIK, news feed and what is `missing` and why, or "not monitored" |

Prompt `why_now_email(domain)`: the two-sentence "why now" for an outreach email, built from
the top two signals with their receipt URLs. Tool descriptions ask the agent to cite the
`url` of every signal it mentions and to call `explain` before writing outreach copy.

## Is the data current?

tell serves a published snapshot, not live data. Every read tool result (`in_market`, `explain`,
`events`, `coverage`) carries `snapshot`, with `status` (`current`, `stale`, `paused`, `demo` or
`unknown`), `as_of`, `generated_at`, `age_days` and a `notice` the agent can repeat.
`watch_accounts` reads no data and has only a top-level `status`. A snapshot generated more than 24
hours ago is `stale`, and so is data whose `as_of` day ended that long ago, even when the site's
health report is newer. One published while collection is switched off is `paused`. In all of these
cases the scores are historical: give the date.

Version 0.1.0 predates `snapshot`; there `in_market` and `coverage` return bare lists.

## Demo mode

`tell-mcp --demo` serves three invented accounts (watchlist `demo`) from files packaged with the
server: no network, no key. `--demo 2026-10-06` is the earlier of its two dates. Every read
tool result has `snapshot.status` `demo`, and `watch_accounts` has `status` `demo`. Not in
release 0.1.0; until the next release, run it from a checkout with
`uv run tell-mcp --demo`.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `TELL_BASE_URL` | `https://karank2512.github.io/tell-data` | The static site to read |
| `TELL_API_KEY`, `TELL_API_URL` | unset | Both set: read companies and watchlists from the FastAPI service with a Bearer key |
| `TELL_INTAKE_FORM_URL` | unset | Intake form for `watch_accounts` (default: the repo's "Watch these domains" issue form) |
| `TELL_DEMO` | unset | `latest` or a demo date: the same as `--demo` |

## v0 limitations

- `watch_accounts` returns a prefilled link; it does not create the watchlist.
- `in_market` reads public watchlists only (`api/v0/watchlists/{slug}.json`).
- `events` has no raw event endpoint to read: it lists the scored contributions and the
  counted postings behind them.
- The data is a published snapshot; check `snapshot.status`. A domain quiet for 180 days has no
  file and reads as "not monitored".

When the FastAPI service is deployed, setting `TELL_API_KEY` and `TELL_API_URL` switches
company and watchlist reads to it without any other change.

Full docs: [docs/mcp.md](https://github.com/karank2512/tell-ai/blob/main/docs/mcp.md).
License: Apache-2.0.

<!-- mcp-name: io.github.karank2512/tell-mcp -->
