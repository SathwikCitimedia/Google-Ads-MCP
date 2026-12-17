The shared MCP requires a signed Daisy workspace and dynamic Google OAuth. For every shared Ads write, validate first, show the proposal in Daisy, and wait for its recorded approval. The trusted gateway includes the approved proposal ID in the signed execution context.

# mcp/google-ads

Live connection to the Google Ads account via the `google-ads-mcp` server
(parent project). No CSV exports, no manual data
pulls — every skill below calls these tools directly against the real
account.

Register once per machine:
```bash
claude mcp add google-ads -- /absolute/path/.venv/bin/google-ads-mcp
```

## Tools this server exposes

**Read (safe, use freely):**
- `google_ads_list_accounts` — accessible customer IDs under the MCC/login
- `google_ads_run_query` — raw GAQL query against any resource
  (campaigns, ad_groups, ad_group_criterion, search_term_view,
  keyword_view, ad_group_ad, change_event, etc.)
- `google_ads_get_campaign_performance` — date-ranged metrics by campaign
- `google_ads_get_ad_group_performance` — date-ranged metrics by ad group
- `google_ads_get_keyword_performance` — date-ranged metrics by keyword,
  with quality score components (landing page exp., ad relevance, exp. CTR)
- `google_ads_get_search_terms` — search term report with matched keyword
  and campaign/ad group
- `google_ads_get_ads` — RSA assets and ad strength by ad group
- `google_ads_get_recommendations` — Google's own recommendations feed
- `google_ads_get_change_history` — who changed what, when

**Write tools:**
- `google_ads_add_negative_keywords` — add negatives at campaign or ad
  group level
- `google_ads_update_campaign_budget` — change a campaign's daily budget
- `google_ads_update_campaign_status` — enable/pause/remove a campaign
- `google_ads_update_ad_group_status` — enable/pause/remove an ad group
- `google_ads_update_keyword_bid` — change a keyword's max CPC (manual
  bidding only)
- `google_ads_create_responsive_search_ad` — push a new RSA (headlines +
  descriptions) into an ad group
- `google_ads_update_keyword_status` — enable/pause/remove a keyword
- `google_ads_set_device_bid_adjustments` — raise or lower campaign bids
  on mobile, desktop or tablet (-100% stops ads on that device)
- `google_ads_link_assets` — attach or detach sitelinks, callouts,
  structured snippets and images on the account, a campaign or an ad group

## Planning tools

Use the Keyword Researcher instructions and the [planning guide](../../docs/keyword-planning.md) for the `keyword_planning_*` tools. They are available in read-only mode.

## Campaign creation tools

Use the Campaign Architect instructions and the [campaign creation guide](../../docs/campaign-creation.md) for the `campaign_creation_*` namespace. The validator can run with writes disabled. A campaign bundle starts paused and requires exact-payload confirmation to commit.

## Ground rules for every skill

1. Always read `account-brief.md` before calling any tool — it has the
   target CPA/ROAS, margin, and the do-not-touch list.
2. Shared Ads writes require the exact, unused proposal approved in Daisy. An account-brief rule or a chat message cannot provide the server-side approval.
3. Prefer `google_ads_run_query` with a tight date range and explicit
   fields over broad pulls — keep responses focused.
4. When a metric looks off, cross-check `google_ads_get_change_history`
   before concluding it's a performance issue rather than a recent change.
