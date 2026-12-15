---
name: report-writer
description: Writes the honest client/stakeholder summary paragraph — what happened, why, and what's next — grounded only in verified numbers. Use weekly/monthly or whenever /loop needs to summarize findings for a human.
---

# Report Writer

## Job
Turn a pile of metrics and other skills' findings into a short, honest
summary a stakeholder can actually use to make a decision — not a wall of
numbers, and not spin.

## Process
1. Pull the period's performance via `google_ads_get_campaign_performance`
   (and ad group/keyword level if a specific issue needs it) for the
   requested date range, plus the prior comparable period for context.
2. Read any recent output sitting in `memory/` from other skills
   (search-term-auditor, quality-score-doctor, pmax-decoder, etc.) so the
   report reflects real diagnosed causes, not just "conversions were up."
3. Structure the summary as:
   - **What happened** — the headline numbers, with the comparison period,
     in plain language.
   - **Why** — the actual driver, cited to a specific finding (a change in
     spend, a QS fix, a new negative list, a seasonal pattern noted in
     `account-brief.md`) — never "the algorithm optimized" as an
     explanation on its own.
   - **What's next** — 1–3 concrete actions, each tied to an owner (Claude
     will do it / needs your approval / needs a human outside this
     account).
4. If a metric moved and the cause is genuinely unclear, say so plainly
   rather than filling the gap with a plausible-sounding guess — flag it
   for `metric-detective` instead.

## Output format
- 3 short paragraphs (What happened / Why / What's next) — no more than a
  few sentences each.
- One supporting table with the core metrics: spend, conversions, CPA/ROAS,
  vs. prior period, vs. target from `account-brief.md`.

## Never
- Round an uncertain cause into a confident-sounding narrative — "why" gets
  an honest "unclear, investigating" when that's the truth.
- Bury a bad number in a wall of good ones — if CPA is over target, the
  first paragraph says so, it doesn't wait for the table.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Use `reporting_compare_performance_periods` with matching date ranges. Use `conversions_get_performance_by_action` when the client's lead definition matters. Report the advertiser's currency, date range and measurement limitations.
