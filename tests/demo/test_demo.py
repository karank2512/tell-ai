"""The synthetic demo (ADR 0048): a faithful replay, and refusals that keep it synthetic."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import pytest
from lxml import html as lxml_html
from typer.testing import CliRunner

from tell.cli import app
from tell.demo import cli as demo_cli
from tell.demo.build import NOTES, DemoInputError, build, load_inputs
from tell.demo.cli import freeze
from tell.demo.render import _packaged
from tell.publish.json_api import (
    validate_company_json,
    validate_health_json,
    validate_watchlist_json,
)
from tell.signals.velocity import BASE_WINDOWS, MAGNITUDE_CAP, MIN_NEW7, MIN_RATIO, WINDOW
from tell_mcp import demo

PACKAGED = Path(str(files("tell_mcp").joinpath("demo")))
FIRST, LAST = demo.DATES
ALDER, BIRCH, CEDAR = (
    "alder-logistics.example",
    "birch-health.example",
    "cedar-robotics.example",
)
REPO_LINK = "https://github.com/karank2512/tell-ai/tree/main/tell/demo"
EXCLUDED_TITLE = "Birch Example, the board game, ships a second edition"


@pytest.fixture(scope="module")
def built() -> dict[str, bytes]:
    return build(load_inputs())


def _company(date: str, domain: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_packaged(date, f"companies/{domain}.json"))
    return data


def _account(domain: str) -> dict[str, Any]:
    (account,) = (a for a in demo.ledger()["accounts"] if a["domain"] == domain)
    return dict(account)


# --- the packaged files are a replay ------------------------------------------------------------


def test_packaged_demo_matches_a_fresh_replay(built: dict[str, bytes]) -> None:
    """A failure means a rule or an input moved: run ``tell demo freeze`` and read the diff."""
    packaged = {
        p.relative_to(PACKAGED).as_posix(): p.read_bytes() for p in PACKAGED.rglob("*.json")
    }
    assert packaged.keys() == built.keys()
    assert packaged == built
    assert build(load_inputs()) == built


def test_freeze_writes_the_replay_and_drops_what_it_no_longer_produces(
    tmp_path: Path, built: dict[str, bytes]
) -> None:
    gone = tmp_path / "2025-01-01" / "api" / "v0" / "health.json"
    gone.parent.mkdir(parents=True)
    gone.write_text("{}")
    kept = tmp_path / "__init__.py"
    kept.write_text("")
    assert freeze(tmp_path) == sorted(built)
    assert not gone.exists()
    assert {
        p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()
    } == built.keys() | {"__init__.py"}


def test_freeze_command_writes_to_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, built: dict[str, bytes]
) -> None:
    (tmp_path / "demo").mkdir()
    monkeypatch.setattr(demo_cli, "files", {"tell_mcp": tmp_path}.__getitem__)
    result = CliRunner().invoke(app, ["demo", "freeze"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"written": len(built)}
    assert (tmp_path / "demo" / "ledger.json").read_bytes() == built["ledger.json"]


def test_every_packaged_file_validates_and_declares_itself_a_demo() -> None:
    for day in demo.DATES:
        health = json.loads(_packaged(day, "health.json"))
        validate_health_json(health)
        assert health["collection"] == {"status": "demo"}
        assert health["generated_at"] == f"{day}T12:00:00+00:00"
        watchlist = json.loads(_packaged(day, f"watchlists/{demo.WATCHLIST}.json"))
        validate_watchlist_json(watchlist)
        scores = [c["score"] for c in watchlist["companies"]]
        assert scores == sorted(scores, reverse=True)
        for member in watchlist["companies"]:
            company = _company(day, member["domain"])
            validate_company_json(company)
            assert member == company | {"heat": member["heat"]}
        assert {c["domain"] for c in watchlist["companies"]} == {ALDER, BIRCH, CEDAR}
    assert demo.ledger()["synthetic"] is True
    with pytest.raises(FileNotFoundError):
        _packaged(FIRST, "companies/other.example.json")


# --- what it shows ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("domain", "first", "last"),
    [
        (ALDER, (4.1, [2.5, 1.6]), (7.7, [4.5, 1.8, 1.4])),
        (BIRCH, (0.5, [0.5]), (0.4, [0.4])),
        (CEDAR, (26.0, [24.2, 1.8]), (23.2, [21.7, 1.5])),
    ],
)
def test_scores_are_pinned_and_add_up(
    domain: str, first: tuple[float, list[float]], last: tuple[float, list[float]]
) -> None:
    for day, (score, parts) in ((FIRST, first), (LAST, last)):
        company = _company(day, domain)
        assert company["score"] == score
        assert [c["contribution"] for c in company["contributions"]] == parts
        assert sum(parts) == pytest.approx(score)
        assert company["why_not_higher"] == []
    account = _account(domain)
    assert account["score_change"] == pytest.approx(last[0] - first[0])
    assert sum(c["difference"] for c in account["changes"]) == pytest.approx(
        account["score_change"]
    )
    for change in account["changes"]:
        assert change["difference"] == pytest.approx(change["after"] - change["before"])
        assert change["change"] == ("new" if change["before"] == 0 else "decayed")


def test_alder_crosses_into_a_decision() -> None:
    decisions = _account(ALDER)["snapshots"]
    assert decisions[FIRST]["decision"] == {
        "verdict": "no_action",
        "reason": "below_alert_threshold",
    }
    assert decisions[LAST]["decision"]["verdict"] == "enrich"
    assert decisions[LAST]["decision"]["families"] == ["hiring_velocity", "leadership"]
    assert "coverage_ok" in decisions[LAST]["decision"]["reasons"]
    spike = _company(LAST, ALDER)["contributions"][0]
    assert (spike["type"], spike["occurred_at"]) == ("hiring_velocity", "2026-10-16")
    assert len(spike["postings"]) == 5


def test_birch_is_refused_and_its_namesake_story_reaches_no_consumer(
    built: dict[str, bytes],
) -> None:
    for day in demo.DATES:
        assert _account(BIRCH)["snapshots"][day]["decision"]["verdict"] == "no_action"
    (excluded,) = demo.ledger()["excluded"]
    assert (excluded["domain"], excluded["title"]) == (BIRCH, EXCLUDED_TITLE)
    assert excluded["reason"] == "google_news_excluded"
    assert excluded["fixture_note"] == "same name, different entity"
    assert excluded["excluded_on"] == [FIRST, LAST]
    for path, data in built.items():
        if "/api/v0/" in path:
            assert EXCLUDED_TITLE.encode() not in data, path
            assert b"news.google.com" not in data, path


def test_cedar_is_held_because_its_hiring_is_unknown() -> None:
    for day in demo.DATES:
        decision = _account(CEDAR)["snapshots"][day]["decision"]
        assert decision["verdict"] == "hold"
        assert "thin_coverage:unsupported:workday" in decision["reasons"]
        sources = _company(day, CEDAR)["sources"]
        assert (sources["ats"], sources["coverage_note"]) == ("no_board", "unsupported:workday")


def test_hiring_inputs_are_spikes_the_detector_would_report() -> None:
    """The replay starts at the spike, so each one must satisfy the detector's own thresholds."""
    spikes = [
        i
        for account in load_inputs()["accounts"]
        for i in account["inputs"]
        if i["type"] == "hiring_velocity"
    ]
    assert len(spikes) == 3
    for spike in spikes:
        payload, day = spike["payload"], datetime.fromisoformat(spike["occurred_at"])
        new7, base = payload["new7"], payload["base"]
        assert new7 >= MIN_NEW7
        assert base >= 0.5
        assert (base * BASE_WINDOWS).is_integer()  # a mean of whole weekly counts
        assert payload["ratio"] == round(new7 / base, 4)
        assert payload["ratio"] >= MIN_RATIO
        assert spike["signal"]["magnitude"] == min(new7, MAGNITUDE_CAP)
        posted = [datetime.fromisoformat(p["posted_at"]) for p in payload["counted_postings"]]
        assert len(posted) == new7
        assert all(day - WINDOW < at <= day for at in posted)


