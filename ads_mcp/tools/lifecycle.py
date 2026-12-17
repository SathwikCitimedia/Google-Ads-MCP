"""Readiness and coordinated status changes for standard Search campaigns."""

from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from ads_mcp.tools._campaign_operations import submit, update
from ads_mcp.tools._verified_queries import (
    campaign_scope,
    complete,
    one,
    query,
    require_search,
)
from ads_mcp.tools.conversions import goal_view
from ads_mcp.tools.marketing import Id, READ, WRITE, account
from ads_mcp.tools.reporting import CAMPAIGN_HEALTH, policy
from ads_mcp.tools.targeting import current

lifecycle = FastMCP("lifecycle")


def entities(cid, campaign_id):
    scope = campaign_scope(campaign_id)
    groups = complete(
        query(
            cid,
            "ad_group",
            ["ad_group.id", "ad_group.status"],
            [*scope, "ad_group.status != 'REMOVED'"],
            500,
        ),
        "Ad groups",
    )
    ads = complete(policy(cid, campaign_id, 1000), "Ads")
    # GAQL still returns ads whose ad group was removed; those can never serve.
    live_groups = {str(row["ad_group.id"]) for row in groups}
    ads = [ad for ad in ads if str(ad["ad_group.id"]) in live_groups]
    return groups, ads


@lifecycle.tool(annotations=READ)
def validate_launch_readiness(campaign_id: Id, customer_id: str | None = None) -> dict:
    """Review visible Search launch blockers, budget, locations, goals and ad policy. Does not enable ads or guarantee delivery."""
    cid = account(customer_id)
    require_search(cid, campaign_id)
    campaign = one(
        query(cid, "campaign", CAMPAIGN_HEALTH, campaign_scope(campaign_id), 1),
        "Campaign",
    )
    groups, ads = entities(cid, campaign_id)
    config, goals = goal_view(cid, campaign_id, 200)
    locations = current(cid, campaign_id, "LOCATION")
    blockers = []
    cautions = []
    if not groups or not ads:
        blockers.append("NO_AD_GROUP_OR_AD")
    approved = [
        ad
        for ad in ads
        if ad["ad_group_ad.policy_summary.approval_status"]
        in ("APPROVED", "APPROVED_LIMITED")
    ]
    if not approved:
        blockers.append("NO_APPROVED_AD_OBSERVED")
    if not campaign["campaign_budget.amount_micros"]:
        blockers.append("NO_POSITIVE_DAILY_BUDGET_OBSERVED")
    if not any(not negative for _, negative, _ in locations):
        cautions.append("NO_EXPLICIT_POSITIVE_LOCATION")
    if campaign["campaign_budget.explicitly_shared"]:
        cautions.append("SHARED_BUDGET")
    if (
        goals["truncated"]
        or config["conversion_goal_campaign_config.custom_conversion_goal"]
        or not any(row["campaign_conversion_goal.biddable"] for row in goals["rows"])
    ):
        cautions.append("CONVERSION_GOALS_NEED_REVIEW")
    return {
        "campaign": campaign,
        "ad_groups": len(groups),
        "ads": len(ads),
        "approved_ads": len(approved),
        "locations": locations,
        "blockers": blockers,
        "cautions": cautions,
    }


class AdTarget(BaseModel):
    ad_group_id: Id
    ad_id: Id


@lifecycle.tool(annotations=WRITE)
def propose_status_bundle(
    campaign_id: Id,
    status: Literal["ENABLED", "PAUSED"],
    ad_group_ids: Annotated[list[Id], Field(max_length=100)] | None = None,
    ads: Annotated[list[AdTarget], Field(max_length=200)] | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Validate or execute approved campaign, group and ad status changes. Enabling uses an explicit list of intended serving groups and ads."""
    cid = account(customer_id)
    require_search(cid, campaign_id)
    groups, current_ads = entities(cid, campaign_id)
    group_map = {str(item["ad_group.id"]): item["ad_group.status"] for item in groups}
    ad_map = {
        (str(item["ad_group.id"]), str(item["ad_group_ad.ad.id"])): item
        for item in current_ads
    }
    picks = set(ad_group_ids or [])
    picked_ads = {(ad.ad_group_id, ad.ad_id) for ad in (ads or [])}
    if picks - group_map.keys() or picked_ads - ad_map.keys():
        raise ToolError("A selected ad group or ad does not belong to this campaign.")
    if status == "ENABLED":
        if not picks or not picked_ads or {group for group, _ in picked_ads} != picks:
            raise ToolError(
                "Select eligible ads for every ad group you intend to enable."
            )
        if any(
            ad_map[pair]["ad_group_ad.policy_summary.approval_status"]
            not in ("APPROVED", "APPROVED_LIMITED")
            for pair in picked_ads
        ):
            raise ToolError("Selected ads must have an eligible approval status.")
        if {
            group for group, state in group_map.items() if state == "ENABLED"
        } - picks or {
            pair
            for pair, item in ad_map.items()
            if pair[0] in picks and item["ad_group_ad.status"] == "ENABLED"
        } - picked_ads:
            raise ToolError(
                "Other enabled groups or ads could serve. Include them explicitly or pause them before this launch."
            )
    updates = [
        update(
            "campaign", f"customers/{cid}/campaigns/{campaign_id}", {"status": status}
        )
    ]
    updates.extend(
        update("ad_group", f"customers/{cid}/adGroups/{group}", {"status": status})
        for group in sorted(picks)
    )
    updates.extend(
        update(
            "ad_group_ad",
            f"customers/{cid}/adGroupAds/{group}~{ad}",
            {"status": status},
        )
        for group, ad in sorted(picked_ads)
    )
    return submit(cid, updates, validate_only, checksum)
