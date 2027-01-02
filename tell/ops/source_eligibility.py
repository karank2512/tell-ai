"""Source eligibility: the news source exclusion, permits, retention and attribution.

Review candidate (``docs/review/source-exclusion-retention-design.md``). Four pieces are
wired: the news collector reads :func:`news_fetch_plan` (what a run may fetch), the
publisher reads :func:`feed_attribution` (the credit a permitted feed's licence is owed
beside a stored receipt), fresh scoring (``tell.signals.scoring._load_views``) skips any
signal whose event :func:`classify_event` calls ineligible, and the ``tell-data`` JSONL
writers (``tell.publish.data_repo``) hold any row it calls ineligible, so prune, which
deletes only archived rows, never deletes one. :func:`classify_crossing` is still unwired,
so every ``score_crossed_threshold`` row is held there. :func:`eligible_signal_ids` and
:func:`archive_disposition` have no caller either; the writers apply the same HOLD rule
through :func:`classify_event`. The module reads nothing, writes nothing and opens no
connection; every function here takes plain values and returns a decision.

It keeps four concerns apart:

1. **Exclusion** (:func:`classify_event`, :func:`classify_crossing`): whether a stored row
   may feed scores, exports, notifications or reports. A read-time decision. It never
   changes or deletes the row.
2. **Retention** (:func:`archive_disposition`): what the size-budget prune may do with a
   row. An excluded row is HELD: it is never archived to the public ``tell-data`` JSONL
   and never becomes eligible for deletion. That is a holding state, not a retention
   policy; the owner's choice is still open (see the design doc).
3. **Lineage and audit** (:class:`Decision`, :class:`ExclusionAudit`): every decision
   names its provenance, its reason and the policy version that produced it.
4. **Log hygiene** (:meth:`ExclusionAudit.to_log_line`): counts and enum values only.
   No URL, headline, query string, payload value or secret ever reaches a log line.

Provenance is identified from three markers the news collector has written since its
first commit (``tell/collectors/news.py``, ``derive_events``): ``payload.match.rule``,
the host of ``payload.query`` (the request URL) and the host of the item ``url``. A row
counts as Google News only when all three agree. A row where they disagree, or where one
is missing, is ``unknown`` and excluded. The publisher label (``payload.source``) is never
used: it is the feed's own text, not provenance.

Permission is separate from provenance. Google News is excluded whatever the permits
say; changing that needs a reviewed code change, not a setting. A company feed is
eligible only when a :class:`FeedPermit` for its exact feed URL is in :data:`PERMITS`, a
code constant (one entry today: the OneUptime blog feed). No environment variable or
config file is read.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Final
from urllib.parse import unquote, urlsplit

__all__ = [
    "INDEPENDENT_SOURCES",
    "PERMITS",
    "POLICY_VERSION",
    "ArchiveDisposition",
    "Decision",
    "ExclusionAudit",
    "FeedPermit",
    "FetchPlan",
    "NewsCoverage",
    "Provenance",
    "Reason",
    "StoredScore",
    "archive_disposition",
    "cached_output_trusted",
    "classify_crossing",
    "classify_event",
    "eligible_signal_ids",
    "feed_attribution",
    "news_coverage",
    "news_fetch_plan",
]

POLICY_VERSION: Final = "source-exclusion/1"
"""Stamped on every decision. A cached output made under another version (or none) is untrusted."""

INDEPENDENT_SOURCES: Final[frozenset[str]] = frozenset(
    {"edgar", "greenhouse", "lever", "ashby", "smartrecruiters", "github"}
)
"""``events.source`` values written by collectors that never read news (verified 2026-11-17)."""

NEWS_SOURCE: Final = "news"
TELL_SOURCE: Final = "tell"
HIRING_VELOCITY: Final = "hiring_velocity"
"""``source='tell'`` type derived only from ATS postings (``tell/signals/velocity.py``)."""
SCORE_CROSSED_THRESHOLD: Final = "score_crossed_threshold"
"""``source='tell'`` type derived from stored scores; eligible only through its lineage."""

GOOGLE_RULE: Final = "news_query"
COMPANY_FEED_RULES: Final[frozenset[str]] = frozenset({"R1", "company_feed"})

_SCORE_TOLERANCE: Final = 1e-9


class Provenance(StrEnum):
    INDEPENDENT = "independent"
    GOOGLE_NEWS = "google_news"
    COMPANY_FEED = "company_feed"
    DERIVED = "derived"
    UNKNOWN = "unknown"


class Reason(StrEnum):
    INDEPENDENT_SOURCE = "independent_source"
    GOOGLE_NEWS_EXCLUDED = "google_news_excluded"
    NO_FEED_PERMIT = "no_feed_permit"
    FEED_PERMITTED = "feed_permitted"
    PROVENANCE_CONFLICT = "provenance_conflict"
    PROVENANCE_UNKNOWN = "provenance_unknown"
    UNRECOGNIZED_SOURCE = "unrecognized_source"
    LINEAGE_REQUIRED = "lineage_required"
    LINEAGE_INCOMPLETE = "lineage_incomplete"
    LINEAGE_RESTRICTED = "lineage_restricted"
    LINEAGE_CLEAN = "lineage_clean"


_ELIGIBLE_REASONS: Final[frozenset[Reason]] = frozenset(
    {Reason.INDEPENDENT_SOURCE, Reason.FEED_PERMITTED, Reason.LINEAGE_CLEAN}
)


@dataclass(frozen=True)
class Decision:
    """One row's eligibility. Holds no payload, URL or headline (safe to log by design)."""

    provenance: Provenance
    reason: Reason
    policy_version: str = POLICY_VERSION

    @property
    def eligible(self) -> bool:
        return self.reason in _ELIGIBLE_REASONS


