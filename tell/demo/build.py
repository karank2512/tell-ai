"""Replay the demo's synthetic inputs into the snapshots ``tell-mcp`` ships (ADR 0048).

Pure: :func:`build` takes the parsed ``inputs.json`` and returns file contents. Nothing here
reimplements a rule. Each input goes through the shipped source policy
(:func:`~tell.ops.source_eligibility.classify_event`), the shipped decay and magnitude formulas
(:mod:`tell.signals.scoring`, the ``default`` profile as shipped), the shipped rounding and
schemas (:mod:`tell.publish.json_api`) and the shipped enrichment gate
(:func:`tell.signals.gate.decide`).

For each date the output holds ``<date>/api/v0/`` (``health.json``, ``watchlists/demo.json``,
``companies/<domain>.json``). ``ledger.json`` holds what has no place in that contract: the
decision per account and date, what changed between the dates, and the inputs the source policy
excluded. An excluded input appears in the ledger and nowhere else.

The inputs are refused unless they declare themselves synthetic and stay on reserved ``.example``
names, so this cannot be pointed at a real company.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tell.collectors.base import iso_utc, parse_iso
from tell.ops.source_eligibility import Decision, classify_event
from tell.publish.health import Health
from tell.publish.json_api import (
    apportion_tenths,
    build_health_json,
    round_half_up,
    validate_company_json,
    validate_health_json,
    validate_watchlist_json,
)
from tell.publish.status import Collection
from tell.publish.weekly import velocity_postings
from tell.signals.gate import decide
from tell.signals.profiles import DEFAULT_PROFILE_NAME, Profile, load_profiles
from tell.signals.scoring import (
    EXPIRY_HALF_LIVES,
    WHY_NOT_HIGHER_DAYS,
    SignalView,
    contribution,
    funding_magnitude,
    heat,
    score_instant,
    summarize,
)
from tell.signals.velocity import HIRING_VELOCITY

__all__ = ["GENERATED_BY", "INPUTS_PATH", "NOTES", "DemoInputError", "build", "load_inputs"]

INPUTS_PATH = Path(__file__).resolve().parent / "inputs.json"
GENERATED_BY = "https://github.com/karank2512/tell-ai/tree/main/tell/demo"
"""``generated_by`` of every demo file: a fixed link, so the output depends on the inputs alone."""

NOTES: tuple[str, ...] = (
    (
        "The enrichment gate normally runs on an event that crosses the alert threshold. Here "
        "it is applied to the contributions as of each date, with no CRM lookup, no earlier credit "
        "on the account and budget available."
    ),
    (
        "The same-name label on the excluded story is the fixture author's annotation. The "
        "pipeline excluded the story by source policy, not by recognising a different entity."
    ),
    (
        "Nothing here measures whether a signal predicts anything. The companies, filings, "
        "postings and headline are invented."
    ),
)

_RESERVED = ".example"
_UNREAD = ("no_board", "unsupported:", "dead:", "paused:")


class DemoInputError(ValueError):
    """``inputs.json`` is not safe to present as a synthetic demo."""


@dataclass(frozen=True)
class _Input:
    """One input event with its source-policy decision and the signal it stands for."""

    raw: Mapping[str, Any]
    decision: Decision
    view: SignalView


@dataclass(frozen=True)
class _Part:
    """One signal with a positive contribution at one date, as shown."""

    view: SignalView
    value: float
    shown: float


def load_inputs(path: Path = INPUTS_PATH) -> dict[str, Any]:
    """The parsed inputs file."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --- reading the inputs -------------------------------------------------------------------------


def _require_reserved(host: str | None, what: str) -> None:
    if host is None or not host.endswith(_RESERVED):
        msg = f"{what}: {host!r} is not a reserved {_RESERVED} name"
        raise DemoInputError(msg)


def _read(
    account: Mapping[str, Any], company_id: int, first_id: int, profile: Profile
) -> list[_Input]:
    _require_reserved(str(account["domain"]), "company domain")
    out: list[_Input] = []
    for offset, raw in enumerate(account["inputs"]):
        payload = raw["payload"]
        decision = classify_event(raw["source"], raw["type"], raw["url"], payload)
        if decision.eligible:
            urls = [raw["url"], *(p["url"] for p in payload.get("counted_postings", ()))]
            for url in urls:
                _require_reserved(urlsplit(url).hostname, f"receipt URL of {raw['id']}")
        signal = raw["signal"]
        magnitude = signal.get("magnitude")
        if magnitude is None:
            magnitude = funding_magnitude(payload.get("total_offering_amount"))
        occurred_at = parse_iso(raw["occurred_at"])
        view = SignalView(
            id=first_id + offset,
            company_id=company_id,
            event_id=raw["id"],
            signal_type=signal["type"],
            role_family=signal.get("role_family"),
            magnitude=Decimal(str(magnitude)),
            half_life_days=profile.half_life_days[signal["type"]],
            starts_at=occurred_at,
            url=raw["url"],
            occurred_at=occurred_at,
            payload=payload,
        )
        out.append(_Input(raw=raw, decision=decision, view=view))
    return out


