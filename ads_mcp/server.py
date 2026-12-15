# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Entry point for the MCP server."""

import os

from fastmcp.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

# Unified fork: avoid an unrelated package update request at MCP startup.
os.environ.setdefault("FASTMCP_SHOW_SERVER_BANNER", "false")

from ads_mcp.coordinator import mcp

# The following imports are necessary to register the resources with the `mcp`
# object, even though they are not directly used in this file.
# Tools are loaded dynamically via reflection in coordinator.py.
# The `# noqa: F401` comment tells the linter to ignore the "unused import"
# warning.
from ads_mcp.resources import (
    discovery,
    metrics,
    release_notes,
    segments,
)  # noqa: F401


@mcp.custom_route("/daisy/review", methods=["POST"])
async def review_change(request: Request):
    """Called by the trusted Daisy review service after a human decision."""
    from ads_mcp.change_store import review
    from ads_mcp.workspace import Review, shared_mode, verify_claims

    if not shared_mode():
        return JSONResponse({"error": "Shared deployment required."}, status_code=404)
    try:
        claims = verify_claims(
            request.headers.get("x-daisy-review"),
            "DAISY_MCP_REVIEW_KEY",
            Review,
            "ads_review",
        )
    except ToolError:
        return JSONResponse(
            {"error": "Invalid or expired review authorization."}, status_code=401
        )
    try:
        return JSONResponse(review(claims))
    except ToolError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)


def run_server() -> None:
    _CLIENT_ID = os.environ.get("GOOGLE_ADS_MCP_OAUTH_CLIENT_ID")
    _CLIENT_SECRET = os.environ.get("GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET")
    port = int(os.environ.get("PORT", "8080"))

    if _CLIENT_ID and _CLIENT_SECRET:
        mcp.run(
            transport="streamable-http",
            port=port,
            host="0.0.0.0",
            uvicorn_config={"access_log": False},
        )
    else:
        mcp.run()


if __name__ == "__main__":
    run_server()
