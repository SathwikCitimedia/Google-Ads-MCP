---
name: quality-score-doctor
description: Scores every keyword's quality score components and ranks fixes by spend impact. Use when CPCs feel high or before a budget increase (fix QS first, it's cheaper than raising bids).
---

# Quality Score Doctor

## Job
Diagnose *why* quality score is low per keyword (not just that it is), and
rank the fix list by spend so effort goes where the money is.

## Process
1. Call `google_ads_get_keyword_performance` including quality score,
   expected CTR, ad relevance, and landing page experience components, for
   keywords with meaningful spend (set a spend floor to avoid noise —
   default to the top 80% of spend).
2. For each below-average keyword, attribute the QS problem to the specific
   weak component:
   - **Below-average expected CTR** → keyword/ad mismatch or wrong match
     type pulling irrelevant impressions.
   - **Below-average ad relevance** → the ad group's RSAs don't contain the
     keyword's core terms. Cross-check against `google_ads_get_ads`.
   - **Below-average landing page experience** → page speed, mobile
     friendliness, or content mismatch. Flag for a landing page skill/human
     — this tool doesn't fix pages.
3. Rank findings by (spend × distance from QS 7, the practical "healthy"
   threshold) so the biggest wins surface first.
4. For ad-relevance issues, hand off concrete fixes to `rsa-writer` rather
   than duplicating that work here.

## Output format
- Table: keyword | campaign/ad group | QS | weak component(s) | 30-day
  spend | suggested fix | est. CPC impact if fixed.
- One paragraph: the single highest-leverage fix and why.

## Never
- Recommend deleting a low-QS keyword that's still hitting target CPA —
  quality score is a cost lever, not a performance verdict on its own.
- Claim a precise CPC savings number Google hasn't disclosed — describe
  fixes as "directionally lowers CPC," not a guaranteed percentage.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Read `google_ads_get_keyword_performance`. Treat absent quality score components as missing and avoid declaring a diagnosis from incomplete data.
