"""The ``tell-mcp`` stdio MCP server (``docs/SPEC.md`` section 10, PLAN Phase 9).

Five tools and one prompt over tell's public static JSON (``TELL_BASE_URL``):

=================  ==========================================================================
``watch_accounts``  v0: the intake form link, prefilled with the domains (nothing is written)
``in_market``       a public watchlist's accounts above ``min_score``, and why the rest are not
``explain``         every contribution with its receipt URL, plus the "why not higher" list
``events``          contributions and counted postings, newest first, at most 200 (v0 view)
``coverage``        per domain: job board, SEC CIK, news feed, or "not monitored"
``why_now_email``   prompt: the two-sentence "why now" from the top two receipts
=================  ==========================================================================

Every read tool's result carries ``snapshot`` (:func:`snapshot_status`, ADR 0047): whether the
data is current, stale, paused or a demo, evaluated against this machine's clock on each call.

``tell-mcp --demo [DATE]`` serves the packaged synthetic demo instead (ADR 0048, offline).

Every tool is a plain ``async`` function registered with the SDK's decorator, so tests
call them directly. Network and HTTP failures surface as tool errors (``ToolError``: the
client sees ``isError`` with a one-line message); the server never exits on them.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

from tell_mcp import __version__, demo
from tell_mcp.client import TellClient, TellError, normalize_domain, normalize_slug

try:  # mcp >= 2: FastMCP was renamed MCPServer.
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover - mcp 1.x still calls it FastMCP
    from mcp.server import fastmcp as _fastmcp_v1

    MCPServer = _fastmcp_v1.FastMCP  # type: ignore[attr-defined,misc]  # mcp 1.x only
    ToolError = _fastmcp_v1.exceptions.ToolError  # type: ignore[attr-defined,misc]  # mcp 1.x only

__all__ = [
    "INTAKE_ISSUE_FORM",
    "MAX_DOMAINS",
    "MAX_EVENTS",
    "MCPServer",
    "ToolError",
    "coverage",
    "coverage_row",
    "derive_events",
    "events",
    "explain",
    "explain_exclusions",
    "in_market",
    "intake_link",
    "main",
    "mcp",
    "select_in_market",
    "snapshot_status",
    "watch_accounts",
    "why_now_email",
    "why_now_text",
]

INTAKE_ISSUE_FORM = "https://github.com/karank2512/tell-ai/issues/new?template=watch-domains.yml"
"""The "Watch these domains" GitHub issue form, used when ``TELL_INTAKE_FORM_URL`` is unset."""

MAX_DOMAINS = 50
"""The intake form takes at most 50 domains per request."""

MAX_COVERAGE_DOMAINS = 200
MAX_EVENTS = 200

STALE_AFTER = timedelta(hours=24)
"""A snapshot older than this is stale; the site's pages use the same threshold (ADR 0047).