@dataclass(frozen=True)
class FeedPermit:
    """A recorded, feed-specific permission to store and republish one company feed.

    ``evidence_ref`` is a repo-relative path under ``docs/`` to the reviewed evidence. A
    URL is refused, so a permit can never carry a credential or point at unreviewed text.

    The last five fields are the credit the feed's licence obliges a surface to show
    beside a stored headline or link: the source's public name and site, the licence's
    name and URL, and ``license_note``, an optional qualifier that keeps the public
    credit line inside what the evidence proves (empty when none is needed)
    (:func:`feed_attribution` finds the permit for a receipt; :attr:`credit` is the
    object surfaces emit).
    """

    feed_url: str
    evidence_ref: str
    recorded_on: date
    source_name: str
    source_url: str
    license_name: str
    license_url: str
    license_note: str = ""

    @property
    def credit(self) -> dict[str, str]:
        """The ``attribution`` object surfaces emit for a matched receipt."""
        out = {
            "source_name": self.source_name,
            "source_url": self.source_url,
            "license_name": self.license_name,
            "license_url": self.license_url,
        }
        if self.license_note:
            out["license_note"] = self.license_note
        return out

    def __post_init__(self) -> None:
        host = _host(self.feed_url)
        parts = urlsplit(self.feed_url)
        if parts.scheme != "https" or host is None or parts.username or parts.password:
            msg = "feed_url must be an https URL with a host and no credentials"
            raise ValueError(msg)
        if _is_google_host(host):
            msg = "a FeedPermit cannot cover a Google host; Google News needs a code change"
            raise ValueError(msg)
        ref = self.evidence_ref
        if not ref.startswith("docs/") or "://" in ref or ".." in ref.split("/"):
            msg = "evidence_ref must be a repo-relative path under docs/"
            raise ValueError(msg)
        if not self.source_name.strip() or not self.license_name.strip():
            msg = "source_name and license_name must not be empty"
            raise ValueError(msg)
        for url_value in (self.source_url, self.license_url):
            url_parts = urlsplit(url_value)
            if (
                url_parts.scheme != "https"
                or _host(url_value) is None
                or url_parts.username
                or url_parts.password
            ):
                msg = "source_url and license_url must be https URLs with a host and no credentials"
                raise ValueError(msg)


# --- provenance -----------------------------------------------------------------------------


def _host(url: object) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host.lower() if host else None


def _is_google_host(host: str) -> bool:
    return host == "google.com" or host.endswith(".google.com")


PERMITS: Final[tuple[FeedPermit, ...]] = (
    FeedPermit(
        feed_url="https://oneuptime.com/blog/rss.xml",
        evidence_ref="docs/sources/oneuptime-blog-feed.md",
        recorded_on=date(2026, 12, 3),
        source_name="OneUptime Blog",
        source_url="https://oneuptime.com/blog",
        license_name="Creative Commons Attribution 4.0 International",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        license_note="as stated by the blog repository's README",
    ),
)
"""Recorded feed permissions. One entry: the OneUptime blog, openly licensed (CC BY 4.0).

The source-safety review of 2026-11-16 found no recorded permission; this is the first. Each
entry needs a reviewed evidence file under ``docs/sources/``. Google hosts are refused."""


