"""``tell-mcp --demo`` and ``TELL_DEMO``: the packaged synthetic demo, offline (ADR 0048)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from mcp.client import Client

from tell_mcp import demo
from tell_mcp import server as srv
from tell_mcp.client import DEMO_BASE_URL, DemoTransport, TellClient, TellError
from tell_mcp.server import ToolError

FIRST, LAST = demo.DATES
ALDER, BIRCH, CEDAR = (
    "alder-logistics.example",
    "birch-health.example",
    "cedar-robotics.example",
)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No request may leave the process, and no configuration may leak between tests.

    ``setenv`` before ``delenv`` makes monkeypatch restore the variable even when ``main`` sets it.
    """
    monkeypatch.setenv("TELL_DEMO", "")
    monkeypatch.delenv("TELL_DEMO")
    with respx.mock() as router:
        yield
        assert router.calls.call_count == 0


def _use(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("TELL_DEMO", value)


# --- the tools ------------------------------------------------------------------------------------


def test_in_market_shows_the_decision_and_both_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, "latest")
    out = asyncio.run(srv.in_market("demo"))
    assert out["as_of"] == LAST
    assert out["snapshot"]["status"] == "demo"
    assert [(a["domain"], a["score"]) for a in out["accounts"]] == [(ALDER, 7.7)]
    assert [(e["domain"], e["reason"]) for e in out["not_in_market"]] == [
        (
            CEDAR,
            (
                "top signal dated 2026-09-25 is older than since_days=7 before 2026-10-20; hiring "
                "is unknown for this account (job board not read), not zero"
            ),
        ),
        (BIRCH, "score 0.4 is below min_score 6.0"),
    ]
    assert out["not_in_market"][0]["coverage_note"] == "unsupported:workday"


def test_in_market_two_weeks_earlier_has_no_account(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, FIRST)
    out = asyncio.run(srv.in_market("demo"))
    assert (out["as_of"], out["accounts"]) == (FIRST, [])
    assert out["snapshot"]["status"] == "demo"
    assert {e["domain"]: e["reason"] for e in out["not_in_market"]} == {
        ALDER: "score 4.1 is below min_score 6.0",
        BIRCH: "score 0.5 is below min_score 6.0",
        CEDAR: (
            "top signal dated 2026-09-25 is older than since_days=7 before 2026-10-06; hiring is "
            "unknown for this account (job board not read), not zero"
        ),
    }


@pytest.mark.parametrize("day", demo.DATES)
def test_every_result_is_labelled_demo_and_hides_the_excluded_story(
    monkeypatch: pytest.MonkeyPatch, day: str
) -> None:
    _use(monkeypatch, day)
    domains = [ALDER, BIRCH, CEDAR]

    async def calls() -> list[dict[str, Any]]:
        out = [await srv.in_market("demo", min_score=0), await srv.coverage(domains)]
        for domain in domains:
            out += [await srv.explain(domain), await srv.events(domain)]
        out.append(await srv.explain("other.example"))
        return out

    (title,) = [e["title"] for e in demo.ledger()["excluded"]]
    for result in asyncio.run(calls()):
        assert result["snapshot"]["status"] == "demo"
        assert "invented companies, not live" in result["snapshot"]["notice"]
        assert title not in str(result)
        assert "news.google.com" not in str(result)


def test_explain_and_coverage_give_the_receipts_and_the_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, "1")
    alder = asyncio.run(srv.explain(ALDER))
    assert len(alder["contributions"][0]["postings"]) == 5
    cedar = asyncio.run(srv.coverage([CEDAR]))["domains"][0]
    assert {"signal": "hiring_velocity", "reason": "unsupported_board:workday"} in cedar["missing"]
    assert "unknown, not zero" in cedar["note"]


def test_nothing_can_be_requested_or_drafted_from_the_demo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, "true")
    out = asyncio.run(srv.watch_accounts(["acme.com"], "My list"))
    assert (out["status"], out["form_url"]) == ("demo", None)
    assert "nothing can be requested" in out["message"]
    assert "do not draft an email" in asyncio.run(srv.why_now_email(ALDER))