A data date is a whole UTC day, so its age is counted from the end of that day."""

UNREAD_BOARD_PREFIXES = ("unsupported:", "dead:", "paused:")
"""``sources.coverage_note`` values that mean a job board exists or existed and is not read."""

CITE = (
    "Cite the `url` of every contribution, posting or signal you mention, and call `explain` "
    "for an account before writing any outreach copy about it."
)

V0_EVENTS_NOTE = (
    "v0 limitation: the static API has no event endpoint, so these are the scored "
    "contributions and the counted job postings behind them, not every raw event tell "
    "ingested. Signals that decayed to zero are listed by `explain` under why_not_higher."
)

INSTRUCTIONS = (
    "tell reports public buying signals (hiring velocity, Form D funding, leadership changes, "
    "launches, expansion) for company domains, each with a receipt URL. It serves a published "
    "snapshot, not live data: every read tool result (`in_market`, `explain`, `events`, "
    "`coverage`) carries `snapshot`, which holds the `as_of` date of the data and its status. "
    "`watch_accounts` reads no data and carries only its own `status`. When "
    "`snapshot.status` is `stale` or `paused`, state the `as_of` date and never describe a score, "
    "a signal or an empty result as current. `demo` means invented data about invented companies. "
    + CITE
    + " A domain without published data is not "
    "monitored (or quiet for 180 days): say so plainly instead of guessing."
)

mcp = MCPServer(name="tell", instructions=INSTRUCTIONS)


def _fail(exc: Exception) -> ToolError:
    return ToolError(str(exc))


def _client() -> TellClient:
    try:
        return TellClient.from_env()
    except TellError as exc:  # an unknown TELL_DEMO: never fall back to real data
        raise _fail(exc) from exc


# --- helpers ----------------------------------------------------------------------------------


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "watchlist"


def _day(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return _now().date()


def _instant(value: Any) -> datetime | None:
    """An ISO 8601 timestamp as an aware UTC datetime (naive means UTC), else ``None``."""
    if not isinstance(value, str) or len(value) <= 10:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value)


def _contributions(company: Mapping[str, Any]) -> list[dict[str, Any]]:
    items = company.get("contributions")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _brief(contribution: Mapping[str, Any]) -> dict[str, Any]:
    """A contribution without its postings: what ``in_market`` shows per account.

    ``attribution`` (the feed licence credit, present only on permitted-feed
    receipts) is kept: a surface that shows the headline or link owes it.
    """
    keys = ("type", "role_family", "contribution", "occurred_at", "summary", "url", "attribution")
    return {key: contribution[key] for key in keys if key in contribution}


def _board_note(company: Mapping[str, Any]) -> str:
    """``sources.coverage_note``, or ``""`` in a file published before the key existed."""
    sources = company.get("sources")
    note = sources.get("coverage_note") if isinstance(sources, dict) else None
    return note if isinstance(note, str) else ""


def _split_domains(domains: Iterable[str]) -> tuple[list[str], list[str]]:
    good: list[str] = []
    bad: list[str] = []
    for raw in domains:
        try:
            domain = normalize_domain(raw)
        except ValueError:
            bad.append(raw)
            continue
        if domain not in good:
            good.append(domain)
    return good, bad


def intake_link(domains: Sequence[str], watchlist: str, form_url: str | None = None) -> str:
    """The intake request link, prefilled with ``domains`` (one per line) and ``watchlist``.

    ``form_url`` (default ``TELL_INTAKE_FORM_URL``) may carry ``{domains}`` / ``{watchlist}``
    placeholders (a Google Form prefill link); without them both values are appended as
    query parameters. Without a form the link opens the repo's "Watch these domains" issue
    form with ``title``, ``domains`` and ``notes`` prefilled (GitHub fills issue-form
    fields from query parameters named after their ids).
    """
    form = form_url if form_url is not None else os.environ.get("TELL_INTAKE_FORM_URL", "")
    joined = "\n".join(domains)
    if form:
        values = {"domains": joined, "watchlist": watchlist}
        if any(f"{{{key}}}" in form for key in values):
            out = form
            for key, value in values.items():
                out = out.replace(f"{{{key}}}", quote(value, safe=""))
            return out
        joiner = "&" if "?" in form else "?"
        return form + joiner + urlencode(values, quote_via=quote)
    fields = {
        "title": f"Watch these domains: {watchlist}",
        "domains": joined,
        "notes": f"Watchlist: {watchlist} (requested through tell-mcp)",
    }
    return INTAKE_ISSUE_FORM + "&" + urlencode(fields, quote_via=quote)


# --- snapshot status ----------------------------------------------------------------------------


def _paused_notice(as_of: str | None, label: str | None, since: str | None) -> str:
    when = f"as of {as_of}" if as_of else f"generated {label}" if label else "of unknown date"
    return (
        f"Collection is paused{f' since {since}' if since else ''}. Data is a historical snapshot "
        f"{when}. Nothing here is current."
    )


def _stale_notice(
    as_of: str | None, label: str | None, age_days: int | None, *, rebuilt: bool
) -> str:
    """``rebuilt``: the health report is recent, so only the data date shows the age."""
    if as_of is None:
        lead = f"Data generated {label}."
    else:
        days = "1 day" if age_days == 1 else f"{age_days} days"
        lead = f"Data as of {as_of}, {days} old."
    if label is None:
        cause = (
            "The time of tell's last build could not be read, so scheduled collection may be "
            "paused."
        )
    elif rebuilt:
        cause = (
            f"tell's health report was generated more recently ({label}), but this data was not "
            "rebuilt with it."
        )
    else:
        cause = (
            "tell's published snapshot has not been rebuilt for more than 24 hours, so scheduled "
            "collection may be paused."
        )
    return f"{lead} {cause} Treat every score and signal as historical and say the date."


def snapshot_status(
    as_of: Any, health: Mapping[str, Any] | None, *, now: datetime, demo: bool = False
) -> dict[str, Any]:
    """The ``snapshot`` object of a tool result: how old the data is at ``now`` (pure).

    ``as_of`` is the data date of the payload being returned, ``health`` the published
    ``health.json`` (``None`` when it could not be read). In order: synthetic data is ``demo``;
    a pause the operator declared is ``paused`` whatever the age; then the older of the two
    dates decides. ``health.json`` can be published without the data, so a recent
    ``generated_at`` proves nothing about the payload: the result is ``stale`` when the build is
    more than :data:`STALE_AFTER` old, or when the whole ``as_of`` day (UTC) ended at least that
    long ago, else ``current``. A build and its own ``as_of`` day always agree within the first
    24 hours, across midnight too. Without a usable build time only data dated today (UTC) is
    ``current``, which errs toward warning. With no date at all: ``unknown``.
    """
    health = health or {}
    collection = health.get("collection")
    collection = collection if isinstance(collection, dict) else {}
    declared = collection.get("status")
    data_day = _day(as_of)
    generated = _instant(health.get("generated_at"))
    since: date | None = None
    day = data_day.isoformat() if data_day else None
    label = f"{generated:%Y-%m-%d %H:%M} UTC" if generated else None
    age_days = (now.date() - data_day).days if data_day else None
    old_build = generated is not None and now - generated > STALE_AFTER
    # Strictly before: the day containing ``now - STALE_AFTER`` had not ended by then.
    old_data = data_day is not None and data_day < (now - STALE_AFTER).date()
    if demo or declared == "demo":
        status = "demo"
        dated = f" as of {day}" if day else ""
        notice = f"Synthetic demo data{dated}: invented companies, not live."
    elif declared == "paused":
        status = "paused"
        since = _day(collection.get("since"))
        notice = _paused_notice(day, label, since.isoformat() if since else None)
    elif generated is None and data_day is None:
        status = "unknown"
        notice = (
            "tell could not determine when this data was generated. Do not describe it as current."
        )
    elif old_build or old_data or (generated is None and data_day != now.date()):
        status = "stale"
        notice = _stale_notice(day, label, age_days, rebuilt=not old_build)
    else:
        status = "current"
        facts = [f"as of {day}" if day else "", f"generated {label}" if label else ""]
        notice = f"Data {', '.join(f for f in facts if f)}."
    stale_sources = health.get("stale_sources")
    return {
        "status": status,
        "as_of": day,
        "generated_at": generated.isoformat() if generated else None,
        "age_days": age_days,
        "checked_at": now.date().isoformat(),
        "paused_since": since.isoformat() if since else None,
        "stale_sources": [s for s in stale_sources if isinstance(s, str)]
        if isinstance(stale_sources, list)
        else [],
        "notice": notice,
    }


async def _health(client: TellClient) -> dict[str, Any] | None:
    """``health.json``, or ``None`` when it cannot be read: a status must not fail a tool."""
    try:
        return await client.health()
    except TellError:
        return None


def _snapshot(client: TellClient, as_of: Any, health: Mapping[str, Any] | None) -> dict[str, Any]:
    return snapshot_status(as_of, health, now=_now(), demo=client.demo)


# --- tools ------------------------------------------------------------------------------------


@mcp.tool(
    name="watch_accounts",
    description=(
        "Request that tell watch company domains for buying signals, as a named watchlist. v0 "
        "cannot create a watchlist: this returns a link to a request form prefilled with the "
        "domains (at most 50 per request) and changes nothing. A maintainer accepts requests by "
        "hand, with no promised pickup time. The default form is a public GitHub issue, so tell "
        "the user that anyone can see the domains submitted there. "
    )
    + CITE,
)
async def watch_accounts(domains: list[str], watchlist: str) -> dict[str, Any]:
    """v0: the prefilled intake link; v1 will create the watchlist through the API."""
    name = watchlist.strip()
    if not name:
        raise ToolError("watchlist must be a non-empty name")
    good, bad = _split_domains(domains)
    if not good:
        raise ToolError("no valid company domains given (expected something like acme.com)")
    included, overflow = good[:MAX_DOMAINS], good[MAX_DOMAINS:]
    slug = _slugify(name)
    client = _client()
    if client.demo:
        return {
            "status": "demo",
            "watchlist": name,
            "slug": slug,
            "domains": included,
            "not_included": overflow,
            "invalid": bad,
            "form_url": None,
            "message": (
                "This is the synthetic demo: nothing can be requested from it and nothing was "
                f"sent. Its only watchlist is {demo.WATCHLIST!r}; read it with in_market."
            ),
        }
    public = not os.environ.get("TELL_INTAKE_FORM_URL")
    message = (
        f"tell v0 cannot create a watchlist. form_url opens a request form for {len(included)} "
        f"domain(s) under the name {name!r}. Nothing changes until a maintainer accepts the request "
        "by hand; tell promises no pickup time, and nothing is picked up while collection is "
        "paused. "
        + (
            "The form is a public GitHub issue: anyone can see the domains submitted there. "
            if public
            else ""
        )
        + "in_market can read a watchlist only if its owner asked to publish it, as "
        f"{client.watchlist_url(slug)}. Until then, use explain and coverage per domain."
    )
    if overflow:
        message += (
            f" The form takes {MAX_DOMAINS} domains per request; submit the other "
            f"{len(overflow)} (listed in not_included) separately."
        )
    return {
        "status": "form_link",
        "watchlist": name,
        "slug": slug,
        "domains": included,
        "not_included": overflow,
        "invalid": bad,
        "form_url": intake_link(included, name),
        "message": message,
    }


def _families(families: Sequence[str] | None) -> set[str]:
    return {f.strip().lower() for f in families or () if f.strip()}


def _exclusion(
    company: Mapping[str, Any],
    *,
    since_days: int,
    min_score: float,
    wanted: set[str],
    reference: date,
) -> str | None:
    """Why ``company`` is not in market under these filters, or ``None`` when it is."""
    score = company.get("score")
    if _number(score) < min_score:
        return f"score {score if score is not None else 0.0} is below min_score {min_score}"
    relevant = _contributions(company)
    if wanted:
        relevant = [
            c
            for c in relevant
            if c.get("type") == "hiring_velocity"
            and str(c.get("role_family", "")).lower() in wanted
        ]
        if not relevant:
            return "no hiring_velocity contribution in the requested families"
    top = max(relevant, key=lambda c: _number(c.get("contribution")), default=None)
    occurred = _day(top.get("occurred_at")) if top else None
    if occurred is None:
        return "no dated contribution"
    if occurred < reference - timedelta(days=since_days):
        return (
            f"top signal dated {occurred} is older than since_days={since_days} before {reference}"
        )
    return None


def select_in_market(
    watchlist: Mapping[str, Any],
    *,
    since_days: int = 7,
    min_score: float = 6.0,
    families: Sequence[str] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Filter and sort a watchlist object (pure; :func:`in_market` fetches and calls this).

    An account qualifies when its ``score`` is at least ``min_score`` and its top
    contribution occurred within ``since_days`` of the watchlist's ``as_of`` (``today``
    when the file has none). With ``families`` only ``hiring_velocity`` contributions in
    one of those role families count, and the top one of those must be recent. Results
    are sorted by score, then heat, highest first; each carries its data date and its top
    three contributions (receipt URLs included, postings left to ``explain``).
    """
    reference = _day(watchlist.get("as_of")) or today or _today()
    wanted = _families(families)
    rows = [
        {
            "domain": company.get("domain"),
            "name": company.get("name"),
            "score": company.get("score"),
            "heat": company.get("heat"),
            "as_of": company.get("as_of") or watchlist.get("as_of"),
            "top_contributions": [_brief(c) for c in _contributions(company)[:3]],
        }
        for company in watchlist.get("companies") or ()
        if isinstance(company, dict)
        and _exclusion(
            company,
            since_days=since_days,
            min_score=min_score,
            wanted=wanted,
            reference=reference,
        )
        is None
    ]
    rows.sort(key=lambda r: (-_number(r["score"]), -_number(r["heat"]), str(r["domain"])))
    return rows