def _news_provenance(url: object, payload: Mapping[str, Any]) -> tuple[Provenance, Reason | None]:
    match = payload.get("match")
    rule = match.get("rule") if isinstance(match, Mapping) else None
    query_host = _host(payload.get("query"))
    url_host = _host(url)
    if not isinstance(rule, str) or query_host is None or url_host is None:
        return Provenance.UNKNOWN, Reason.PROVENANCE_UNKNOWN
    google_markers = (
        rule == GOOGLE_RULE,
        _is_google_host(query_host),
        _is_google_host(url_host),
    )
    if all(google_markers):
        return Provenance.GOOGLE_NEWS, None
    if any(google_markers):
        return Provenance.UNKNOWN, Reason.PROVENANCE_CONFLICT
    if rule in COMPANY_FEED_RULES:
        return Provenance.COMPANY_FEED, None
    return Provenance.UNKNOWN, Reason.PROVENANCE_UNKNOWN


def classify_event(
    source: str,
    type_: str,
    url: object,
    payload: Mapping[str, Any] | None,
    *,
    permits: Sequence[FeedPermit] = PERMITS,
) -> Decision:
    """Classify one stored event. Never reads or changes anything.

    A ``score_crossed_threshold`` row is excluded here (``lineage_required``): only
    :func:`classify_crossing`, given its stored score and signal decisions, can clear it.
    """
    if source in INDEPENDENT_SOURCES:
        return Decision(Provenance.INDEPENDENT, Reason.INDEPENDENT_SOURCE)
    if source == TELL_SOURCE:
        return _TELL_TYPES.get(type_, _UNRECOGNIZED)
    if source == NEWS_SOURCE:
        return _news_decision(url, payload if isinstance(payload, Mapping) else {}, permits)
    return _UNRECOGNIZED


_UNRECOGNIZED: Final = Decision(Provenance.UNKNOWN, Reason.UNRECOGNIZED_SOURCE)
_TELL_TYPES: Final[Mapping[str, Decision]] = {
    HIRING_VELOCITY: Decision(Provenance.INDEPENDENT, Reason.INDEPENDENT_SOURCE),
    SCORE_CROSSED_THRESHOLD: Decision(Provenance.DERIVED, Reason.LINEAGE_REQUIRED),
}


def _news_decision(
    url: object, payload: Mapping[str, Any], permits: Sequence[FeedPermit]
) -> Decision:
    provenance, problem = _news_provenance(url, payload)
    if problem is not None:
        return Decision(provenance, problem)
    if provenance is Provenance.GOOGLE_NEWS:
        return Decision(provenance, Reason.GOOGLE_NEWS_EXCLUDED)
    permitted = any(p.feed_url == payload.get("query") for p in permits)
    return Decision(provenance, Reason.FEED_PERMITTED if permitted else Reason.NO_FEED_PERMIT)


# --- descendants --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredScore:
    """The ``scores`` row a crossing cites: its value and every contributing signal id."""

    score: float
    signal_ids: tuple[int, ...]


def _signal_id(item: object) -> int | None:
    if not isinstance(item, Mapping):
        return None
    value = item.get("signal_id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def classify_crossing(
    payload: Mapping[str, Any],
    stored: StoredScore | None,
    signal_decisions: Mapping[int, Decision],
) -> Decision:
    """Clear a ``score_crossed_threshold`` event only when its whole lineage is known and clean.

    The crossing payload keeps only its top two contributions, so the full set comes from
    the stored ``scores`` row for that day. That row is upserted on a rescore, so it is
    trusted only if its score still equals the crossing's and it still holds the cited top
    signals. Anything missing or inconsistent is ``lineage_incomplete``, never assumed clean.
    Any restricted contributor, however small, makes the crossing ``lineage_restricted``:
    without it the threshold might not have been crossed.
    """
    decisions = (
        [signal_decisions.get(i) for i in stored.signal_ids]
        if stored is not None and _consistent(payload, stored)
        else [None]
    )
    if any(d is None for d in decisions):
        reason = Reason.LINEAGE_INCOMPLETE
    elif any(d is not None and not d.eligible for d in decisions):
        reason = Reason.LINEAGE_RESTRICTED
    else:
        reason = Reason.LINEAGE_CLEAN
    return Decision(Provenance.DERIVED, reason)


