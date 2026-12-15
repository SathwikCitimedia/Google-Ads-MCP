---
name: negative-keywords
description: Maintains the account's negative keyword lists in three states — keep, block, review — ready to paste. Use alongside search-term-auditor or standalone when cleaning up an inherited account.
---

# Negative Keywords

## Job
Keep a single source of truth for negatives across the account: what's
already blocked, what should be blocked now, and what's borderline and
needs a human call. Distinct from `search-term-auditor` (which *finds*
candidates) — this skill *manages the list* so nothing gets negated twice,
contradicted, or silently dropped.

## Process
1. Call `google_ads_run_query` against `shared_criterion` /
   `campaign_criterion` (negative) to inventory every existing negative
   list and where it's applied.
2. Cross-reference incoming candidates (from `search-term-auditor` output,
   or a fresh `google_ads_get_search_terms` pull) against the existing
   inventory to avoid duplicates.
3. Sort every candidate into exactly one bucket:
   - **Keep** — already negated correctly, no action.
   - **Block** — clear negative, spend with zero relevant intent.
   - **Review** — ambiguous; converted at least once, or relevance is
     genuinely unclear; needs a human decision, not an automatic block.
4. Check for **conflict**: a term proposed as a campaign-level negative
   that would also block a keyword actively targeted in a *different*
   campaign under a shared negative list — this is the most common
   self-inflicted traffic loss in multi-campaign accounts.
5. Output in a format ready to paste directly into a shared negative
   keyword list in the Ads UI, grouped by match type.

## Output format
- Three sections: Keep (count only, no need to list), Block (ready-to-paste
  list, grouped by match type and target level), Review (table with the
  one data point that makes it ambiguous).
- A conflict warning section if any cross-campaign conflicts were found.

## Never
- Add a negative at the account/shared-list level without checking it
  doesn't block a keyword some other campaign is actively bidding on.
- Move anything with a conversion in the last 30 days straight to Block —
  it goes to Review regardless of how low the conversion count is.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use `optimization_find_negative_keyword_candidates` for evidence and `keyword_planning_find_keyword_conflicts` before previewing exclusions. A daily spending or search rule cannot approve a shared write.