def explain_exclusions(
    watchlist: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    since_days: int,
    min_score: float,
    families: Sequence[str] | None,
    reference: date,
) -> list[dict[str, Any]]:
    """Every company on ``watchlist`` missing from ``rows``, each with the reason (pure).

    The reasons come from the filter :func:`select_in_market` applies. An account whose job
    board tell does not read says so as well: its missing hiring signals are unknown, not zero.
    """
    shown = {row.get("domain") for row in rows}
    wanted = _families(families)
    out: list[dict[str, Any]] = []
    for company in watchlist.get("companies") or ():
        if not isinstance(company, dict) or company.get("domain") in shown:
            continue
        entry: dict[str, Any] = {
            "domain": company.get("domain"),
            "name": company.get("name"),
            "score": company.get("score"),
            "reason": _exclusion(
                company,
                since_days=since_days,
                min_score=min_score,
                wanted=wanted,
                reference=reference,
            ),
        }
        note = _board_note(company)
        if note.startswith(UNREAD_BOARD_PREFIXES):
            entry["coverage_note"] = note
            entry["reason"] += "; hiring is unknown for this account (job board not read), not zero"
        out.append(entry)
    return out


@mcp.tool(
    name="in_market",
    description=(
        "Accounts on a public tell watchlist that are in market as of the snapshot's data date: "
        "score at least min_score (default 6.0) and a top signal within since_days (default 7) of "
        "that date. families narrows to hiring_velocity in those role families (for example sales, "
        "engineering). Returns {watchlist, as_of, snapshot, filters, accounts, not_in_market}: "
        "accounts is [{domain, name, score, heat, as_of, top_contributions[:3]}] sorted by score "
        "(heat is the 0-100 percentile within the watchlist), and not_in_market lists every other "
        "account on the watchlist with the reason it was left out. Read snapshot.status before "
        "calling anything current. "
    )
    + CITE,
)
async def in_market(
    watchlist: str,
    since_days: int = 7,
    min_score: float = 6.0,
    families: list[str] | None = None,
) -> dict[str, Any]:
    """The in-market accounts of a public watchlist, and why the others are not."""
    if since_days < 0:
        raise ToolError("since_days must be zero or more")
    client = _client()
    try:
        slug = normalize_slug(watchlist)
        data, health = await asyncio.gather(client.watchlist(slug), _health(client))
    except (ValueError, TellError) as exc:
        raise _fail(exc) from exc
    if data is None:
        msg = (
            f"watchlist {slug!r} is not published at {client.watchlist_url(slug)}: only public "
            "watchlists have a JSON file. Use watch_accounts to request one, or explain per domain."
        )
        raise ToolError(msg)
    as_of = _day(data.get("as_of"))
    reference = as_of or _today()
    accounts = select_in_market(
        data, since_days=since_days, min_score=min_score, families=families, today=reference
    )
    return {
        "watchlist": slug,
        "as_of": as_of.isoformat() if as_of else None,
        "snapshot": _snapshot(client, data.get("as_of"), health),
        "filters": {"since_days": since_days, "min_score": min_score, "families": families},
        "accounts": accounts,
        "not_in_market": explain_exclusions(
            data,
            accounts,
            since_days=since_days,
            min_score=min_score,
            families=families,
            reference=reference,
        ),
    }