def _consistent(payload: Mapping[str, Any], stored: StoredScore) -> bool:
    """Whether the stored score row is still the one the crossing was computed from."""
    crossed = _finite(payload.get("score"))
    recorded = _finite(stored.score)
    top = payload.get("top_contributions")
    if (
        not stored.signal_ids
        or crossed is None
        or recorded is None
        # Both finite here, so the difference is finite or +inf (fails), never NaN.
        or abs(crossed - recorded) > _SCORE_TOLERANCE
        or not isinstance(top, list)
        or not top
    ):
        return False
    top_ids = [_signal_id(item) for item in top]
    return all(i is not None for i in top_ids) and set(top_ids) <= set(stored.signal_ids)


def _finite(value: object) -> float | None:
    """``value`` as a finite float, or None for NaN, ±Inf, bool, non-numbers and huge ints.

    NaN compares false with everything and ``inf - inf`` is NaN, so without this a
    ``tolerance`` check on non-finite scores passed and a crossing was cleared.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def eligible_signal_ids(signal_decisions: Mapping[int, Decision]) -> frozenset[int]:
    """Signal ids a fresh score may read: those whose source event is eligible."""
    return frozenset(i for i, d in signal_decisions.items() if d.eligible)


def cached_output_trusted(policy_version: str | None) -> bool:
    """A stored score, crossing or export is trusted only if made under this policy version.

    Everything stored before this candidate has no version, so none of it is trusted:
    it must be recomputed from eligible inputs or cleared through its lineage.
    """
    return policy_version == POLICY_VERSION


# --- retention (separate from exclusion) ----------------------------------------------------


class ArchiveDisposition(StrEnum):
    LIVE = "live"
    """Eligible and newer than the cutoff: nothing to do."""
    ARCHIVE_THEN_PRUNE = "archive_then_prune"
    """Eligible and older than the cutoff: today's prune behavior, unchanged."""
    HOLD = "hold"
    """Excluded: kept unchanged in the database, never archived publicly, never deleted."""


def archive_disposition(
    decision: Decision, observed_at: datetime, cutoff: datetime
) -> ArchiveDisposition:
    """What the size-budget prune may do with one row. Exclusion never implies deletion.

    HOLD has no age limit. How long a held row stays, and whether it ever leaves, is the
    owner's open retention choice; this function does not decide it.
    """
    if not decision.eligible:
        return ArchiveDisposition.HOLD
    if observed_at < cutoff:
        return ArchiveDisposition.ARCHIVE_THEN_PRUNE
    return ArchiveDisposition.LIVE


# --- collector gate and coverage ------------------------------------------------------------


class NewsCoverage(StrEnum):
    UNAVAILABLE = "unavailable"
    PARTIAL = "partial"


@dataclass(frozen=True)
class FetchPlan:
    """What a news run may fetch. Built from code constants only, never from settings."""

    google_news: bool
    company_feed_urls: frozenset[str]

    @property
    def runs(self) -> bool:
        return self.google_news or bool(self.company_feed_urls)


def news_fetch_plan(permits: Sequence[FeedPermit] = PERMITS) -> FetchPlan:
    """Google News is never fetched; only permitted feed URLs are; no permits, no run."""
    return FetchPlan(google_news=False, company_feed_urls=frozenset(p.feed_url for p in permits))


def news_coverage(permits: Sequence[FeedPermit] = PERMITS) -> tuple[NewsCoverage, str]:
    """Coverage follows from policy, not from row counts: zero news rows is not zero news."""
    if not permits:
        return NewsCoverage.UNAVAILABLE, "google_news_excluded;no_company_feed_permits"
    return NewsCoverage.PARTIAL, "google_news_excluded;company_feeds_permitted_only"


# --- attribution ------------------------------------------------------------------------------


