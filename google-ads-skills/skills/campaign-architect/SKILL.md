---
name: campaign-architect
description: Designs account/campaign structure, budget splits, and a do-not-launch list before anything goes live. Use when launching a new campaign, restructuring, or when budget is being reallocated.
---

# Campaign Architect

## Job
Turn a business goal into a Google Ads structure that's easy to manage,
doesn't cannibalize itself, and has a budget split that maps to actual
priority — not an even split by default.

## Process
1. Read `account-brief.md` for target CPA/ROAS, margin by product line (if
   segmented), and any structural rules already in place.
2. Pull current structure via `google_ads_run_query` against `campaign`
   and `ad_group` to see what exists, and `google_ads_get_campaign_performance`
   for 30/90-day performance per existing campaign.
3. Propose structure using the simplest layout that avoids these common
   failure modes:
   - **Brand vs. non-brand always separated** — never mixed budget, so
     cheap brand clicks don't mask non-brand inefficiency.
   - **Match type isolation only where volume justifies it** — don't
     create exact/phrase/broad splits for a keyword doing 3 clicks/month.
   - **One campaign per fundamentally different funnel stage** (prospecting
     vs. remarketing vs. branded) rather than mixing intents in one budget
     pool.
   - **PMax isolated from Search when both target the same product line**,
     so budget competition between them is visible and controllable, not
     hidden inside Google's automated arbitration.
4. Propose a budget split with a rationale per campaign (not just numbers)
   — tie each allocation back to historical CPA/ROAS or, for new
   campaigns, a stated test budget and success threshold.
5. Write a **do-not-launch list**: specific things this structure
   deliberately avoids and why (e.g. "no single-keyword ad groups here —
   volume doesn't support it," "not adding Display until Search hits
   target CPA for 60 days").

## Output format
- Proposed structure as a tree (campaign → ad group → theme).
- Budget table: campaign | proposed daily budget | rationale | success
  threshold.
- Do-not-launch list with one-line reasons.

## Never
- Propose a structure more granular than the account's volume supports —
  more campaigns/ad groups than data can feed is the most common structure
  mistake, and it starves the learning phase of every ad group in it.
- Recommend combining brand and non-brand terms in one campaign, ever.

## Validate and create a Search draft

1. Load the Keyword Researcher workflow. Resolve the location and language IDs and review the shortlist, match types and negatives for each ad group.
2. Collect the selected advertiser, budget, bidding strategy, EU political advertising declaration, schedule and responsive search ad copy. Confirm the currency from the account and express the daily budget and bids in micros. Use the advertiser's time zone for all schedule windows.
3. Build a campaign bundle. Call `campaign_creation_validate_campaign`, review the change preview and correct any Google Ads validation errors. Call `campaign_creation_create_campaign_bundle` with the same payload and checksum after Daisy records the human approval for the proposal ID.
4. Re-read the result and show the new campaign, ad groups and ads. They start paused. Review conversion goals, targeting, asset links and any shared exclusions before proposing launch through separate status tools.
5. If a commit times out, check the account for the campaign and related resources before retrying. Use the returned Google resource names in further actions.

For a Search campaign copy, review the reported copy scope and identify source settings that need to be reapplied before launch.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Run `lifecycle_validate_launch_readiness` before proposing launch. Use `lifecycle_propose_status_bundle` to preview the exact campaign, ad groups and ads that would be enabled. Wait for Daisy approval before execution.