def _not_monitored(domain: str) -> str:
    return (
        f"tell has no published data for {domain}: it is not monitored, or it has had no "
        "signal for 180 days. We cannot see this one; do not infer anything about it. "
        "Ask for it with watch_accounts."
    )


@mcp.tool(
    name="explain",
    description=(
        "Why an account scores what it does: every contribution with its type, decayed "
        "value, date, summary and receipt url (hiring_velocity includes the counted postings), "
        "plus why_not_higher, the signals that decayed to zero in the 30 days before as_of, and "
        "snapshot, which says whether the data is current. Use it before writing outreach copy. "
    )
    + CITE,
)
async def explain(domain: str) -> dict[str, Any]:
    """The full company object, plus ``account_page``; ``monitored: false`` on a 404."""
    client = _client()
    try:
        name = normalize_domain(domain)
        company, health = await asyncio.gather(client.company(name), _health(client))
    except (ValueError, TellError) as exc:
        raise _fail(exc) from exc
    if company is None:
        return {
            "domain": name,
            "monitored": False,
            "snapshot": _snapshot(client, None, health),
            "message": _not_monitored(name),
        }
    return {
        "monitored": True,
        **company,
        "contributions": _contributions(company),
        "why_not_higher": [w for w in company.get("why_not_higher") or () if isinstance(w, dict)],
        "account_page": client.account_page(name),
        "snapshot": _snapshot(client, company.get("as_of"), health),
    }


