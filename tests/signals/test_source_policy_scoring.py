"""Fresh scoring reads only eligible rows (source exclusion policy, read-time gate).

Runs under the real :func:`tell.ops.source_eligibility.classify_event` (the
``production_source_policy`` marker turns off the permissive autouse fixture in
``tests/conftest.py``). Every fixture is synthetic: reserved ``.example`` company domains,
placeholder headlines, no person named anywhere. The OneUptime feed URL appears only
because it is the one recorded permit, and a permit matches its exact URL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tell.collectors.base import TECH_MENTIONED_FIRST_TIME, Event, write_events
from tell.models import Company, EventRow, Score, Signal
from tell.ops import source_eligibility
from tell.ops.source_eligibility import Decision, Provenance, Reason
from tell.signals import scoring as sc
from tell.signals.profiles import Profile, load_profiles
from tell.signals.scoring import (
    FORM_8K_FILED,
    FORM_D_FILED,
    GITHUB_RELEASE,
    NEWS_EXPANSION,
    NEWS_LAUNCH,
    NEWS_LEADERSHIP,
    SCORE_CROSSED_THRESHOLD,
    ScoreResult,
    emit_crossings,
    score,
    score_companies,
    score_instant,
    why_not_higher,
)
from tell.signals.velocity import HIRING_VELOCITY

pytestmark = pytest.mark.production_source_policy

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
D0 = T0.date()
DAY = timedelta(days=1)
RUN = "source-policy-test"

PERMITTED_FEED = "https://oneuptime.com/blog/rss.xml"
UNPERMITTED_FEED = "https://quillstone.example/blog/atom.xml"
GOOGLE_QUERY = "https://news.google.com/rss/search?q=%22Placeholder%20Co%22"
GOOGLE_ITEM = "https://news.google.com/rss/articles/SYNTHETIC-ITEM"

SIGNAL_OF = {
    NEWS_LAUNCH: "launch",
    NEWS_LEADERSHIP: "leadership",
    NEWS_EXPANSION: "expansion",
    GITHUB_RELEASE: "launch",
    FORM_8K_FILED: "leadership",
    FORM_D_FILED: "funding",
    HIRING_VELOCITY: HIRING_VELOCITY,
    TECH_MENTIONED_FIRST_TIME: "tech_adoption",
}


@pytest.fixture
def default() -> Profile:
    return load_profiles(private_dir=None)["default"]


@pytest.fixture
def tech_weighted(default: Profile) -> Profile:
    """``default`` with a non-zero tech weight, so the greenhouse row has a contribution."""
    data = default.model_dump(mode="json")
    data["weights"]["tech_adoption"] = 0.5
    return Profile.model_validate(data)


# --- helpers ---------------------------------------------------------------------------------


def _company(session: Session, n: int) -> Company:
    company = Company(domain=f"policy{n}.example", name=f"Placeholder Co {n}")
    session.add(company)
    session.flush()
    return company


def _row(
    session: Session,
    company: Company,
    *,
    source: str,
    kind: str,
    url: str,
    payload: dict[str, Any],
    occurred_at: datetime,
    magnitude: float = 1.0,
    role_family: str | None = None,
    profile: Profile,
) -> Signal:
    """One stored event and the stored signal derived from it (as an old row would be)."""
    event = Event(
        source=source,
        type=kind,
        external_id=f"{company.id}:{source}:{kind}:{url}:{occurred_at.isoformat()}",
        version="1",
        occurred_at=occurred_at,
        observed_at=occurred_at,
        url=url,
        payload=payload,
        run_id=RUN,
        magnitude=magnitude,
        company_id=company.id,
    )
    write_events(session, [event])
    signal_type = SIGNAL_OF[kind]
    weight = 1.0 if signal_type == HIRING_VELOCITY else profile.weights[signal_type]
    row = Signal(
        company_id=company.id,
        event_id=event.event_id,
        signal_type=signal_type,
        role_family=role_family,
        weight=Decimal(str(weight)),
        magnitude=Decimal(str(magnitude)),
        half_life_days=profile.half_life_days[signal_type],
        starts_at=occurred_at,
    )
    session.add(row)
    session.flush()
    return row


def _google(
    session: Session,
    company: Company,
    kind: str,
    *,
    occurred_at: datetime,
    profile: Profile,
    n: int = 0,
) -> Signal:
    """A Google News row: all three provenance markers agree on Google."""
    return _row(
        session,
        company,
        source="news",
        kind=kind,
        url=f"{GOOGLE_ITEM}-{n}",
        payload={
            "title": f"Placeholder Co headline {n}",
            "query": GOOGLE_QUERY,
            "match": {"rule": "news_query", "guard": "name_in_title"},
        },
        occurred_at=occurred_at,
        profile=profile,
    )


def _independent(
    session: Session, company: Company, *, profile: Profile, base: datetime = T0
) -> list[Signal]:
    """One row from each independent source: edgar, github, tell velocity, greenhouse tech."""
    return [
        _row(
            session,
            company,
            source="edgar",
            kind=FORM_8K_FILED,
            url=f"https://sec.example/filings/{company.id}/8k",
            payload={"items": ["5.02"], "item_5_02": True},
            occurred_at=base - 1 * DAY,
            profile=profile,
        ),
        _row(
            session,
            company,
            source="github",
            kind=GITHUB_RELEASE,
            url=f"https://code.example/{company.id}/releases/v2.0.0",
            payload={"repo": "placeholder", "tag_name": "v2.0.0", "is_flagship": True},
            occurred_at=base - 2 * DAY,
            profile=profile,
        ),
        _row(
            session,
            company,
            source="tell",
            kind=HIRING_VELOCITY,
            url=f"https://jobs.example/{company.id}",
            payload={"role_family": "sales", "new7": 4, "base": 0.5},
            occurred_at=base - 3 * DAY,
            magnitude=4,
            role_family="sales",
            profile=profile,
        ),
        _row(
            session,
            company,
            source="greenhouse",
            kind=TECH_MENTIONED_FIRST_TIME,
            url=f"https://jobs.example/{company.id}/1",
            payload={"keyword": "kubernetes", "scope": str(company.id)},
            occurred_at=base - 4 * DAY,
            profile=profile,
        ),
    ]


def _excluded_rows(session: Session, company: Company, *, profile: Profile) -> list[Signal]:
    """Every excluded shape besides Google News, one each."""
    return [
        # A company feed with no permit.
        _row(
            session,
            company,
            source="news",
            kind=NEWS_LAUNCH,
            url="https://quillstone.example/blog/post-1",
            payload={
                "title": "Placeholder launch",
                "query": UNPERMITTED_FEED,
                "match": {"rule": "R1", "confidence": 0.98},
            },
            occurred_at=T0 - 1 * DAY,
            profile=profile,
        ),
        # Provenance conflict: a company-feed rule on Google hosts.
        _row(
            session,
            company,
            source="news",
            kind=NEWS_LEADERSHIP,
            url=GOOGLE_ITEM,
            payload={
                "title": "Placeholder leadership change",
                "query": GOOGLE_QUERY,
                "match": {"rule": "R1", "confidence": 0.98},
            },
            occurred_at=T0 - 2 * DAY,
            profile=profile,
        ),
        # A news row with no provenance markers at all.
        _row(
            session,
            company,
            source="news",
            kind=NEWS_EXPANSION,
            url="https://press.example/placeholder-office",
            payload={"title": "Placeholder opens an office"},
            occurred_at=T0 - 3 * DAY,
            profile=profile,
        ),
        # An unrecognized source.
        _row(
            session,
            company,
            source="synthetic",
            kind=FORM_D_FILED,
            url="https://example.test/synthetic-filing",
            payload={"is_amendment": False, "total_offering_amount": 18_000_000},
            occurred_at=T0 - 4 * DAY,
            magnitude=7.25,
            profile=profile,
        ),
    ]


def _permissive(*_: object, **__: object) -> Decision:
    return Decision(Provenance.INDEPENDENT, Reason.INDEPENDENT_SOURCE)


def _only(results: list[ScoreResult]) -> ScoreResult:
    (result,) = results
    return result


# --- tests -----------------------------------------------------------------------------------


def test_scoring_calls_the_real_classifier() -> None:
    """The permissive autouse fixture is off here, and scoring reads the policy module."""
    assert sc.classify_event is source_eligibility.classify_event


def test_google_news_rows_never_score_or_reach_why_not_higher(
    db_session: Session, default: Profile
) -> None:
    mixed = _company(db_session, 1)
    control = _company(db_session, 2)
    independent = _independent(db_session, mixed, profile=default)
    _independent(db_session, control, profile=default)
    google = [
        _google(db_session, mixed, NEWS_LAUNCH, occurred_at=T0 - 1 * DAY, profile=default, n=1),
        _google(db_session, mixed, NEWS_LEADERSHIP, occurred_at=T0 - 2 * DAY, profile=default, n=2),
        # Expired 5 days ago (4 x 45 = 180): would be listed under why_not_higher.
        _google(db_session, mixed, NEWS_LAUNCH, occurred_at=T0 - 185 * DAY, profile=default, n=3),
    ]
    expired_independent = _row(
        db_session,
        mixed,
        source="github",
        kind=GITHUB_RELEASE,
        url="https://code.example/expired/releases/v1.0.0",
        payload={"repo": "placeholder", "tag_name": "v1.0.0", "is_flagship": True},
        occurred_at=T0 - 185 * DAY,
        profile=default,
    )

    by_id = {
        r.company_id: r for r in score_companies(db_session, default, D0, [mixed.id, control.id])
    }
    result = by_id[mixed.id]
    google_ids = {s.id for s in google}
    seen = {c["signal_id"] for c in result.contributions}
    assert not seen & google_ids
    assert seen <= {s.id for s in independent}
    assert all("news.google.com" not in c["url"] for c in result.contributions)
    assert result.score == by_id[control.id].score
    assert result.score == pytest.approx(sum(c["contribution"] for c in result.contributions))

    total, parts = score(db_session, mixed.id, default, score_instant(D0))
    assert total == result.score
    assert not {v.id for v, _ in parts} & google_ids

    footer = why_not_higher(db_session, mixed.id, default, D0)
    assert [r["signal_id"] for r in footer] == [expired_independent.id]


def test_permitted_feed_row_scores_and_carries_its_query(
    db_session: Session, default: Profile
) -> None:
    company = _company(db_session, 1)
    permitted = _row(
        db_session,
        company,
        source="news",
        kind=NEWS_LAUNCH,
        url="https://oneuptime.com/blog/post/synthetic-placeholder-launch",
        payload={
            "title": "Placeholder product launch",
            "query": PERMITTED_FEED,
            "match": {"rule": "R1", "confidence": 0.98},
        },
        occurred_at=T0 - 1 * DAY,
        profile=default,
    )
    result = _only(score_companies(db_session, default, D0, [company.id]))
    (part,) = result.contributions
    assert part["signal_id"] == permitted.id
    assert part["query"] == PERMITTED_FEED
    assert result.score == pytest.approx(part["contribution"])
    assert result.score > 0


@pytest.mark.parametrize("index", range(4), ids=["no_permit", "conflict", "unmarked", "synthetic"])
def test_each_excluded_shape_is_left_out(db_session: Session, default: Profile, index: int) -> None:
    company = _company(db_session, 1)
    control = _company(db_session, 2)
    _independent(db_session, company, profile=default)
    _independent(db_session, control, profile=default)
    excluded = _excluded_rows(db_session, company, profile=default)[index]
    by_id = {
        r.company_id: r for r in score_companies(db_session, default, D0, [company.id, control.id])
    }
    assert excluded.id not in {c["signal_id"] for c in by_id[company.id].contributions}
    assert by_id[company.id].score == by_id[control.id].score


def test_independent_sources_score_as_under_the_permissive_policy(
    db_session: Session, tech_weighted: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db_session, 1)
    rows = _independent(db_session, company, profile=tech_weighted)
    gated = _only(score_companies(db_session, tech_weighted, D0, [company.id], write=False))
    monkeypatch.setattr(sc, "classify_event", _permissive)
    open_ = _only(score_companies(db_session, tech_weighted, D0, [company.id], write=False))
    assert gated == open_
    assert {c["signal_id"] for c in gated.contributions} == {s.id for s in rows}


def test_a_company_with_only_excluded_rows_stores_zero_and_never_crosses(
    db_session: Session, default: Profile
) -> None:
    company = _company(db_session, 1)
    _excluded_rows(db_session, company, profile=default)
    _google(db_session, company, NEWS_LAUNCH, occurred_at=T0 - 1 * DAY, profile=default)
    results = score_companies(db_session, default, D0, [company.id])
    result = _only(results)
    assert result.score == 0
    assert result.contributions == []
    stored = db_session.execute(
        select(Score.score, Score.contributions).where(Score.company_id == company.id)
    ).one()
    assert stored.score == 0
    assert stored.contributions == []
    assert emit_crossings(db_session, default, D0, results, now=T0) == []


def test_a_threshold_reached_only_with_google_news_emits_no_crossing(
    db_session: Session, default: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _company(db_session, 1)
    _row(
        db_session,
        company,
        source="edgar",
        kind=FORM_8K_FILED,
        url="https://sec.example/filings/threshold/8k",
        payload={"items": ["5.02"], "item_5_02": True},
        occurred_at=T0 - 1 * DAY,
        profile=default,
    )
    for n, kind in enumerate((NEWS_LEADERSHIP, NEWS_LAUNCH, NEWS_EXPANSION, NEWS_LEADERSHIP)):
        _google(db_session, company, kind, occurred_at=T0 - 1 * DAY, profile=default, n=n)

    with monkeypatch.context() as m:
        m.setattr(sc, "classify_event", _permissive)
        ungated = _only(score_companies(db_session, default, D0, [company.id], write=False))
    assert ungated.score >= default.alert_threshold  # the Google rows alone push it over

    results = score_companies(db_session, default, D0, [company.id])
    assert 0 < _only(results).score < default.alert_threshold
    assert emit_crossings(db_session, default, D0, results, now=T0) == []
    crossings = db_session.scalars(
        select(EventRow).where(EventRow.type == SCORE_CROSSED_THRESHOLD)
    ).all()
    assert crossings == []


def test_scoring_never_changes_event_or_signal_rows(db_session: Session, default: Profile) -> None:
    company = _company(db_session, 1)
    _independent(db_session, company, profile=default)
    _excluded_rows(db_session, company, profile=default)
    _google(db_session, company, NEWS_LAUNCH, occurred_at=T0 - 1 * DAY, profile=default)

    def snapshot() -> tuple[list[Any], list[Any]]:
        events = db_session.execute(select(EventRow.__table__).order_by(EventRow.event_id)).all()
        signals = db_session.execute(select(Signal.__table__).order_by(Signal.id)).all()
        return [tuple(r) for r in events], [tuple(r) for r in signals]

    before = snapshot()
    score_companies(db_session, default, D0, [company.id])
    why_not_higher(db_session, company.id, default, D0)
    assert snapshot() == before
    assert len(before[0]) == 9
    assert len(before[1]) == 9
