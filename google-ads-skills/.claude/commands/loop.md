---
description: Daily/on-demand pass over the account — refresh data, run the relevant skills, write findings to memory, and update account-brief.md and skills when something durable is learned.
---

# /loop — Daily Learning Loop

This is what makes the workspace self-updating. It's file-based, not
magic: findings get written to disk so the next run (today, tomorrow, or
in a cron job) starts smarter than the last one.

## Steps

1. **Read state first.** Load `account-brief.md` and skim
   `memory/learnings.md` (create it if it doesn't exist) so today's pass
   doesn't repeat yesterday's diagnosis from scratch.

2. **Pull fresh data.** Get the last 24–72 hours of performance
   (`google_ads_get_campaign_performance`, `google_ads_get_search_terms`,
   `google_ads_get_change_history`) — enough to catch anything new since
   the last run, not a full historical re-pull every time.

3. **Triage — decide which skills actually need to run today**, don't run
   all 10 by default:
   - New search term volume since last run → `search-term-auditor`.
   - A metric moved outside normal range → `metric-detective`, then
     `report-writer` if it's worth surfacing.
   - It's been 7+ days since the last `quality-score-doctor` or
     `pmax-decoder` pass (check `memory/learnings.md` timestamps) → run
     it.
   - Otherwise, skip a skill rather than force a finding out of it.

4. **Run the triaged skills** in order, each reading `account-brief.md`
   first as they're designed to.

5. **Propose changes for review.** Return findings and prepare validated proposals within the signed advertiser. Execute a shared Ads write only when Daisy records the approval of that exact proposal. If a commit is uncertain, inspect `changes_get_operation_status` and avoid a speculative retry.

6. **Write findings to memory.** Append a dated entry to
   `memory/learnings.md`:
   ```
   ## YYYY-MM-DD
   - Skill run: [which ones and why]
   - Findings: [one line each]
   - Actions taken: [approved actions that were verified]
   - Pending for review: [what needs the user's decision]
   ```

7. **Update `account-brief.md` when something durable was learned** — not
   every run, only when a finding changes a lasting fact about the
   account (a new competitor spotted repeatedly, a structural rule that
   should become permanent, a target that needs adjusting because it's
   been consistently missed for a real reason). Add one line to the
   brief's Change log noting what changed and why, dated.

8. **Update a skill file itself, rarely, and only for real patterns** — if
   the same false-positive or blind spot shows up 3+ times across runs
   (logged in `memory/learnings.md`), refine that skill's `SKILL.md`
   "Never" section to encode the lesson, and note the edit in
   `memory/learnings.md`. This is the actual self-evolution mechanism:
   skills get sharper from repeated real account behavior, not from a
   single anecdote.

9. **End with a short summary to the user**: what ran, what was found,
   what's pending their approval, and whether anything was auto-applied.

## Guardrails
- Require a recorded Daisy approval for every shared Ads commit.
- Never edit a skill file based on a single run's finding — require the
  3-occurrence pattern from step 8.
- If `google_ads_list_accounts` or any read call fails, stop and report
  the connection issue rather than proceeding on stale/assumed data.
