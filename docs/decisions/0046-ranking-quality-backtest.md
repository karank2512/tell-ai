# 0046. Synthetic-only ranking-quality backtest

- Status: proposed
- Date: 2026-11-30

## Context

The score implementation already has deterministic contributions, decay, explainability tests
and threshold crossings. The feedback report already maps verdicts to positive and negative
labels and reports precision by `(signal_type, role_family)`. The section 13 backtests measure
lead time, noise and operations. None of these measures the company-level ranking question:
when scored companies are sorted by score, are positive labels concentrated near the top?

The D5 evidence policy keeps outcome work synthetic-only until a separate owner decision and a
separately reviewed implementation gate. A ranking harness therefore cannot read production
feedback, infer outcomes from sales activity, or treat fixture rows as evidence. At the same
time, a claim that the score ranks useful signals higher should be measurable against explicit
baselines rather than asserted.

## Decision

Add `tell/backtest/ranking.py` and the database-free command
`tell backtest ranking-quality --input FILE`. The input is one JSON object with top-level
`provenance = "synthetic"` and a `rows` array. Each row is one unique company key, its score,
the freshest signal timestamp behind that score, a binary label or SPEC feedback verdict, and
row-level `provenance = "synthetic"`. Missing, mixed, real or unknown provenance is refused by
the loader and by the pure evaluation functions.

For one fixed cutoff `k`, the harness reports:

1. score `precision@k`, with scores descending and company keys ascending as the deterministic
   tie break;
2. the positive prevalence as the expected random-ordering precision, and lift over it;
3. `precision@k` for a recency-only ordering on the freshest signal timestamp, and lift over
   it;
4. a deterministic shuffled-label placebo distribution with the score order fixed, including
   mean placebo precision and the share of replications at or above the observed count;
5. a deterministic row-resampling bootstrap percentile interval for score `precision@k`.

The output is one JSON object with `synthetic: true`, `provenance = "synthetic"` and the
deterministic seed. It omits company keys and carries a caveat that it is not evidence of sales
outcomes or production lift.
The placebo share is descriptive, not an automatic significance decision. The harness does not
write a methods report, does not fit or change weights, does not read the database and does not
call the network.

This is not the real-data outcome log referenced by the D5 policy. Real outcome collection,
offline baseline comparison on real attempts, held-out evaluation and weight-change proposals
remain governed by `docs/methods/d5-evidence-thresholds.md` and require their own decision and
reviewed implementation.

## Consequences

A planted ranking in synthetic data can now be detected end to end with a small command and a
frozen fixture. Future experiment designs have fixed definitions for precision@k, the two lift
baselines, placebo shuffling and the bootstrap interval, so results can be compared instead of
reinvented.

The harness makes small or biased cohorts easy to describe but not safe to generalize. Its
numbers are only as meaningful as the input snapshot, and while the input remains synthetic they
say nothing about customers or sales. Enforcing provenance in the pure functions makes accidental
use on unlabelled or real data a hard error rather than a documentation convention.
