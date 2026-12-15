"""Inspect conversion measurements and propose explicit website goal changes."""

from typing import Annotated, Literal
from pydantic import BaseModel, Field
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from google.ads.googleads.v26.enums.types.conversion_action_category import (
    ConversionActionCategoryEnum,
)
from google.ads.googleads.v26.enums.types.conversion_origin import ConversionOriginEnum

from ads_mcp.tools._campaign_models import Name
from ads_mcp.tools._campaign_operations import create, submit, update
from ads_mcp.tools._verified_queries import (
    Count,
    Period,
    campaign_scope,
    complete,
    one,
    query,
    require_search,
)
from ads_mcp.tools.marketing import Id, READ, WRITE, account

conversions = FastMCP("conversions")
ACTIONS = [
    "conversion_action.id",
    "conversion_action.name",
    "conversion_action.status",
    "conversion_action.type",
    "conversion_action.category",
    "conversion_action.origin",
    "conversion_action.primary_for_goal",
    "conversion_action.owner_customer",
    "conversion_action.counting_type",
]
GOALS = [
    "campaign_conversion_goal.resource_name",
    "campaign_conversion_goal.category",
    "campaign_conversion_goal.origin",
    "campaign_conversion_goal.biddable",
]
CONFIG = [
    "conversion_goal_campaign_config.goal_config_level",
    "conversion_goal_campaign_config.custom_conversion_goal",
]


def checked_enum(value, enum, field):
    if value not in enum.__members__ or value in ("UNKNOWN", "UNSPECIFIED"):
        raise ToolError(f"Unsupported {field}.")
    return value


def actions(cid, limit):
    return query(
        cid,
        "conversion_action",
        ACTIONS,
        ["conversion_action.status != 'REMOVED'"],
        limit,
        "conversion_action.id",
    )


def goal_view(cid, campaign_id, limit):
    scope = campaign_scope(campaign_id)
    config = one(
        query(cid, "conversion_goal_campaign_config", CONFIG, scope, 1),
        "Campaign goal configuration",
    )
    return config, query(cid, "campaign_conversion_goal", GOALS, scope, limit)


def performance(cid, period, campaign_id, limit):
    return query(
        cid,
        "campaign",
        [
            "campaign.id",
            "segments.conversion_action",
            "segments.conversion_action_name",
            "metrics.conversions",
            "metrics.all_conversions",
            "metrics.conversions_value",
        ],
        [*campaign_scope(campaign_id), period.where()],
        limit,
        "metrics.all_conversions DESC",
    )


@conversions.tool(annotations=READ)
def list_actions(customer_id: str | None = None, limit: Count = 200) -> dict:
    """List conversion actions visible to the advertiser, including owner, category and primary status."""
    return actions(account(customer_id), limit)


@conversions.tool(annotations=READ)
def get_campaign_goals(
    campaign_id: Id, customer_id: str | None = None, limit: Count = 100
) -> dict:
    """Show campaign conversion configuration and category/origin biddability."""
    config, goals = goal_view(account(customer_id), campaign_id, limit)
    return {"configuration": config, **goals}


@conversions.tool(annotations=READ)
def get_performance_by_action(
    period: Period,
    campaign_id: Id | None = None,
    customer_id: str | None = None,
    limit: Count = 200,
) -> dict:
    """Report attributed conversions and values by action. No results can be attributed for an action with zero volume."""
    return performance(account(customer_id), period, campaign_id, limit)