def derive_events(
    company: Mapping[str, Any],
    *,
    since: date | None = None,
    types: Sequence[str] | None = None,
    limit: int = MAX_EVENTS,
) -> tuple[list[dict[str, Any]], bool]:
    """Events from a company object: contributions and their counted postings, newest first.

    ``types`` matches an event's ``type`` (``hiring_velocity`` keeps the velocity
    contributions and their postings) or its ``kind`` (``posting`` keeps postings only).
    Postings shared by two contributions are listed once. Returns ``(events, truncated)``.
    """
    wanted = {t.strip().lower() for t in types or () if t.strip()}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for c in _contributions(company):
        kind_type = str(c.get("type", ""))
        out.append(
            {
                "kind": "contribution",
                **_brief(c),
            }
        )
        for p in c.get("postings") or ():
            if not isinstance(p, dict) or str(p.get("url")) in seen:
                continue
            seen.add(str(p.get("url")))
            posting: dict[str, Any] = {
                "kind": "posting",
                "type": kind_type,
                "occurred_at": p.get("posted_at"),
                "summary": p.get("title"),
                "url": p.get("url"),
            }
            if "role_family" in c:
                posting["role_family"] = c["role_family"]
            out.append(posting)
    if wanted:
        out = [e for e in out if str(e.get("type")) in wanted or e["kind"] in wanted]
    if since is not None:
        out = [e for e in out if (d := _day(e.get("occurred_at"))) is not None and d >= since]
    order = {"contribution": 0, "posting": 1}
    out.sort(key=lambda e: str(e.get("url")))
    out.sort(key=lambda e: order[e["kind"]])
    out.sort(key=lambda e: _day(e.get("occurred_at")) or date.min, reverse=True)
    return out[:limit], len(out) > limit


