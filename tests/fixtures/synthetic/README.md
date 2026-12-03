# Synthetic universe

Every name in `normal_synthetic.json` files and in
`tests/resolve/synthetic_match_cases.json` is invented for the 2026-12-03
licensing + entity-match lane. No real companies, people, CIKs or accession
numbers appear anywhere: domains use reserved `.example` TLDs, EDGAR CIKs are
`99920000xx` / `00099920xx` placeholders, and accession numbers are
`0009992000-26-00000x` patterns.

## Universe

| key            | name               | domain                 | hq                | notes                              |
|----------------|--------------------|------------------------|-------------------|------------------------------------|
| veltrix        | Veltrix Systems    | veltrix.dev        | San Francisco, CA | anchor for legal-name variants     |
| veltrix-health | Veltrix Health     | veltrix-health.dev | Austin, TX        | shares the veltrix prefix          |
| brevano        | Brevano Robotics   | brevano.io        | Boston, MA        | hyphen/concat/holdings variants    |
| kelvora        | Kelvora            | kelvora.io        | New York, NY      | parent of invented subsidiaries    |
| kelvora-health | Kelvora Health     | kelvora-health.io | New York, NY      | child brand in the same city       |
| solbriar       | Solbriar Energy    | solbriar.dev       | Denver, CO        | renamed to Solbriar Grid (rb01)    |
| fourfold       | 4Fold Analytics    | 4fold.dev          | New York, NY      | digit vs spelled-out brand         |
| morvay         | Morvay Therapeutics| morvay.io         | San Diego, CA     | typo + rebrand cases               |
| halcyon        | Halcyon Systems    | halcyon-sys.io    | Chicago, IL       | shares alias `halcyon`             |
| halcyon-mat    | Halcyon Materials  | halcyon-mat.io    | Chicago, IL       | shares alias `halcyon`             |
| osprey         | Osprey Dynamics    | osprey.net         | Austin, TX        | dba + fund exclusion cases         |
| driftline      | Driftline          | driftline.dev      | Portland, OR      | shares alias `driftline`           |
| driftline-co   | Driftline Collective| driftline-co.co  | Seattle, WA       | shares alias `driftline`           |
| amberline      | Amberline          | amberline.dev      | New York, NY      | no YC facts -> site-evidence guard |
| quartzlyn      | Quartzlyn          | quartzlyn.dev      | (none)            | no YC facts -> site-evidence guard |

`amberline` and `quartzlyn` deliberately have no `yc_status` so the
`no_site_evidence` guard has something to exercise. The `aliases` entries in
`synthetic_match_cases.json` are written as manual aliases (e.g. a founder
typed `halcyon`), which is how a bare brand name legitimately lands on two
companies.

## Files

- `tests/fixtures/{greenhouse,lever,ashby,smartrecruiters,github,edgar,news}/normal_synthetic.json` -
  one full-shape response per source, replayable through `COLLECTOR.run_fixture`.
- `tests/fixtures/yc/synthetic.json` - the universe as YC rows for
  `seed_companies_from_yc` (not loaded by the gap harness; kept for shape).
- `tests/resolve/synthetic_match_cases.json` - the ordered match cases consumed
  by `tests/resolve/test_synthetic_gaps.py`, which seeds the companies, replays
  the events through `resolve_events`, and asserts the desired outcomes.