@conversions.tool(annotations=READ)
def audit_tracking(
    campaign_id: Id, period: Period, customer_id: str | None = None, limit: Count = 200
) -> dict:
    """Audit Google Ads goal configuration and attributed activity. Zero activity cannot establish a broken website tag."""
    cid = account(customer_id)
    config, goals = goal_view(cid, campaign_id, limit)
    inventory = actions(cid, limit)
    activity = performance(cid, period, campaign_id, limit)
    eligible = {
        (
            goal["campaign_conversion_goal.category"],
            goal["campaign_conversion_goal.origin"],
        )
        for goal in goals["rows"]
        if goal["campaign_conversion_goal.biddable"]
    }
    flags = []
    if any(result["truncated"] for result in (goals, inventory, activity)):
        flags.append("PARTIAL_DATA")
    if config["conversion_goal_campaign_config.custom_conversion_goal"]:
        flags.append("CUSTOM_GOAL_REQUIRES_REVIEW")
    elif not eligible:
        flags.append("NO_BIDDABLE_GOALS_OBSERVED")
    elif not any(
        action["conversion_action.status"] == "ENABLED"
        and action["conversion_action.primary_for_goal"]
        and (action["conversion_action.category"], action["conversion_action.origin"])
        in eligible
        for action in inventory["rows"]
    ):
        flags.append("NO_ENABLED_PRIMARY_ACTION_OBSERVED_IN_BIDDABLE_GOALS")
    if not any(row["metrics.all_conversions"] for row in activity["rows"]):
        flags.append("NO_ATTRIBUTED_ACTIVITY_OBSERVED")
    return {
        "flags": flags,
        "configuration": config,
        "goals": goals,
        "actions": inventory,
        "attributed_activity": activity,
        "scope": "Google Ads observation only. Check tag firing and conversion delay separately.",
    }


@conversions.tool(annotations=WRITE)
def create_action(
    name: Name,
    category: str,
    primary_for_goal: bool = False,
    counting_type: Literal["ONE_PER_CLICK", "MANY_PER_CLICK"] = "ONE_PER_CLICK",
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose creating a website conversion action in the selected conversion-owning account. Tag installation is separate."""
    cid = account(customer_id)
    checked_enum(
        category,
        ConversionActionCategoryEnum.ConversionActionCategory,
        "conversion category",
    )
    addition = create(
        "conversion_action",
        type_="WEBPAGE",
        name=name,
        category=category,
        status="ENABLED",
        primary_for_goal=primary_for_goal,
        counting_type=counting_type,
    )
    return submit(cid, [addition], validate_only, checksum)


@conversions.tool(annotations=WRITE)
def update_action(
    action_id: Id,
    name: Name | None = None,
    primary_for_goal: bool | None = None,
    status: Literal["ENABLED", "HIDDEN"] | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose an account-wide action update. Primary/status changes can affect multiple campaigns."""
    cid = account(customer_id)
    fields = {
        key: value
        for key, value in {
            "name": name,
            "primary_for_goal": primary_for_goal,
            "status": status,
        }.items()
        if value is not None
    }
    if not fields:
        raise ToolError("Supply a change to the conversion action.")
    return submit(
        cid,
        [
            update(
                "conversion_action",
                f"customers/{cid}/conversionActions/{action_id}",
                fields,
            )
        ],
        validate_only,
        checksum,
    )


class GoalChange(BaseModel):
    category: str
    origin: str
    biddable: bool


@conversions.tool(annotations=WRITE)
def update_campaign_goals(
    campaign_id: Id,
    goals: Annotated[list[GoalChange], Field(min_length=1, max_length=25)],
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose explicitly scoped category/origin edits. Google switches affected campaigns to campaign-specific goals. Custom goal assignments are excluded."""
    cid = account(customer_id)
    require_search(cid, campaign_id)
    config, result = goal_view(cid, campaign_id, 200)
    if config["conversion_goal_campaign_config.custom_conversion_goal"]:
        raise ToolError(
            "Review the existing custom conversion goal in Google Ads before changing goals."
        )
    current = {
        (
            row["campaign_conversion_goal.category"],
            row["campaign_conversion_goal.origin"],
        ): row
        for row in complete(result, "Campaign goals")
    }
    keys = set()
    updates = []
    for goal in goals:
        key = (
            checked_enum(
                goal.category,
                ConversionActionCategoryEnum.ConversionActionCategory,
                "conversion category",
            ),
            checked_enum(
                goal.origin, ConversionOriginEnum.ConversionOrigin, "conversion origin"
            ),
        )
        if key in keys or key not in current:
            raise ToolError("Each campaign goal must exist and be supplied only once.")
        keys.add(key)
        row = current[key]
        if row["campaign_conversion_goal.biddable"] != goal.biddable:
            updates.append(
                update(
                    "campaign_conversion_goal",
                    row["campaign_conversion_goal.resource_name"],
                    {"biddable": goal.biddable},
                )
            )
    return submit(cid, updates, validate_only, checksum)
