# Keyword research and planning

Install the unified MCP package and use the Google Ads connection described in the project README. All ten tools are available with `GOOGLE_ADS_ALLOW_WRITES=false`. If your team uses a custom YAML namespace allowlist, add `keyword_planning: true` under `namespaces`. Reconnect the MCP client after upgrading. Production use requires project access that covers Keyword Planning and an OAuth user authorized for the target advertiser. Google's Explorer tier restricts Keyword Planning. See [access levels](https://developers.google.com/google-ads/api/docs/api-policy/access-levels) and [test account guidance](https://developers.google.com/google-ads/api/docs/best-practices/test-accounts).

## Tools

| MCP tool | Operation |
| --- | --- |
| `keyword_planning_resolve_targeting` | Find geo IDs and language IDs before selecting a market. |
| `keyword_planning_generate_keyword_ideas` | Discover ideas from seeds or seeds plus a public landing page. |
| `keyword_planning_get_keywords_from_website` | Discover ideas from a public page or site root. |
| `keyword_planning_get_keyword_historical_metrics` | Retrieve available search volume, competition and bid estimates for a supplied list. |
| `keyword_planning_generate_ad_group_themes` | Get Google's suggestions for existing ad groups. |
| `keyword_planning_forecast_keyword_performance` | Forecast one Search bidding and budget scenario. |
| `keyword_planning_compare_keyword_forecasts` | Compare up to five scenarios with fixed targeting, keywords and dates. |
| `keyword_planning_get_keyword_inventory` | Read Search campaign positives and applicable negatives, including accessible linked lists. |
| `keyword_planning_find_keyword_conflicts` | Check whether each candidate's literal wording matches a supplied negative rule. |
| `keyword_planning_find_duplicate_keywords` | Identify repeated text and match types and flag same-text variants separately. |

## Agent integration

Register the MCP in your agent's client. To guide end-to-end keyword research, load the bundled `google-ads-skills/skills/keyword-researcher/SKILL.md` through the client or use its contents as your keyword agent's instructions. MCP tools work independently of that file. Custom agents can discover the JSON schemas with `tools/list`. The tests include a snapshot of the default catalog.

For a quick check, call `keyword_planning_resolve_targeting` with `location_names: ["Hyderabad"]`, `country_code: "IN"`, and `language_codes: ["en"]`. Review the returned IDs. Call `keyword_planning_generate_keyword_ideas` using those IDs as `geo_ids` and `language_id`, then add `keywords: ["3 bhk apartments in gachibowli"]`. Pass the advertiser's `customer_id` explicitly when the server has no local default.

Once shortlisted, submit a forecast payload with this structure. Replace the location placeholder with the resolved numeric ID and choose future dates within a year in the advertiser's time zone.

```json
{
  "settings": {
    "geo_ids": ["REPLACE_WITH_RESOLVED_ID"],
    "language_ids": ["1000"],
    "start_date": "<YYYY-MM-DD>",
    "end_date": "<YYYY-MM-DD>",
    "ad_groups": [
      {
        "keywords": [
          {"text": "3 bhk apartments in gachibowli", "match_type": "PHRASE"}
        ]
      }
    ]
  },
  "scenarios": [
    {"name": "base", "strategy": "MAXIMIZE_CLICKS", "daily_budget_micros": 1000000000},
    {"name": "higher", "strategy": "MAXIMIZE_CLICKS", "daily_budget_micros": 1500000000}
  ]
}
```

A single forecast takes `scenario` instead of `scenarios`. The budgets above represent 1,000 and 1,500 units of the account currency. `MANUAL_CPC` also requires `max_cpc_micros`. `MAXIMIZE_CLICKS` accepts an optional CPC ceiling. `MAXIMIZE_CONVERSIONS` takes the daily spend without a CPC ceiling.

## Interpreting results

- Ideas and historical metrics default to Google Search. Ideas return one page at a time, and historical metrics can group close variants. Use the same request fields and page size with the continuation token. Google can omit a metric. Large integer fields can arrive as strings from the SDK.
- Forecasts use Google Search, a single campaign-level bidding strategy and the advertiser’s currency. Available metrics depend on the strategy. Google Ads API v26 supports neither negative-keyword inputs nor per-keyword CPC overrides in this forecast request. Estimates can change with market conditions. See [Google’s forecast guide](https://developers.google.com/google-ads/api/docs/keyword-planning/generate-forecast-metrics).
- Inventory is capped per source. `incomplete_sources` identifies truncation and visible cross-account list references. When planning for an existing ad group, use its ID to include its exclusions. Literal conflict checks and duplicate flags help review a plan and do not simulate Google's matching or auction logic.
- Planning RPCs are paced per advertiser within each server process. For multiple replicas, coordinate rate limits across the host application and reuse identical results within a research session. The MCP uses bounded retries for transient RPC failures. Google quota exhaustion is surfaced to the caller. See [Google’s quota guide](https://developers.google.com/google-ads/api/docs/best-practices/quotas).

## Credential-backed checks

Using an authorized advertiser, verify location resolution and one ideas page first. Compare a small historical result with Keyword Planner using matching geography and network. Then compare two small forecast scenarios and, if evaluating an existing campaign, check the inventory against the corresponding Google Ads screens. This requires live API credentials and feature access. The project’s automated tests mock live calls.
