"""Claims in the root ``README.md`` that were wrong once and must not come back.

This is not a style checker: each test pins one statement about what the code does, or the
evidence rules in ``docs/methods/d5-evidence-thresholds.md``. It reads one local file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tell.ops.source_eligibility import PERMITS, news_fetch_plan

README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
NUMBERS_INTRO = "Dated measurements. Each is a reading on the date shown, not a current figure:"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_RATE = re.compile(r"\d%|\b[01]\.\d{2,}")
_DENOMINATOR = re.compile(r"\bN=\d|\d of (the )?\d|\d/\d|\b\d+-(company|row)\b")
_EFFECT = re.compile(r"\b(works|predicts|leads to)\b")
_BUYING_PREDICTION = re.compile(
    r"\b(about|going|ready|likely|set|poised) to (buy|purchase)\b"
    r"|\b(will|must) (\w+ )?(buy|purchase)\b"
    r"|\b(means?|predicts?|shows?|proves?) [^.!?\n]{0,60}\b(buy|buys|buying|purchases?)\b",
    re.IGNORECASE,
)

NEGATED = ('never "the signal works"',)
"""The sentences that may say a signal works, because they say it must not be claimed."""


def _line(needle: str) -> str:
    """The one README line that contains ``needle``."""
    (line,) = [line for line in README.splitlines() if needle in line]
    return line


def _numbers_table() -> list[list[str]]:
    """The cells of every row under :data:`NUMBERS_INTRO`, header and rule excluded."""
    table = README.split(NUMBERS_INTRO, 1)[1].lstrip("\n").split("\n\n", 1)[0]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()]
    assert rows[0] == ["Measure", "Value", "Measured", "Caveat"]
    return rows[2:]


def _claims_an_effect(text: str) -> list[str]:
    """Sentences about a signal that say it works, predicts or leads to something."""
    return [
        sentence
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text)
        if "signal" in sentence.lower()
        and _EFFECT.search(sentence)
        and not any(allowed in sentence for allowed in NEGATED)
    ]


def _buying_predictions(text: str) -> list[str]:
    """Sentences that say what a company is going to buy."""
    return [
        sentence
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text)
        if _BUYING_PREDICTION.search(sentence)
    ]


def test_readme_does_not_describe_google_news_as_a_live_source() -> None:
    assert not news_fetch_plan().google_news  # when this changes, so may the README
    for stale in ("Google News RSS +", "whether this half ships enabled"):
        assert stale not in README
    assert "Google News RSS is not fetched" in _line("[news.md](docs/sources/news.md)")
    assert "recorded permit" in _line("NW[")


def test_readme_names_every_permitted_feed() -> None:
    """A new permit has to show up in the data sources row, with its evidence page."""
    row = _line("[news.md](docs/sources/news.md)")
    for permit in PERMITS:
        assert f"]({permit.evidence_ref})" in row


def test_headline_redaction_is_described_as_accepted() -> None:
    assert "provisional pending maintainer confirmation" not in README
    assert "accepted" in _line("Headline-redaction policy:")


def test_privacy_claim_covers_the_intake_contacts() -> None:
    """ADR 0027: contact details exist, in one private place."""
    assert "`tell-private`" in _line("Form D related-person lists")


def test_opt_out_is_described_as_checked_by_a_maintainer() -> None:
    """ADR 0044: an issue alone removes nothing."""
    assert "a maintainer checks" in _line("`Opt out: <domain>`")


def test_news_storage_claim_names_the_metadata_kept_beside_the_article() -> None:
    """``derive_events`` also stores the category, the rule, the match and the feed URL."""
    for row in (_line("[news.md](docs/sources/news.md)"), _line("Store job descriptions")):
        assert "headline" in row
        assert "classification and matching metadata" in row
    assert "no article body text is stored" in _line("[news.md](docs/sources/news.md)")
    assert "Only headline, URL, date and publisher are kept" not in README


@pytest.mark.parametrize(
    "stale", ["first supervised runs", "Numbers that exist today", "pending soak"]
)
def test_readme_does_not_describe_a_past_stage_as_the_present(stale: str) -> None:
    assert stale not in README


def test_every_number_has_a_date_and_every_rate_a_denominator() -> None:
    rows = _numbers_table()
    assert rows
    for measure, value, measured, caveat in rows:
        assert _DATE.fullmatch(measured), f"{measure}: no date"
        if _RATE.search(value):
            row = " ".join((measure, value, caveat))
            assert _DENOMINATOR.search(row), f"{measure}: a rate without its N"


def test_readme_never_says_a_signal_works() -> None:
    """The D5 standing qualifier: report what was logged, never that a signal works."""
    assert _claims_an_effect(README) == []


@pytest.mark.parametrize(
    ("sentence", "flagged"),
    [
        ("The hiring signal works.", True),
        ("A funding signal predicts a purchase.", True),
        ('Report what was logged, never "the signal works".', False),
        ("`pip install tell-mcp` also works.", False),
    ],
)
def test_the_signal_check_itself(sentence: str, flagged: bool) -> None:
    assert bool(_claims_an_effect(sentence)) is flagged


def test_readme_never_predicts_a_purchase() -> None:
    """Hiring as a buying signal is a hypothesis; D5 allows no stronger wording."""
    assert _buying_predictions(README) == []
    assert "hypothesis" in _line("hiring velocity may be a buying signal")


@pytest.mark.parametrize(
    ("sentence", "flagged"),
    [
        ("A company that opens several roles is about to buy tools.", True),
        ("A company that is hiring will soon buy tools.", True),
        ("Companies hiring this fast are likely to purchase software.", True),
        ("A burst of postings means the company is buying.", True),
        ("Hiring velocity predicts a purchase.", True),
        ("Hiring velocity may be a buying signal.", False),
        ("A posting shows hiring, not what a company plans to spend.", False),
        ("Explainable buying signals from public job boards.", False),
    ],
)
def test_the_buying_prediction_check_itself(sentence: str, flagged: bool) -> None:
    assert bool(_buying_predictions(sentence)) is flagged
