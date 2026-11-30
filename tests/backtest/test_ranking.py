"""Synthetic-only ranking-quality backtest: input guard, metrics, simulation and CLI."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tell.backtest import cli
from tell.backtest.ranking import (
    SYNTHETIC,
    NonSyntheticInputError,
    RankingInputError,
    RankingRow,
    evaluate_rows,
    load_rows,
    precision_at_k,
    rows_from_json,
)

runner = CliRunner()
FIXTURE = Path(__file__).parents[1] / "fixtures" / "ranking" / "synthetic.json"
T0 = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


def make_row(
    company: str,
    score: float,
    day: int,
    positive: bool,
    *,
    provenance: str = SYNTHETIC,
) -> RankingRow:
    return RankingRow(
        company=company,
        score=score,
        latest_signal_at=datetime(2026, 10, day, 12, 0, tzinfo=UTC),
        positive=positive,
        provenance=provenance,
    )


def input_row(
    company: str = "a.example",
    *,
    label: object = "useful",
    provenance: object = SYNTHETIC,
    score: object = 1.0,
    latest_signal_at: object = "2026-10-05T12:00:00Z",
) -> dict[str, object]:
    return {
        "company": company,
        "score": score,
        "latest_signal_at": latest_signal_at,
        "label": label,
        "provenance": provenance,
    }


def payload(rows: list[dict[str, object]], *, provenance: object = SYNTHETIC) -> dict[str, object]:
    return {"provenance": provenance, "rows": rows}


def control_rows() -> list[RankingRow]:
    return [
        make_row("a.example", 10, 5, True),
        make_row("b.example", 9, 6, False),
        make_row("c.example", 8, 1, True),
        make_row("d.example", 7, 4, False),
        make_row("e.example", 6, 3, True),
        make_row("f.example", 5, 2, False),
    ]


def test_rows_from_json_canonicalizes_verdicts_and_zulu_instants() -> None:
    rows = rows_from_json(
        payload(
            [
                input_row("a.example", label="won"),
                input_row("b.example", label="negative"),
                input_row("c.example", label="already_knew"),
                input_row("d.example", label="positive"),
            ]
        )
    )
    assert [row.positive for row in rows] == [True, False, False, True]
    assert all(row.provenance == SYNTHETIC for row in rows)
    assert rows[0].latest_signal_at == T0


@pytest.mark.parametrize("provenance", ["real", "mixed", "", None])
def test_every_non_synthetic_top_level_provenance_is_refused(provenance: object) -> None:
    with pytest.raises(NonSyntheticInputError, match="refuses non-synthetic input"):
        rows_from_json(payload([input_row()], provenance=provenance))


@pytest.mark.parametrize("provenance", ["real", "fixture", ""])
def test_every_non_synthetic_row_provenance_is_refused(provenance: object) -> None:
    with pytest.raises(NonSyntheticInputError, match="refuses non-synthetic input"):
        rows_from_json(payload([input_row(provenance=provenance)]))


def test_the_pure_entry_points_refuse_a_non_synthetic_row_too() -> None:
    rows = [make_row("real.example", 1.0, 1, True, provenance="real")]
    with pytest.raises(NonSyntheticInputError, match="refuses non-synthetic input"):
        evaluate_rows(rows, k=1, placebo_runs=0, bootstrap_runs=0)
    with pytest.raises(NonSyntheticInputError, match="refuses non-synthetic input"):
        precision_at_k(rows, 1)


def test_programmatic_rows_are_validated_before_evaluation() -> None:
    valid = make_row("valid.example", 1.0, 1, True)
    invalid_rows = [
        replace(valid, company=" "),
        replace(valid, score=float("nan")),
        replace(valid, latest_signal_at=datetime(2026, 10, 1, 12, 0)),
    ]
    for row in invalid_rows:
        with pytest.raises(RankingInputError):
            evaluate_rows([row], k=1, placebo_runs=0, bootstrap_runs=0)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("company", "", "non-empty"),
        ("score", "high", "finite number"),
        ("score", float("nan"), "finite number"),
        ("latest_signal_at", None, "with a timezone"),
        ("latest_signal_at", "2026-10-05 12:00:00", "timezone"),
        ("latest_signal_at", "not-a-date", "ISO datetime"),
        ("label", None, "must be positive"),
        ("label", "meh", "feedback verdicts"),
    ],
)
def test_row_field_validation(field: str, value: object, match: str) -> None:
    row = {**input_row(), field: value}
    with pytest.raises(RankingInputError, match=match):
        rows_from_json(payload([row]))


def test_shape_empty_duplicate_and_load_validation(tmp_path: Path) -> None:
    with pytest.raises(RankingInputError, match="JSON object"):
        rows_from_json([])
    with pytest.raises(RankingInputError, match="rows must be an array"):
        rows_from_json({"provenance": SYNTHETIC, "rows": {}})
    with pytest.raises(RankingInputError, match="must be an object"):
        rows_from_json({"provenance": SYNTHETIC, "rows": ["not an object"]})
    with pytest.raises(RankingInputError, match="at least one row"):
        rows_from_json(payload([]))
    with pytest.raises(RankingInputError, match="more than once"):
        rows_from_json(payload([input_row("same.example"), input_row("same.example")]))

    missing = tmp_path / "missing.json"
    with pytest.raises(RankingInputError, match="cannot read"):
        load_rows(missing)
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    with pytest.raises(RankingInputError, match="not valid JSON"):
        load_rows(bad)


def test_exact_precision_lifts_and_output_label() -> None:
    evaluated = evaluate_rows(control_rows(), k=3, placebo_runs=0, bootstrap_runs=0)
    assert evaluated.rows == 6
    assert evaluated.positives == 3
    assert evaluated.base_rate == pytest.approx(0.5)
    assert evaluated.score_positives_at_k == 2
    assert evaluated.score_precision_at_k == pytest.approx(2 / 3)
    assert evaluated.recency_positives_at_k == 1
    assert evaluated.recency_precision_at_k == pytest.approx(1 / 3)
    assert evaluated.lift_over_random == pytest.approx(4 / 3)
    assert evaluated.lift_over_recency == pytest.approx(2.0)
    assert evaluated.placebo_precision_at_k_mean is None
    assert evaluated.bootstrap_precision_at_k_low is None

    rendered = evaluated.to_dict()
    assert rendered["synthetic"] is True
    assert rendered["provenance"] == SYNTHETIC
    assert rendered["precision_at_k"] == {
        "score": pytest.approx(2 / 3),
        "recency_only": pytest.approx(1 / 3),
        "random_expected": pytest.approx(0.5),
    }
    assert "a.example" not in json.dumps(rendered)
    assert "Synthetic measurement harness only" in str(rendered["caveat"])


def test_ties_break_by_company_key_deterministically() -> None:
    rows = [
        make_row("z.example", 5.0, 1, False),
        make_row("a.example", 5.0, 1, True),
    ]
    assert precision_at_k(rows, 1) == 1.0
    assert precision_at_k(rows, 1, "recency") == 1.0
    with pytest.raises(ValueError, match="unknown ranking"):
        precision_at_k(rows, 1, "length")  # type: ignore[arg-type]  # runtime validation case


def test_placebo_and_bootstrap_are_deterministic_and_bounded() -> None:
    first = evaluate_rows(control_rows(), k=3, placebo_runs=40, bootstrap_runs=80, seed=123)
    second = evaluate_rows(control_rows(), k=3, placebo_runs=40, bootstrap_runs=80, seed=123)
    assert first == second
    assert first.placebo_precision_at_k_mean is not None
    assert 0.0 <= first.placebo_precision_at_k_mean <= 1.0
    assert first.placebo_at_or_above_observed_share is not None
    assert 0.0 <= first.placebo_at_or_above_observed_share <= 1.0
    assert first.bootstrap_precision_at_k_low is not None
    assert first.bootstrap_precision_at_k_high is not None
    assert 0.0 <= first.bootstrap_precision_at_k_low <= first.bootstrap_precision_at_k_high <= 1.0


def test_zero_positive_rows_leave_lift_undefined_but_evaluate() -> None:
    rows = [make_row(f"{n}.example", float(10 - n), n, False) for n in range(1, 5)]
    evaluated = evaluate_rows(rows, k=2, placebo_runs=4, bootstrap_runs=4)
    assert evaluated.base_rate == 0.0
    assert evaluated.lift_over_random is None
    assert evaluated.lift_over_recency is None
    assert evaluated.score_precision_at_k == 0.0


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"k": 0}, "positive integer"),
        ({"k": 7}, "must not exceed"),
        ({"placebo_runs": -1}, "non-negative"),
        ({"bootstrap_runs": -1}, "non-negative"),
        ({"confidence": 1.0}, "between 0 and 1"),
    ],
)
def test_evaluation_parameter_validation(kwargs: dict[str, object], match: str) -> None:
    arguments = {"k": 3, **kwargs}
    with pytest.raises(ValueError, match=match):
        evaluate_rows(control_rows(), **arguments)  # type: ignore[arg-type]  # invalid runtime case


def test_cli_reads_the_synthetic_fixture_and_prints_one_labeled_json_line() -> None:
    result = runner.invoke(
        cli.app,
        [
            "ranking-quality",
            "--input",
            str(FIXTURE),
            "--k",
            "10",
            "--placebo-runs",
            "25",
            "--bootstrap-runs",
            "50",
            "--seed",
            "7",
        ],
    )
    assert result.exit_code == 0, (result.output, result.stderr, result.exception)
    (line,) = [json.loads(text) for text in result.stdout.splitlines()]
    assert line["synthetic"] is True
    assert line["provenance"] == SYNTHETIC
    assert line["rows"] == 24
    assert line["positives"] == 9
    assert line["k"] == 10
    assert line["seed"] == 7
    assert line["precision_at_k"]["score"] == pytest.approx(0.5)
    assert line["precision_at_k"]["recency_only"] == pytest.approx(0.2)
    assert line["precision_at_k"]["random_expected"] == pytest.approx(0.375)
    assert line["lift"]["over_random"] == pytest.approx(0.5 / 0.375)
    assert line["lift"]["over_recency_only"] == pytest.approx(2.5)
    assert line["placebo"]["runs"] == 25
    assert line["bootstrap"]["runs"] == 50
    assert len(line["bootstrap"]["precision_at_k_interval"]) == 2
    assert "synthetic-alpha" not in result.stdout
    assert "Synthetic measurement harness only" in line["caveat"]


def test_cli_refuses_real_input(tmp_path: Path) -> None:
    path = tmp_path / "real.json"
    path.write_text(json.dumps(payload([input_row()], provenance="real")), encoding="utf-8")
    result = runner.invoke(cli.app, ["ranking-quality", "--input", str(path)])
    assert result.exit_code == 2
    assert "refuses non-synthetic input" in result.output + result.stderr
    assert result.stdout == ""


def test_cli_reports_an_impossible_cutoff_as_an_input_error() -> None:
    result = runner.invoke(cli.app, ["ranking-quality", "--input", str(FIXTURE), "--k", "25"])
    assert result.exit_code == 2
    assert "k must not exceed the number of rows" in result.output + result.stderr
    assert result.stdout == ""
