"""MCP tools to validate, build and maintain Search campaigns."""

import json
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from ads_mcp.tools._campaign_models import (
    PoliticalStatus,
    AdGroupDraft,
    Bidding,
    CampaignBundle,
    CampaignChanges,
    Name,
    Schedule,
    ScheduleWindow,
    SearchCampaign,
    check_keywords,
    check_schedule,
)
from ads_mcp.tools._campaign_operations import (
    budget_change,
    bundle_changes,
    campaign_criteria,
    create,
    keyword_changes,
    remove,
    schedule_change,
    submit,
    update,
)
from ads_mcp.tools._campaign_clone import copy_source
from ads_mcp.tools.keyword_planning import Keyword, read_query
from ads_mcp.tools.marketing import Amount, Id, READ, Status, WRITE, account

creation = FastMCP("campaign_creation")


@creation.tool(annotations=WRITE)
def create_campaign_budget(
    name: Name,
    daily_budget_micros: Amount,
    explicitly_shared: bool = False,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose an average daily budget in the advertiser's currency micros. Creating a budget does not start ads."""
    return submit(
        account(customer_id),
        [budget_change(name, daily_budget_micros, explicitly_shared)],
        validate_only,
        checksum,
    )


@creation.tool(annotations=WRITE)
def create_search_campaign(
    campaign: SearchCampaign,
    budget_id: Id,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a paused Search campaign linked to an existing budget, including its locations, languages, schedule and campaign negatives."""
    cid = account(customer_id)
    name = f"customers/{cid}/campaigns/-1"
    budget = f"customers/{cid}/campaignBudgets/{budget_id}"
    changes = [
        create("campaign", resource_name=name, **campaign.to_google(cid, budget)),
        *campaign_criteria(name, campaign),
    ]
    return submit(cid, changes, validate_only, checksum)


@creation.tool(annotations=WRITE)
def create_ad_group(
    campaign_id: Id,
    ad_group: AdGroupDraft,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a paused Search Standard ad group, optionally with keywords, negatives and paused responsive search ads."""
    cid = account(customer_id)
    name = f"customers/{cid}/adGroups/-1"
    changes = [
        create(
            "ad_group",
            resource_name=name,
            **ad_group.to_google(f"customers/{cid}/campaigns/{campaign_id}"),
        )
    ]
    changes.extend(keyword_changes(name, ad_group.keywords))
    changes.extend(keyword_changes(name, ad_group.negative_keywords, negative=True))
    changes.extend(create("ad_group_ad", **ad.to_google(name)) for ad in ad_group.ads)
    return submit(cid, changes, validate_only, checksum)


@creation.tool(annotations=WRITE)
def add_keywords(
    ad_group_id: Id,
    keywords: Annotated[list[Keyword], Field(min_length=1, max_length=200)],
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose positive keywords for an existing ad group. Keywords can begin serving if the campaign and ad group are active."""
    cid = account(customer_id)
    check_keywords(keywords)
    return submit(
        cid,
        keyword_changes(f"customers/{cid}/adGroups/{ad_group_id}", keywords),
        validate_only,
        checksum,
    )


@creation.tool(annotations=WRITE)
def update_campaign(
    campaign_id: Id,
    changes: CampaignChanges,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose changes to campaign name, end date, network, location matching or linked budget. Specify only intended changes."""
    cid = account(customer_id)
    fields = {}
    mask = []
    if changes.name is not None:
        fields["name"] = changes.name
        mask.append("name")
    if changes.end_date is not None:
        fields["end_date_time"] = f"{changes.end_date} 23:59:59"
        mask.append("end_date_time")
    elif changes.clear_end_date:
        # Clearing means naming the field in the mask while leaving it unset;
        # an explicit empty string is not a valid date-time.
        mask.append("end_date_time")
    if changes.search_partners is not None:
        fields["network_settings"] = {"target_search_network": changes.search_partners}
        mask.append("network_settings.target_search_network")
    if changes.positive_geo_target_type is not None:
        fields["geo_target_type_setting"] = {
            "positive_geo_target_type": changes.positive_geo_target_type
        }
        mask.append("geo_target_type_setting.positive_geo_target_type")
    if changes.budget_id is not None:
        fields["campaign_budget"] = (
            f"customers/{cid}/campaignBudgets/{changes.budget_id}"
        )
        mask.append("campaign_budget")
    if not mask:
        raise ToolError("Provide at least one campaign field to update.")
    return submit(
        cid,
        [update("campaign", f"customers/{cid}/campaigns/{campaign_id}", fields, mask)],
        validate_only,
        checksum,
    )


@creation.tool(annotations=WRITE)
def update_ad_group(
    ad_group_id: Id,
    name: Name | None = None,
    cpc_bid_micros: Amount | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a new ad group name or default CPC bid. Manual CPC bidding must permit a bid change."""
    cid = account(customer_id)
    fields = {
        key: value
        for key, value in (("name", name), ("cpc_bid_micros", cpc_bid_micros))
        if value is not None
    }
    if not fields:
        raise ToolError("Provide a new name or CPC bid.")
    return submit(
        cid,
        [update("ad_group", f"customers/{cid}/adGroups/{ad_group_id}", fields)],
        validate_only,
        checksum,
    )


@creation.tool(annotations=WRITE)
def update_ad_status(
    ad_group_id: Id,
    ad_id: Id,
    status: Status,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose enabling, pausing or permanently removing an ad. Enabling can affect serving in an enabled campaign and ad group."""
    cid = account(customer_id)
    ad = f"customers/{cid}/adGroupAds/{ad_group_id}~{ad_id}"
    change = (
        remove("ad_group_ad", ad)
        if status == "REMOVED"
        else update("ad_group_ad", ad, {"status": status})
    )
    return submit(cid, [change], validate_only, checksum)


@creation.tool(annotations=WRITE)
def configure_bidding_strategy(
    campaign_id: Id,
    bidding: Bidding,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a full replacement of a Search bidding strategy. Optional targets and bid ceilings omitted from the selected strategy are cleared."""
    cid = account(customer_id)
    fields, mask = bidding.to_google(cid)
    return submit(
        cid,
        [update("campaign", f"customers/{cid}/campaigns/{campaign_id}", fields, mask)],
        validate_only,
        checksum,
    )


def schedule_from_row(row) -> ScheduleWindow:
    key = "campaign_criterion.ad_schedule."
    minutes = {"ZERO": "00", "FIFTEEN": "15", "THIRTY": "30", "FORTY_FIVE": "45"}
    return ScheduleWindow(
        day=row[key + "day_of_week"],
        start=f"{int(row[key+'start_hour']):02}:{minutes[row[key+'start_minute']]}",
        end=f"{int(row[key+'end_hour']):02}:{minutes[row[key+'end_minute']]}",
    )


@creation.tool(annotations=WRITE)
def configure_ad_schedule(
    campaign_id: Id,
    windows: Schedule,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Replace campaign ad scheduling in account-local time. An empty windows list clears restrictions. Split overnight intervals across days."""
    cid = account(customer_id)
    check_schedule(windows)
    campaign = f"customers/{cid}/campaigns/{campaign_id}"
    query = (
        "SELECT campaign_criterion.resource_name,campaign_criterion.ad_schedule.day_of_week,"
        "campaign_criterion.ad_schedule.start_hour,campaign_criterion.ad_schedule.start_minute,"
        "campaign_criterion.ad_schedule.end_hour,campaign_criterion.ad_schedule.end_minute "
        f"FROM campaign_criterion WHERE campaign.id = {campaign_id} AND campaign_criterion.type = 'AD_SCHEDULE' "
        "AND campaign_criterion.status != 'REMOVED' ORDER BY campaign_criterion.criterion_id LIMIT 101"
    )
    result = read_query(cid, query, 100)
    if result["truncated"]:
        raise ToolError(
            "Cannot safely replace the schedule because the complete existing schedule was unavailable."
        )
    old = {
        tuple(schedule_from_row(row).model_dump().values()): row[
            "campaign_criterion.resource_name"
        ]
        for row in result["rows"]
    }
    new = {tuple(window.model_dump().values()): window for window in windows}
    changes = [
        remove("campaign_criterion", name)
        for key, name in old.items()
        if key not in new
    ] + [
        schedule_change(campaign, window)
        for key, window in new.items()
        if key not in old
    ]
    return submit(cid, changes, validate_only, checksum)


@creation.tool(annotations=WRITE)
def create_campaign_bundle(
    bundle: CampaignBundle,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose or commit one atomic Search bundle. Created campaign, ad groups and ads are paused. An approved proposal checksum is required for commit."""
    cid = account(customer_id)
    return submit(cid, bundle_changes(cid, bundle), validate_only, checksum)


@creation.tool(annotations=READ)
def validate_campaign(bundle: CampaignBundle, customer_id: str | None = None) -> str:
    """Ask Google Ads to validate the exact campaign bundle. The returned proposal checksum is compatible with create_campaign_bundle. This tool always uses validate_only."""
    cid = account(customer_id)
    return submit(cid, bundle_changes(cid, bundle))


@creation.tool(annotations=WRITE)
def duplicate_campaign(
    source_campaign_id: Id,
    name: Name,
    eu_political_advertising: PoliticalStatus,
    daily_budget_micros: Amount | None = None,
    existing_budget_id: Id | None = None,
    bidding: Bidding | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Duplicate supported Search settings into a paused campaign in the same advertiser. Copies core targeting, schedules, enabled keywords and non-removed responsive search ads. Review omitted settings before launch."""
    if (daily_budget_micros is None) == (existing_budget_id is None):
        raise ToolError(
            "Supply either daily_budget_micros or existing_budget_id for the copy."
        )
    cid = account(customer_id)
    bundle = copy_source(
        cid,
        source_campaign_id,
        name,
        eu_political_advertising,
        daily_budget_micros,
        existing_budget_id,
        bidding,
        schedule_from_row,
    )
    result = json.loads(
        submit(cid, bundle_changes(cid, bundle), validate_only, checksum)
    )
    result["copy_scope"] = (
        "Same-account Search copy. Copies supported bidding, Search partner setting, locations, "
        "languages, schedules, enabled keywords and non-removed responsive search ads. "
        "Review dates, tracking, shared negative lists, assets, conversion goals, audiences, "
        "bid modifiers, keyword bids, and other custom settings separately before enabling."
    )
    return json.dumps(result)