# --- it stays synthetic -------------------------------------------------------------------------


def test_build_refuses_inputs_that_are_not_marked_synthetic() -> None:
    for value in (None, False, "true"):
        with pytest.raises(DemoInputError, match="synthetic"):
            build(load_inputs() | {"synthetic": value})


def test_build_refuses_a_real_looking_domain() -> None:
    inputs = copy.deepcopy(load_inputs())
    inputs["accounts"][0]["domain"] = "alder-logistics.com"
    with pytest.raises(DemoInputError, match="company domain"):
        build(inputs)


@pytest.mark.parametrize("where", ["event", "posting"])
def test_build_refuses_a_receipt_off_the_reserved_names(where: str) -> None:
    inputs = copy.deepcopy(load_inputs())
    spike = inputs["accounts"][0]["inputs"][1]
    target = spike if where == "event" else spike["payload"]["counted_postings"][0]
    target["url"] = "https://boards.greenhouse.io/alder"
    with pytest.raises(DemoInputError, match="SYNTHETIC-ALDER-SALES-1"):
        build(inputs)


def test_build_reports_gone_and_decayed_signals() -> None:
    """Two branches the shipped inputs do not reach: a signal that expires between the dates,
    and an excluded input from after the last one."""
    inputs = copy.deepcopy(load_inputs())
    spike = inputs["accounts"][0]["inputs"][1]
    spike["occurred_at"] = "2026-06-15T12:00:00+00:00"  # 4 half-lives of 30 days: 2026-10-13
    inputs["accounts"][1]["inputs"][1]["occurred_at"] = "2026-11-01T12:00:00+00:00"
    files = build(inputs)
    ledger = json.loads(files["ledger.json"])
    assert ledger["excluded"] == []
    gone = next(c for c in ledger["accounts"][0]["changes"] if c["change"] == "gone")
    assert gone["after"] == 0.0
    assert gone["difference"] == -gone["before"]
    company = json.loads(files[f"{LAST}/api/v0/companies/{ALDER}.json"])
    assert [w["decayed_at"] for w in company["why_not_higher"]] == ["2026-10-13"]
    assert company["why_not_higher"][0]["role_family"] == "sales"
    earlier = json.loads(files[f"{FIRST}/api/v0/companies/{ALDER}.json"])
    assert earlier["why_not_higher"] == []


