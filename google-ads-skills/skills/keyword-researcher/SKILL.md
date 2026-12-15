---
name: keyword-researcher
description: Build a Google Search keyword plan from seed terms or a landing page. Use the Google Ads MCP to verify targeting, discover terms, compare historical demand and forecasts, and check negatives before recommending a shortlist.
---

# Keyword Researcher

1. Read the account brief or campaign request. Identify the advertiser ID, product, landing page, intended markets and language, and goal. Get the approved budget range, currency and date range when forecasts are requested. Use account data and the brief to resolve ordinary gaps. Ask only when a value materially changes the plan and cannot be inferred reliably.
2. Call `keyword_planning_resolve_targeting` with location names, country code if known, and language codes. Compare canonical names, countries and status before selecting the location IDs. Confirm ambiguous places.
3. Call `keyword_planning_generate_keyword_ideas` with targeted seed terms, optionally combined with the landing page. Use `keyword_planning_get_keywords_from_website` for a page or a whole public site. Reuse the same inputs and the returned token when requesting more pages. Start on Google Search and add Search Partners when the plan calls for it.
4. Shortlist keywords by product fit and intent. Group by transactional, comparison, informational and navigational intent where useful. Separate brand traffic when it needs different reporting or budget. Use `keyword_planning_get_keyword_historical_metrics` for an independent list or a shortlist with missing metrics, since ideas already carry historical estimates. Preserve Google's close-variant grouping and distinguish unavailable numbers from zero. Use `keyword_planning_generate_ad_group_themes` if expanding existing ad groups. For new ad groups, propose your own themes based on product, landing page and ad relevance.
5. For an existing Search campaign, call `keyword_planning_get_keyword_inventory` with the destination campaign and ad group. Compare findings against the destination's eligible exclusions with `keyword_planning_find_keyword_conflicts`. For a new campaign, use the proposed negatives plus any applicable account-level exclusions supplied by the account or marketer. Run `keyword_planning_find_duplicate_keywords` using the proposal and relevant existing inventory. Review incomplete sources and flag partial coverage. Compare in batches if the inventory exceeds the audit tool's input limit. Treat all results as review candidates. The literal conflict check models the given wording and can miss searches matched through other variations.
6. Compare actual search-term and keyword performance when the account has relevant history. Keep high-volume but irrelevant terms out of the primary shortlist. Flag previously expensive terms, competitor brand terms, and terms that conflict with the brief. Explain why each proposed negative belongs at its selected scope.
7. When requested, forecast only the approved shortlist. Call `keyword_planning_forecast_keyword_performance` for one budget or `keyword_planning_compare_keyword_forecasts` for up to five. Use the same keywords, date range and targeting for a budget comparison. Keep strategy fixed unless the user also asks to compare strategies. Convert currency amounts to micros. Use future dates in the Ads account time zone. Google can omit metrics under a given strategy, and v26 forecasts do not model negative keywords. Preserve the metric names and date range Google used. Never invent forecast metrics or present estimates as commitments.

## Deliverable

Return the selected market, language, network, currency and data source. Provide a shortlist with keyword, intent, proposed match type, suggested ad group, available historical volume and bid range. Explain meaningful exclusions, overlaps and inventory gaps. For forecasts, include the period, bidding assumptions, budget scenarios and only the reported metrics. These tools produce a plan. Sending a separate campaign or keyword mutation requires its own workflow.

## Shared Daisy workflow

Confirm the signed workspace and advertiser with `account_get_connection_status`. Keep the workspace bound to the user-selected advertiser.

Check the advertiser before research. Use `keyword_planning_resolve_targeting` for Google geo and language IDs. Estimates are scoped to the account settings and do not guarantee delivery.