# --- one account at one date ------------------------------------------------------------------------


def _parts(inputs: Sequence[_Input], profile: Profile, as_of: date) -> tuple[list[_Part], float]:
    """The signals behind the score at ``as_of``, largest first, and the unrounded score."""
    t = score_instant(as_of)
    scored = [(i.view, contribution(i.view, profile, t)) for i in inputs if i.decision.eligible]
    scored = sorted((p for p in scored if p[1] > 0), key=lambda p: (-p[1], p[0].id))
    total = sum(value for _, value in scored)
    shown = apportion_tenths([value for _, value in scored], total)
    return [_Part(v, value, s) for (v, value), s in zip(scored, shown, strict=True)], total


def _decayed(inputs: Sequence[_Input], profile: Profile, as_of: date) -> list[dict[str, Any]]:
    """``why_not_higher``: signals whose contribution reached zero in the 30 days to ``as_of``."""
    t = score_instant(as_of)
    rows: list[tuple[datetime, dict[str, Any]]] = []
    for item in inputs:
        view = item.view
        expired = view.starts_at + timedelta(
            days=EXPIRY_HALF_LIVES * profile.half_life_days[view.signal_type]
        )
        if item.decision.eligible and t - timedelta(days=WHY_NOT_HIGHER_DAYS) < expired <= t:
            row = _typed(view) | {
                "decayed_at": expired.date().isoformat(),
                "url": view.url,
                "summary": summarize(view),
            }
            rows.append((expired, row))
    return [row for _, row in sorted(rows, key=lambda r: r[0], reverse=True)]


def _typed(view: SignalView) -> dict[str, Any]:
    out: dict[str, Any] = {"type": view.signal_type}
    if view.role_family:
        out["role_family"] = view.role_family
    return out


def _company(
    account: Mapping[str, Any],
    inputs: Sequence[_Input],
    scored: tuple[list[_Part], float],
    profile: Profile,
    as_of: date,
) -> dict[str, Any]:
    parts, total = scored
    contributions: list[dict[str, Any]] = []
    for part in parts:
        view = part.view
        entry = _typed(view) | {
            "contribution": part.shown,
            "occurred_at": view.occurred_at.date().isoformat(),
            "summary": summarize(view),
            "url": view.url,
        }
        if view.signal_type == HIRING_VELOCITY:
            entry["postings"] = velocity_postings(dict(view.payload), view.occurred_at)
        contributions.append(entry)
    note = str(account["coverage_note"])
    t = score_instant(as_of)
    company = {
        "domain": account["domain"],
        "name": account["name"],
        "as_of": as_of.isoformat(),
        "profile": profile.name,
        "score": round_half_up(total),
        "contributions": contributions,
        "open_postings": account["open_postings"],
        "long_open_roles": account["long_open_roles"],
        "sources": {
            "ats": "no_board" if note.startswith(_UNREAD) else note,
            "edgar_cik": account["edgar_cik"],
            # As the publisher sets it: any news event on record counts, an excluded one included.
            "news": any(i.raw["source"] == "news" and i.view.occurred_at <= t for i in inputs),
            "coverage_note": note,
        },
        "generated_by": GENERATED_BY,
        "why_not_higher": _decayed(inputs, profile, as_of),
    }
    validate_company_json(company)
    return company


def _decision(
    parts: Sequence[_Part], total: float, coverage_note: str, profile: Profile
) -> dict[str, Any]:
    """The gate's verdict, or no action below the profile's alert threshold."""
    if total < profile.alert_threshold:
        return {"verdict": "no_action", "reason": "below_alert_threshold"}
    verdict = decide(
        [
            {"signal_type": p.view.signal_type, "url": p.view.url, "contribution": p.value}
            for p in parts
        ],
        coverage_note=coverage_note,
    )
    return {
        "verdict": verdict.verdict,
        "reasons": verdict.reasons,
        "families": verdict.families,
        "line": verdict.line,
    }


# --- between the dates and across accounts ------------------------------------------------------


def _changes(before: Sequence[_Part], after: Sequence[_Part]) -> list[dict[str, Any]]:
    """Per signal: new, decayed or gone, with both shown values. They add up to the score's."""
    was = {p.view.id: p for p in before}
    now = {p.view.id: p for p in after}
    out: list[dict[str, Any]] = []
    for part in [*after, *(p for p in before if p.view.id not in now)]:
        view = part.view
        old = was[view.id].shown if view.id in was else 0.0
        new = now[view.id].shown if view.id in now else 0.0
        kind = "new" if view.id not in was else "decayed" if view.id in now else "gone"
        out.append(
            {"change": kind}
            | _typed(view)
            | {
                "occurred_at": view.occurred_at.date().isoformat(),
                "summary": summarize(view),
                "before": old,
                "after": new,
                "difference": round_half_up(new - old),
            }
        )
    return out


