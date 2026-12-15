# Shared Daisy workspace integration

Deploy one Google Ads MCP with a Web application OAuth client and HTTPS. Set the redirect URI to the public origin plus `/auth/callback`, and connect the gateway's MCP client to the origin plus `/mcp`. Use [Google's MCP deployment guide](https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server) to configure the Cloud project. The Ads API access level belongs to that project. Start with the supplied shared environment template. HTTP starts when both OAuth application variables are configured.

## Trust boundaries

- Google OAuth identifies the active Google user and Google enforces that user's Ads permissions.
- Daisy authenticates its own user and records a workspace-to-advertiser binding. The gateway supplies a signed assertion with every MCP tool request. Do not set a shared global default advertiser, manager or user refresh token.
- Daisy's reviewer service independently verifies the human's permission and submits a signed approval or rejection. A prompt, a checksum, and a signed execution context without a recorded approval cannot approve an Ads mutation.
- Keep provider secrets and signing keys in server-only configuration. Use the tokens from the authenticated Google connection for the intended Daisy user. The gateway owns the MCP session and must never hand OAuth or signing secrets to the model.

## Connect and select the account

1. Start the per-user OAuth session from Daisy. Use the OAuth-enabled MCP client to connect after consent.
2. If the gateway does not yet know the Google subject, use the signed context below with neither `google_subject`, `advertiser_id`, `manager_id` nor write privileges. Call `account_get_connection_status` through the just-connected OAuth session. It returns the verified Google subject. Store that subject against the Daisy connection. This pairing context allows only this tool.
3. In a signed context containing the verified Google subject and no selected advertiser, use `google_ads_list_accounts` for directly accessible customer IDs. For an approved manager path, add its verified ID as `manager_id` and call `account_list_manager_advertisers`. Workspace tool calls bound to an advertiser cannot enumerate other accounts under its manager.
4. Select an advertiser in the Daisy UI. Store the advertiser ID and optional manager path server-side. Confirm name, test-account flag, currency and time zone with `account_get_advertiser_details`. This tool rejects a manager as the target advertiser. Pass the selected binding on each call.
5. Keep a separate OAuth connection for each Daisy user. Reconnect through the OAuth flow when Google access is revoked or expired. Workspace assertions expire independently of OAuth.

## Issue the workspace assertion

Generate the header on the trusted Daisy backend. Validate workspace membership and the stored advertiser selection before signing. Use the package’s `ads_mcp.workspace.sign_claims(claims, key_bytes)` or the same wire algorithm in another language. Encode UTF-8 JSON as base64url without padding, HMAC-SHA256 sign that encoded string, and concatenate the encoded payload, a dot, and the lowercase hex signature. Use an independent random secret of at least 32 bytes. The receiving server allows a maximum remaining lifetime of 300 seconds.

```json
{
  "purpose": "ads_workspace",
  "actor_id": "daisy-user-17",
  "google_subject": "verified-google-subject",
  "workspace_id": "client-builder-a",
  "advertiser_id": "1234567890",
  "manager_id": "9876543210",
  "can_write": false,
  "exp": 0
}
```

Replace `exp` with a future Unix timestamp within five minutes. Omit `manager_id` for direct access. Send the result as `X-Daisy-Context` in the MCP client's request headers together with the client-managed MCP OAuth token. Do not cache this header across users, advertisers, or after expiration. An optional integer `max_daily_budget_micros` caps supported proposed budget creation and amount updates. It does not cap actual Google spend or check eligibility of an already existing budget during campaign launch.

The server checks the verified subject against this binding and restricts Google RPCs to that advertiser. Manager calls are restricted to account-picker discovery. Tools that accept local file paths cannot read or upload server files in shared mode. Global read-only mode removes write tools independently of signed claims.

## Review and execute a write

1. Call a mutation tool with `validate_only=true`, or use the read-only Search bundle validator. Show the returned proposal ID, advertiser and preview to the reviewer.
2. After the reviewer approves in Daisy, the reviewer service signs a separate short-lived payload with `purpose: "ads_review"`, verified `reviewer_id`, `workspace_id`, `advertiser_id`, `proposal_id`, the exact `checksum`, `decision: "approve"` or `"reject"`, and `exp`. Send it as `X-Daisy-Review` to `POST /daisy/review`. This route uses the separate review signing key. An agent's workspace signing key does not authorize review. The review service must enforce reviewer permissions.
3. Reissue the original validated arguments with `validate_only=false` and the checksum. The Daisy gateway signs a new workspace assertion for the original actor and Google subject, with `can_write: true` and the approved `proposal_id`. The server checks the advertiser, manager path, actor, Google subject, tool, checksum, and approval state before it claims the operation once.
4. Use `changes_get_operation_status` and `changes_verify_result` to read the outcome. Verification checks existence and available status of supported resource receipts. Verify other settings from the targeted read tools when needed. An unknown or interrupted execution needs readback or Google change history before a human authorizes another proposal. A process interruption may leave `EXECUTING` in the durable log; recover it through reconciliation and operational review.

## Deployment and validation

Use one MCP server with an owner-protected persistent SQLite volume for the operation database. SQLite serializes approval consumption for callers sharing that database. This package does not ship distributed operation storage or a Daisy UI. Configure OAuth persistence and token signing separately using the existing provider settings. Do not enable writes on independent replicas with separate operation stores. Review and tool audit records should be access-controlled and retained according to the team's client policy.

Verify browser consent and Google refresh on the actual deployed client. Test direct and manager-linked advertisers, two Daisy workspaces with different access, read-only permissions, and test-account validation before an approved paused creation. The included tests simulate Google API responses and verified OAuth identities. No production account is needed for them.