@mcp.tool(
    name="events",
    description=(
        "Dated events behind an account's signals, newest first, at most 200, each with its "
        "url: the scored contributions and the counted job postings. They come from a published "
        "snapshot: read snapshot before calling the newest one recent. since (YYYY-MM-DD) keeps "
        "events on or after that date; types filters by signal type (hiring_velocity, funding, "
        "leadership, launch, expansion, tech_adoption) or by kind (posting). v0 limitation: no "
        "raw event endpoint exists yet, so events tell saw but did not score are not listed. "
    )
    + CITE,
)
async def events(
    domain: str, since: str | None = None, types: list[str] | None = None
) -> dict[str, Any]:
    """Contributions and counted postings for ``domain`` (the v0 stand-in for raw events)."""
    since_day: date | None = None
    if since:
        since_day = _day(since.strip())
        if since_day is None:
            raise ToolError(f"since must be an ISO date like 2026-10-01, got {since!r}")
    client = _client()
    try:
        name = normalize_domain(domain)
        company, health = await asyncio.gather(client.company(name), _health(client))
    except (ValueError, TellError) as exc:
        raise _fail(exc) from exc
    if company is None:
        return {
            "domain": name,
            "monitored": False,
            "snapshot": _snapshot(client, None, health),
            "events": [],
            "message": _not_monitored(name),
        }
    found, truncated = derive_events(company, since=since_day, types=types)
    return {
        "domain": name,
        "monitored": True,
        "as_of": company.get("as_of"),
        "snapshot": _snapshot(client, company.get("as_of"), health),
        "events": found,
        "truncated": truncated,
        "note": V0_EVENTS_NOTE,
    }


NOTHING_MISSING = (
    "a job board and an SEC CIK are on record; a news feed or past news event is on record, and "
    "news collection is restricted by source policy, so an absence of news signals is not "
    "evidence of no news"
)


def _board_gap(board_note: str) -> tuple[str, str]:
    """``(machine reason, sentence)`` for a company without a job board tell reads."""
    kind, _, vendor = board_note.partition(":")
    if kind == "unsupported":
        text = f"the job board is on a vendor tell does not read ({vendor})"
        return f"unsupported_board:{vendor}", f"{text}, so hiring is unknown, not zero"
    if kind in ("dead", "paused"):
        text = f"the job board is no longer read ({board_note})"
        return f"board_unreadable:{board_note}", f"{text}, so hiring is unknown, not zero"
    return "no_board_found", "no supported job board, so hiring velocity is invisible"


