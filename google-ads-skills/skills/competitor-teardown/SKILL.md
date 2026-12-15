---
name: competitor-teardown
description: Analyzes competitor ad angles and finds the gap nobody's claiming yet. Use before a copy refresh, before entering a new market, or quarterly as a standing check.
---

# Competitor Teardown

## Job
Understand what competitors are actually saying in their ads (not just that
they exist), and find the positioning angle the brand can own because
nobody else is using it.

## Process
1. Read `account-brief.md` for the competitor list and the brand's own
   current positioning/claims (to avoid recommending something the brand
   already does but isn't saying).
2. Pull the account's own **Auction Insights** via
   `google_ads_run_query` against `campaign` joined with auction insight
   fields (impression share, overlap rate, position above rate) to know
   who's actually competing for the same auctions — this is real data,
   distinct from step 3.
3. For competitor ad copy itself (not available via the Ads API for other
   advertisers' accounts), rely on what the user supplies — screenshots,
   URLs, or pasted copy — or web search for their live ads/landing pages.
   Be explicit in the output about which findings are from the account's
   own auction data (hard data) vs. observed competitor messaging
   (qualitative, point-in-time).
4. Categorize each competitor's angle: price, speed, breadth of
   selection, trust/social proof, convenience, guarantee, niche
   specialization.
5. Map the account's own current ad copy against the same categories to
   see where it overlaps (crowded, avoid) vs. where there's a real gap.
6. Recommend one angle the brand can credibly claim, based only on
   capabilities confirmed in `account-brief.md` — never invent a
   differentiator the brand doesn't actually have.

## Output format
- Auction insight summary (real data): who overlaps most, who's gaining
  impression share.
- Competitor angle table: competitor | primary angle(s) | example
  claim.
- Brand's current angle(s) plotted against the same categories.
- One recommended gap to claim, with the account-brief fact that supports
  it being credible.

## Never
- Present competitor ad copy pulled from search/observation with the same
  confidence as the account's own auction insight data — label sources.
- Recommend a claim not backed by something already true in
  `account-brief.md` — this feeds directly into `rsa-writer`, which won't
  invent claims either.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use public evidence for competitors. Keep advertiser results within the selected workspace and label competitor budget, targeting and conversions as unknown when they cannot be verified.
