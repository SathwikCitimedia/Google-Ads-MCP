# Search campaign creation

Connect the unified Google Ads MCP using the setup in the project README. The Keyword Planning tools prepare the shortlist. The Campaign Creation tools turn an approved shortlist, budget and targeting into Google Ads resources. They support standard Search campaigns and responsive search ads.

The validation tool is available with writes disabled. Its Google Ads request always has `validate_only=true`. Google still applies its API and account permissions to validation requests. Set `GOOGLE_ADS_ALLOW_WRITES=true` and restart only for a deployment whose MCP host can obtain human approval for commits. For a custom tool namespace allowlist, enable `campaign_creation` under `namespaces`. The bundled Campaign Architect instructions describe how agents should use the tools.

## Tool catalog

| Tool suffix under `campaign_creation_` | Action |
| --- | --- |
| `validate_campaign` | Validate a complete proposed bundle with Google and return its change preview and checksum. |
| `create_campaign_bundle` | Stage or create the budget, paused campaign, campaign criteria, paused ad groups, keywords and paused responsive search ads in one atomic request. |
| `create_campaign_budget` | Create a standard average daily budget. Choose whether campaigns may share it. |
| `create_search_campaign` | Create a paused Search campaign on an existing budget, with optional targeting, schedule and campaign negatives. |
| `create_ad_group` | Add a paused Search Standard group with optional keywords and responsive search ads. |
| `add_keywords` | Add positive keywords with an explicit match type to an existing ad group. |
| `update_campaign` | Edit the name, end date, Search Partners setting, location-matching setting or linked budget. |
| `update_ad_group` | Edit the group name or default manual CPC bid. |
| `update_ad_status` | Enable, pause or permanently remove an ad by ad group and ad ID. |
| `configure_bidding_strategy` | Set a supported standard bidding strategy or link an existing same-account portfolio. |
| `configure_ad_schedule` | Replace weekly schedule windows using the account time zone. An empty array removes all schedule restrictions. |
| `duplicate_campaign` | Copy supported settings from a Search campaign into a new paused campaign within the same advertiser. |

The prior tools for updating budget amounts, campaign and ad group status, and creating individual ads remain available.

## Example bundle

Replace the example advertiser ID, location ID and landing page, and verify the declaration and targeting with the advertiser before proposing. Monetary values use account-currency micros. The example daily budget is 500 account currency units.

```json
{
  "customer_id": "1234567890",
  "bundle": {
    "daily_budget_micros": 500000000,
    "campaign": {
      "name": "Hyderabad Apartments Search",
      "eu_political_advertising": "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
      "bidding": {"strategy": "MAXIMIZE_CLICKS", "cpc_bid_ceiling_micros": 40000000},
      "geo_ids": ["REPLACE_WITH_RESOLVED_CITY_ID"],
      "language_ids": ["1000"],
      "search_partners": false,
      "schedule": [{"day": "MONDAY", "start": "09:00", "end": "18:00"}],
      "negative_keywords": [{"text": "jobs", "match_type": "BROAD"}]
    },
    "ad_groups": [
      {
        "name": "3 BHK Apartments",
        "keywords": [{"text": "3 bhk apartments", "match_type": "PHRASE"}],
        "ads": [
          {
            "headlines": [{"text": "Explore 3 BHK Homes"}, {"text": "Flats in Hyderabad"}, {"text": "Book a Site Visit"}],
            "descriptions": [{"text": "Explore floor plans and amenities in Hyderabad."}, {"text": "Request details and schedule a site visit."}],
            "final_urls": ["https://example.com/apartments"]
          }
        ]
      }
    ]
  }
}
```

The sample Monday window limits serving to that window after launch. Add windows for other intended days or omit the schedule for unrestricted hours. Google uses 15-minute increments and allows end time `24:00`. Split overnight intervals at midnight. When replacing a schedule, identical existing windows stay in place and keep their bid modifiers. Changed windows are removed and recreated. Review any schedule bid adjustments on the underlying campaign before committing.

