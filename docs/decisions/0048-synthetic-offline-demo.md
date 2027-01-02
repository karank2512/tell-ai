# 0048. A synthetic demo that runs offline

- Status: proposed
- Date: 2027-01-02

## Context

Someone who finds this repository cannot see what tell decides without a database, a collection
run and time for signals to accumulate. The public site shows real companies, and while collection
is paused it shows them as they were. Neither is a good first look at the part that is hard to
believe from a README: that the same rules say yes to one account and refuse another, with the
reason.

A hand-drawn demo would answer that badly. It would show what the author wished the code did, and
nothing would fail when the two came apart.

## Decision

**Only the inputs are written by hand.** `tell/demo/inputs.json` holds three invented accounts
with the filings, hiring spikes and one headline tell would have collected for them. Everything
else is computed by the shipped code: `classify_event` for the source policy, `contribution` and
`score_instant` with the shipped `default` profile, `summarize`, `apportion_tenths`, `heat`, the
v0 validators and `gate.decide`. `tell/demo/build.py` holds no rule of its own. Hiring spikes are
entered as the velocity detector would report them, so the detector itself is not exercised; a
test checks each one against the detector's thresholds.

**The result is committed and replayed by a test.** `tell demo freeze` writes two dated snapshots
(2026-10-06 and 2026-10-20) in the v0 JSON contract into the `tell-mcp` package, and a test
compares them byte for byte with a fresh replay. A change to scoring, the source policy or the gate
that moves the demo fails that test, so the demo changes in the same pull request or the change is
not what its author thought.

**One tree, two readers.** `tell demo render --out DIR` turns the packaged files into static
pages. `tell-mcp --demo [DATE]` (or `TELL_DEMO`) answers the five tools from the same bytes through
an `httpx` transport that opens no socket. An unknown date is an error, never a fall-back to real
data.

**What the three accounts show.** Alder goes from no action to `enrich` when a second hiring spike
carries it over the threshold. Birch stays at no action, and a same-name headline is excluded by
the source policy. Cedar scores well above the threshold on filings and is still held, because its
job board is on a vendor tell does not read.

**It cannot be mistaken for, or turned into, real data.**

- `build.py` refuses inputs without `"synthetic": true`, a company domain that is not a reserved
  `.example` name, and a receipt URL on any other host unless the source policy excludes the input.
- Every page carries the demo banner, `health.json` declares `collection.status` `demo`, every read
  tool result (`in_market`, `explain`, `events`, `coverage`) has `snapshot.status` `demo`, and
  `watch_accounts` has a top-level `status` of `demo`.
- There are no rating links: nobody should label an invented signal. `watch_accounts` offers no
  request form, and `why_now_email` asks for no draft.
- Receipt URLs are printed as text, marked as not resolving.

**It makes no claim about signal quality.** The demo shows that the rules run and explain
themselves. It is not evidence that a signal predicts anything, and the D5 evidence policy
(`docs/methods/d5-evidence-thresholds.md`) is unaffected.

## Consequences

- The excluded headline is in `ledger.json` and on the rendered page, and in no JSON under
  `api/v0` and no tool result. That is how the real pipeline treats excluded content.
- Birch still reports a news event on record (`sources.news`), because the publisher sets that
  flag from any stored news event, an excluded one included.
- The gate normally runs on an event that crosses the alert threshold. The demo applies it to the
  contributions as of each date, and the page says so.
- The `tell-mcp` package grows by eleven small JSON files.
- Changing a weight, a half-life or the gate now also means running `tell demo freeze` and reading
  the diff.
