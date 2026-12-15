"""Workspace-scoped Google Ads account discovery."""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server import dependencies

from ads_mcp.tools._verified_queries import Count, query, one
from ads_mcp.tools.marketing import READ, Id, account
from ads_mcp.workspace import ACTIVE, check_customer

accounts = FastMCP("account")


@accounts.tool(annotations=READ)
def get_connection_status() -> dict:
    """Report the signed workspace binding and OAuth context without revealing tokens."""
    scope = ACTIVE.get()
    verified = dependencies.get_access_token()
    return {
        "mode": "shared_oauth" if scope else "local",
        "oauth_present": verified is not None,
        "workspace_id": scope.workspace_id if scope else None,
        "google_subject": (
            scope.google_subject if scope and not scope.advertiser_id else None
        ),
        "advertiser_id": scope.advertiser_id if scope else None,
        "manager_id": scope.manager_id if scope else None,
        "agent_write_allowed": scope.can_write if scope else None,
    }


@accounts.tool(annotations=READ)
def list_manager_advertisers(manager_id: Id, limit: Count = 200) -> dict:
    """List enabled advertisers visible through the authorized manager path. Use returned advertiser IDs for explicit workspace bindings."""
    scope = ACTIVE.get()
    if scope is not None and scope.advertiser_id is not None:
        raise ToolError(
            "Manager discovery requires an account-picker context from Daisy."
        )
    check_customer(manager_id, manager_discovery=True)
    if len(manager_id) != 10:
        raise ToolError("Provide a ten-digit manager ID.")
    return query(
        manager_id,
        "customer_client",
        [
            "customer_client.id",
            "customer_client.descriptive_name",
            "customer_client.currency_code",
            "customer_client.time_zone",
            "customer_client.level",
        ],
        ["customer_client.manager = FALSE", "customer_client.status = 'ENABLED'"],
        limit,
        "customer_client.id",
    )


@accounts.tool(annotations=READ)
def get_advertiser_details(customer_id: str | None = None) -> dict:
    """Read the billing currency, account time zone, name and advertiser ID through the signed manager path."""
    cid = account(customer_id)
    row = one(
        query(
            cid,
            "customer",
            [
                "customer.id",
                "customer.descriptive_name",
                "customer.currency_code",
                "customer.time_zone",
                "customer.manager",
                "customer.test_account",
            ],
            limit=1,
        ),
        "Advertiser",
    )
    if row["customer.manager"]:
        raise ToolError("Select a client advertiser under the manager account.")
    scope = ACTIVE.get()
    return {
        "customer_id": cid,
        "manager_id": scope.manager_id if scope else None,
        "advertiser": row,
    }
