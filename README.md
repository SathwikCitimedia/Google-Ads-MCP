# Unified Google Ads MCP

A Python fork combining Google Ads MCP with the 15 tool names from the supplied TypeScript server. One MCP process and one Google Ads SDK. The client supplies the LLM. No Node runtime is needed.

For the shared Daisy server, start with [Team handoff](TEAM_HANDOFF.md) and [Shared workspace integration](docs/shared-workspace.md).

## Local setup

Use Python 3.12 in a fresh virtual environment. Avoid installing the upstream google-ads-mcp distribution into the same environment because both use the ads_mcp module name.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install .
Copy-Item .env.example .env
```

On macOS or Linux use `python3.12 -m venv .venv`, `.venv/bin/python -m pip install .` and `cp .env.example .env`. Keep your existing .env if you already have one.

1. Enable the Google Ads API in your Cloud project. Set the developer token and Desktop OAuth client ID and secret in .env. Use your existing refresh token or run `.venv\Scripts\python.exe -m ads_mcp.token_setup` from this directory. The local helper opens a consent page and writes the returned token into .env. Never share this file.
2. Set GOOGLE_ADS_DEFAULT_CUSTOMER_ID to the advertiser account ID if desired. Set GOOGLE_ADS_LOGIN_CUSTOMER_ID only for manager access. A default ID is a convenience, not an account restriction. Use a test account first.
3. Add the following entry to your MCP host, adjusting the paths. Alternatively set the credential variables in the host environment directly. Environment variables take precedence over the explicitly selected file. With no local refresh token the server falls back to Google Application Default Credentials with the Ads scope.

```json
{
  "mcpServers": {
    "google-ads": {
      "command": "C:/projects/unified-google-ads/.venv/Scripts/google-ads-mcp.exe",
      "args": [],
      "env": {
        "GOOGLE_ADS_ENV_FILE": "C:/projects/unified-google-ads/.env"
      }
    }
  }
}
```

On Linux or macOS point command to the absolute path of .venv/bin/google-ads-mcp. Restart the host. Ask it to list tools and call google_ads_list_accounts. This lists directly accessible accounts. For MCC children query customer_client. Then call google_ads_get_campaign_performance with customer_id and date_range LAST_7_DAYS. A standalone stdio server waits for MCP requests.

## Tool catalog

The default configuration exposes 48 read or validation tools. Setting GOOGLE_ADS_ALLOW_WRITES=true and restarting exposes 82 total tool names, including compatibility aliases. The complete schemas are in tests/smoke/golden_tools_list.json.

| Origin | Tools |
|---|---|
| Google reads | customers_list_accessible_customers, search_search, metadata_get_resource_metadata |
| Google writes | assets_create_asset, assets_upload_video_asset, labels_manage_labels, labels_manage_label_associations, criteria_manage_negative_keywords, criteria_manage_shared_negative_sets |
| Ported reads | google_ads_list_accounts, google_ads_run_query, google_ads_get_campaign_performance, google_ads_get_ad_group_performance, google_ads_get_keyword_performance, google_ads_get_search_terms, google_ads_get_ads, google_ads_get_recommendations, google_ads_get_change_history |
| Ported writes | google_ads_add_negative_keywords, google_ads_update_campaign_budget, google_ads_update_campaign_status, google_ads_update_ad_group_status, google_ads_update_keyword_bid, google_ads_create_responsive_search_ad |
| Search gap writes | google_ads_update_keyword_status, google_ads_set_device_bid_adjustments, google_ads_link_assets |

Account listing and negative keyword creation delegate to upstream functions. Raw GAQL and structured search have different input shapes. Reports return flat field keys, row_count and truncated, with a default cap of 1,000. Change history supports today, yesterday and the last 7 or 14 days to stay inside retention. Performance reports calculate the last 90 days in the account time zone. Monetary inputs use micros, e.g. 500,000,000 for 500 account currency units. Budget IDs differ from campaign IDs.

## Keyword planning

The ten read-only planning tools cover targeting lookup, ideas, volume, trends, ad group themes, forecast comparisons, inventory and keyword audits. See [Keyword research and planning](docs/keyword-planning.md) for agent setup and request examples.

## Search campaign creation

Validate a Search campaign bundle, then create its budget, campaign, ad groups, keywords and responsive search ads together. This namespace also includes focused creation and update tools. See [Search campaign creation](docs/campaign-creation.md) for the payload and test-account workflow.

## Account and campaign operations

The release adds workspace-bound account discovery, durable approvals, conversion actions and goals, Search targeting changes, campaign health, spend pacing, and launch readiness. See the [33-tool catalog](docs/v0.3-tools.md).

## Write controls

For shared deployments, create a valid proposal, show it in Daisy, and have an authorized human review it. The backend signs the per-request workspace context and submits the exact approved proposal once. See the [integration contract](docs/shared-workspace.md). The checksum-only workflow is limited to the local developer harness. Check shared budget scope before edits. REMOVED is permanent. Newly created responsive search ads are paused. Reconcile account state before retrying a timed-out write.

For custom YAML allowlists include the google_ads namespace. Restrict compatibility aliases as well as their upstream equivalents. For remote HTTP, configure the separate GOOGLE_ADS_MCP_OAUTH_CLIENT_ID, GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET and public HTTPS GOOGLE_ADS_MCP_BASE_URL as described in UPSTREAM.md. Use a single tenant or isolate deployments, restrict ingress, and configure persistent OAuth storage for replicas. Remote requests require user OAuth context. Never put desktop refresh tokens in a shared deployment. Review local file access before exposing video or asset tools remotely.

## Development

Install with `python -m pip install -e ".[firestore]" pytest` then run `python -m pytest -q`. Tests enable full tool registration in their own process. A separate subprocess checks read-only enforcement. Leave GEMINI_API_KEY unset for offline testing. See CHECKS.md for verification scope.

The 10 Markdown marketing skills and client commands in google-ads-skills are optional client guidance. They do not run automatically. This release includes Keyword Planning and Search campaign creation. See UPSTREAM.md for the original Google guide, whose install commands refer to the upstream package.

## Provenance

Based on https://github.com/googleads/google-ads-mcp at 587b8d0f02d0c9c802ba5fce77789aaa3fc8f115, with Google's Apache 2.0 license and headers retained. This is an independent modification. Local changes include tool registration, auth, packaging, startup, smoke catalog, tests and the Python port of the user-provided google-ads-agent.zip. The original skills retain their own provenance.
