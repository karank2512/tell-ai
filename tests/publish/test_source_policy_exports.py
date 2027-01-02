"""The public ``tell-data`` JSONL holds only rows the source policy lets out.

Both writers are covered: the daily file (``write_events_jsonl``) and the 180-day archive
(``archive_events``), plus what prune may delete afterwards. Runs under the real
:func:`tell.ops.source_eligibility.classify_event`: the ``production_source_policy`` marker
turns off the permissive autouse fixture in ``tests/conftest.py``, which covers the export
path (``tell.publish.data_repo``) as well as scoring.

Every row is synthetic: reserved ``.example`` domains, placeholder ids, no person named
anywhere. The OneUptime feed URL appears only because it is the one recorded permit, and a
permit matches its exact URL.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tell.models import EventRow, Run
from tell.ops import prune, source_eligibility
from tell.ops.source_eligibility import Reason
from tell.publish import cli, data_repo
from tests.ops.helpers import everything_pushed

pytestmark = [pytest.mark.db, pytest.mark.production_source_policy]

DAY = timedelta(days=1)
T0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
D0 = T0.date()
CUTOFF = T0 + 30 * DAY
NOW = T0 + 200 * DAY

PERMITTED_FEED = "https://oneuptime.com/blog/rss.xml"
UNPERMITTED_FEED = "https://quillstone.example/blog/atom.xml"
GOOGLE_QUERY = "https://news.google.com/rss/search?q=%22Placeholder%20Co%22"
GOOGLE_ITEM = "https://news.google.com/rss/articles/SYNTHETIC-ITEM"


class Shape(NamedTuple):
    """The columns the source policy reads."""

    source: str
    type: str
    url: str
    payload: Any


def _news(rule: str, query: str, url: str) -> Shape:
    return Shape("news", "news_launch", url, {"match": {"rule": rule}, "query": query})


GOOGLE_NEWS = _news("news_query", GOOGLE_QUERY, GOOGLE_ITEM)
FORM_D = Shape(
    "edgar", "form_d_filed", "https://www.sec.gov/Archives/edgar/data/1/", {"form_type": "D"}
)

HELD = {
    "google news": (GOOGLE_NEWS, Reason.GOOGLE_NEWS_EXCLUDED),
    "unpermitted company feed": (
        _news("company_feed", UNPERMITTED_FEED, "https://quillstone.example/blog/post-1"),
        Reason.NO_FEED_PERMIT,
    ),
    "provenance conflict": (
        _news("news_query", GOOGLE_QUERY, "https://quillstone.example/blog/post-1"),
        Reason.PROVENANCE_CONFLICT,
    ),
    "missing markers": (
        Shape("news", "news_launch", "https://quillstone.example/blog/post-1", {}),
        Reason.PROVENANCE_UNKNOWN,
    ),
    "null payload": (
        Shape("news", "news_launch", GOOGLE_ITEM, None),
        Reason.PROVENANCE_UNKNOWN,
    ),
    "unrecognised source": (
        Shape("synthetic", "news_launch", "https://feed.example/1", {}),
        Reason.UNRECOGNIZED_SOURCE,
    ),
    "score crossing": (
        Shape("tell", "score_crossed_threshold", "https://tell.example/c/1", {"score": 12.0}),
        Reason.LINEAGE_REQUIRED,
    ),
}

ELIGIBLE = {
    "edgar": FORM_D,
    "greenhouse": Shape(
        "greenhouse", "job_opened", "https://boards.greenhouse.io/quillstone/jobs/1", {}
    ),
    "github": Shape(
        "github", "github_release", "https://github.com/quillstone-example/app/releases/tag/v1", {}
    ),
    "hiring velocity": Shape("tell", "hiring_velocity", "https://tell.example/v/1", {}),
    "permitted feed": _news("company_feed", PERMITTED_FEED, "https://oneuptime.com/blog/post/one"),
}


# --- helpers ---------------------------------------------------------------------------------


def _add(session: Session, event_id: str, shape: Shape, observed: datetime = T0) -> EventRow:
    row = EventRow(
        event_id=event_id,
        source=shape.source,
        type=shape.type,
        occurred_at=observed - timedelta(hours=6),
        observed_at=observed,
        magnitude=Decimal(1),
        url=shape.url,
        payload=shape.payload,
        run_id="source-policy-exports-test",
    )
    session.add(row)
    session.flush()
    return row


def _lines(out: Path) -> list[dict[str, Any]]:
    """Every line of every events file under ``out``, in path then file order."""
    return [
        json.loads(line)
        for path in sorted((out / "events").rglob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def _ids(out: Path) -> list[str]:
    return [line["event_id"] for line in _lines(out)]


def _stored(session: Session) -> dict[str, tuple[Any, ...]]:
    """Every ``events`` row as the database holds it (no identity map)."""
    columns = [getattr(EventRow, name) for name in data_repo.EVENT_COLUMNS]
    return {row[0]: tuple(row) for row in session.execute(select(*columns))}


# --- tests -----------------------------------------------------------------------------------


def test_data_repo_calls_the_real_classifier() -> None:
    """The permissive autouse fixture is off here, and the writers read the policy module."""
    assert vars(data_repo)["classify_event"] is source_eligibility.classify_event


def test_a_held_google_news_event_reaches_neither_jsonl_path(
    db_session: Session, tmp_path: Path
) -> None:
    row = _add(db_session, "SYNTHETIC-HELD", GOOGLE_NEWS)
    before = _stored(db_session)
    daily, archive = tmp_path / "daily", tmp_path / "archive"

    written = data_repo.write_events_jsonl(db_session, daily, D0)
    assert "SYNTHETIC-HELD" not in _ids(daily)
    assert (written.written, written.present, written.held) == ([], [], 1)
    assert not written.path.exists()

    assert data_repo.archive_events(db_session, archive, CUTOFF) == []
    assert _ids(archive) == []
    report = data_repo.archive_events_report(db_session, archive, CUTOFF)
    assert (report.archived, report.held, report.files) == ([], 1, {})
    assert not archive.exists()

    assert row.raw_ref is None
    assert _stored(db_session) == before


@pytest.mark.parametrize(("shape", "reason"), HELD.values(), ids=HELD.keys())
def test_every_held_shape_stays_out_of_both_files(
    db_session: Session, tmp_path: Path, shape: Shape, reason: Reason
) -> None:
    decision = source_eligibility.classify_event(shape.source, shape.type, shape.url, shape.payload)
    assert decision.reason is reason
    _add(db_session, "SYNTHETIC-HELD", shape)
    before = _stored(db_session)
    written = data_repo.write_events_jsonl(db_session, tmp_path, D0)
    archived = data_repo.archive_events(db_session, tmp_path, CUTOFF)
    assert _ids(tmp_path) == []
    assert archived == []
    assert written.held == 1
    assert _stored(db_session) == before


@pytest.mark.parametrize("shape", ELIGIBLE.values(), ids=ELIGIBLE.keys())
def test_eligible_rows_still_export(db_session: Session, tmp_path: Path, shape: Shape) -> None:
    daily, archive = tmp_path / "daily", tmp_path / "archive"
    row = _add(db_session, "SYNTHETIC-OPEN", shape)
    written = data_repo.write_events_jsonl(db_session, daily, D0)
    assert (written.written, written.held) == (["SYNTHETIC-OPEN"], 0)
    assert _ids(daily) == ["SYNTHETIC-OPEN"]
    assert row.raw_ref == "events/2026/03/01.jsonl#L1"
    report = data_repo.archive_events_report(db_session, archive, CUTOFF)
    assert report.archived == ["SYNTHETIC-OPEN"]
    assert report.held == 0
    assert report.files == {"events/2026/03/01.jsonl": ["SYNTHETIC-OPEN"]}
    assert _ids(archive) == ["SYNTHETIC-OPEN"]


def test_a_mixed_day_writes_only_eligible_lines_in_order(
    db_session: Session, tmp_path: Path
) -> None:
    hour = timedelta(hours=1)
    # Held rows first, between and last, so a reference that counted them would be off.
    held = [
        _add(db_session, f"held-{n}", GOOGLE_NEWS, T0 + offset * hour)
        for n, offset in enumerate((0, 2, 9))
    ]
    _add(db_session, "open-c", FORM_D, T0 + 3 * hour)
    _add(db_session, "open-b", FORM_D, T0 + hour)
    _add(db_session, "open-a", FORM_D, T0 + hour)
    written = data_repo.write_events_jsonl(db_session, tmp_path, D0)
    assert written.written == ["open-a", "open-b", "open-c"]
    assert written.held == 3
    assert [(line["event_id"], line["raw_ref"]) for line in _lines(tmp_path)] == [
        ("open-a", "events/2026/03/01.jsonl#L1"),
        ("open-b", "events/2026/03/01.jsonl#L2"),
        ("open-c", "events/2026/03/01.jsonl#L3"),
    ]
    assert [row.raw_ref for row in held] == [None, None, None]

    # The archive splits each day the same way; a day with only held rows gets no file.
    _add(db_session, "held-alone", GOOGLE_NEWS, T0 + DAY)
    _add(db_session, "open-d", FORM_D, T0 + 2 * DAY)
    report = data_repo.archive_events_report(db_session, tmp_path, CUTOFF)
    assert report.archived == ["open-a", "open-b", "open-c", "open-d"]
    assert report.held == 4
    assert report.files == {
        "events/2026/03/01.jsonl": ["open-a", "open-b", "open-c"],
        "events/2026/03/03.jsonl": ["open-d"],
    }
    assert not data_repo.events_path(tmp_path, D0 + DAY).exists()


def test_a_line_leaked_before_the_fix_is_neither_returned_nor_pruned(
    db_session: Session, tmp_path: Path
) -> None:
    """The day file already holds the held row, as an earlier run would have written it."""
    row = _add(db_session, "SYNTHETIC-LEAKED", GOOGLE_NEWS)
    path = data_repo.events_path(tmp_path, D0)
    path.parent.mkdir(parents=True)
    record = data_repo.event_record(row, raw_ref="events/2026/03/01.jsonl#L1")
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    before = path.read_bytes()

    assert data_repo.archive_events(db_session, tmp_path, CUTOFF) == []
    result = prune.prune(db_session, tmp_path, now=NOW, receipt=everything_pushed)
    assert (result.events_archived, result.events_deleted, result.events_held) == (0, 0, 1)
    assert list(_stored(db_session)) == ["SYNTHETIC-LEAKED"]
    written = data_repo.write_events_jsonl(db_session, tmp_path, D0)
    assert (written.written, written.present, written.held) == ([], [], 1)
    assert path.read_bytes() == before


def test_a_second_run_writes_nothing_and_reports_the_same_held(
    db_session: Session, tmp_path: Path
) -> None:
    _add(db_session, "held", GOOGLE_NEWS)
    _add(db_session, "open", FORM_D)
    first = data_repo.write_events_jsonl(db_session, tmp_path, D0)
    before = first.path.read_bytes()
    again = data_repo.write_events_jsonl(db_session, tmp_path, D0)
    assert (first.written, first.held) == (["open"], 1)
    assert (again.written, again.present, again.held) == ([], ["open"], 1)
    reports = [data_repo.archive_events_report(db_session, tmp_path, CUTOFF) for _ in range(2)]
    assert reports[0] == reports[1]
    assert (reports[0].archived, reports[0].held) == (["open"], 1)
    assert first.path.read_bytes() == before


def test_a_row_cleared_later_reaches_the_archive(db_session: Session, tmp_path: Path) -> None:
    """Holding loses nothing: the archive takes the row once the policy lets it out."""
    row = _add(db_session, "held-then-open", GOOGLE_NEWS)
    assert data_repo.archive_events(db_session, tmp_path, CUTOFF) == []
    row.source, row.type, row.url, row.payload = FORM_D
    db_session.flush()
    assert data_repo.archive_events(db_session, tmp_path, CUTOFF) == ["held-then-open"]
    assert row.raw_ref == "events/2026/03/01.jsonl#L1"


def test_the_data_step_reports_held_rows(db_session: Session, tmp_path: Path) -> None:
    """``tell publish data`` counts yesterday's and today's held rows, in its line and its run."""
    _add(db_session, "held-yesterday", GOOGLE_NEWS, T0 - DAY)
    _add(db_session, "held-today", GOOGLE_NEWS)
    _add(db_session, "open", FORM_D)
    record = cli._run_data(db_session, tmp_path, D0)
    assert (record["events_written"], record["held"]) == (1, 2)
    run = db_session.scalars(select(Run).where(Run.source == cli.PUBLISH_SOURCE)).one()
    assert run.notes is not None
    assert (run.notes["step"], run.notes["held"]) == ("data", 2)


def test_prune_keeps_an_old_held_row_that_no_signal_references(
    db_session: Session, tmp_path: Path
) -> None:
    _add(db_session, "held", GOOGLE_NEWS)
    _add(db_session, "open", FORM_D)
    result = prune.prune(db_session, tmp_path, now=NOW, receipt=everything_pushed)
    assert list(_stored(db_session)) == ["held"]
    assert (result.events_archived, result.events_deleted) == (1, 1)
    assert result.events_held == 1
    assert result.to_dict()["events_held"] == 1
    assert _ids(tmp_path) == ["open"]
