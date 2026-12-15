"""Review and inspect shared advertiser operations."""

import re
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field, StringConstraints

from ads_mcp import change_store
from ads_mcp.tools._verified_queries import query
from ads_mcp.tools.marketing import READ, WRITE

changes = FastMCP("changes")
Proposal = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Page = Annotated[int, Field(ge=1, le=100)]

_VERIFY = {
    "campaign": "campaigns",
    "campaign_budget": "campaignBudgets",
    "ad_group": "adGroups",
    "ad_group_ad": "adGroupAds",
    "campaign_criterion": "campaignCriteria",
    "ad_group_criterion": "adGroupCriteria",
    "conversion_action": "conversionActions",
    "campaign_conversion_goal": "campaignConversionGoals",
}


@changes.tool(annotations=READ)
def get_proposal(proposal_id: Proposal) -> dict:
    """Read a proposal and its approval state within the current workspace."""
    return change_store.get_record(proposal_id)


@changes.tool(annotations=READ)
def list_pending(limit: Page = 25) -> dict:
    """List proposals awaiting a Daisy decision."""
    return {"pending": change_store.list_records(True, limit)}


@changes.tool(annotations=WRITE)
def cancel_proposal(
    proposal_id: Proposal, validate_only: bool = True, checksum: str | None = None
) -> dict:
    """Cancel the caller's own pending or approved proposal before execution. No Ads mutation."""
    if validate_only:
        return {
            "preview": "Cancel this unexecuted proposal",
            "proposal": change_store.get_record(proposal_id),
        }
    from hmac import compare_digest

    if not checksum or not compare_digest(
        checksum.encode(), change_store.get_record(proposal_id)["checksum"].encode()
    ):
        raise ToolError("Supply this proposal's checksum when cancelling.")
    return change_store.cancel(proposal_id)


@changes.tool(annotations=READ)
def get_operation_status(proposal_id: Proposal) -> dict:
    """Read execution state, result or need for reconciliation."""
    item = change_store.get_record(proposal_id)
    return {
        key: item[key]
        for key in ("id", "state", "tool", "result", "created", "reviewer")
    }


@changes.tool(annotations=READ)
def list_operation_history(limit: Page = 25) -> dict:
    """List recent workspace change records, decisions and execution outcomes."""
    return {"operations": change_store.list_records(False, limit)}


@changes.tool(annotations=READ)
def verify_result(proposal_id: Proposal) -> dict:
    """Read back supported resource names from a committed receipt. Reports existence or removal where observable, not full field parity."""
    operation = change_store.get_record(proposal_id)
    result = operation["result"]
    if (
        operation["state"] != "COMPLETED"
        or not isinstance(result, dict)
        or not result.get("results")
    ):
        raise ToolError(
            "No verifiable committed resource receipt. Inspect Google Ads before retrying."
        )
    customer = operation["advertiser"]
    items = []
    for item in result["results"]:
        if not isinstance(item, dict):
            continue
        kind = item.get("resource")
        name = item.get("resource_name") or ""
        collection = _VERIFY.get(kind)
        if not collection or not re.fullmatch(
            rf"customers/{customer}/{collection}/[A-Za-z0-9_~-]+", name
        ):
            items.append({"resource_name": name, "verification": "UNSUPPORTED_RECEIPT"})
            continue
        # Resources that Google exposes with a status can be observed after removal.
        fields = [f"{kind}.resource_name"]
        if kind != "campaign_conversion_goal":
            fields.append(f"{kind}.status")
        result_rows = query(
            customer, kind, fields, [f"{kind}.resource_name = '{name}'"], 1
        )["rows"]
        state = result_rows[0].get(f"{kind}.status") if result_rows else None
        if item.get("operation") == "REMOVE":
            verification = (
                "REMOVAL_OBSERVED" if state == "REMOVED" else "REMOVAL_UNCONFIRMED"
            )
        else:
            verification = (
                "VISIBLE"
                if result_rows and state != "REMOVED"
                else "RESOURCE_UNCONFIRMED"
            )
        items.append(
            {
                "resource_name": name,
                "verification": verification,
                "current_status": state,
            }
        )
    return {
        "proposal_id": proposal_id,
        "resources": items,
        "coverage": "resource existence and available status",
    }