def coverage_row(domain: str, company: Mapping[str, Any] | None) -> dict[str, Any]:
    """What tell can and cannot see for one domain (``company`` is ``None`` on a 404)."""
    if company is None:
        return {
            "domain": domain,
            "status": "not monitored",
            "has_board": None,
            "has_cik": None,
            "has_feed": None,
            "note": _not_monitored(domain),
        }
    sources = company.get("sources")
    sources = sources if isinstance(sources, dict) else {}
    ats = sources.get("ats")
    has_board = isinstance(ats, str) and bool(ats) and ats != "no_board"
    cik = sources.get("edgar_cik")
    has_cik = isinstance(cik, str) and bool(cik)
    has_feed = sources.get("news") is True
    board_note = _board_note(company)
    blind: list[str] = []
    missing: list[dict[str, str]] = []
    if not has_board:
        reason, text = _board_gap(board_note)
        missing.append({"signal": "hiring_velocity", "reason": reason})
        blind.append(text)
    if not has_cik:
        missing.append({"signal": "funding", "reason": "no_sec_cik"})
        blind.append("no SEC CIK, so Form D funding is invisible")
    if not has_feed:
        missing.append({"signal": "news", "reason": "no_feed_or_news_event_on_record"})
        blind.append("no news feed or news event, so launches and leadership news may be missed")
    row = {
        "domain": domain,
        "status": "monitored",
        "name": company.get("name"),
        "has_board": has_board,
        "board": ats if has_board else None,
        "has_cik": has_cik,
        "cik": cik if has_cik else None,
        "has_feed": has_feed,
        "as_of": company.get("as_of"),
        "missing": missing,
        "note": "; ".join(blind) if blind else NOTHING_MISSING,
    }
    if board_note:
        row["coverage_note"] = board_note
    return row


@mcp.tool(
    name="coverage",
    description=(
        "What tell can see for each domain. Returns {snapshot, domains}, one row per domain: "
        "has_board (a supported job board), has_cik (an SEC CIK for Form D filings), has_feed "
        "(news), and missing, the signals tell cannot see and why. Status 'not monitored' means "
        "tell has no data, which is the honest answer: do not guess about those. "
    )
    + CITE,
)
async def coverage(domains: list[str]) -> dict[str, Any]:
    """One row per requested domain, in request order."""
    if len(domains) > MAX_COVERAGE_DOMAINS:
        raise ToolError(f"at most {MAX_COVERAGE_DOMAINS} domains per call")
    client = _client()

    async def one(raw: str) -> dict[str, Any]:
        try:
            domain = normalize_domain(raw)
        except ValueError as exc:
            return {"domain": raw, "status": "invalid domain", "note": str(exc)}
        try:
            company = await client.company(domain)
        except TellError as exc:
            return {"domain": domain, "status": "error", "note": str(exc)}
        return coverage_row(domain, company)

    health, rows = await asyncio.gather(
        _health(client), asyncio.gather(*(one(raw) for raw in domains))
    )
    days = [day for row in rows if (day := _day(row.get("as_of")))]
    as_of = min(days).isoformat() if days else None
    return {"snapshot": _snapshot(client, as_of, health), "domains": rows}


# --- prompt -----------------------------------------------------------------------------------


def _receipt_line(index: int, c: Mapping[str, Any]) -> str:
    family = f" ({c['role_family']})" if c.get("role_family") else ""
    line = (
        f"{index}. {c.get('type')}{family}, {c.get('occurred_at')}, contribution "
        f"{c.get('contribution')}: {c.get('summary')}\n   receipt: {c.get('url')}"
    )
    attribution = c.get("attribution")
    if isinstance(attribution, Mapping):
        note = attribution.get("license_note")
        line += (
            f"\n   source: {attribution.get('source_name')}"
            f" <{attribution.get('source_url')}>"
            f" ({attribution.get('license_name')}{f', {note}' if note else ''})"
            f" <{attribution.get('license_url')}>"
        )
    return line