def _normalized_path(path: str) -> str:
    """``path`` with dot segments resolved the way a browser resolves them.

    Each ``/``-separated segment that is ``.`` or ``..`` (also percent-encoded,
    like ``%2e``) is applied before the result is compared to a permit's
    directory, so ``/blog/../changelog/x`` is seen as ``/changelog/x``.
    """
    if "." not in path and "%" not in path:
        return path
    out: list[str] = []
    for segment in path.split("/"):
        decoded = unquote(segment)
        if decoded == "..":
            if out:
                out.pop()
        elif decoded != ".":
            out.append(segment)
    return "/".join(out)


def feed_attribution(
    url: object,
    payload: Mapping[str, Any] | None = None,
    *,
    permits: Sequence[FeedPermit] = PERMITS,
) -> FeedPermit | None:
    """The permit a stored news receipt belongs to, or ``None`` when none matches.

    Two signals decide, feed origin first where the row carries it. ``payload`` is
    the row's event payload, or any mapping that may hold ``query`` (the request
    URL the collector recorded): when ``query`` is a permit's exact ``feed_url``
    the row came from that feed, so it is credited wherever its link points; a
    stored ``query`` that names no permitted feed earns nothing, even when the
    link sits under a permitted path. Without a usable ``query`` the match falls
    back to the receipt URL, deliberately narrow: ``url`` must be an http(s) URL
    with no credentials and no backslashes, whose host is the permit feed's
    exact host (``oneuptime.com`` matches; ``sub.oneuptime.com`` and
    ``oneuptime.com.evil.test`` do not) and whose path, dot segments resolved
    (``/blog/../changelog/x`` resolves to ``/changelog/x``), sits under the
    feed's own directory (``/blog/`` for a feed at ``/blog/rss.xml``, so a post
    at ``/blog/<slug>`` and the feed document itself match, while a page
    elsewhere on the host does not). A feed at the host root has no directory
    to match under: only its own ``query`` earns the credit, so a permit can
    never label a whole site. Anything unparseable, schemeless or off-site
    returns ``None``: the credit is never inferred from a title or a label.
    """
    if not isinstance(url, str) or not url or "\\" in url:
        return None
    if isinstance(payload, Mapping):
        query = payload.get("query")
        if isinstance(query, str) and query:
            # the row's origin is known: it earns the matching permit or nothing
            return next((p for p in permits if query == p.feed_url), None)
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (
        parts.scheme not in ("http", "https")
        or parts.hostname is None
        or parts.username is not None
        or parts.password is not None
    ):
        return None
    host = parts.hostname.lower()
    path = _normalized_path(parts.path)
    for permit in permits:
        feed = urlsplit(permit.feed_url)
        directory = feed.path.rsplit("/", 1)[0] + "/"
        if directory == "/":
            continue
        if host == feed.hostname and path.startswith(directory):
            return permit
    return None


# --- audit ----------------------------------------------------------------------------------


@dataclass
class ExclusionAudit:
    """Counts of decisions for one evaluation pass, safe to log.

    Event ids of excluded rows are kept for a private audit artifact (:meth:`excluded_ids`)
    but are never written to the log line.
    """

    permits: Sequence[FeedPermit] = PERMITS
    _reasons: Counter[str] = field(default_factory=Counter)
    _provenance: Counter[str] = field(default_factory=Counter)
    _excluded: list[str] = field(default_factory=list)

    def add(self, event_id: str, decision: Decision) -> None:
        self._reasons[decision.reason.value] += 1
        self._provenance[decision.provenance.value] += 1
        if not decision.eligible:
            self._excluded.append(event_id)

    def extend(self, items: Iterable[tuple[str, Decision]]) -> None:
        for event_id, decision in items:
            self.add(event_id, decision)

    def excluded_ids(self) -> tuple[str, ...]:
        return tuple(self._excluded)

    def to_log_dict(self) -> dict[str, Any]:
        coverage, why = news_coverage(self.permits)
        evaluated = sum(self._reasons.values())
        return {
            "policy_version": POLICY_VERSION,
            "evaluated": evaluated,
            "eligible": evaluated - len(self._excluded),
            "excluded": len(self._excluded),
            "by_reason": dict(sorted(self._reasons.items())),
            "by_provenance": dict(sorted(self._provenance.items())),
            "news_coverage": coverage.value,
            "news_coverage_reason": why,
            "permits": len(self.permits),
        }

    def to_log_line(self) -> str:
        return json.dumps(self.to_log_dict(), sort_keys=True, separators=(",", ":"))
