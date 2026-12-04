# Permit evidence: OneUptime blog feed

Feed: `https://oneuptime.com/blog/rss.xml`
Retrieved: 2026-12-03 (NZDT), once. No earlier snapshot exists.
Covers: storing the feed's headlines, links and dates, and showing them on the surfaces listed below, each carrying the credit the licence requires beside the headline or link. No other use is covered (no post bodies, no other OneUptime feed, no other company's feed).

## What was read

1. The blog's source repository, `https://github.com/OneUptime/blog` (homepage field: `https://oneuptime.com/blog`). Its README says: "All of the content will be licensed under the [Creative Commons Attribution 4.0 International License](https://creativecommons.org/licenses/by/4.0/)." Its `LICENSE` file is the Creative Commons Attribution 4.0 International text. The README also says marketing content is not accepted and that the owners may add disclaimers.
2. The feed itself, `https://oneuptime.com/blog/rss.xml`: HTTP 200, `application/rss+xml`, 100 items, generator "OneUptime Blog". `https://oneuptime.com/blog` advertises it as `rel="alternate"` titled "OneUptime Blog RSS Feed", so it sits on the company's own domain.
3. `https://oneuptime.com/robots.txt`: crawlers are explicitly welcomed, with a link to an `llms.txt` index.

## Why this is enough for this use

CC BY 4.0 allows copying and redistributing the material in any medium, including commercially, if the licensor is credited, a link to the licence is given and changes are indicated. Storing headlines and links and showing them in a digest is inside that grant.

## Conditions Tell must meet

- Attribute OneUptime wherever a post's headline or link is shown, and link the post.
- Link the licence (`https://creativecommons.org/licenses/by/4.0/`) where the attribution is shown, or in the surface's source notes.
- Do not present OneUptime content as endorsed by OneUptime.

## How a row is credited

`tell.ops.source_eligibility.feed_attribution` decides. A news row whose stored payload `query` is exactly this feed's URL is credited wherever its link points: the collector recorded that the row came from this feed, and a stored `query` naming any other origin earns no credit even when the link sits under `/blog/`. Without a recorded `query` the match falls back to the receipt URL: the feed's exact host and a path under the feed's own directory (`/blog/` here), dot segments resolved (`/blog/../changelog/x` is `/changelog/x`), credentials and backslashes refused. A feed at a host's root has no directory to match under, so it credits only rows whose `query` is the feed; a permit can never label a whole site.

## Gaps

- The licence is stated in the blog repository's README, not in a site-wide footer or in the feed (the feed has no copyright element). It is not proven that every post on the site comes from that repository; every public credit therefore carries `license_note` "as stated by the blog repository's README".
- Read once, on the date above. A change to the licence would not be noticed without a re-check.
- Attribution is a condition of the grant. Wired 2026-12-04: the account page and `api/v0/companies/{domain}.json` carry `attribution` (source name and site, licence name and URL, `license_note` as above) on every credited contribution and `why_not_higher` row; the v1 API serves the same object and also credits the contribution entries of `/v1/in-market` and the rows of `/v1/companies/{domain}/events`; the home page's top-movers "Top signal" cell shows "Source: ..." under a credited link; the Slack digest and per-event nudges add a "Source: ..." suffix to a credited receipt bullet (their "Why now" line only restates the same headlines inside the same section); tell-mcp keeps `attribution` in its `in_market`, `explain` and `events` contribution objects and prints a `source:` line for it in `why_now_email` output.
- Still without the credit: the CSV export's `top_signal_N`/`top_signal_N_url` columns, the HubSpot company properties `tell_top_signal`/`tell_receipt_url` and the note body, and the public tell-data events archive (`events/YYYY/MM/DD.jsonl` writes each event's `url` and `payload`, headline included, verbatim). A headline or link shown on any of these has no attribution there.
- The permit covers only the exact feed URL above. It does not cover any other OneUptime feed or any other company's feed.
