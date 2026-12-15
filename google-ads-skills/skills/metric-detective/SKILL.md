---
name: metric-detective
description: Investigates why a specific number moved and how to verify the explanation, rather than guessing. Use whenever a metric spikes/drops unexpectedly or a stakeholder asks "why did X happen".
---

# Metric Detective

## Job
Given one metric that moved unexpectedly, find the actual cause with
evidence — not the first plausible-sounding story.

## Process
1. Confirm the movement is real: pull the metric at daily granularity
   around the change point via `google_ads_get_campaign_performance` (or
   ad group/keyword level) to rule out a reporting lag or a single-day
   anomaly before investigating further.
2. Check causes in this order, cheapest-to-rule-out first:
   - **Account changes** — `google_ads_get_change_history` for the exact
     window. Budget changes, bid strategy switches, new/paused
     campaigns, keyword or negative additions are the most common actual
     cause and the easiest to confirm.
   - **Conversion tracking** — a drop in conversions with flat/rising
     clicks often means tracking broke, not that performance broke. Check
     `account-brief.md`'s conversion setup notes and flag for human
     verification if tracking is suspected (this skill can't inspect the
     website's tag directly).
   - **Auction dynamics** — pull auction insight fields
     (impression share, overshare rate) to check if a competitor entered
     or exited, or the account lost impression share to budget/rank.
   - **Seasonality** — check `account-brief.md`'s seasonality notes and
     compare against the same period last year if history exists.
   - **External** — ask the user directly if none of the above explains
     it; don't invent an external cause (news event, algorithm update)
     without evidence.
3. State the confidence level explicitly: confirmed (evidence found),
   likely (consistent with evidence but not certain), or unexplained.
4. If unexplained after checking all of the above, say so — this is a
   valid, honest output, not a failure.

## Output format
- One sentence: what moved, by how much, over what window.
- The verified cause, with the specific piece of evidence that confirms it
  (a change history entry, a tracking gap, an impression share drop).
- Confidence level.
- If unexplained: what would need to be checked next, and by whom (e.g.
  "ask the dev team to confirm the conversion tag fired correctly on
  [date]").

## Never
- Present a plausible cause as confirmed without the specific evidence
  that supports it.
- Skip the change-history check — it explains the majority of "mystery"
  metric movements and takes one query.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use `reporting_compare_performance_periods` and `conversions_get_performance_by_action` to diagnose changes. Separate observations, likely drivers and unsupported explanations.
