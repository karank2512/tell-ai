# Permit evidence: OneUptime blog feed

Feed: `https://oneuptime.com/blog/rss.xml`
Retrieved: 2026-12-03 (NZDT), once. No earlier snapshot exists.
Covers: storing the feed's headlines, links and dates, and showing them in Tell's scored digest with attribution. Nothing else.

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

## Gaps

- The licence is stated in the blog repository's README, not in a site-wide footer or in the feed (the feed has no copyright element). It is not proven that every post on the site comes from that repository.
- Read once, on the date above. A change to the licence would not be noticed without a re-check.
- Attribution is a condition of the grant. The digest and exports do not carry it everywhere yet; the permit is for the feed, and wiring attribution into each output is separate work.
- The permit covers only the exact URL above. It does not cover any other OneUptime feed or any other company's feed.
