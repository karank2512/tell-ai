# Feedback pilot rehearsal: read-through sheet

`examples.csv` is the planning sheet for the Stage 1 outreach feedback pilot.
Every row is SYNTHETIC: invented companies on `.example` domains, invented
people at `example.invalid` addresses. The log stays synthetic-only (D5).

Each row is one made-up outreach episode: the definition it exercises, the
proposed call, the `feedback` verdict it would log. Mark `owner_call` where
you disagree. The questions to settle:

## What counts as a reply

- A plain reply counts (S01). A referral reply counts: our note was forwarded
  and someone else replied (S02). A decline is still a real reply (S03).
- A bare auto-reply does not count (S04, S06). An auto-reply followed by a
  real reply does (S05). A bounce does not (S12). A reply that lands after
  the observation window still counts (S13).
- No reply at all logs nothing: silence is not a negative (S11).

## What counts as a meeting

- A meeting that happened counts (S07). A declined meeting is a reply, not a
  meeting (S09). Two open calls: a booked-but-future call (S08) and a no-show
  (S10) log `booked`/`worked` today; decide whether that is right.

## What counts as an outcome

- The ladder is `worked` (reply), `booked` (meeting), `won` (deal, S16).
  `already_knew` (S17) and `not_useful` (S18) are the negatives.

## What the log refuses

- Rows that cannot belong to a surfaced signal are refused: an unknown signal
  id (S19), a domain naming a different company than the signal's (S20), a
  verdict outside the six allowed values (S21).
- The log is append-only: a correction adds a second row (S14) and a repeated
  submission is skipped (S15).

Run through the real `feedback_sync` code in a throwaway database: 15 rows
landed, all three planted bad rows were refused, a re-read applied nothing.
