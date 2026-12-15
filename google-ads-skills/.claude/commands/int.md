---
description: Onboard a new Google Ads account into this workspace — interview the user and fill in account-brief.md
---

# /int — Account Interview

Run this once per account, the first time this workspace is used for it.

1. Confirm the MCP connection works: call `google_ads_list_accounts` and
   show the user the accessible customer IDs. If this fails, stop and walk
   the user through `../README.md` instead of
   guessing at credentials.
2. Ask the user to confirm which customer ID this workspace manages (an
   account could have access to several).
3. Pull a structure snapshot: campaigns, ad groups, campaign types, and
   last 30/90-day performance, via `google_ads_run_query` and
   `google_ads_get_campaign_performance`.
4. Interview the user for everything the API can't tell you. Ask these as
   plain questions, one topic at a time, don't dump the whole list at once:
   - Target CPA or ROAS, and gross margin.
   - What conversion actions actually matter (a "form fill" counts, but
     does every form fill? are some junk leads?).
   - Any campaigns/budgets that must never be touched.
   - Brand voice notes and any legally required ad copy.
   - Known competitors.
   - Seasonality (sales events, slow months).
5. Write everything into `account-brief.md`, replacing the placeholders.
   Use the structure snapshot from step 3 for the "Account structure
   snapshot" section directly — don't ask the user to describe what you
   can already see.
6. Anything the user doesn't know yet, put in "Open questions" rather than
   guessing or leaving blank silently.
7. Finish by telling the user what `/loop` will do from now on, and ask if
   they want to set up the cron job described in the root `README.md`.