def why_now_text(
    domain: str, company: Mapping[str, Any] | None, snapshot: Mapping[str, Any] | None = None
) -> str:
    """The ``why_now_email`` prompt body for ``domain`` and its fetched company object.

    ``snapshot`` is its :func:`snapshot_status`. A current one (or none) adds nothing. A
    historical one opens with the warning the user must be given, and a demo asks for no draft.
    """
    status = snapshot.get("status") if snapshot else "current"
    if snapshot is None or status == "current":
        return _why_now(domain, company)
    if status == "demo":
        return (
            f"{snapshot.get('notice')} {domain} is an invented account, so no outreach should be "
            "written. Tell the user this is demo data and do not draft an email."
        )
    generated = str(snapshot.get("generated_at") or "")
    day = snapshot.get("as_of") or generated[:10] or "an unknown date"
    return (
        f"Before anything else, tell the user that this is a historical snapshot as of {day}, not "
        f'a current reading. {snapshot.get("notice")} If they still want a draft, write "as of '
        f'{day}" in each sentence and do not present any signal as recent.\n\n'
        + _why_now(domain, company)
    )


def _why_now(domain: str, company: Mapping[str, Any] | None) -> str:
    if company is None:
        return (
            f"tell has no published data for {domain}: it is not monitored, or quiet for 180 "
            "days. Tell the user there is no evidence-backed 'why now' for this account and do "
            "not invent one. Suggest the watch_accounts tool to start monitoring it."
        )
    top = _contributions(company)[:2]
    if not top:
        return (
            f"tell monitors {domain} but it has no live signal (score {company.get('score')}). "
            "Tell the user there is no evidence-backed 'why now' and do not invent one."
        )
    lines = "\n".join(_receipt_line(i, c) for i, c in enumerate(top, start=1))
    name = company.get("name") or domain
    return (
        f"Write the 'why now' for an outreach email to {name} ({domain}): exactly two "
        f"sentences, built only from the top {len(top)} tell signal(s) below. Each sentence "
        "states one signal in plain words with its date and ends with its receipt URL in "
        "parentheses. Where a receipt names a source, credit that source in the sentence. "
        "No claims beyond the receipts, no superlatives, no guesses about intent.\n\n"
        f"Data as of {company.get('as_of')} (score {company.get('score')}, profile "
        f"{company.get('profile')}):\n{lines}\n\n"
        "After the two sentences, list the receipt URLs you cited under 'Receipts:'."
    )


@mcp.prompt(
    name="why_now_email",
    description=(
        "The two-sentence 'why now' for an outreach email to a domain, built from its top two "
        "tell contributions, each cited by its receipt URL."
    ),
)
async def why_now_email(domain: str) -> str:
    """Fetch ``domain`` and return the prompt text with its top two receipts inlined."""
    try:
        name = normalize_domain(domain)
    except ValueError as exc:
        return f"{exc}. Ask the user for the company's domain."
    try:
        client = _client()
        company, health = await asyncio.gather(client.company(name), _health(client))
    except (TellError, ToolError) as exc:
        return (
            f"tell's data for {name} could not be fetched ({exc}). Tell the user, and do not "
            "write a 'why now' without receipts."
        )
    as_of = company.get("as_of") if company else None
    return why_now_text(name, company, _snapshot(client, as_of, health))


# --- entry point ------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tell-mcp",
        description=(
            "MCP server (stdio) for tell buying signals: tools watch_accounts, in_market, "
            "explain, events, coverage and the why_now_email prompt."
        ),
        epilog=(
            "Environment: TELL_BASE_URL (default https://karank2512.github.io/tell-data), "
            "TELL_API_KEY and TELL_API_URL (optional, the FastAPI service), "
            "TELL_INTAKE_FORM_URL (optional watchlist intake form), "
            "TELL_DEMO (latest or a date: same as --demo). "
            "Docs: https://github.com/karank2512/tell-ai/blob/main/docs/mcp.md"
        ),
    )
    parser.add_argument("--version", action="version", version=f"tell-mcp {__version__}")
    parser.add_argument(
        "--demo",
        nargs="?",
        const=demo.DEFAULT_DATE,
        choices=demo.DATES,
        metavar="DATE",
        help=(
            "serve the packaged synthetic demo (invented accounts, offline) as of DATE: "
            f"{' or '.join(demo.DATES)} (default {demo.DEFAULT_DATE})"
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """``tell-mcp``: parse ``--help``, ``--version`` and ``--demo``, then serve over stdio."""
    args = _parser().parse_args(argv)
    if args.demo:
        os.environ["TELL_DEMO"] = args.demo
    mcp.run("stdio")


if __name__ == "__main__":
    main()
