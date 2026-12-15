# Verification

## v0.3.0 release checks

- 247 tests passed and one optional Gemini test was skipped. Google Ads API calls were mocked using actual v26 request/response types. All 33 new tool handlers were exercised, and the original 46 tool definitions matched the v0.2.0 release schema fixture.
- The installed wheel served shared HTTP with simulated OAuth identities. Discovery worked, unauthenticated calls were rejected, the wrong Google subject could not use another workspace assertion, and a matching signed context returned the bound advertiser.
- Review tests rejected missing approval, changed payloads, cross-workspace commits, disabled write claims, budget over-ceiling requests, and repeated use. Concurrent callers claimed one approved operation once. A simulated Google timeout produced an unknown state and the retry never issued another RPC.
- The standalone mock agent discovered 79 tools, made 17 calls including one expected rejection, and read back eight simulated resources with the campaign, ad group and ad paused. See [the trace](docs/mock-agent-trace.json).
- All ten marketing skills were checked for valid YAML frontmatter, exact MCP tool references, and account and approval instructions. The external Gemini tool-selection test requires its model API key. Structured offline tests do not establish how a live model interprets every skill.
- The dependency checker found no conflicts. Live Google consent and refresh, live Google Ads API responses, and the real Daisy gateway and reviewer UI remain unverified. This release is suitable for code review and offline integration testing. Configure and verify those live paths before enabling production writes.

Python 3.12, google-ads 35.2.0 (v26 request types), fastmcp 4.2.9, mcp 2.3.0. Tested with the optional Firestore dependencies installed. No live Google Ads credentials were used.

The suite includes upstream tests and new tests covering discovery, report fields, filters, local credential loading, remote isolation, mocked consent, negative keyword delegation, paused RSA creation, field masks, removal operations and checksum failures on changed accounts or amounts. SDK protobufs were real. Google Ads RPCs were mocked. The full tool-list fixture reflects this fork. A clean child process rejected the budget tool in read-only mode.

## Search campaign creation release 0.2.0

The full suite passed 201 tests. The optional Gemini tool-selection test was skipped because GEMINI_API_KEY was unset. The campaign creation tests call all twelve new tools through MCP using real Google Ads v26 request types and mocked network responses. Coverage includes bundle structure, paused statuses, field masks, invalid inputs, changed proposals, schedule replacement, duplication, uncertain commits, receipts and the validate-only path.

The installed wheel was started outside the source directory in both modes. With writes disabled it exposed 23 tools, including campaign validation. With writes enabled it exposed 46 tools, including all twelve campaign creation tools. Both rejected a malformed bundle. The 34 pre-existing tool schemas were compared with the v0.1.0 release and matched exactly. No live advertiser credentials were used. Follow the [live account verification steps](docs/campaign-creation.md#copy-scope-and-limits) before enabling this release for real campaign changes.

## Keyword Planning release 0.1.0

The updated suite passed 178 tests with one optional Gemini test skipped. New checks cover every planning tool, the four discovery seed modes, cursor handling, missing metrics, passed-through forecast fields, negative list coverage, auditing and per-advertiser call pacing. The installed wheel exposed 22 tools in read-only mode and 34 with writes enabled. All ten planning tools were available in each mode. A client called the duplicate checker in both modes. The credential-backed checks are in [Keyword research and planning](docs/keyword-planning.md).

## Previous merge verification

```
...................................................................s.... [ 42%]
........................................................................ [ 85%]
........................                                                 [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/smoke/llm_test.py:37: GEMINI_API_KEY not set
167 passed, 1 skipped in 21.65s
wheel tools 12 resources 4
wheel tools 24 resources 4
pip check: No broken requirements found.
```

The wheel was installed and launched through its console entry point outside the project directory in both modes. The skipped test exercises Gemini selection of tools. Docker, live browser consent, deployed HTTP OAuth, server-side GAQL compatibility and real account changes remain unverified.

## Test-account acceptance

1. Connect test credentials. Verify list_accounts and the advertiser ID in a small report against the Google Ads UI.
2. Check all seven reports using a test advertiser. Confirm dates, currency micros and row counts.
3. Enable writes only in a test deployment. Propose a pause on a test campaign. Confirm PROPOSED and unchanged account state. Verify a wrong checksum fails.
4. Only after approval, commit the exact test change, verify with an independent read, then restore the prior status if appropriate. Check shared budget scope before any budget test. Never test removal on production data.