def _excluded(
    account: Mapping[str, Any], inputs: Sequence[_Input], dates: Sequence[date]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in inputs:
        seen = [d.isoformat() for d in dates if item.view.occurred_at <= score_instant(d)]
        if item.decision.eligible or not seen:
            continue
        row = {
            "domain": account["domain"],
            "input": item.raw["id"],
            "source": item.raw["source"],
            "type": item.raw["type"],
            "occurred_at": item.view.occurred_at.date().isoformat(),
            "title": summarize(item.view),
            "url": item.view.url,
            "reason": item.decision.reason.value,
            "policy_version": item.decision.policy_version,
            "excluded_on": seen,
        }
        if item.raw.get("fixture_note"):
            row["fixture_note"] = item.raw["fixture_note"]
        out.append(row)
    return out


def _dump(obj: Any) -> bytes:
    """The bytes :func:`tell.publish.site.write_json` would write."""
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def build(inputs: Mapping[str, Any]) -> dict[str, bytes]:
    """Every packaged demo file, by path relative to ``tell_mcp/demo``.

    Raises :class:`DemoInputError` unless the inputs are marked synthetic, every company domain
    is a reserved ``.example`` name, and so is the host of every receipt an eligible input cites.
    """
    if inputs.get("synthetic") is not True:
        msg = 'the inputs must declare "synthetic": true'
        raise DemoInputError(msg)
    profile = load_profiles(private_dir=None)[DEFAULT_PROFILE_NAME]
    dates = [date.fromisoformat(d) for d in inputs["dates"]]
    first, last = dates[0], dates[-1]
    accounts = list(inputs["accounts"])
    read = {
        n: _read(account, n, 1 + sum(len(a["inputs"]) for a in accounts[:n]), profile)
        for n, account in enumerate(accounts)
    }
    parts = {(n, d): _parts(read[n], profile, d) for n in read for d in dates}

    files: dict[str, bytes] = {}
    for day in dates:
        api = f"{day.isoformat()}/api/v0"
        companies = {
            n: _company(account, read[n], parts[n, day], profile, day)
            for n, account in enumerate(accounts)
        }
        for company in companies.values():
            files[f"{api}/companies/{company['domain']}.json"] = _dump(company)
        heats = heat({n: parts[n, day][1] for n in companies})
        members = [_with_heat(company, heats[n]) for n, company in companies.items()]
        watchlist = {
            **inputs["watchlist"],
            "profile": profile.name,
            "as_of": day.isoformat(),
            "generated_by": GENERATED_BY,
            "companies": sorted(members, key=lambda c: (-c["score"], c["domain"])),
        }
        validate_watchlist_json(watchlist)
        files[f"{api}/watchlists/{watchlist['slug']}.json"] = _dump(watchlist)
        generated_at = iso_utc(datetime.combine(day, time(12), UTC))
        health = build_health_json(
            Health(generated_at=generated_at, sources=[], freshness_p95_h=None),
            collection=Collection("demo"),
        ) | {"generated_by": GENERATED_BY}
        validate_health_json(health)
        files[f"{api}/health.json"] = _dump(health)

    files["ledger.json"] = _dump(
        {
            "synthetic": True,
            "profile": profile.name,
            "alert_threshold": profile.alert_threshold,
            "dates": [d.isoformat() for d in dates],
            "accounts": [
                {
                    "domain": account["domain"],
                    "name": account["name"],
                    "coverage_note": account["coverage_note"],
                    "snapshots": {
                        d.isoformat(): {
                            "score": round_half_up(parts[n, d][1]),
                            "decision": _decision(*parts[n, d], account["coverage_note"], profile),
                        }
                        for d in dates
                    },
                    "score_change": round_half_up(
                        round_half_up(parts[n, last][1]) - round_half_up(parts[n, first][1])
                    ),
                    "changes": _changes(parts[n, first][0], parts[n, last][0]),
                }
                for n, account in enumerate(accounts)
            ],
            "excluded": [
                row
                for n, account in enumerate(accounts)
                for row in _excluded(account, read[n], dates)
            ],
            "notes": list(NOTES),
            "generated_by": GENERATED_BY,
        }
    )
    return files


def _with_heat(company: Mapping[str, Any], value: int) -> dict[str, Any]:
    """``company`` with ``heat`` after ``score``, where the publisher puts it."""
    out: dict[str, Any] = {}
    for key, item in company.items():
        out[key] = item
        if key == "score":
            out["heat"] = value
    return out
