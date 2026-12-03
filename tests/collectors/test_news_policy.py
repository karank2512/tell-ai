"""The production news plan: Google News is never fetched, company feeds only when permitted."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from tell.collectors import news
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
