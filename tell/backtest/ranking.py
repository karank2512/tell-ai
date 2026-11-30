"""Synthetic-only ranking-quality backtest for company scores.

The harness answers one narrow question about an already scored snapshot: when companies are
ordered by tell's score, are positive labels concentrated near the top? It reports precision
at one cutoff, the prevalence-implied random baseline, a recency-only ordering, a deterministic
shuffled-label placebo distribution and a bootstrap interval for the score's precision.

This is deliberately offline input validation and arithmetic, not a production feedback loop.
Every row must carry ``provenance = "synthetic"``; missing, mixed or real provenance is refused
both by the JSON loader and by the pure evaluation entry points. The output never names a
company and never claims a sales outcome.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from tell.backtest.common import percentile
from tell.signals.feedback import NEGATIVE, POSITIVE, label_for

__all__ = [
    "BOOTSTRAP_CONFIDENCE",
    "DEFAULT_BOOTSTRAP_RUNS",
    "DEFAULT_K",
    "DEFAULT_PLACEBO_RUNS",
    "DEFAULT_SEED",
    "SYNTHETIC",
    "SYNTHETIC_CAVEAT",
    "NonSyntheticInputError",
    "RankingEvaluation",
    "RankingInputError",
    "RankingName",
    "RankingRow",
    "evaluate_rows",
    "load_rows",
    "precision_at_k",
    "rows_from_json",
]

SYNTHETIC = "synthetic"
SYNTHETIC_CAVEAT = (
    "Synthetic measurement harness only; not evidence of sales outcomes or production lift."
)

DEFAULT_K = 10
DEFAULT_PLACEBO_RUNS = 200
DEFAULT_BOOTSTRAP_RUNS = 1000
DEFAULT_SEED = 20261130
BOOTSTRAP_CONFIDENCE = 0.95

RankingName = Literal["score", "recency"]


class RankingInputError(ValueError):
    """The input file or rows cannot be evaluated as a synthetic ranking snapshot."""


class NonSyntheticInputError(RankingInputError):
    """The input is missing an explicit synthetic provenance marker or declares another one."""


@dataclass(frozen=True)
class RankingRow:
    """One labelled company-score row of a synthetic snapshot.

    ``latest_signal_at`` is the freshest signal timestamp behind the row's score. It is the
    only input to the recency-only baseline. ``positive`` is the binary outcome or verdict
    label after the SPEC feedback mapping.
    """

    company: str
    score: float
    latest_signal_at: datetime
    positive: bool
    provenance: str


@dataclass(frozen=True)
class RankingEvaluation:
    """The deterministic result of :func:`evaluate_rows`."""

    rows: int
    positives: int
    k: int
    base_rate: float
    score_positives_at_k: int
    score_precision_at_k: float
    recency_positives_at_k: int
    recency_precision_at_k: float
    lift_over_random: float | None
    lift_over_recency: float | None
    placebo_runs: int
    placebo_precision_at_k_mean: float | None
    placebo_at_or_above_observed_share: float | None
    bootstrap_runs: int
    bootstrap_confidence: float
    seed: int
    bootstrap_precision_at_k_low: float | None
    bootstrap_precision_at_k_high: float | None

    def to_dict(self) -> dict[str, object]:
        """A JSON-ready summary with no company keys and an explicit synthetic label."""
        interval = None
        if self.bootstrap_precision_at_k_low is not None and (
            self.bootstrap_precision_at_k_high is not None
        ):
            interval = [
                self.bootstrap_precision_at_k_low,
                self.bootstrap_precision_at_k_high,
            ]
        return {
            "synthetic": True,
            "provenance": SYNTHETIC,
            "rows": self.rows,
            "positives": self.positives,
            "k": self.k,
            "seed": self.seed,
            "base_rate": self.base_rate,
            "precision_at_k": {
                "score": self.score_precision_at_k,
                "recency_only": self.recency_precision_at_k,
                "random_expected": self.base_rate,
            },
            "positive_counts_at_k": {
                "score": self.score_positives_at_k,
                "recency_only": self.recency_positives_at_k,
            },
            "lift": {
                "over_random": self.lift_over_random,
                "over_recency_only": self.lift_over_recency,
            },
            "placebo": {
                "runs": self.placebo_runs,
                "precision_at_k_mean": self.placebo_precision_at_k_mean,
                "at_or_above_observed_share": self.placebo_at_or_above_observed_share,
            },
            "bootstrap": {
                "runs": self.bootstrap_runs,
                "confidence": self.bootstrap_confidence,
                "precision_at_k_interval": interval,
            },
            "method": {
                "score_ranking": "score descending",
                "recency_ranking": "latest_signal_at descending",
                "tie_break": "company ascending",
            },
            "caveat": SYNTHETIC_CAVEAT,
        }


def _require_synthetic(value: object, where: str) -> None:
    if value != SYNTHETIC:
        msg = f"{where} must be 'synthetic'; ranking-quality refuses non-synthetic input"
        raise NonSyntheticInputError(msg)


def _row_error(index: int, field: str, detail: str) -> RankingInputError:
    return RankingInputError(f"rows[{index}].{field}: {detail}")


def _parse_positive(value: object, index: int) -> bool:
    if not isinstance(value, str) or not value.strip():
        raise _row_error(index, "label", "must be positive, negative, or a feedback verdict")
    label = value.strip()
    if label == POSITIVE:
        return True
    if label == NEGATIVE:
        return False
    try:
        return label_for(label) == POSITIVE
    except KeyError as exc:
        raise _row_error(
            index,
            "label",
            "must be positive, negative, or one of the six feedback verdicts",
        ) from exc


def _parse_instant(value: object, index: int) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise _row_error(index, "latest_signal_at", "must be an ISO datetime with a timezone")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise _row_error(index, "latest_signal_at", "must be an ISO datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _row_error(index, "latest_signal_at", "must carry a timezone")
    return parsed.astimezone(UTC)


def _parse_row(raw: object, index: int) -> RankingRow:
    if not isinstance(raw, dict):
        raise RankingInputError(f"rows[{index}] must be an object")
    _require_synthetic(raw.get("provenance"), f"rows[{index}].provenance")

    company = raw.get("company")
    if not isinstance(company, str) or not company.strip():
        raise _row_error(index, "company", "must be a non-empty string")

    score_value = raw.get("score")
    if isinstance(score_value, bool) or not isinstance(score_value, int | float):
        raise _row_error(index, "score", "must be a finite number")
    score = float(score_value)
    if not math.isfinite(score):
        raise _row_error(index, "score", "must be a finite number")

    return RankingRow(
        company=company.strip(),
        score=score,
        latest_signal_at=_parse_instant(raw.get("latest_signal_at"), index),
        positive=_parse_positive(raw.get("label"), index),
        provenance=SYNTHETIC,
    )


def rows_from_json(data: object) -> list[RankingRow]:
    """Validate a decoded JSON snapshot and return its rows.

    The accepted shape is ``{"provenance": "synthetic", "rows": [...]}``. Every row also
    repeats ``"provenance": "synthetic"`` so a copied row cannot lose its guard. Unknown keys
    are ignored; this function never calls the network or a database.
    """
    if not isinstance(data, dict):
        raise RankingInputError(
            "input must be a JSON object with provenance 'synthetic' and a rows array"
        )
    _require_synthetic(data.get("provenance"), "top-level provenance")
    raw_rows = data.get("rows")
    if not isinstance(raw_rows, list):
        raise RankingInputError("input rows must be an array")
    rows = [_parse_row(raw, index) for index, raw in enumerate(raw_rows)]
    return _validate_rows(rows)


def load_rows(path: Path) -> list[RankingRow]:
    """Read and validate a synthetic JSON snapshot; decode failures become input errors."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RankingInputError(f"cannot read ranking input {path}: {exc}") from exc
    try:
        decoded: object = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RankingInputError(f"ranking input {path} is not valid JSON: {exc}") from exc
    try:
        return rows_from_json(decoded)
    except RankingInputError as exc:
        raise type(exc)(f"{path}: {exc}") from exc


