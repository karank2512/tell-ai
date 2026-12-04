# Synthetic universe

Every name in `normal_synthetic.json` files and in
`tests/resolve/synthetic_match_cases.json` is invented for the 2026-12-03
licensing + entity-match lane. No real companies, people, CIKs or accession
numbers appear anywhere: company domains use the reserved `.example` top-level
name (RFC 2606), EDGAR CIKs are `99920000xx` / `00099920xx` placeholders, and
accession numbers are `0009992000-26-00000x` patterns. The only real hosts are
the vendor endpoints each collector calls (`jobs.lever.co`, `jobs.ashbyhq.com`,
`api.smartrecruiters.com`, `github.com`, `news.google.com`), kept so the
fixtures have the real response shape. `.example` is not on the public suffix
list, so `tell.discovery.domain_label` treats it (and `.test`, `.invalid`,
`.localhost`) as a suffix: `veltrix.example` keeps the label `veltrix`.

## Universe

| key            | name                 | domain                 | hq                | notes                              |
|----------------|----------------------|------------------------|-------------------|------------------------------------|
| veltrix        | Veltrix Systems      | veltrix.example        | San Francisco, CA | anchor for legal-name variants     |
| veltrix-health | Veltrix Health       | veltrix-health.example | Austin, TX        | shares the veltrix prefix          |
| brevano        | Brevano Robotics     | brevano.example        | Boston, MA        | hyphen/concat/holdings variants    |
| kelvora        | Kelvora              | kelvora.example        | New York, NY      | parent of invented subsidiaries    |
| kelvora-health | Kelvora Health       | kelvora-health.example | New York, NY      | child brand in the same city       |
| solbriar       | Solbriar Energy      | solbriar.example       | Denver, CO        | renamed to Solbriar Grid (rb01)    |
| fourfold       | 4Fold Analytics      | 4fold.example          | New York, NY      | digit vs spelled-out brand         |
| morvay         | Morvay Therapeutics  | morvay.example         | San Diego, CA     | typo + rebrand cases               |
| halcyon        | Halcyon Systems      | halcyon-sys.example    | Chicago, IL       | shares alias `halcyon`             |
| halcyon-mat    | Halcyon Materials    | halcyon-mat.example    | Chicago, IL       | shares alias `halcyon`             |
| osprey         | Osprey Dynamics      | osprey.example         | Austin, TX        | dba + fund exclusion cases         |
| driftline      | Driftline            | driftline.example      | Portland, OR      | shares alias `driftline`           |
| driftline-co   | Driftline Collective | driftline-co.example   | Seattle, WA       | shares alias `driftline`           |
| amberline      | Amberline            | amberline.example      | New York, NY      | no YC facts -> site-evidence guard |
| quartzlyn      | Quartzlyn            | quartzlyn.example      | (none)            | no YC facts -> site-evidence guard |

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
