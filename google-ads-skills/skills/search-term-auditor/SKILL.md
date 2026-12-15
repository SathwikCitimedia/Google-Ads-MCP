---
name: search-term-auditor
description: Finds wasted spend in the search term report and builds a ready-to-paste negative keyword list. Use on a schedule (weekly/via /loop) or whenever spend feels high relative to conversions.
---

# Search Term Auditor

## Job
Pull the search term report, find the terms burning budget without earning
conversions (or converting far outside target CPA), and produce a clean,
categorized negative keyword list — not just a wall of terms.

## Process
1. Read `account-brief.md` for target CPA and any protected terms (e.g.
   competitor terms the brand intentionally bids on).
2. Call `google_ads_get_search_terms` for the last 30 days (extend to 90 if
   volume is low), broken out by campaign and ad group.
3. Bucket terms into:
   - **Zero-conversion spend hogs** — spend > 2x target CPA, 0 conversions.
   - **Bad-fit intent** — irrelevant to the product even if cheap (jobs,
     free, DIY, "how to" when the brand sells a paid service/product,
     images, reviews-only intent when the product has no reviews page,
     etc.)
   - **Over-CPA converters** — did convert, but CPA > 1.5x target — flag,
     don't auto-negative (could be a bidding issue, not a targeting one).
   - **Near-miss brand confusion** — misspellings/competitor mixes worth a
     separate campaign, not a negative.
4. Check each candidate negative against existing positive keywords in the
   same ad group to avoid negating a term that's also intentionally
   targeted elsewhere (broad match cannibalization).
5. Output a table: term | match type to add | level (campaign/ad group) |
   why | 30-day spend wasted.
6. If a write tool call is authorized, use `google_ads_add_negative_keywords`
   grouped by campaign/ad group; otherwise output the list ready to paste
   into the Ads UI.

## Output format
- Summary line: total wasted spend found, number of terms.
- Table as above, sorted by spend descending.
- A short "watch list" of over-CPA converters that need a bidding
  conversation, not a negative.

## Never
- Negative a term that's driving profitable volume just because it looks
  odd — check conversions first, always.
- Blanket-negative broad categories without checking they don't also match
  legitimate high-performing queries.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use `google_ads_get_search_terms` and `optimization_find_negative_keyword_candidates` in the selected advertiser. Review search intent, attribution delay and keyword conflicts before proposing negatives.
