"""Exercise the installed shared HTTP authorization path with simulated OAuth identities."""

import asyncio
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx2


def test_installed_http_workspace_session(tmp_path):
    environment = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GOOGLE_", "DAISY_", "FASTMCP_"))
    }
    environment.update(
        {
            "GOOGLE_ADS_MCP_OAUTH_CLIENT_ID": "offline-web-client",
            "GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET": "offline-secret",
            "GOOGLE_ADS_MCP_BASE_URL": "https://mcp.example.test",
            "GOOGLE_ADS_ALLOW_WRITES": "false",
            "DAISY_MCP_OPERATION_DB": str(tmp_path / "changes.sqlite"),
            "DAISY_MCP_CONTEXT_KEY": "offline-context-signing-key-only-123456",
        }
    )
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve())],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def exercise_http():
    from fastmcp.server.auth import AccessToken
    from ads_mcp.server import mcp
    from ads_mcp.workspace import sign_claims

    scopes = mcp.auth.required_scopes

    async def verify_offline(token):
        if token in ("offline-A", "offline-B"):
            return AccessToken(
                token=token,
                client_id="offline-client",
                subject="google-" + token[-1],
                scopes=scopes,
            )
        return None

    mcp.auth.load_access_token = verify_offline
    app = mcp.http_app(stateless_http=True, json_response=True)
    headers = {
        "accept": "application/json, text/event-stream",
        "mcp-protocol-version": "2025-11-25",
    }
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="https://mcp.example.test",
            headers=headers,
        ) as client:
            data = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "account_get_connection_status",
                    "arguments": {},
                },
            }
            assert (
                await client.get("/.well-known/oauth-authorization-server")
            ).status_code == 200
            assert (await client.post("/mcp", json=data)).status_code == 401
            state = {
                "purpose": "ads_workspace",
                "actor_id": "actor-A",
                "google_subject": "google-A",
                "workspace_id": "workspace-A",
                "advertiser_id": "1234567890",
                "exp": int(time.time()) + 120,
            }
            token = sign_claims(state, os.environ["DAISY_MCP_CONTEXT_KEY"].encode())

            async def advertised(bearer, assertion=None):
                auth = {"authorization": f"Bearer {bearer}"}
                if assertion:
                    auth["x-daisy-context"] = assertion
                response = await client.post("/mcp", json=data, headers=auth)
                assert response.status_code == 200, (
                    response.status_code,
                    response.text,
                )
                return response.json()["result"]

            assert (await advertised("offline-A"))["isError"]
            assert (await advertised("offline-B", token))["isError"]
            valid = await advertised("offline-A", token)
            assert not valid.get("isError", False), valid
            assert valid["structuredContent"]["advertiser_id"] == "1234567890"
            denied = await client.post("/daisy/review")
            assert denied.status_code == 401


if __name__ == "__main__":
    asyncio.run(exercise_http())