# --- the pages ----------------------------------------------------------------------------------


@pytest.fixture
def pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``tell demo render`` with a database that does not exist."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://nobody@/none?host=/nonexistent")
    out = tmp_path / "demo"
    result = CliRunner().invoke(app, ["demo", "render", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"index": str(out / "index.html")}
    return out


def test_render_writes_every_page_and_the_json_it_shows(pages: Path) -> None:
    written = {p.relative_to(pages).as_posix() for p in pages.rglob("*") if p.is_file()}
    expected = {"index.html", "inputs.html", "style.css"}
    for day in demo.DATES:
        expected |= {f"{day}/{d}.html" for d in (ALDER, BIRCH, CEDAR)}
        expected |= {f"{day}/api/v0/companies/{d}.json" for d in (ALDER, BIRCH, CEDAR)}
        expected |= {f"{day}/api/v0/health.json", f"{day}/api/v0/watchlists/demo.json"}
    assert written == expected
    for path in written:
        if path.endswith(".json"):
            day, _, rest = path.partition("/api/v0/")
            assert (pages / path).read_bytes() == demo.read(day, rest)


def test_index_shows_a_decision_two_refusals_and_the_exclusion(pages: Path) -> None:
    text = (pages / "index.html").read_text(encoding="utf-8")
    for expected in (
        "Synthetic demo.",
        *demo.DATES,
        ALDER,
        BIRCH,
        CEDAR,
        "<strong>enrich</strong>",
        "<strong>hold</strong>",
        "<strong>no_action</strong>",
        "google_news_excluded",
        "same name, different entity",
        "unsupported:workday",
        "uv run tell demo render --out /tmp/tell-demo",
        "uv run tell-mcp --demo",
    ):
        assert expected in text, expected
    body = str(lxml_html.document_fromstring(text).xpath("string()"))
    for note in NOTES:
        assert note in body


def test_pages_carry_the_banner_and_link_nowhere_real(pages: Path) -> None:
    for page in pages.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        doc = lxml_html.document_fromstring(text)
        links = [str(link) for link in cast("list[Any]", doc.xpath("//@href | //@src"))]
        assert links, page
        assert text.count('id="snapshot-status"') == 1, page
        assert 'class="banner demo"' in text, page
        assert "<script" not in text, page
        for link in links:
            if urlsplit(link).scheme:
                assert link == REPO_LINK, page
            else:
                assert (page.parent / link).resolve().is_file(), (page, link)
        if "news.google.com" in text or ".example/" in text:
            assert "does not resolve" in text, page


def test_account_page_lists_the_counted_postings_and_the_unknown_board(pages: Path) -> None:
    alder = (pages / LAST / f"{ALDER}.html").read_text(encoding="utf-8")
    assert "Enterprise Account Executive" in alder
    assert "hiring_velocity + leadership" in alder
    assert "below the alert threshold of 6.0" in (pages / FIRST / f"{ALDER}.html").read_text(
        "utf-8"
    )
    cedar = (pages / FIRST / f"{CEDAR}.html").read_text(encoding="utf-8")
    assert "hiring here is unknown, not zero" in cedar
    assert "open postings" not in cedar


def test_dates_are_ordered_and_two_weeks_apart() -> None:
    first, last = (date.fromisoformat(d) for d in demo.DATES)
    assert last - first == timedelta(days=14)
    assert list(demo.DATES) == load_inputs()["dates"] == demo.ledger()["dates"]
    assert load_inputs()["watchlist"]["slug"] == demo.WATCHLIST
