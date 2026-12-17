"""Preview and make narrow targeting changes to existing Search campaigns."""

from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from ads_mcp.tools._campaign_operations import create, remove, submit, update
from ads_mcp.tools._verified_queries import (
    Count,
    campaign_scope,
    complete,
    one,
    query,
    require_search,
)
from ads_mcp.tools.marketing import Id, READ, WRITE, account

targeting = FastMCP("targeting")
Ids = Annotated[list[Id], Field(max_length=100)]
Mode = Literal["ADD", "REPLACE"]
Kinds = Literal["LOCATION", "LANGUAGE", "USER_LIST"]
_PATHS = {
    "LOCATION": ("location", "geo_target_constant", "geoTargetConstants"),
    "LANGUAGE": ("language", "language_constant", "languageConstants"),
    "USER_LIST": ("user_list", "user_list", "userLists"),
}
_TARGET_RESTRICTIONS = "campaign.targeting_setting.target_restrictions"


def current(cid, campaign_id, kind):
    child, key, _ = _PATHS[kind]
    field = f"campaign_criterion.{child}.{key}"
    result = query(
        cid,
        "campaign_criterion",
        ["campaign_criterion.resource_name", "campaign_criterion.negative", field],
        [
            *campaign_scope(campaign_id),
            f"campaign_criterion.type = '{kind}'",
            "campaign_criterion.status != 'REMOVED'",
        ],
        500,
        "campaign_criterion.criterion_id",
    )
    return [
        (
            row[field].rsplit("/", 1)[-1],
            row["campaign_criterion.negative"],
            row["campaign_criterion.resource_name"],
        )
        for row in complete(result, "Targeting inventory")
    ]


def diff(cid, campaign_id, kind, mode, positive, negative=None):
    require_search(cid, campaign_id)
    existing = current(cid, campaign_id, kind)
    before = {(value, flag) for value, flag, _ in existing}
    requested = {(value, False) for value in positive} | {
        (value, True) for value in (negative or [])
    }
    if mode == "ADD":
        after = before | requested
    else:
        after = requested | (
            {item for item in before if item[1]} if negative is None else set()
        )
    if any((value, not flag) in after for value, flag in after):
        raise ToolError(
            "An ID cannot be both included and excluded. Use REPLACE to move it between lists."
        )
    dropped = [
        (value, flag, name)
        for value, flag, name in existing
        if (value, flag) not in after
    ]
    child, key, collection = _PATHS[kind]
    if kind == "USER_LIST":
        collection = f"customers/{cid}/{collection}"
    campaign = f"customers/{cid}/campaigns/{campaign_id}"
    proposed = [remove("campaign_criterion", name) for _, _, name in dropped]
    proposed.extend(
        create(
            "campaign_criterion",
            campaign=campaign,
            negative=flag,
            **{child: {key: f"{collection}/{value}"}},
        )
        for value, flag in sorted(after - before)
    )
    preview = {
        "kind": kind,
        "included_before": sorted(value for value, flag in before if not flag),
        "excluded_before": sorted(value for value, flag in before if flag),
        "included_after": sorted(value for value, flag in after if not flag),
        "excluded_after": sorted(value for value, flag in after if flag),
    }
    return preview, proposed


@targeting.tool(annotations=READ)
def get_campaign_settings(campaign_id: Id, customer_id: str | None = None) -> dict:
    """Read included and excluded Search locations, language IDs and location matching."""
    cid = account(customer_id)
    require_search(cid, campaign_id)
    match = one(
        query(
            cid,
            "campaign",
            [
                "campaign.geo_target_type_setting.positive_geo_target_type",
                "campaign.geo_target_type_setting.negative_geo_target_type",
            ],
            campaign_scope(campaign_id),
            1,
        ),
        "Location matching",
    )
    return {
        "location_criteria": current(cid, campaign_id, "LOCATION"),
        "language_criteria": current(cid, campaign_id, "LANGUAGE"),
        "matching": match,
    }


@targeting.tool(annotations=READ)
def preview_changes(
    campaign_id: Id,
    kind: Literal["LOCATION", "LANGUAGE"],
    included_ids: Ids,
    mode: Mode = "ADD",
    excluded_ids: Ids | None = None,
    customer_id: str | None = None,
) -> dict:
    """Preview location or language changes. ADD preserves existing criteria. REPLACE sets the complete selected list."""
    if kind == "LANGUAGE" and excluded_ids:
        raise ToolError("Language exclusion is not supported by this tool.")
    preview, _ = diff(
        account(customer_id), campaign_id, kind, mode, included_ids, excluded_ids
    )
    return preview