Supply either `daily_budget_micros` for a new dedicated budget or `existing_budget_id`. Existing budgets may already be shared. Omitted geographic and language criteria leave reach unrestricted in those dimensions. Search Partners are disabled by default and positive location matching defaults to presence. Dates, when supplied, use the advertiser's time zone and calendar-day granularity. The advertiser must supply the EU political advertising declaration.

## Validate, create and review

1. Call `campaign_creation_validate_campaign` using the payload above. The same payload through `campaign_creation_create_campaign_bundle` also defaults to validation.
2. Show the proposed changes to an authorized reviewer, including the selected account, linked or new budget, bidding, targeting, ad copy and intended schedule.
3. After approval, call `campaign_creation_create_campaign_bundle` with the exact same payload plus `validate_only: false` and the returned `checksum`. Google uses temporary IDs to link the resources and applies the bundle with partial failure disabled. The response lists Google resource names. See [Google's mutate guidance](https://developers.google.com/google-ads/api/docs/mutating/best-practices).
4. Re-read the results and review Ads policy, target markets, extensions and conversion goals. New campaigns, ad groups and responsive search ads are all paused. Launch uses distinct status changes through the existing campaign and ad-group status tools and the new ad status tool.

The checksum binds the operation payload to the designated advertiser. Your MCP host owns the human approval step. The checksum is reproducible and does not prevent replay. A timeout can leave the outcome uncertain. Read back the affected resources or check change history before retrying. The campaign creation RPCs are configured without automatic retries.

## Bidding

Supported choices are `MANUAL_CPC`, `MAXIMIZE_CLICKS`, `MAXIMIZE_CONVERSIONS`, `MAXIMIZE_CONVERSION_VALUE`, `TARGET_IMPRESSION_SHARE` and `PORTFOLIO`. For a new manual CPC ad group, provide its intended default bid when known. Maximize Clicks maps to Google's `target_spend` strategy and supports an optional CPC ceiling. Maximize Conversions can take `target_cpa_micros` and Maximize Conversion Value can take a `target_roas` ratio such as 3.0 for 300%. Target Impression Share needs a location, CPC ceiling, and `location_fraction_micros`, where 800000 represents 80%. Portfolio requires `portfolio_id` from the same advertiser. Google validates account and campaign eligibility. Bidding updates replace settings for the selected strategy, so include any caps and targets you intend to keep.

## Copy scope and limits

Campaign duplication carries supported bidding, Search Partners, location and language criteria, ad schedules, enabled keywords, and non-removed responsive search ads in Search Standard ad groups. It uses the newly provided budget and declaration. Review tracking, shared exclusions, audience settings, conversion goals, assets, bids, and flight dates separately. Campaigns, groups and ads in the copy start paused. If the source settings change the generated operations after preview, approval must be based on a new preview.

The bundle accepts up to 20 groups and 1,000 total operations. Perform a live check with authorized Google Ads test credentials by validating a small bundle, confirming no resources were created, then committing the approved paused bundle and reading back its budget, locations, groups, criteria and ad status. The automated tests mock Google RPCs and use real v26 request messages.

## Run the scripted agent offline

After installing the package, run this from the extracted project directory.

```powershell
.\.venv\Scripts\python.exe tests/mock_agent_workflow_test.py
```

On Linux or macOS use `.venv/bin/python tests/mock_agent_workflow_test.py`. The script starts a separate MCP server process over STDIO and supplies an in-memory Google Ads fixture. It ignores any inherited Google credentials. The agent is scripted and needs no model API key. A JSON trace is printed on standard output. The included trace records a successful run.

The agent resolves the market, generates keywords, excludes rental intent, compares two fixture budget scenarios, validates the selected bundle and checks that validation created zero resources. It confirms that submitting an unapproved commit fails and leaves the fixture empty. Then it uses the proposal checksum after a simulated approval. It reads back the budget, targeting, keywords and paused campaign, ad group and ad. Forecast and account data are simulated. Use the credential-backed check above for Google Ads service behavior.
