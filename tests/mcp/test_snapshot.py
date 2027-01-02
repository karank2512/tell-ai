"""What tell-mcp says about the age of the data it returns, and why an account is left out.

ADR 0047. The fixture site was generated at 2026-10-06T12:00:00Z with ``as_of`` 2026-10-06.
"""

from __future__ import annotations

import asyncio
import copy
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx

from tell_mcp import server as srv
from tests.mcp.conftest import FIXTURES

GENERATED_AT = datetime(2026, 10, 6, 12, tzinfo=UTC)
LATER = datetime(2027, 1, 2, 9, tzinfo=UTC)
HEALTH = "/api/v0/health.json"


def _load(path: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "api/v0" / path).read_text(encoding="utf-8"))
    return data


def _set_clock(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    monkeypatch.setattr(srv, "_now", lambda: now)


def _read_all() -> dict[str, dict[str, Any]]:
    """Every read tool's result on an account and a list the fixture site publishes."""

    async def calls() -> list[dict[str, Any]]:
        return [
            await srv.in_market("pilot"),
            await srv.explain("northwind.example"),
            await srv.events("northwind.example"),
            await srv.coverage(["northwind.example"]),
        ]

    return dict(
        zip(("in_market", "explain", "events", "coverage"), asyncio.run(calls()), strict=True)
    )


# --- age ------------------------------------------------------------------------------------------


def test_a_day_old_snapshot_is_never_reported_as_current(
    site: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_clock(monkeypatch, GENERATED_AT + timedelta(days=1, seconds=1))
    for tool, out in _read_all().items():
        assert out["snapshot"]["status"] == "stale", tool
        assert "2026-10-06" in out["snapshot"]["notice"], tool
        assert "1 day old" in out["snapshot"]["notice"], tool
    _set_clock(monkeypatch, LATER)
    for tool, out in _read_all().items():
        snapshot = out["snapshot"]
        assert (snapshot["status"], snapshot["age_days"]) == ("stale", 88), tool
        assert snapshot["checked_at"] == "2027-01-02", tool
        assert snapshot["notice"] == (
            "Data as of 2026-10-06, 88 days old. tell's published snapshot has not been rebuilt "
            "for more than 24 hours, so scheduled collection may be paused. Treat every score and "
            "signal as historical and say the date."
        ), tool


def test_a_snapshot_exactly_a_day_old_is_still_current(
    site: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary the site's pages use: more than 24 hours, not 24 hours."""
    _set_clock(monkeypatch, GENERATED_AT + timedelta(days=1))
    for tool, out in _read_all().items():
        assert out["snapshot"] == {
            "status": "current",
            "as_of": "2026-10-06",
            "generated_at": "2026-10-06T12:00:00+00:00",
            "age_days": 1,
            "checked_at": "2026-10-07",
            "paused_since": None,
            "stale_sources": ["edgar", "greenhouse"],
            "notice": "Data as of 2026-10-06, generated 2026-10-06 12:00 UTC.",
        }, tool


STALE_DESPITE_HEALTH = (
    "Data as of 2026-10-06, 48 days old. tell's health report was generated more recently "
    "(2026-11-23 12:00 UTC), but this data was not rebuilt with it. Treat every score and signal "
    "as historical and say the date."
)


def test_a_newer_health_file_never_makes_old_data_current(
    site: respx.MockRouter,
    overrides: dict[str, httpx.Response | Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``tell publish health`` rewrites health.json alone: accounts stay at 2026-10-06."""
    health = _load("health.json") | {"generated_at": "2026-11-23T12:00:00+00:00"}
    overrides[HEALTH] = httpx.Response(200, json=health)
    _set_clock(monkeypatch, datetime(2026, 11, 23, 13, tzinfo=UTC))
    results = _read_all()
    assert set(results) == {"in_market", "explain", "events", "coverage"}
    for tool, out in results.items():
        snapshot = out["snapshot"]
        assert snapshot["status"] == "stale", tool
        assert (snapshot["as_of"], snapshot["age_days"]) == ("2026-10-06", 48), tool
        assert snapshot["generated_at"] == "2026-11-23T12:00:00+00:00", tool
        assert snapshot["notice"] == STALE_DESPITE_HEALTH, tool
    prompt = asyncio.run(srv.why_now_email("northwind.example"))
    assert prompt.startswith(
        "Before anything else, tell the user that this is a historical snapshot as of 2026-10-06, "
        f"not a current reading. {STALE_DESPITE_HEALTH}"
    )
    assert 'write "as of 2026-10-06" in each sentence' in prompt


def test_a_late_build_stays_current_across_midnight(
    site: respx.MockRouter,
    overrides: dict[str, httpx.Response | Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Built at 23:00 UTC, read 19 hours later: the date has changed, the data is not old."""
    health = _load("health.json") | {"generated_at": "2026-10-06T23:00:00+00:00"}
    overrides[HEALTH] = httpx.Response(200, json=health)
    _set_clock(monkeypatch, datetime(2026, 10, 7, 18, tzinfo=UTC))
    for tool, out in _read_all().items():
        assert (out["snapshot"]["status"], out["snapshot"]["age_days"]) == ("current", 1), tool
    prompt = asyncio.run(srv.why_now_email("northwind.example"))
    assert prompt.startswith("Write the 'why now'")


@pytest.mark.parametrize(
    ("generated_at", "now", "expected"),
    [
        # A build of 2026-10-06 keeps its full 24 hours, whatever time of day it ran.
        ("2026-10-06T00:00:00Z", "2026-10-07T00:00:00Z", "current"),
        ("2026-10-06T23:59:59.999999Z", "2026-10-07T23:59:59.999999Z", "current"),
        ("2026-10-06T23:00:00Z", "2026-10-07T23:00:00.000001Z", "stale"),
        # health.json rebuilt later: the data date decides once its day ended 24 hours ago.
        ("2026-10-07T20:00:00Z", "2026-10-07T23:59:59.999999Z", "current"),
        ("2026-10-07T20:00:00Z", "2026-10-08T00:00:00Z", "stale"),
        ("2026-10-08T00:00:01Z", "2026-10-08T00:00:01Z", "stale"),
        # A fraction of a second counts at the 24-hour boundary, as it does on a page.
        ("2026-10-06T12:00:00.500000Z", "2026-10-07T12:00:00.500000Z", "current"),
        ("2026-10-06T12:00:00.500000Z", "2026-10-07T12:00:00.501000Z", "stale"),
    ],
)
def test_the_boundary_of_data_from_2026_10_06(generated_at: str, now: str, expected: str) -> None:
    snapshot = srv.snapshot_status(
        "2026-10-06", {"generated_at": generated_at}, now=datetime.fromisoformat(now)
    )
    assert snapshot["status"] == expected


def test_a_declared_pause_overrides_a_fresh_snapshot(
    site: respx.MockRouter, overrides: dict[str, httpx.Response | Exception]
) -> None:
    paused = _load("health.json") | {"collection": {"status": "paused", "since": "2026-10-06"}}
    overrides[HEALTH] = httpx.Response(200, json=paused)
    for tool, out in _read_all().items():
        assert out["snapshot"]["status"] == "paused", tool
        assert out["snapshot"]["paused_since"] == "2026-10-06", tool
        assert out["snapshot"]["notice"] == (
            "Collection is paused since 2026-10-06. Data is a historical snapshot as of "
            "2026-10-06. Nothing here is current."
        ), tool


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(404),
        httpx.Response(503),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"generated_at": "yesterday", "stale_sources": "edgar"}),
        httpx.Response(200, json={"generated_at": None, "collection": "paused"}),
        httpx.ConnectError("down"),
    ],
)
def test_an_unreadable_health_file_never_fails_a_tool_and_errs_toward_warning(
    site: respx.MockRouter,
    overrides: dict[str, httpx.Response | Exception],
    monkeypatch: pytest.MonkeyPatch,
    failure: httpx.Response | Exception,
) -> None:
    overrides[HEALTH] = failure
    for tool, out in _read_all().items():  # the day the data is from
        assert out["snapshot"]["status"] == "current", tool
        assert out["snapshot"]["generated_at"] is None, tool
        assert out["snapshot"]["stale_sources"] == [], tool
        assert out["snapshot"]["notice"] == "Data as of 2026-10-06.", tool
    _set_clock(monkeypatch, datetime(2026, 10, 7, 0, 1, tzinfo=UTC))
    for tool, out in _read_all().items():
        assert out["snapshot"]["status"] == "stale", tool
        assert out["snapshot"]["notice"] == (
            "Data as of 2026-10-06, 1 day old. The time of tell's last build could not be read, so "
            "scheduled collection may be paused. Treat every score and signal as historical and "
            "say the date."
        ), tool


def test_snapshot_status_without_any_date_is_unknown() -> None:
    for health in (None, {}, {"generated_at": "2026-10-06"}):
        snapshot = srv.snapshot_status(None, health, now=LATER)
        assert snapshot["status"] == "unknown"
        assert (snapshot["as_of"], snapshot["generated_at"], snapshot["age_days"]) == (None,) * 3
        assert "Do not describe it as current" in snapshot["notice"]


def test_snapshot_status_dates_a_payload_that_has_none_by_its_build() -> None:
    """A domain tell does not monitor has no ``as_of``, but the snapshot still has an age."""
    health = {"generated_at": "2026-10-06T12:00:00"}  # naive means UTC
    fresh = srv.snapshot_status(None, health, now=GENERATED_AT)
    assert (fresh["status"], fresh["notice"]) == ("current", "Data generated 2026-10-06 12:00 UTC.")
    old = srv.snapshot_status(None, health, now=LATER)
    assert (old["status"], old["age_days"]) == ("stale", None)
    assert old["notice"].startswith("Data generated 2026-10-06 12:00 UTC.")
    health_paused = health | {"collection": {"status": "paused"}}
    paused = srv.snapshot_status(None, health_paused, now=GENERATED_AT)
    assert paused["notice"] == (
        "Collection is paused. Data is a historical snapshot generated 2026-10-06 12:00 UTC. "
        "Nothing here is current."
    )
    undated = srv.snapshot_status(None, {"collection": {"status": "paused"}}, now=LATER)
    assert undated["status"] == "paused"
    assert "of unknown date" in undated["notice"]


def test_snapshot_status_reads_offsets_and_the_data_date_of_a_timestamp() -> None:
    health = {"generated_at": "2026-10-06T14:00:00+02:00"}
    snapshot = srv.snapshot_status("2026-10-06T00:00:00Z", health, now=GENERATED_AT)
    assert snapshot["generated_at"] == "2026-10-06T12:00:00+00:00"
    assert (snapshot["as_of"], snapshot["age_days"]) == ("2026-10-06", 0)


def test_demo_data_is_demo_whatever_its_age_or_pause() -> None:
    paused = {"generated_at": "2026-10-06T12:00:00+00:00", "collection": {"status": "paused"}}
    declared = paused | {"collection": {"status": "demo"}}
    for snapshot in (
        srv.snapshot_status("2026-10-06", paused, now=LATER, demo=True),
        srv.snapshot_status("2026-10-06", declared, now=LATER),
    ):
        assert snapshot["status"] == "demo"
        assert snapshot["paused_since"] is None
        assert snapshot["notice"] == (
            "Synthetic demo data as of 2026-10-06: invented companies, not live."
        )


def test_coverage_dates_the_answer_by_its_oldest_row(
    site: respx.MockRouter,
    overrides: dict[str, httpx.Response | Exception],
) -> None:
    older = _load("companies/northwind.example.json") | {"as_of": "2026-10-04"}
    overrides["/api/v0/companies/northwind.example.json"] = httpx.Response(200, json=older)
    out = asyncio.run(srv.coverage(["quillstone.example", "northwind.example", "gone.example"]))
    assert out["snapshot"]["as_of"] == "2026-10-04"
    assert out["domains"][2]["status"] == "not monitored"
    assert asyncio.run(srv.coverage([]))["domains"] == []


# --- refusals -------------------------------------------------------------------------------------


def test_an_empty_in_market_answer_says_why_and_as_of_when(
    site: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This used to be a bare ``[]``, which reads as "nobody is in market"."""
    _set_clock(monkeypatch, LATER)
    out = asyncio.run(srv.in_market("pilot", min_score=50))
    assert out["accounts"] == []
    assert out["snapshot"]["status"] == "stale"
    companies = _load("watchlists/pilot.json")["companies"]
    assert [e["domain"] for e in out["not_in_market"]] == [c["domain"] for c in companies]
    assert [e["reason"] for e in out["not_in_market"]] == [
        f"score {c['score']} is below min_score 50" for c in companies
    ]


def _watchlist(**changes: Any) -> dict[str, Any]:
    """One account scoring 7.9, as of 2026-10-06: sales 2026-10-04, engineering 2026-10-01."""
    company = copy.deepcopy(_load("companies/northwind.example.json")) | changes
    return {"slug": "one", "as_of": "2026-10-06", "companies": [company, "junk"]}


def _reasons(watchlist: dict[str, Any], **filters: Any) -> list[dict[str, Any]]:
    wanted: dict[str, Any] = {"since_days": 7, "min_score": 6.0, "families": None} | filters
    rows = srv.select_in_market(watchlist, **wanted)
    return srv.explain_exclusions(watchlist, rows, **wanted, reference=date(2026, 10, 6))


def test_an_account_in_market_is_not_explained() -> None:
    assert _reasons(_watchlist()) == []


def test_exclusion_by_score() -> None:
    assert _reasons(_watchlist(), min_score=8.0) == [
        {
            "domain": "northwind.example",
            "name": "Northwind Example",
            "score": 7.9,
            "reason": "score 7.9 is below min_score 8.0",
        }
    ]
    (entry,) = _reasons(_watchlist(score=None))
    assert entry["reason"] == "score 0.0 is below min_score 6.0"


def test_exclusion_by_age_of_the_top_signal() -> None:
    (entry,) = _reasons(_watchlist(), since_days=1)
    assert entry["reason"] == (
        "top signal dated 2026-10-04 is older than since_days=1 before 2026-10-06"
    )


def test_exclusion_by_family() -> None:
    (entry,) = _reasons(_watchlist(), families=["finance"])
    assert entry["reason"] == "no hiring_velocity contribution in the requested families"


def test_exclusion_without_a_dated_contribution() -> None:
    for contributions in ([], [{"type": "funding", "contribution": 7.9, "occurred_at": None}]):
        (entry,) = _reasons(_watchlist(contributions=contributions))
        assert entry["reason"] == "no dated contribution"


@pytest.mark.parametrize("note", ["unsupported:workday", "dead:lever:acme", "paused:ashby:acme"])
def test_exclusion_of_an_account_whose_board_is_not_read_says_hiring_is_unknown(note: str) -> None:
    sources = {"ats": "no_board", "edgar_cik": None, "news": False, "coverage_note": note}
    (entry,) = _reasons(_watchlist(score=1.0, sources=sources))
    assert entry["coverage_note"] == note
    assert entry["reason"] == (
        "score 1.0 is below min_score 6.0; hiring is unknown for this account (job board not "
        "read), not zero"
    )
    (plain,) = _reasons(_watchlist(score=1.0, sources=sources | {"coverage_note": "no_board"}))
    assert "coverage_note" not in plain
    assert "unknown" not in plain["reason"]


# --- coverage -------------------------------------------------------------------------------------


FULL = {
    "ats": "lever:acme",
    "edgar_cik": "0009990009",
    "news": True,
    "coverage_note": "lever:acme",
}


@pytest.mark.parametrize(
    ("changes", "missing", "words"),
    [
        ({}, [], "restricted by source policy"),
        (
            {"ats": "no_board", "coverage_note": "no_board"},
            [{"signal": "hiring_velocity", "reason": "no_board_found"}],
            "no supported job board",
        ),
        (
            {"ats": "no_board", "coverage_note": "unsupported:workday"},
            [{"signal": "hiring_velocity", "reason": "unsupported_board:workday"}],
            "hiring is unknown, not zero",
        ),
        (
            {"ats": "no_board", "coverage_note": "dead:lever:acme"},
            [{"signal": "hiring_velocity", "reason": "board_unreadable:dead:lever:acme"}],
            "no longer read (dead:lever:acme)",
        ),
        ({"edgar_cik": None}, [{"signal": "funding", "reason": "no_sec_cik"}], "no SEC CIK"),
        (
            {"news": False},
            [{"signal": "news", "reason": "no_feed_or_news_event_on_record"}],
            "no news feed or news event",
        ),
    ],
)
def test_coverage_row_lists_what_is_missing_and_why(
    changes: dict[str, Any], missing: list[dict[str, str]], words: str
) -> None:
    sources = FULL | changes
    row = srv.coverage_row("acme.com", {"name": "Acme", "sources": sources})
    assert row["missing"] == missing
    assert words in row["note"]
    assert row["coverage_note"] == sources["coverage_note"]
    assert "all monitored" not in row["note"]


# --- words ----------------------------------------------------------------------------------------


def test_nothing_an_agent_reads_promises_a_schedule_or_a_present_tense(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TELL_INTAKE_FORM_URL", raising=False)
    texts = {t.name: t.description or "" for t in asyncio.run(srv.mcp.list_tools())}
    texts["instructions"] = srv.INSTRUCTIONS
    texts["message"] = asyncio.run(srv.watch_accounts(["acme.com"], "w"))["message"]
    for name, text in texts.items():
        for phrase in (
            "nightly",
            "a few times a day",
            "four a day",
            "in market now",
            "private by default",
        ):
            assert phrase not in text.lower(), (name, phrase)
    assert "`snapshot.status` is `stale` or `paused`" in srv.INSTRUCTIONS
    assert (
        "every read tool result (`in_market`, `explain`, `events`, `coverage`) carries `snapshot`"
    ) in srv.INSTRUCTIONS
    assert "snapshot" not in asyncio.run(srv.watch_accounts(["acme.com"], "w"))


def _snapshot(status: str) -> dict[str, Any]:
    health: dict[str, Any] = {"generated_at": GENERATED_AT.isoformat()}
    if status in ("paused", "demo"):
        health["collection"] = {"status": status}
    now = GENERATED_AT if status == "current" else LATER
    out = srv.snapshot_status("2026-10-06", health, now=now)
    assert out["status"] == status
    return out


def test_why_now_text_is_unchanged_on_current_data() -> None:
    company = _load("companies/northwind.example.json")
    plain = srv.why_now_text("northwind.example", company)
    assert srv.why_now_text("northwind.example", company, _snapshot("current")) == plain
    assert plain.startswith("Write the 'why now'")


@pytest.mark.parametrize("status", ["stale", "paused"])
def test_why_now_text_on_historical_data_opens_with_the_date(status: str) -> None:
    company = _load("companies/northwind.example.json")
    text = srv.why_now_text("northwind.example", company, _snapshot(status))
    assert text.startswith(
        "Before anything else, tell the user that this is a historical snapshot as of 2026-10-06"
    )
    assert 'write "as of 2026-10-06" in each sentence' in text
    assert srv.why_now_text("northwind.example", company) in text


def test_why_now_text_of_unknown_age_does_not_invent_a_date() -> None:
    snapshot = srv.snapshot_status(None, None, now=LATER)
    text = srv.why_now_text("gone.example", None, snapshot)
    assert "as of an unknown date" in text
    assert "not invent one" in text


def test_why_now_text_refuses_to_draft_from_demo_data() -> None:
    company = _load("companies/northwind.example.json")
    text = srv.why_now_text("northwind.example", company, _snapshot("demo"))
    assert "do not draft an email" in text
    assert "Write the 'why now'" not in text
    assert "receipt:" not in text


def test_the_prompt_reads_the_snapshot_and_survives_a_health_failure(
    site: respx.MockRouter,
    overrides: dict[str, httpx.Response | Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert asyncio.run(srv.why_now_email("northwind.example")).startswith("Write the 'why now'")
    _set_clock(monkeypatch, LATER)
    for failure in (None, httpx.ConnectError("down")):
        if failure:
            overrides[HEALTH] = failure
        text = asyncio.run(srv.why_now_email("northwind.example"))
        assert "historical snapshot as of 2026-10-06" in text
        assert "Write the 'why now'" in text
    unmonitored = asyncio.run(srv.why_now_email("gone.example"))
    assert "Tell the user there is no evidence-backed 'why now'" in unmonitored