def _validate_rows(rows: Sequence[RankingRow]) -> list[RankingRow]:
    checked = list(rows)
    if not checked:
        raise RankingInputError("ranking input must contain at least one row")
    seen: set[str] = set()
    for row in checked:
        _require_synthetic(row.provenance, f"row {row.company!r} provenance")
        company = row.company.strip()
        if not company:
            raise RankingInputError("row company must be a non-empty string")
        if company in seen:
            raise RankingInputError(f"company {company!r} appears more than once")
        seen.add(company)
        if not math.isfinite(row.score):
            raise RankingInputError(f"row {company!r} score must be finite")
        if row.latest_signal_at.tzinfo is None or row.latest_signal_at.utcoffset() is None:
            raise RankingInputError(f"row {company!r} latest_signal_at must carry a timezone")
    return checked


def _validate_k(k: int, rows: int) -> int:
    if isinstance(k, bool) or k < 1:
        msg = f"k must be a positive integer, got {k}"
        raise ValueError(msg)
    if k > rows:
        msg = f"k must not exceed the number of rows ({k} > {rows})"
        raise ValueError(msg)
    return k


def _validate_replications(name: str, value: int) -> None:
    if isinstance(value, bool) or value < 0:
        msg = f"{name} must be a non-negative integer, got {value}"
        raise ValueError(msg)


def _ranked(rows: Sequence[RankingRow], ranking: str) -> list[RankingRow]:
    if ranking == "score":
        return sorted(rows, key=lambda row: (-row.score, row.company))
    if ranking == "recency":
        return sorted(rows, key=lambda row: (-row.latest_signal_at.timestamp(), row.company))
    msg = f"unknown ranking {ranking!r}"
    raise ValueError(msg)


def _positive_count_at_k(rows: Sequence[RankingRow], k: int, ranking: RankingName) -> int:
    return sum(1 for row in _ranked(rows, ranking)[:k] if row.positive)


