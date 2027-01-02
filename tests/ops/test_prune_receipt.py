"""Prune deletes an event only once its archive line is in the pushed ``tell-data`` commit.

Each test prunes into a real clone with a bare remote beside it under ``tmp_path`` (local
paths only), through the default receipt.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tell.models import EventRow
from tell.ops import prune
from tell.publish.data_repo import events_path, read_event_ids, write_events_jsonl
from tests.ops.helpers import (
    DataCheckout,
    add_company,
    add_event,
    add_signal,
    data_checkout,
)

pytestmark = pytest.mark.db

NOW = datetime(2026, 10, 6, 20, 30, tzinfo=UTC)
DAY = timedelta(days=1)
OLD = NOW - 200 * DAY


@pytest.fixture
def checkout(tmp_path: Path) -> DataCheckout:
    return data_checkout(tmp_path)


def _event_ids(session: Session) -> list[str]:
    return sorted(session.scalars(select(EventRow.event_id)))


def _counts(result: prune.PruneResult) -> dict[str, int]:
    """The non-zero event counts, by short name."""
    names = ("archived", "deleted", "kept", "held", "unverified")
    counts = {name: getattr(result, f"events_{name}") for name in names}
    return {name: count for name, count in counts.items() if count}


def _add_held(session: Session, event_id: str, observed: datetime) -> EventRow:
    """A stored Google News row, which the real source policy holds."""
    row = add_event(session, event_id, observed)
    row.source, row.type = "news", "news_launch"
    row.url = "https://news.google.com/rss/articles/SYNTHETIC-ITEM"
    row.payload = {
        "match": {"rule": "news_query"},
        "query": "https://news.google.com/rss/search?q=%22Placeholder%20Co%22",
    }
    session.flush()
    return row


def test_nothing_is_deleted_until_the_archive_line_is_pushed(
    db_session: Session, checkout: DataCheckout
) -> None:
    add_event(db_session, "old-a", OLD)
    add_event(db_session, "old-b", OLD + DAY)
    add_event(db_session, "recent", NOW - DAY)
    before = checkout.git("rev-parse", "origin/main")

    first = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(first) == {"archived": 2, "unverified": 2}
    assert (first.receipt_ref, first.receipt_commit) == ("refs/remotes/origin/main", before)
    assert read_event_ids(events_path(checkout.path, OLD.date())) == ["old-a"]
    checkout.commit()  # committed is still not pushed
    assert _counts(prune.prune(db_session, checkout.path, now=NOW)) == _counts(first)
    assert _event_ids(db_session) == ["old-a", "old-b", "recent"]

    checkout.git("push", "-q", "origin", "HEAD")
    second = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(second) == {"archived": 2, "deleted": 2}
    assert second.receipt_commit == checkout.git("rev-parse", "HEAD") != before
    assert second.to_dict()["events_unverified"] == 0
    assert _event_ids(db_session) == ["recent"]


def test_a_line_the_nightly_publish_pushed_is_deleted_at_once(
    db_session: Session, checkout: DataCheckout
) -> None:
    """The usual case: publish wrote and pushed the line 180 days before prune needs it."""
    add_event(db_session, "old", OLD)
    write_events_jsonl(db_session, checkout.path, OLD.date())
    checkout.push()
    result = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(result) == {"archived": 1, "deleted": 1}
    assert _event_ids(db_session) == []


def test_a_failed_push_delays_the_deletion(db_session: Session, checkout: DataCheckout) -> None:
    add_event(db_session, "old", OLD)
    prune.prune(db_session, checkout.path, now=NOW)
    checkout.commit()
    away = checkout.remote.with_name("unreachable.git")
    checkout.remote.rename(away)
    tracked = checkout.git("rev-parse", "origin/main")
    checkout.git("push", "-q", "origin", "HEAD", check=False)
    assert checkout.git("rev-parse", "origin/main") == tracked != checkout.git("rev-parse", "HEAD")

    result = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(result) == {"archived": 1, "unverified": 1}
    assert _event_ids(db_session) == ["old"]

    away.rename(checkout.remote)
    checkout.git("push", "-q", "origin", "HEAD")
    assert _counts(prune.prune(db_session, checkout.path, now=NOW)) == {"archived": 1, "deleted": 1}
    assert _event_ids(db_session) == []
    assert _counts(prune.prune(db_session, checkout.path, now=NOW)) == {}
    assert read_event_ids(events_path(checkout.path, OLD.date())) == ["old"]


def test_a_fresh_checkout_archives_again_after_a_lost_runner(
    db_session: Session, checkout: DataCheckout, tmp_path: Path
) -> None:
    """The runner dies before its push: its lines are gone, and the rows are still there."""
    add_event(db_session, "old", OLD)
    prune.prune(db_session, checkout.path, now=NOW)
    checkout.git("clone", "-q", str(checkout.remote), str(tmp_path / "next-run"))
    fresh = DataCheckout(path=tmp_path / "next-run", remote=checkout.remote)
    assert _counts(prune.prune(db_session, fresh.path, now=NOW)) == {"archived": 1, "unverified": 1}
    fresh.push()
    assert _counts(prune.prune(db_session, fresh.path, now=NOW)) == {"archived": 1, "deleted": 1}


@pytest.mark.parametrize("state", ["plain directory", "detached head", "branch never pushed"])
def test_an_unverifiable_checkout_keeps_every_event(
    db_session: Session, checkout: DataCheckout, tmp_path: Path, state: str
) -> None:
    add_event(db_session, "old", OLD)
    write_events_jsonl(db_session, checkout.path, OLD.date())
    checkout.push()
    out = checkout.path
    if state == "plain directory":
        out = tmp_path / "plain"
    elif state == "detached head":
        checkout.git("checkout", "-q", "--detach")
    else:
        checkout.git("checkout", "-q", "-b", "side")
    result = prune.prune(db_session, out, now=NOW)
    assert _counts(result) == {"archived": 1, "unverified": 1}
    assert (result.receipt_ref, result.receipt_commit) == (None, None)
    assert _event_ids(db_session) == ["old"]


def test_an_event_a_signal_cites_is_kept_after_its_push(
    db_session: Session, checkout: DataCheckout
) -> None:
    company = add_company(db_session, "cited.example")
    add_signal(db_session, add_event(db_session, "cited", OLD, company=company), company)
    add_event(db_session, "plain", OLD, company=company)
    first = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(first) == {"archived": 2, "unverified": 2}
    checkout.push()
    second = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(second) == {"archived": 2, "deleted": 1, "kept": 1}
    assert _event_ids(db_session) == ["cited"]


@pytest.mark.production_source_policy
def test_mixed_sources_across_the_cutoff(db_session: Session, checkout: DataCheckout) -> None:
    """Under the real policy: eligible rows follow the rule, held rows are never touched."""
    add_event(db_session, "open-old", OLD)
    add_event(db_session, "open-recent", NOW - DAY)
    _add_held(db_session, "held-old", OLD)
    _add_held(db_session, "held-recent", NOW - DAY)
    held = EventRow.event_id.in_(["held-old", "held-recent"])
    columns: Any = select(*EventRow.__table__.columns).where(held).order_by(EventRow.event_id)
    before = db_session.execute(columns).all()

    first = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(first) == {"archived": 1, "held": 1, "unverified": 1}
    checkout.push()
    second = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(second) == {"archived": 1, "deleted": 1, "held": 1}
    assert _event_ids(db_session) == ["held-old", "held-recent", "open-recent"]
    assert db_session.execute(columns).all() == before
    assert "held" not in "".join(
        path.read_text(encoding="utf-8") for path in checkout.path.glob("events/**/*.jsonl")
    )


def test_a_replaced_remote_commit_deletes_nothing(
    db_session: Session, checkout: DataCheckout
) -> None:
    """A local ``git replace`` does not turn an unpushed archive line into a pushed one."""
    add_event(db_session, "old", OLD)
    prune.prune(db_session, checkout.path, now=NOW)
    pushed = checkout.git("rev-parse", "origin/main")
    checkout.git("replace", pushed, checkout.commit())
    day_file = events_path(checkout.path, OLD.date()).relative_to(checkout.path)
    assert '"old"' in checkout.git("show", f"origin/main:{day_file}")  # git itself is misled

    result = prune.prune(db_session, checkout.path, now=NOW)
    assert _counts(result) == {"archived": 1, "unverified": 1}
    assert result.receipt_commit == pushed
    assert _event_ids(db_session) == ["old"]


def test_a_malformed_pushed_file_deletes_nothing(
    db_session: Session, checkout: DataCheckout
) -> None:
    add_event(db_session, "old", OLD)
    path = events_path(checkout.path, OLD.date())
    path.parent.mkdir(parents=True)
    path.write_text("not json\n", encoding="utf-8")
    checkout.push()
    path.write_text("", encoding="utf-8")  # mended on disk, still broken at the remote
    with pytest.raises(ValueError, match="not JSON"):
        prune.prune(db_session, checkout.path, now=NOW)
    assert _event_ids(db_session) == ["old"]