# --- configuration --------------------------------------------------------------------------------


def test_demo_mode_ignores_the_site_and_the_api_key() -> None:
    client = TellClient.from_env(
        {
            "TELL_DEMO": "latest",
            "TELL_BASE_URL": "https://tell-data.test",
            "TELL_API_KEY": "tell_k",
            "TELL_API_URL": "https://api.tell.test",
        }
    )
    assert client.demo
    assert client.base_url == DEMO_BASE_URL
    assert not client.uses_api
    watchlist = asyncio.run(client.watchlist("demo"))
    assert watchlist is not None
    assert watchlist["as_of"] == LAST
    assert asyncio.run(client.weekly()) is None
    assert not TellClient.from_env({"TELL_DEMO": ""}).demo


def test_an_unknown_demo_date_is_an_error_not_real_data(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TellError, match="2026-10-06 or 2026-10-20"):
        TellClient.from_env({"TELL_DEMO": "2026-10-07"})
    _use(monkeypatch, "yes")
    with pytest.raises(ToolError, match="not a demo snapshot"):
        asyncio.run(srv.in_market("demo"))
    assert "not a demo snapshot" in asyncio.run(srv.why_now_email(ALDER))


@pytest.mark.parametrize(
    ("argv", "expected"), [(["--demo"], LAST), (["--demo", FIRST], FIRST), ([], None)]
)
def test_main_sets_the_demo_date_before_serving(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], expected: str | None
) -> None:
    served: list[str | None] = []
    monkeypatch.setattr(
        srv.mcp, "run", lambda transport: served.append(os.environ.get("TELL_DEMO"))
    )
    srv.main(argv)
    assert served == [expected]


def test_main_rejects_an_unknown_demo_date(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(srv.mcp, "run", lambda transport: pytest.fail("must not serve"))
    with pytest.raises(SystemExit) as stopped:
        srv.main(["--demo", "2026-10-07"])
    assert stopped.value.code == 2
    error = capsys.readouterr().err
    assert all(day in error for day in demo.DATES)


def test_the_demo_works_through_the_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, "latest")

    async def session() -> Any:
        async with Client(srv.mcp) as client:
            return await client.call_tool("in_market", {"watchlist": "demo"})

    result = asyncio.run(session())
    assert result.is_error is False
    assert ALDER in result.content[0].text


# --- the transport --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v0/weekly/latest.json",
        "/api/v0/companies/other.example.json",
        "/api/v0/",
        "/api/v0/companies",
        "/health.json",
        "/ledger.json",
        "/x/api/v0/health.json",
        "/api/v0/../../../ledger.json",
        "/api/v0/%2e%2e/%2e%2e/%2e%2e/ledger.json",
        "/api/v0/companies/..%2f..%2f..%2f..%2fledger.json",
        "/api/v0//health.json",
    ],
)
def test_transport_answers_404_for_anything_but_a_packaged_file(path: str) -> None:
    async def get() -> httpx.Response:
        async with httpx.AsyncClient(transport=DemoTransport(LAST)) as http:
            return await http.get(DEMO_BASE_URL + path)

    assert asyncio.run(get()).status_code == 404


def test_transport_serves_reads_only() -> None:
    async def both() -> tuple[int, int]:
        async with httpx.AsyncClient(transport=DemoTransport(LAST)) as http:
            url = f"{DEMO_BASE_URL}/api/v0/health.json"
            return (await http.get(url)).status_code, (await http.post(url)).status_code

    assert asyncio.run(both()) == (200, 404)


def test_read_refuses_other_dates_and_traversal() -> None:
    assert demo.read("2026-10-07", "health.json") is None
    assert demo.read("..", "health.json") is None
    assert demo.read(LAST, "../../../ledger.json") is None
    assert demo.read(LAST, "") is None
    assert demo.read(LAST, "health.json") is not None
