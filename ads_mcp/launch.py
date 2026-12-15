"""Local or OAuth HTTP launcher for the combined server."""

import os
from dotenv import load_dotenv


def main():
    path = os.getenv("GOOGLE_ADS_ENV_FILE")
    if path:
        load_dotenv(path, interpolate=False)
    pair = [
        bool(os.getenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_" + k)) for k in ("ID", "SECRET")
    ]
    if any(pair) and not all(pair):
        raise ValueError("Incomplete remote OAuth configuration")
    if all(pair):
        context = os.getenv("DAISY_MCP_CONTEXT_KEY", "")
        if len(context.encode()) < 32:
            raise ValueError(
                "Configure a strong DAISY_MCP_CONTEXT_KEY for this shared server"
            )
        if (
            not os.getenv("DAISY_MCP_OPERATION_DB")
            or os.getenv("DAISY_MCP_OPERATION_DB") == ":memory:"
        ):
            raise ValueError(
                "Configure durable DAISY_MCP_OPERATION_DB storage for this shared server"
            )
        if os.getenv("GOOGLE_ADS_ALLOW_WRITES") == "true":
            review = os.getenv("DAISY_MCP_REVIEW_KEY", "")
            if len(review.encode()) < 32 or review == context:
                raise ValueError(
                    "Configure an independent DAISY_MCP_REVIEW_KEY to enable shared writes"
                )
    from ads_mcp.server import run_server

    run_server()


if __name__ == "__main__":
    main()
