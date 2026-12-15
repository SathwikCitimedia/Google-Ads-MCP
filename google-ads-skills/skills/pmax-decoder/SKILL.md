---
name: pmax-decoder
description: Surfaces the data Google hides in Performance Max — asset group performance, search category insights, and channel/placement signals pieced together from what the API does expose. Use weekly for any account running PMax.
---

# PMax Decoder

## Job
PMax deliberately withholds search-term-level data. This skill pulls
everything the API *does* expose and reconstructs as much signal as
possible, so PMax isn't a black box the account just trusts blindly.

## Process
1. Call `google_ads_run_query` against `campaign` filtered to
   `advertising_channel_type = PERFORMANCE_MAX`, joined with
   `campaign_criterion` and `asset_group` / `asset_group_asset` resources
   for creative-level performance where available.
2. Pull **search category insights** (`campaign_search_term_insight` /
   equivalent GAQL resource) — this is the closest thing PMax gives to a
   search term report; it's category-level, not exact-term, but still
   actionable.
3. Pull asset group level performance and asset-level performance ratings
   ("Best"/"Good"/"Low") to find creative dragging the campaign down.
4. Check placement/channel signals where exposed
   (`campaign_asset_metrics`, `detail_placement_view` if the campaign has
   a Display/YouTube component) to catch obviously wrong placements (kids'
   apps, unrelated content) — flag, since PMax placement exclusion is
   limited.
5. Compare PMax performance against the account's Search campaigns on the
   same target CPA — PMax cannibalizing branded/high-intent traffic that
   Search would've converted more cheaply is the most common PMax failure
   mode; check for this explicitly using overlapping search category
   insight terms vs. Search campaign converting keywords.
6. Flag listing group / feed issues if it's a Shopping-sourced PMax
   (missing GTINs, disapproved items, low feed quality) since these quietly
   cap PMax scale.

## Output format
- What's actually happening, in plain language, before the tables.
- Asset group performance table with the weakest asset group flagged.
- Search category insight table with anything that overlaps with existing
  Search campaign keywords (possible cannibalization).
- One clear recommendation: scale, hold, or restructure.

## Never
- Pretend to have exact search-term data PMax doesn't expose — be explicit
  that category insights are directional, not literal terms.
- Recommend killing PMax outright without checking blended account CPA
  first — PMax often looks worse in isolation than its true incremental
  contribution.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use reporting tools to analyze existing Performance Max campaigns only. The Search bundle and Search launch tools cannot create or launch Performance Max campaigns.
