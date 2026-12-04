"""The production news plan: Google News is never fetched, company feeds only when permitted."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from sqlalchemy.orm import Session

from tell.collectors import news
from tell.http import HostRateBudgets
from tell.models import Company, CompanyFeed
from tell.ops.source_eligibility import FeedPermit, FetchPlan, news_fetch_plan

pytestmark = pytest.mark.production_news_plan

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


ONEUPTIME = "https://oneuptime.com/blog/rss.xml"


def test_production_plan_has_no_google_news_and_one_permitted_feed() -> None:
    plan = news_fetch_plan()
    assert plan.google_news is False
    assert plan.company_feed_urls == frozenset({ONEUPTIME})
    assert plan.runs is True


def test_collect_with_no_permits_sends_no_request(
    db_session,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    monkeypatch.setattr(news, "news_fetch_plan", lambda *a, **k: FetchPlan(False, frozenset()))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.route().mock(return_value=httpx.Response(500))
        result = news.collect(db_session, run_id="policy-1", now=NOW)
    assert route.call_count == 0
    assert result.google_requests == 0
    assert result.fetched == 0
    assert result.stopped is not None
    assert result.stopped["reason"] == "source_policy"


def test_google_news_stays_off_even_with_feed_permits(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = FetchPlan(google_news=False, company_feed_urls=frozenset({"https://example.test/feed"}))
    monkeypatch.setattr(news, "news_fetch_plan", lambda *a, **k: plan)
    assert plan.runs is True
    assert news.run_plan_google(news._Run.__new__(news._Run)) is False


def test_a_permit_names_an_exact_feed_url() -> None:
    fields = FeedPermit.__dataclass_fields__
    assert "feed_url" in fields


UNPERMITTED = "https://quillstone.example/blog/atom.xml"


def _two_active_feeds(
    db_session: Session, permitted: str
) -> tuple[Company, CompanyFeed, CompanyFeed]:
    company = Company(domain="quillstone.example", name="Quillstone Analytics")
    db_session.add(company)
    db_session.flush()
    allowed = CompanyFeed(company_id=company.id, feed_url=permitted, status="active")
    refused = CompanyFeed(company_id=company.id, feed_url=UNPERMITTED, status="active")
    db_session.add_all([allowed, refused])
    db_session.flush()
    return company, allowed, refused


def _collect_two_feeds(db_session: Session, permitted: str) -> None:
    company, allowed, refused = _two_active_feeds(db_session, permitted)
    with respx.mock(assert_all_called=False) as mock:
        mock.get(permitted).mock(return_value=httpx.Response(304))
        other = mock.route().mock(return_value=httpx.Response(200, content=b"<rss/>"))
        result = news.collect(
            db_session,
            run_id="policy-permit-filter",
            now=NOW,
            company_ids=[company.id],
            budgets=HostRateBudgets(1.0, sleep=lambda _seconds: None),
        )
        fetched = [str(call.request.url) for call in mock.calls]
    assert fetched == [permitted]
    assert other.call_count == 0
    assert result.google_requests == 0
    assert result.errors == 0
    assert result.site["feeds_polled"] == 1
    assert allowed.last_polled_at == NOW
    assert refused.last_polled_at is None
    assert refused.status == "active"


@pytest.mark.db
def test_production_plan_fetches_only_the_permitted_active_feed(db_session: Session) -> None:
    # The real plan, unpatched: whatever PERMITS holds, an active feed row whose URL has
    # no permit is never requested, even when its company has a permitted one.
    permitted = sorted(news_fetch_plan().company_feed_urls)
    assert permitted, "needs a permit; the no-permit run is covered above"
    assert UNPERMITTED not in permitted
    _collect_two_feeds(db_session, permitted[0])


@pytest.mark.db
def test_a_recorded_permit_is_the_only_feed_fetched(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same filter with a test permit, independent of which real feed is permitted.
    permit = FeedPermit(
        feed_url="https://permitted.example/feed.xml",
        evidence_ref="docs/sources/news.md",
        recorded_on=date(2026, 12, 5),
        source_name="Permitted Example",
        source_url="https://permitted.example/",
        license_name="Test licence",
        license_url="https://permitted.example/licence",
    )
    plan = news_fetch_plan((permit,))
    assert plan.google_news is False
    monkeypatch.setattr(news, "news_fetch_plan", lambda *a, **k: plan)
    _collect_two_feeds(db_session, permit.feed_url)
