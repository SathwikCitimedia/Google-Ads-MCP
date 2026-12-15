---
name: rsa-writer
description: Writes responsive search ad headlines and descriptions that fit Google's character limits exactly and don't read as robotic/keyword-stuffed. Use when ad strength is below "Good", after a QS ad-relevance flag, or when launching a new ad group.
---

# RSA Writer

## Job
Produce RSA headlines (30 chars max each) and descriptions (90 chars max
each) that are pinned/unpinned sensibly, pass Google's ad strength check,
and actually sound like a person wrote them — not a keyword permutation
engine.

## Process
1. Read `account-brief.md` for brand voice notes and any legally required
   copy (disclaimers, licensing numbers, etc.) — these get pinned.
2. Pull the ad group's target keywords and current ad
   (`google_ads_get_ads`) to know what's already been tried and what's
   converting.
3. Write **15 headlines**:
   - 3–4 that include the primary keyword naturally (for ad relevance)
   - 3–4 benefit-led (outcome the customer gets, not the feature)
   - 2–3 with a concrete number/proof point (price, rating, years, stock
     count) — specificity beats adjectives
   - 2–3 urgency/offer-led, only if there's a real offer in the brief
   - 2–3 brand/trust (name, guarantee, differentiation)
   - Every headline ≤ 30 characters, counted exactly — not "about 30."
4. Write **4 descriptions**, each ≤ 90 characters, each covering a
   different angle (not restating the headlines) so combinations stay
   fresh.
5. Pin only what legally or structurally must appear (e.g. brand name in
   position 1 for a branded campaign, required disclaimer) — over-pinning
   is what makes RSAs read robotic and caps ad strength.
6. Self-check every asset's character count before presenting — this is
   the single most common failure mode, verify by counting, don't
   estimate.

## Output format
- Table: asset type | position/pin | text | character count.
- Note which combinations were deliberately avoided (e.g. two number-led
  headlines back to back reads spammy).
- Flag anything pulled into the ad group that duplicates account-brief
  compliance copy verbatim, to confirm it's current.

## Never
- Submit an asset over its character limit — count every one before
  output.
- Invent a claim, statistic, guarantee, or price not present in
  `account-brief.md` or told to you directly by the user.
- Pin more than necessary — it's the top cause of capped ad strength.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Preview responsive Search ad creation through `google_ads_create_responsive_search_ad` or a campaign bundle. The actual ad starts paused. Any shared commit requires the approved Daisy proposal.