def precision_at_k(rows: Sequence[RankingRow], k: int, ranking: RankingName = "score") -> float:
    """Positive share of the top ``k`` rows under ``score`` or ``recency`` ordering.

    Ties are deterministic: after the descending ranking value, rows are ordered by their
    company key ascending. ``k`` must not exceed the row count.
    """
    checked = _validate_rows(rows)
    cutoff = _validate_k(k, len(checked))
    return _positive_count_at_k(checked, cutoff, ranking) / cutoff


def _percentile_nonempty(values: Sequence[float], q: float) -> float:
    result = percentile(values, q)
    if result is None:  # pragma: no cover - callers only pass non-empty samples
        msg = "percentile of an empty bootstrap sample"
        raise RuntimeError(msg)
    return result


def _placebo(
    rows: Sequence[RankingRow], k: int, runs: int, seed: int, observed: int
) -> tuple[float | None, float | None]:
    if runs == 0:
        return None, None
    order = sorted(range(len(rows)), key=lambda i: (-rows[i].score, rows[i].company))
    top = order[:k]
    labels = [row.positive for row in rows]
    rng = random.Random(seed)  # noqa: S311 - deterministic statistics, not security
    counts: list[int] = []
    for _ in range(runs):
        shuffled = list(labels)
        rng.shuffle(shuffled)
        counts.append(sum(1 for i in top if shuffled[i]))
    mean = sum(counts) / (runs * k)
    at_or_above = sum(1 for count in counts if count >= observed) / runs
    return mean, at_or_above


def _bootstrap_interval(
    rows: Sequence[RankingRow], k: int, runs: int, seed: int, confidence: float
) -> tuple[float | None, float | None]:
    if runs == 0:
        return None, None
    rng = random.Random(seed + 1)  # noqa: S311 - deterministic statistics, not security
    estimates: list[float] = []
    for _ in range(runs):
        sample = [rows[rng.randrange(len(rows))] for _ in rows]
        estimates.append(_positive_count_at_k(sample, k, "score") / k)
    alpha = 1.0 - confidence
    return (
        _percentile_nonempty(estimates, alpha / 2.0),
        _percentile_nonempty(estimates, 1.0 - alpha / 2.0),
    )


def evaluate_rows(
    rows: Sequence[RankingRow],
    *,
    k: int = DEFAULT_K,
    placebo_runs: int = DEFAULT_PLACEBO_RUNS,
    bootstrap_runs: int = DEFAULT_BOOTSTRAP_RUNS,
    seed: int = DEFAULT_SEED,
    confidence: float = BOOTSTRAP_CONFIDENCE,
) -> RankingEvaluation:
    """Evaluate the score ranking of one synthetic snapshot.

    ``lift_over_random`` divides score precision at ``k`` by the snapshot's positive
    prevalence. ``lift_over_recency`` divides it by the precision of the recency-only top
    ``k``. Either lift is ``None`` when its denominator is zero. The placebo share is the
    fraction of shuffled-label replications whose positive count at ``k`` is at least the
    observed count; it is descriptive, not a decision rule. The percentile bootstrap interval
    covers score precision at ``k`` only.
    """
    checked = _validate_rows(rows)
    cutoff = _validate_k(k, len(checked))
    _validate_replications("placebo_runs", placebo_runs)
    _validate_replications("bootstrap_runs", bootstrap_runs)
    if not 0.0 < confidence < 1.0:
        msg = f"confidence must be between 0 and 1, got {confidence}"
        raise ValueError(msg)

    positives = sum(1 for row in checked if row.positive)
    base_rate = positives / len(checked)
    score_positives = _positive_count_at_k(checked, cutoff, "score")
    score_precision = score_positives / cutoff
    recency_positives = _positive_count_at_k(checked, cutoff, "recency")
    recency_precision = recency_positives / cutoff
    placebo_mean, placebo_share = _placebo(checked, cutoff, placebo_runs, seed, score_positives)
    bootstrap_low, bootstrap_high = _bootstrap_interval(
        checked, cutoff, bootstrap_runs, seed, confidence
    )
    return RankingEvaluation(
        rows=len(checked),
        positives=positives,
        k=cutoff,
        base_rate=base_rate,
        score_positives_at_k=score_positives,
        score_precision_at_k=score_precision,
        recency_positives_at_k=recency_positives,
        recency_precision_at_k=recency_precision,
        lift_over_random=score_precision / base_rate if base_rate else None,
        lift_over_recency=score_precision / recency_precision if recency_precision else None,
        placebo_runs=placebo_runs,
        placebo_precision_at_k_mean=placebo_mean,
        placebo_at_or_above_observed_share=placebo_share,
        bootstrap_runs=bootstrap_runs,
        bootstrap_confidence=confidence,
        seed=seed,
        bootstrap_precision_at_k_low=bootstrap_low,
        bootstrap_precision_at_k_high=bootstrap_high,
    )