@targeting.tool(annotations=WRITE)
def update_campaign_locations(
    campaign_id: Id,
    included_ids: Ids,
    excluded_ids: Ids | None = None,
    mode: Mode = "ADD",
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose location additions or an exact replacement including exclusions. Empty replacement removes explicit included locations. Omitted exclusions stay in place."""
    cid = account(customer_id)
    _, ops = diff(cid, campaign_id, "LOCATION", mode, included_ids, excluded_ids)
    return submit(cid, ops, validate_only, checksum)


@targeting.tool(annotations=WRITE)
def update_campaign_languages(
    campaign_id: Id,
    language_ids: Ids,
    mode: Mode = "ADD",
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose language additions or replacement. Empty replacement removes explicit language criteria."""
    cid = account(customer_id)
    _, ops = diff(cid, campaign_id, "LANGUAGE", mode, language_ids)
    return submit(cid, ops, validate_only, checksum)


@targeting.tool(annotations=READ)
def list_audience_segments(customer_id: str | None = None, limit: Count = 200) -> dict:
    """List eligible Search user lists available to this advertiser. Does not enumerate individual members."""
    return query(
        account(customer_id),
        "user_list",
        [
            "user_list.id",
            "user_list.name",
            "user_list.type",
            "user_list.membership_status",
            "user_list.eligible_for_search",
        ],
        ["user_list.eligible_for_search = TRUE"],
        limit,
        "user_list.id",
    )


def restrictions(cid, campaign_id):
    row = one(
        query(cid, "campaign", [_TARGET_RESTRICTIONS], campaign_scope(campaign_id), 1),
        "Audience settings",
    )
    # Repeated messages come back with numeric enums; report names instead.
    return [
        {
            **item,
            "targeting_dimension": _dimension_name(item.get("targeting_dimension")),
        }
        for item in row[_TARGET_RESTRICTIONS] or []
    ]


def _dimension_name(value):
    from google.ads.googleads.v26.enums.types.targeting_dimension import (
        TargetingDimensionEnum,
    )

    if isinstance(value, int):
        try:
            return TargetingDimensionEnum.TargetingDimension(value).name
        except ValueError:
            return value
    return value


@targeting.tool(annotations=READ)
def get_audience_settings(campaign_id: Id, customer_id: str | None = None) -> dict:
    """Read campaign-level Search user lists, exclusions and explicit observation or targeting settings."""
    cid = account(customer_id)
    require_search(cid, campaign_id)
    return {
        "user_list_criteria": current(cid, campaign_id, "USER_LIST"),
        "target_restrictions": restrictions(cid, campaign_id),
        "scope": "Campaign-level user lists. Ad group criteria and other audience types are separate.",
    }


@targeting.tool(annotations=WRITE)
def update_audience_targeting(
    campaign_id: Id,
    user_list_ids: Ids,
    mode: Mode = "ADD",
    excluded_ids: Ids | None = None,
    application: Literal["OBSERVATION", "TARGETING"] | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose campaign-level Search user list changes, optionally setting observation or targeting. Other targeting restrictions are preserved."""
    cid = account(customer_id)
    preview, ops = diff(
        cid, campaign_id, "USER_LIST", mode, user_list_ids, excluded_ids
    )
    if application:
        if application == "TARGETING" and not preview["included_after"]:
            raise ToolError(
                "TARGETING needs at least one positive user list in this operation's resulting scope."
            )
        current_settings = restrictions(cid, campaign_id)
        normalized = []
        for setting in current_settings:
            dimension = setting["targeting_dimension"]
            if isinstance(dimension, int):
                from google.ads.googleads.v26.enums.types.targeting_dimension import (
                    TargetingDimensionEnum,
                )

                dimension = TargetingDimensionEnum.TargetingDimension(dimension).name
            normalized.append(
                {
                    "targeting_dimension": dimension,
                    "bid_only": bool(setting.get("bid_only", False)),
                }
            )
        desired = {
            "targeting_dimension": "AUDIENCE",
            "bid_only": application == "OBSERVATION",
        }
        for item in normalized:
            if item["targeting_dimension"] == "AUDIENCE":
                item.update(desired)
                break
        else:
            normalized.append(desired)
        ops.append(
            update(
                "campaign",
                f"customers/{cid}/campaigns/{campaign_id}",
                {"targeting_setting": {"target_restrictions": normalized}},
                [_TARGET_RESTRICTIONS.removeprefix("campaign.")],
            )
        )
    return submit(cid, ops, validate_only, checksum)
