"""Snapshot status: no published page says anything that stops being true (ADR 0047).

The site is rendered from ``tests/publish/scenario.py``; the stamp command then runs on
copies of that tree, once as rendered and once with the status block stripped from every
page, which stands in for a site published before the block existed.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from freezegun import freeze_time
from lxml import html as lxml_html
from pydantic import ValidationError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from tell.config import Settings, get_settings
from tell.publish import cli
from tell.publish.json_api import validate_health_json, validate_site_tree
from tell.publish.site import TEMPLATE_DIR, environment, page_context, render_site
from tell.publish.status import (
    END_MARKER,
    INSERTED_MARKER,
    START_MARKER,
    Collection,
    StampError,
    snapshot_context,
    snapshot_state,
    stamp_site,
)
from tests.publish import scenario as sc

SHA = "0123456789abcdef0123456789abcdef01234567"
LABEL = "2026-10-06 12:00 UTC"
DATED_COPY = "Top movers, 7 days to 2026-10-06"
UNDATED_COPY = "This week's top movers"
ACTIVE = Collection("active")
PAUSED = Collection("paused", since=date(2026, 10, 7), note="Resuming is the owner's call.")
WEEKLY = "weekly/2026-W40.html"
ARCHIVED = "weekly/2026-W39.html"
STAMPED_PAGES = ("index.html", "health.html", WEEKLY, "form-d-filings.html")
WEEKLY_PAUSED = (
    f"Historical weekly snapshot generated {LABEL}. Collection was paused when this page was "
    "labelled (since 2026-10-07); nothing on this page is current."
)
UNRECORDED = (
    "Collection is paused since 2026-10-07. This page is a historical snapshot; its generation "
    "time was not recorded (health report generated {label}). Nothing on it is current. "
    "Resuming is the owner's call."
)
WEEKLY_UNRECORDED = (
    "Historical weekly snapshot. Its generation time was not recorded (health report generated "
    "{label}). Collection was paused when this page was labelled (since 2026-10-07); nothing on "
    "this page is current."
)
UNREACHABLE = "postgresql+psycopg://nobody@/nowhere?host=/nonexistent/socket"

runner = CliRunner()


@pytest.fixture
def scenario(db_session: Session) -> Iterator[sc.Scenario]:
    with freeze_time(sc.NOW):
        yield sc.build(db_session)


@pytest.fixture
def render(db_session: Session, scenario: sc.Scenario) -> Callable[[Path], Path]:
    def _render(out: Path) -> Path:
        render_site(
            db_session, out, as_of=sc.AS_OF, now=sc.NOW, profiles=scenario.profiles, sha=SHA
        )
        return out / "site"

    return _render


@pytest.fixture
def site(render: Callable[[Path], Path], tmp_path: Path) -> Path:
    site = render(tmp_path / "data")
    (site / ARCHIVED).write_text("<main>archived edition</main>", encoding="utf-8")
    return site


@pytest.fixture
def old_site(site: Path, tmp_path: Path) -> Path:
    """The same site as a build from before this change would have left it.

    No status block, no script, no ``collection``, and the undated copy of that time.
    """
    old = tmp_path / "old" / "site"
    shutil.copytree(site, old)
    block = re.compile(
        re.escape(START_MARKER) + ".*?" + re.escape(END_MARKER) + "\n", flags=re.DOTALL
    )
    for page in _pages(old):
        text = block.sub("", page.read_text(encoding="utf-8"))
        page.write_text(re.sub(r"<script>.*?</script>\n", "", text, flags=re.DOTALL))
    index = old / "index.html"
    text = index.read_text(encoding="utf-8")
    assert text.count(DATED_COPY) == 1
    index.write_text(text.replace(DATED_COPY, UNDATED_COPY), encoding="utf-8")
    health = old / "api" / "v0" / "health.json"
    obj = json.loads(health.read_text(encoding="utf-8"))
    del obj["collection"]
    health.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    return old


def _pages(site: Path) -> list[Path]:
    """Every page :func:`stamp_site` labels."""
    return [*(site / name for name in STAMPED_PAGES), *sorted((site / "companies").glob("*.html"))]


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _health(site: Path) -> dict[str, Any]:
    obj: dict[str, Any] = json.loads((site / "api" / "v0" / "health.json").read_text())
    return obj


def _elements(page: Path, tag: str | None = None) -> list[lxml_html.HtmlElement]:
    """The HTML elements of ``page``, in order (comments left out)."""
    doc = lxml_html.document_fromstring(page.read_text(encoding="utf-8"))
    found = doc.iter() if tag is None else doc.iter(tag)
    return [e for e in found if isinstance(e, lxml_html.HtmlElement) and isinstance(e.tag, str)]


def _status(page: Path) -> lxml_html.HtmlElement:
    (element,) = [e for e in _elements(page) if e.get("id") == "snapshot-status"]
    return element


# --- the rule ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("age", "collection", "expected"),
    [
        (timedelta(0), ACTIVE, "current"),
        (timedelta(hours=23, minutes=59), ACTIVE, "current"),
        (timedelta(hours=24), ACTIVE, "current"),
        (timedelta(hours=24, seconds=1), ACTIVE, "stale"),
        (timedelta(days=48), ACTIVE, "stale"),
        (timedelta(0), PAUSED, "paused"),
        (timedelta(days=48), PAUSED, "paused"),
        (timedelta(0), Collection("demo"), "demo"),
        (timedelta(days=48), Collection("demo"), "demo"),
    ],
)
def test_snapshot_state(age: timedelta, collection: Collection, expected: str) -> None:
    assert snapshot_state(sc.NOW, sc.NOW + age, collection) == expected


def test_collection_describes_only_a_pause() -> None:
    assert ACTIVE.to_dict() == {"status": "active"}
    assert PAUSED.to_dict() == {
        "status": "paused",
        "since": "2026-10-07",
        "note": "Resuming is the owner's call.",
    }
    with pytest.raises(ValueError, match="not paused"):
        Collection("active", since=date(2026, 10, 7))
    with pytest.raises(ValueError, match="not paused"):
        Collection("demo", note="x")
    with pytest.raises(ValueError, match="blank"):
        Collection("paused", note="  ")


def test_snapshot_context_labels_the_time_or_only_the_day() -> None:
    exact = snapshot_context(sc.NOW, ACTIVE)
    assert exact["generated_label"] == LABEL
    assert exact["generated_at"] == "2026-10-06T12:00:00.000+00:00"
    assert exact["stale_after_hours"] == 24
    day = snapshot_context(datetime(2026, 10, 6, tzinfo=UTC), ACTIVE, exact=False)
    assert day["generated_label"] == "2026-10-06 (UTC)"


def test_the_recorded_time_keeps_milliseconds_so_the_script_agrees_with_the_rule() -> None:
    """Truncated to whole seconds, a page would turn stale half a second before the rule does."""
    made = datetime(2026, 10, 6, 12, 0, 0, 500000, tzinfo=UTC)
    snapshot = snapshot_context(made, ACTIVE)
    assert snapshot["generated_at"] == "2026-10-06T12:00:00.500+00:00"
    block = environment().get_template("snapshot_status.html").render(snapshot=snapshot)
    found = re.search(r'data-generated-at="([^"]*)"', block)
    assert found is not None
    recorded = datetime.fromisoformat(found.group(1))
    assert recorded == made
    for now, expected in (
        (made + timedelta(hours=24), "current"),
        (made + timedelta(hours=24, milliseconds=1), "stale"),
    ):
        assert snapshot_state(made, now, ACTIVE) == expected
        assert snapshot_state(recorded, now, ACTIVE) == expected  # what the script compares


def test_a_weekly_edition_words_a_pause_as_a_past_fact() -> None:
    partial = environment().get_template("snapshot_status.html")

    def text(collection: Collection) -> str:
        snapshot = snapshot_context(sc.NOW, collection, weekly_edition=True)
        element = lxml_html.fromstring(partial.render(snapshot=snapshot))
        assert isinstance(element, lxml_html.HtmlElement)
        return str(element.text_content()).strip()

    assert WEEKLY_PAUSED in text(PAUSED)
    assert "owner's call" not in text(PAUSED)  # a note can stop being true
    undated = text(Collection("paused"))
    assert "Collection was paused when this page was labelled; nothing on this page" in undated
    assert "does not update itself" in text(ACTIVE)


def test_a_page_without_a_build_time_is_dated_to_the_start_of_its_day() -> None:
    snapshot = page_context(sc.AS_OF, None, "2026-W40", "")["snapshot"]
    assert snapshot["generated_at"] == "2026-10-06T00:00:00.000+00:00"  # never later than the build
    assert snapshot["generated_label"] == "2026-10-06 (UTC)"


def test_paused_since_without_a_pause_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELL_COLLECTION_PAUSED_SINCE", "2026-10-07")
    with pytest.raises(ValidationError, match="TELL_COLLECTION_STATUS is not paused"):
        Settings()
    monkeypatch.setenv("TELL_COLLECTION_STATUS", "paused")
    assert Settings().tell_collection_paused_since == date(2026, 10, 7)
    monkeypatch.setenv("TELL_COLLECTION_STATUS", "demo")  # never a setting
    with pytest.raises(ValidationError, match=r"(?i)tell_collection_status"):
        Settings()


def test_health_schema_takes_collection_as_optional_and_closed() -> None:
    health: dict[str, Any] = {
        "generated_at": "2026-10-06T12:00:00+00:00",
        "stale_sources": [],
        "freshness_p95_h": None,
        "sources": [],
        "generated_by": "local",
    }
    validate_health_json(health)  # every file published before the key existed
    for collection in (ACTIVE, PAUSED, Collection("demo")):
        validate_health_json(health | {"collection": collection.to_dict()})
    for bad in (
        {"status": "resting"},
        {"status": "paused", "since": "last week"},
        {"status": "paused", "note": ""},
        {"status": "active", "until": "2026-10-07"},
        {},
    ):
        with pytest.raises(jsonschema.ValidationError):
            validate_health_json(health | {"collection": bad})


# --- rendered pages -----------------------------------------------------------------------------------


@pytest.mark.db
def test_no_page_claims_liveness_without_a_timestamp(site: Path) -> None:
    pages = [*STAMPED_PAGES, f"companies/{sc.ROBOTICS}.html"]
    for name in pages:
        status = _status(site / name)
        assert datetime.fromisoformat(status.get("data-generated-at") or "") == sc.NOW, name
        assert status.get("data-stale-after-hours") == "24"
        (script,) = _elements(site / name, "script")
        source = script.text or ""
        assert 'getAttribute("data-collection") !== "active"' in source
        assert "age <= limit" in source  # the boundary of snapshot_state
        assert "textContent" in source
        assert "innerHTML" not in source
        root = script.getroottree().getroot()
        script.drop_tree()
        assert isinstance(root, lxml_html.HtmlElement)
        text = root.text_content()
        assert LABEL in text, name
        assert "does not update itself" in text, name
    health = (site / "health.html").read_text(encoding="utf-8")
    assert "windows ending at that time" in health
    assert "over the 24 hours of events before the generation time" in health
    assert "Top movers, 7 days to 2026-10-06" in (site / "index.html").read_text(encoding="utf-8")


def test_health_page_all_clear_is_dated() -> None:
    page = (
        environment()
        .get_template("health.html")
        .render(
            **page_context(sc.AS_OF, None, "2026-W40", "", generated_at=sc.NOW),
            h={
                "generated_at": sc.NOW.isoformat(),
                "stale_sources": [],
                "freshness_p95_h": None,
                "sources": [],
            },
        )
    )
    assert (
        f'<div class="banner ok">At {LABEL}: every source that runs had succeeded in the 24 '
        "hours before that.</div>"
    ) in page


def test_no_template_uses_an_undated_phrase() -> None:
    templates = sorted(TEMPLATE_DIR.glob("*.html"))
    assert len(templates) >= 9
    for template in templates:
        text = template.read_text(encoding="utf-8")
        for phrase in (
            "This week's",
            "this week.",
            "score today",
            "have succeeded in the last 24 hours",
            "The next publish removes it.",
            "in the last 30 days",
        ):
            assert phrase not in text, (template.name, phrase)


@pytest.mark.db
def test_a_declared_pause_is_on_every_page(
    render: Callable[[Path], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TELL_COLLECTION_STATUS", "paused")
    monkeypatch.setenv("TELL_COLLECTION_PAUSED_SINCE", "2026-10-07")
    get_settings.cache_clear()
    site = render(tmp_path)
    for page in _pages(site):
        status = _status(page)
        assert status.get("class") == "banner paused", page.name
        assert status.text_content() == (
            WEEKLY_PAUSED
            if page == site / WEEKLY
            else "Collection is paused since 2026-10-07. This page is a historical snapshot "
            f"generated {LABEL}. Nothing on it is current."
        ), page.name
        assert "<script" not in page.read_text(encoding="utf-8"), page.name
    assert _health(site)["collection"] == {"status": "paused", "since": "2026-10-07"}


@pytest.mark.db
def test_rendering_twice_is_byte_identical(render: Callable[[Path], Path], tmp_path: Path) -> None:
    assert _tree(render(tmp_path / "a")) == _tree(render(tmp_path / "b"))


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        (
            "unsupported:workday",
            "Job board: on a vendor tell does not read (workday); hiring here is unknown, not zero",
        ),
        (
            "dead:lever:acme",
            "Job board: no longer readable (dead:lever:acme); hiring here is unknown",
        ),
        (
            "paused:lever:acme",
            "Job board: no longer readable (paused:lever:acme); hiring here is unknown",
        ),
        ("no_board", "Job board: no_board"),
        (None, "Job board: no_board"),
    ],
)
def test_company_page_says_when_hiring_is_unknown(note: str | None, expected: str) -> None:
    sources: dict[str, Any] = {"ats": "no_board", "edgar_cik": None, "news": False}
    if note is not None:
        sources["coverage_note"] = note
    company = {
        "domain": "acme.example",
        "name": "Acme",
        "as_of": "2026-10-06",
        "profile": "default",
        "score": 0.0,
        "open_postings": 0,
        "sources": sources,
        "why_not_higher": [],
    }
    page = (
        environment()
        .get_template("company.html")
        .render(
            **page_context(sc.AS_OF, None, "2026-W40", "../"),
            c=company,
            heats=[],
            bars=[],
            long_open=[],
            feedback="#",
            opt_out="#",
        )
    )
    assert f"{expected}." in page
    assert "No signal contributes to the score as of 2026-10-06." in page
    assert "No signal decayed to zero in the 30 days to 2026-10-06." in page


# --- stamp ---------------------------------------------------------------------------------------------


@pytest.mark.db
def test_stamp_labels_a_rendered_tree_and_active_restores_it(site: Path) -> None:
    before = _tree(site)
    result = stamp_site(site, PAUSED)
    assert result.to_dict() == {
        "status": "paused",
        "since": "2026-10-07",
        "pages_stamped": 8,
        "health_json": "api/v0/health.json",
        "skipped_archived_weekly": 1,
    }
    once = _tree(site)
    for page in _pages(site):
        text = _status(page).text_content()
        if page == site / WEEKLY:
            assert text == WEEKLY_PAUSED
            continue
        assert text.startswith("Collection is paused since 2026-10-07."), page.name
        assert text.endswith("Resuming is the owner's call."), page.name
        assert LABEL in text
    health = _health(site)
    assert health["collection"] == PAUSED.to_dict()
    assert health | {"collection": None} == json.loads(before["api/v0/health.json"]) | {
        "collection": None
    }
    changed = {name for name in once if once[name] != before[name]}
    assert changed == {
        "api/v0/health.json",
        *(p.relative_to(site).as_posix() for p in _pages(site)),
    }
    assert set(once) == set(before)
    validate_site_tree(site)
    stamp_site(site, PAUSED)
    assert _tree(site) == once
    stamp_site(site, ACTIVE)
    assert _tree(site) == before


@pytest.mark.db
def test_stamp_labels_pages_published_before_the_block_existed(old_site: Path) -> None:
    before = _tree(old_site)
    assert stamp_site(old_site, PAUSED).pages_stamped == 8
    once = _tree(old_site)
    for page in _pages(old_site):
        name = page.relative_to(old_site).as_posix()
        if name == "health.html":  # rendered again from health.json
            continue
        text = once[name].decode()
        assert text.index(END_MARKER) < text.index("<main>")
        block = text[text.index(INSERTED_MARKER) : text.index(END_MARKER) + len(END_MARKER) + 1]
        assert text.replace(block, "").encode() == before[name], name
    assert once[ARCHIVED] == before[ARCHIVED]
    stamp_site(old_site, PAUSED)
    assert _tree(old_site) == once

    # Lifting the label takes an added block out again.
    assert stamp_site(old_site, ACTIVE).pages_stamped == 1  # health.html alone has one of its own
    after = _tree(old_site)
    assert {n for n in after if after[n] != before[n]} == {"api/v0/health.json", "health.html"}
    stamp_site(old_site, ACTIVE)
    assert _tree(old_site) == after


@pytest.mark.db
def test_stamp_does_not_date_an_old_page_by_a_later_health_report(old_site: Path) -> None:
    """``tell publish health`` can rewrite health.json weeks after the pages were built."""
    path = old_site / "api" / "v0" / "health.json"

    def stamp_with_health_from(generated_at: str, label: str) -> None:
        path.write_text(json.dumps(_health(old_site) | {"generated_at": generated_at}))
        stamp_site(old_site, PAUSED)
        for page in _pages(old_site):
            if page.name == "health.html":  # rendered from health.json, so its time is the page's
                assert f"snapshot generated {label}." in _status(page).text_content()
                continue
            expected = WEEKLY_UNRECORDED if page == old_site / WEEKLY else UNRECORDED
            status = _status(page)
            assert status.text_content() == expected.format(label=label), page.name
            assert f"snapshot generated {label}" not in status.text_content(), page.name
            assert status.get("data-generated-at") is None, page.name
            assert status.get("data-generated-label") is None, page.name

    assert "As of 2026-10-06." in (old_site / "index.html").read_text(encoding="utf-8")
    stamp_with_health_from("2026-11-23T12:00:00+00:00", "2026-11-23 12:00 UTC")
    # The added block is no record either: a second stamp must not take a time from it.
    stamp_with_health_from("2026-12-01T08:30:00+00:00", "2026-12-01 08:30 UTC")


@pytest.mark.db
def test_stamp_active_on_a_block_without_a_time_does_not_invent_one(site: Path) -> None:
    index = site / "index.html"
    text = index.read_text(encoding="utf-8")
    start, end = text.index(START_MARKER), text.index(END_MARKER)
    untimed = f'{START_MARKER}\n<p id="snapshot-status">Undated.</p>\n'
    index.write_text(text[:start] + untimed + text[end:], encoding="utf-8")
    stamp_site(site, ACTIVE)
    status = _status(index)
    assert status.text_content() == (
        "This page is static and does not update itself. Its generation time was not recorded "
        f"(health report generated {LABEL}), so treat everything here as historical."
    )
    assert status.get("data-generated-at") is None


@pytest.mark.db
def test_stamp_leaves_old_page_copy_for_the_next_publish(
    old_site: Path, render: Callable[[Path], Path]
) -> None:
    """On a site published before the block existed the stamp adds a banner and edits nothing."""
    stamp_site(old_site, PAUSED)
    index = (old_site / "index.html").read_text(encoding="utf-8")
    assert index.index("Collection is paused since 2026-10-07.") < index.index(UNDATED_COPY)
    assert DATED_COPY not in index
    render(old_site.parent)
    index = (old_site / "index.html").read_text(encoding="utf-8")
    assert DATED_COPY in index
    assert UNDATED_COPY not in index
    assert "Collection is paused" not in index


@pytest.mark.db
def test_stamp_keeps_the_time_a_page_recorded_itself(site: Path) -> None:
    """Pages are not always built with the health file; each keeps its own time."""
    weekly = site / WEEKLY
    text = weekly.read_text(encoding="utf-8")
    weekly.write_text(
        text.replace("2026-10-06T12:00:00", "2026-10-05T06:30:00").replace(
            LABEL, "2026-10-05 06:30 UTC"
        ),
        encoding="utf-8",
    )
    original = weekly.read_bytes()
    stamp_site(site, PAUSED)
    assert "snapshot generated 2026-10-05 06:30 UTC" in _status(weekly).text_content()
    stamp_site(site, ACTIVE)
    assert weekly.read_bytes() == original


@pytest.mark.db
def test_a_normal_render_in_the_same_week_overwrites_every_stamped_file(
    site: Path, old_site: Path, render: Callable[[Path], Path]
) -> None:
    fresh = _tree(site)
    stamp_site(old_site, PAUSED)
    render(old_site.parent)
    assert _tree(old_site) == fresh


@pytest.mark.db
def test_no_page_says_collection_is_paused_after_it_resumed_weeks_later(
    site: Path, db_session: Session, scenario: sc.Scenario
) -> None:
    """The weekly page stamped during the pause is an archive by then and is not rewritten."""
    stamp_site(site, PAUSED)
    stamped = (site / WEEKLY).read_bytes()
    resumed = sc.NOW + timedelta(days=48)
    result = render_site(
        db_session,
        site.parent,
        as_of=resumed.date(),
        now=resumed,
        profiles=scenario.profiles,
        sha=SHA,
    )
    assert result.weekly == "2026-W47"
    for name in ("weekly/2026-W47.html", "health.html", "index.html", "form-d-filings.html"):
        status = _status(site / name)
        assert status.get("data-collection") == "active", name
        assert "Snapshot generated 2026-11-23 12:00 UTC" in status.text_content(), name
    assert _health(site)["collection"] == {"status": "active"}

    assert (site / WEEKLY).read_bytes() == stamped
    assert _status(site / WEEKLY).text_content() == WEEKLY_PAUSED
    pages = sorted(site.rglob("*.html"))
    assert site / WEEKLY in pages
    for page in pages:
        assert "Collection is paused" not in page.read_text(encoding="utf-8"), page.name


@pytest.mark.db
def test_stamp_without_a_weekly_edition_or_a_commit(site: Path) -> None:
    (site / "api" / "v0" / "weekly" / "latest.json").unlink()
    path = site / "api" / "v0" / "health.json"
    path.write_text(json.dumps(_health(site) | {"generated_by": "local"}), encoding="utf-8")
    result = stamp_site(site, PAUSED)
    assert result.skipped_archived_weekly == 1  # 2026-W40, the week before the build, is stamped
    page = (site / "health.html").read_text(encoding="utf-8")
    assert 'href="weekly/2026-W40.html"' in page
    assert "a local build" in page


@pytest.mark.db
def test_stamp_refuses_a_tree_it_cannot_label_and_changes_nothing(site: Path) -> None:
    health = site / "api" / "v0" / "health.json"
    good = health.read_bytes()

    def refused(match: str) -> None:
        before = _tree(site)
        with pytest.raises(StampError, match=match):
            stamp_site(site, PAUSED)
        assert _tree(site) == before

    health.write_text("{not json")
    refused("health.json")
    health.write_text(json.dumps({"generated_at": "2026-10-06T12:00:00+00:00"}))
    refused("required property")
    health.write_text(json.dumps(json.loads(good) | {"generated_at": "some time last autumn"}))
    refused("not a timestamp")
    health.write_bytes(good)
    (site / "index.html").write_text("<p>no main element</p>")
    refused("no status block")


@pytest.mark.db
def test_stamp_command_needs_no_database(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE)
    get_settings.cache_clear()

    def no_session() -> None:
        raise AssertionError("the stamp command opened a session")

    monkeypatch.setattr(cli, "session_scope", no_session)
    args = ["stamp", "--out", str(site.parent), "--status", "paused", "--since", "2026-10-07"]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "status": "paused",
        "since": "2026-10-07",
        "pages_stamped": 8,
        "health_json": "api/v0/health.json",
        "skipped_archived_weekly": 1,
    }
    for extra, message in (
        (["--status", "active", "--since", "2026-10-07"], "not paused"),
        (["--status", "paused", "--since", "soon"], "ISO date"),
        (["--status", "demo"], "demo"),
    ):
        bad = runner.invoke(cli.app, ["stamp", "--out", str(site.parent), *extra])
        assert bad.exit_code == 2, extra
        assert message in bad.output


def test_stamp_command_outside_a_site_exits_1_with_one_line(tmp_path: Path) -> None:
    (tmp_path / "site").mkdir()
    result = runner.invoke(cli.app, ["stamp", "--out", str(tmp_path), "--status", "paused"])
    assert result.exit_code == 1
    assert result.output.count("\n") == 1
    assert "not a published site" in result.output
    assert _tree(tmp_path) == {}
