# Unified Google Ads MCP v0.3.0

This package extends the v0.2.0 source and keeps its existing tool names and schemas. It includes 79 tool definitions, of which 48 are available with Ads writes disabled. Shared HTTP calls use dynamic Google OAuth and a short-lived workspace assertion signed by the Daisy backend. The archive contains source, an installable wheel, test fixtures, and the original ten marketing skills.

Start with [Shared workspace integration](docs/shared-workspace.md) for the Daisy gateway and review endpoint, [the tool catalog](docs/v0.3-tools.md) for the new 33 tools, and [verification results](CHECKS.md) for what has been exercised.

## Developer checks

Use Python 3.12. After creating and activating a virtual environment, run:

```sh
python -m pip install -e ".[firestore]" pytest
python -m pytest -q
python tests/mock_agent_workflow_test.py
```

The test script uses the installed MCP over STDIO and simulates Google Ads. Its output is a JSON trace. For shared integration tests, use the mocked Google subject and signed request scenarios in `tests/enterprise_tools_test.py`. The production path uses Streamable HTTP and per-user OAuth. Keep the shared server read-only during initial real account checks and use a separate test advertiser for an approved write.

## Deployment responsibility

Daisy must provide its Google connection handshake, workspace/account selection, reviewer UI, and signing credentials on its server side. These integration points are described in the contract. No Daisy backend source, Google account access or deployment is included. The operation store is SQLite on a durable volume for a single-server deployment. A horizontally scaled deployment needs a shared transactional operation store before writes are enabled.
