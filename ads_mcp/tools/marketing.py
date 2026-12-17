"""Python port of the uploaded server. Shared Ads services and proposal protocol."""

import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Annotated, Literal
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from mcp.types import ToolAnnotations
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    WithJsonSchema,
)
from ads_mcp import utils
from ads_mcp.tools.core import list_accessible_customers
from ads_mcp.tools.negative_keywords import (
    manage_negative_keywords,
    NegativeKeywordInput,
    NegativeKeywordOperation,
    NegativeKeywordLevel,
)
from ads_mcp.propose_and_confirm import ChangeItem, propose_and_confirm

marketing = FastMCP("google_ads")
READ = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
Id = Annotated[str, Field(pattern=r"^[1-9][0-9]*$")]
Amount = Annotated[int, Field(gt=0, le=9223372036854775807, strict=True)]
Limit = Annotated[int, Field(ge=1, le=10000)]
Period = Literal[
    "TODAY",
    "YESTERDAY",
    "LAST_7_DAYS",
    "LAST_14_DAYS",
    "LAST_30_DAYS",
    "LAST_90_DAYS",
    "THIS_MONTH",
    "LAST_MONTH",
]
Status = Literal["ENABLED", "PAUSED", "REMOVED"]


from ads_mcp.workspace import ACTIVE, check_customer


def account(value):
    scope = ACTIVE.get()
    if value is None and scope is not None:
        value = scope.advertiser_id
    if value is None and not utils.is_remote_oauth_mode():
        value = os.getenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID")
    if not value or not re.fullmatch(r"[0-9]{3}-?[0-9]{3}-?[0-9]{4}", value):
        raise ValueError("Specify a ten-digit Google Ads customer_id")
    check_customer(value)
    return value.replace("-", "")


_TREE_QUERY = (
    "SELECT customer_client.id, customer_client.descriptive_name, "
    "customer_client.manager, customer_client.status, customer_client.level, "
    "customer_client.currency_code, customer_client.time_zone, "
    "customer_client.test_account FROM customer_client "
    "WHERE customer_client.level <= 1 LIMIT 1001"
)


@marketing.tool(annotations=READ)
def list_accounts() -> dict:
    """List the accounts you can use: directly accessible accounts and the client accounts directly under any manager (MCC) you can access. Pass any listed customer_id to other tools; the manager path is added automatically. For clients under sub-managers, use account_list_manager_advertisers."""
    direct = list_accessible_customers()
    if ACTIVE.get() is not None:
        return {"accessible_customers": direct}
    accounts: dict[str, dict] = {}
    unavailable = []
    truncated = len(direct) > 50
    for cid in direct[:50]:
        try:
            result = fetch(cid, _TREE_QUERY, 1000)
        except ToolError as exc:
            unavailable.append({"customer_id": cid, "error": str(exc)})
            continue
        truncated = truncated or result["truncated"]
        for row in result["rows"]:
            child = str(row["customer_client.id"])
            entry = {
                "customer_id": child,
                "name": row["customer_client.descriptive_name"],
                "manager": row["customer_client.manager"],
                "status": row["customer_client.status"],
                "currency_code": row["customer_client.currency_code"],
                "time_zone": row["customer_client.time_zone"],
                "test_account": row["customer_client.test_account"],
                "access": "direct" if child == cid else "via_manager",
                "manager_id": None if child == cid else cid,
            }
            known = accounts.get(child)
            if known is None or (
                known["access"] == "via_manager" and entry["access"] == "direct"
            ):
                accounts[child] = entry
    return {
        "accessible_customers": direct,
        "accounts": list(accounts.values()),
        "unavailable": unavailable,
        "truncated": truncated,
    }


def fetch(cid, query, limit):
    svc = utils.get_googleads_service("GoogleAdsService")
    rows = []
    try:
        for batch in svc.search_stream(customer_id=cid, query=query):
            for row in batch.results:
                if len(rows) == limit:
                    return dict(row_count=len(rows), rows=rows, truncated=True)
                rows.append(utils.format_output_row(row, batch.field_mask.paths))
    except GoogleAdsException as exc:
        raise ToolError(utils.format_google_ads_error(exc)) from exc
    return dict(row_count=len(rows), rows=rows, truncated=False)


@marketing.tool(annotations=READ)
def run_query(query: str, customer_id: str | None = None, limit: Limit = 1000) -> dict:
    """Run a SELECT GAQL query. Output uses flat field names. Limit caps returned rows."""
    if not re.match(r"^\s*SELECT\s", query, re.I):
        raise ValueError("Expected SELECT")
    return fetch(account(customer_id), query, limit)


FIELDS = {
    "campaign": "campaign_budget.id, campaign.id, campaign.name, campaign.advertising_channel_type, campaign.status, campaign.bidding_strategy_type, campaign_budget.amount_micros, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions, metrics.conversions_value, metrics.ctr, metrics.average_cpc",
    "ad_group": "campaign.id, campaign.name, ad_group.id, ad_group.name, ad_group.status, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions, metrics.conversions_value, metrics.ctr",
    "keyword_view": "campaign.id, ad_group.id, ad_group_criterion.criterion_id, campaign.name, ad_group.name, ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, ad_group_criterion.quality_info.quality_score, ad_group_criterion.quality_info.creative_quality_score, ad_group_criterion.quality_info.post_click_quality_score, ad_group_criterion.quality_info.search_predicted_ctr, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions, metrics.average_cpc",
    "search_term_view": "campaign.name, ad_group.name, search_term_view.search_term, search_term_view.status, segments.keyword.info.text, segments.keyword.info.match_type, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions",
    "ad_group_ad": "campaign.name, ad_group.name, ad_group_ad.ad.id, ad_group_ad.ad.responsive_search_ad.headlines, ad_group_ad.ad.responsive_search_ad.descriptions, ad_group_ad.ad_strength, ad_group_ad.status",
    "recommendation": "recommendation.type, recommendation.impact, recommendation.campaign, recommendation.dismissed",
    "change_event": "change_event.change_date_time, change_event.change_resource_type, change_event.resource_change_operation, change_event.user_email, change_event.campaign, change_event.ad_group",
}


def report(resource, customer_id, limit, period=None, filters=None):
    cid = account(customer_id)
    clauses = list(filters or [])
    history = resource == "change_event"
    if period:
        field = "change_event.change_date_time" if history else "segments.date"
        if period == "LAST_90_DAYS":
            zone = fetch(cid, "SELECT customer.time_zone FROM customer LIMIT 1", 1)[
                "rows"
            ][0]["customer.time_zone"]
            today = datetime.now(ZoneInfo(zone)).date()
            clauses.append(
                f"{field} BETWEEN '{today-timedelta(days=90)}' AND '{today-timedelta(days=1)}'"
            )
        else:
            clauses.append(f"{field} DURING {period}")
    q = f"SELECT {FIELDS[resource]} FROM {resource}"
    if clauses:
        q += " WHERE " + " AND ".join(clauses)
    if period:
        q += (
            " ORDER BY "
            + ("change_event.change_date_time" if history else "metrics.cost_micros")
            + " DESC"
        )
    return fetch(cid, q + f" LIMIT {limit+1}", limit)


def campaign_filter(cid):
    return [f"campaign.id = {cid}"] if cid else []


@marketing.tool(annotations=READ)
def get_campaign_performance(
    customer_id: str | None = None,
    date_range: Period = "LAST_30_DAYS",
    campaign_status: Literal["ENABLED", "PAUSED", "REMOVED", "ANY"] = "ENABLED",
    limit: Limit = 1000,
) -> dict:
    """Campaign results and daily budget in micros. Defaults to enabled campaigns."""
    return report(
        "campaign",
        customer_id,
        limit,
        date_range,
        [] if campaign_status == "ANY" else [f"campaign.status = '{campaign_status}'"],
    )


@marketing.tool(annotations=READ)
def get_ad_group_performance(
    customer_id: str | None = None,
    date_range: Period = "LAST_30_DAYS",
    campaign_id: Id | None = None,
    limit: Limit = 1000,
) -> dict:
    """Compare ad groups by spend and conversions."""
    return report(
        "ad_group", customer_id, limit, date_range, campaign_filter(campaign_id)
    )


@marketing.tool(annotations=READ)
def get_keyword_performance(
    customer_id: str | None = None,
    date_range: Period = "LAST_30_DAYS",
    campaign_id: Id | None = None,
    min_impressions: Annotated[int, Field(ge=0)] = 0,
    limit: Limit = 1000,
) -> dict:
    """Keyword performance with criterion IDs and quality indicators."""
    filters = campaign_filter(campaign_id)
    if min_impressions:
        filters.append(f"metrics.impressions >= {min_impressions}")
    return report("keyword_view", customer_id, limit, date_range, filters)


@marketing.tool(annotations=READ)
def get_search_terms(
    customer_id: str | None = None,
    date_range: Period = "LAST_30_DAYS",
    campaign_id: Id | None = None,
    limit: Limit = 1000,
) -> dict:
    """Search terms, matching keywords, traffic and cost."""
    return report(
        "search_term_view", customer_id, limit, date_range, campaign_filter(campaign_id)
    )


@marketing.tool(annotations=READ)
def get_ads(
    customer_id: str | None = None,
    campaign_id: Id | None = None,
    ad_group_id: Id | None = None,
    limit: Limit = 1000,
) -> dict:
    """List ads, responsive search ad copy, strength and status."""
    filters = campaign_filter(campaign_id)
    if ad_group_id:
        filters.append(f"ad_group.id = {ad_group_id}")
    return report("ad_group_ad", customer_id, limit, filters=filters)


@marketing.tool(annotations=READ)
def get_recommendations(customer_id: str | None = None, limit: Limit = 1000) -> dict:
    """List Google Ads recommendations and estimated impact."""
    return report("recommendation", customer_id, limit)


@marketing.tool(annotations=READ)
def get_change_history(
    customer_id: str | None = None,
    date_range: Literal[
        "TODAY", "YESTERDAY", "LAST_7_DAYS", "LAST_14_DAYS"
    ] = "LAST_7_DAYS",
    limit: Annotated[int, Field(ge=1, le=9999)] = 1000,
) -> dict:
    """Recent account edits. Short ranges respect change_event retention and row limits."""
    return report("change_event", customer_id, limit, date_range)


@marketing.tool(annotations=WRITE)
def add_negative_keywords(
    level: Literal["CAMPAIGN", "AD_GROUP"],
    resource_id: Id,
    keywords: list[NegativeKeywordInput],
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose negative keywords. Confirm only with explicit approval of the returned proposal."""
    return manage_negative_keywords(
        customer_id=account(customer_id),
        operation=NegativeKeywordOperation.CREATE,
        level=NegativeKeywordLevel(level),
        target_id=resource_id,
        keywords=keywords,
        validate_only=validate_only,
        checksum=checksum,
    )


def _operation(client, kind, verb, data):
    # Build a typed GoogleAdsService operation so all edits share a single RPC.
    op = client.get_type("MutateOperation")
    part = getattr(op, kind + "_operation")
    if verb == "remove":
        part.remove = data["resource_name"]
    else:
        entity = client.get_type("".join(word.title() for word in kind.split("_")))
        entity = type(entity)(data)
        setattr(part, verb, entity)
        if verb == "update":
            part.update_mask.paths.extend(k for k in data if k != "resource_name")
    return op


def mutate(cid, kind, verb, data, validate_only, checksum, items=None):
    return mutate_many(cid, [(kind, verb, data)], validate_only, checksum, items)


def mutate_many(cid, changes, validate_only, checksum, items=None):
    """Send (kind, verb, data) changes as one atomic request: all apply or none do."""
    client = utils.get_googleads_client()
    ops = [_operation(client, kind, verb, data) for kind, verb, data in changes]

    def send(check):
        svc = utils.get_googleads_service_from_client(client, "GoogleAdsService")
        req = client.get_type("MutateGoogleAdsRequest")
        req.customer_id = cid
        req.mutate_operations.extend(ops)
        req.validate_only = check
        return svc.mutate(request=req)

    def commit():
        response = send(False)
        return json.dumps(
            {
                "status": "COMMITTED",
                "customer_id": cid,
                "result": type(response).to_dict(response),
            }
        )

    return propose_and_confirm(
        customer_id=cid,
        validate_only=validate_only,
        checksum=checksum,
        operation_payload=ops,
        change_items=items
        or [
            ChangeItem(
                operation=verb.upper(),
                entity_readable=kind,
                primary_key_readable=data.get(
                    "resource_name", data.get("ad_group", "")
                ),
                value_readable=json.dumps(data, ensure_ascii=False),
            )
            for kind, verb, data in changes
        ],
        validate_fn=lambda: send(True),
        commit_fn=commit,
    )


@marketing.tool(annotations=WRITE)
def update_campaign_budget(
    campaign_budget_id: Id,
    new_daily_budget_micros: Amount,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose an average daily amount in micros. A shared budget affects all linked campaigns. Check scope and obtain explicit approval before commit."""
    cid = account(customer_id)
    return mutate(
        cid,
        "campaign_budget",
        "update",
        dict(
            resource_name=f"customers/{cid}/campaignBudgets/{campaign_budget_id}",
            amount_micros=new_daily_budget_micros,
        ),
        validate_only,
        checksum,
    )


def set_status(customer_id, kind, path, target, status, validate_only, checksum):
    cid = account(customer_id)
    data = dict(resource_name=f"customers/{cid}/{path}/{target}")
    verb = "remove" if status == "REMOVED" else "update"
    if verb == "update":
        data["status"] = status
    return mutate(cid, kind, verb, data, validate_only, checksum)


@marketing.tool(annotations=WRITE)
def update_campaign_status(
    campaign_id: Id,
    status: Status,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose enabling, pausing or permanently removing a campaign. Require explicit confirmation."""
    return set_status(
        customer_id,
        "campaign",
        "campaigns",
        campaign_id,
        status,
        validate_only,
        checksum,
    )


@marketing.tool(annotations=WRITE)
def update_ad_group_status(
    ad_group_id: Id,
    status: Status,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose enabling, pausing or permanently removing an ad group. Require explicit confirmation."""
    return set_status(
        customer_id,
        "ad_group",
        "adGroups",
        ad_group_id,
        status,
        validate_only,
        checksum,
    )


@marketing.tool(annotations=WRITE)
def update_keyword_bid(
    ad_group_id: Id,
    criterion_id: Id,
    new_cpc_bid_micros: Amount,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a keyword CPC bid in micros. Confirm only with approval. Bidding strategy must permit it."""
    cid = account(customer_id)
    return mutate(
        cid,
        "ad_group_criterion",
        "update",
        dict(
            resource_name=f"customers/{cid}/adGroupCriteria/{ad_group_id}~{criterion_id}",
            cpc_bid_micros=new_cpc_bid_micros,
        ),
        validate_only,
        checksum,
    )


_KEYWORD_QUERY = (
    "SELECT ad_group_criterion.criterion_id, ad_group_criterion.type, "
    "ad_group_criterion.negative, ad_group_criterion.status, "
    "ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type "
    "FROM ad_group_criterion WHERE ad_group.id = {ad_group} "
    "AND ad_group_criterion.criterion_id = {criterion} LIMIT 1"
)


@marketing.tool(annotations=WRITE)
def update_keyword_status(
    ad_group_id: Id,
    criterion_id: Id,
    status: Status,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose enabling, pausing or permanently removing a keyword. Find criterion IDs with google_ads_get_keyword_performance. Enabling can start serving in an enabled ad group. Require explicit confirmation."""
    cid = account(customer_id)
    rows = fetch(
        cid, _KEYWORD_QUERY.format(ad_group=ad_group_id, criterion=criterion_id), 1
    )["rows"]
    if not rows:
        raise ToolError(
            f"Ad group {ad_group_id} has no keyword with criterion ID {criterion_id}. "
            "Find criterion IDs with google_ads_get_keyword_performance."
        )
    row = rows[0]
    if row["ad_group_criterion.type"] != "KEYWORD" or row["ad_group_criterion.negative"]:
        raise ToolError(
            "This criterion is not a positive keyword. "
            "Manage negative keywords with criteria_manage_negative_keywords."
        )
    current = row["ad_group_criterion.status"]
    if current == "REMOVED":
        raise ToolError("This keyword is already removed and cannot be changed.")
    data = dict(
        resource_name=f"customers/{cid}/adGroupCriteria/{ad_group_id}~{criterion_id}"
    )
    verb = "remove" if status == "REMOVED" else "update"
    if verb == "update":
        data["status"] = status
    keyword = (
        f'keyword "{row["ad_group_criterion.keyword.text"]}" '
        f'({row["ad_group_criterion.keyword.match_type"]})'
    )
    items = [
        ChangeItem(
            operation=verb.upper(),
            entity_readable=keyword,
            primary_key_readable=data["resource_name"],
            field_readable="status",
            value_readable=status,
            original_value_readable=current,
        )
    ]
    return mutate(
        cid, "ad_group_criterion", verb, data, validate_only, checksum, items
    )


def _device_percent(value: int) -> int:
    if -100 < value < -90:
        raise ValueError("Use -100 to exclude a device, or a value from -90 to 900.")
    return value


class DeviceAdjustment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: Literal["MOBILE", "DESKTOP", "TABLET"]
    percent: Annotated[
        int,
        Field(
            ge=-100,
            le=900,
            description="Bid change in percent: -90 to 900. 0 clears the adjustment. -100 stops ads on this device.",
        ),
        AfterValidator(_device_percent),
    ]


_SMART_BIDDING = {
    "MAXIMIZE_CONVERSIONS",
    "MAXIMIZE_CONVERSION_VALUE",
    "TARGET_CPA",
    "TARGET_ROAS",
}


def _percent_text(modifier) -> str:
    if modifier is None:
        return "no adjustment"
    percent = round((modifier - 1) * 100)
    if percent == -100:
        return "-100% (device excluded)"
    return "no adjustment" if percent == 0 else f"{percent:+d}%"


def _device_rows(cid, campaign_id) -> dict:
    """Device criteria by device: (resource name, modifier or None when no adjustment is set).

    Google omits bid_modifier when no adjustment is set, while 0 means the device is
    excluded, so this reads field presence instead of the flattened fetch() output.
    """
    svc = utils.get_googleads_service("GoogleAdsService")
    query = (
        "SELECT campaign_criterion.resource_name, campaign_criterion.device.type, "
        "campaign_criterion.bid_modifier FROM campaign_criterion "
        f"WHERE campaign.id = {campaign_id} AND campaign_criterion.type = 'DEVICE'"
    )
    found = {}
    try:
        for batch in svc.search_stream(customer_id=cid, query=query):
            for row in batch.results:
                criterion = row.campaign_criterion
                found[criterion.device.type_.name] = (
                    criterion.resource_name,
                    criterion.bid_modifier if "bid_modifier" in criterion else None,
                )
    except GoogleAdsException as exc:
        raise ToolError(utils.format_google_ads_error(exc)) from exc
    return found


@marketing.tool(annotations=WRITE)
def set_device_bid_adjustments(
    campaign_id: Id,
    adjustments: Annotated[list[DeviceAdjustment], Field(min_length=1, max_length=3)],
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose campaign bid adjustments by device, in percent. Devices you leave out keep their current adjustment. Smart Bidding ignores adjustments except -100%, which stops ads on that device. Require explicit confirmation."""
    devices = [item.device for item in adjustments]
    if len(set(devices)) != len(devices):
        raise ToolError("List each device once.")
    cid = account(customer_id)
    campaign = fetch(
        cid,
        "SELECT campaign.id, campaign.name, campaign.status, "
        "campaign.bidding_strategy_type FROM campaign "
        f"WHERE campaign.id = {campaign_id} LIMIT 1",
        1,
    )["rows"]
    if not campaign or campaign[0]["campaign.status"] == "REMOVED":
        raise ToolError(f"Campaign {campaign_id} was not found or is removed.")
    existing = _device_rows(cid, campaign_id)
    name = f'campaign "{campaign[0]["campaign.name"]}" ({campaign_id})'
    smart = campaign[0]["campaign.bidding_strategy_type"] in _SMART_BIDDING
    changes, items = [], []
    for item in adjustments:
        modifier = round(1 + item.percent / 100, 2)
        resource, current = existing.get(item.device, (None, None))
        if resource is not None:
            changes.append(
                (
                    "campaign_criterion",
                    "update",
                    dict(resource_name=resource, bid_modifier=modifier),
                )
            )
        else:
            changes.append(
                (
                    "campaign_criterion",
                    "create",
                    dict(
                        campaign=f"customers/{cid}/campaigns/{campaign_id}",
                        device=dict(type_=item.device),
                        bid_modifier=modifier,
                    ),
                )
            )
        value = _percent_text(modifier)
        if smart and item.percent != -100:
            value += " (ignored by this campaign's Smart Bidding)"
        items.append(
            ChangeItem(
                operation=changes[-1][1].upper(),
                entity_readable=f"{item.device} bid adjustment",
                primary_key_readable=name,
                field_readable="bid adjustment",
                value_readable=value,
                original_value_readable=_percent_text(current),
            )
        )
    return mutate_many(cid, changes, validate_only, checksum, items)


# Asset type -> field types it can be linked as. The first one is the default.
_ASSET_FIELDS = {
    "SITELINK": ("SITELINK",),
    "CALLOUT": ("CALLOUT",),
    "STRUCTURED_SNIPPET": ("STRUCTURED_SNIPPET",),
    "IMAGE": ("AD_IMAGE", "BUSINESS_LOGO"),
    "CALL": ("CALL",),
    "PRICE": ("PRICE",),
    "PROMOTION": ("PROMOTION",),
    "LEAD_FORM": ("LEAD_FORM",),
    "MOBILE_APP": ("MOBILE_APP",),
    # Text assets are usually ad copy, so a business name link must be explicit.
    "TEXT": ("BUSINESS_NAME",),
}
_EXPLICIT_FIELD = {"TEXT"}
AssetField = Literal[
    "SITELINK",
    "CALLOUT",
    "STRUCTURED_SNIPPET",
    "AD_IMAGE",
    "BUSINESS_LOGO",
    "BUSINESS_NAME",
    "CALL",
    "PRICE",
    "PROMOTION",
    "LEAD_FORM",
    "MOBILE_APP",
]
_ASSET_LEVELS = {
    "ACCOUNT": ("customer_asset", "customerAssets", None, "account"),
    "CAMPAIGN": ("campaign_asset", "campaignAssets", "campaigns", "campaign"),
    "AD_GROUP": ("ad_group_asset", "adGroupAssets", "adGroups", "ad group"),
}
_ASSET_QUERY = (
    "SELECT asset.id, asset.type, asset.name, asset.sitelink_asset.link_text, "
    "asset.callout_asset.callout_text, asset.structured_snippet_asset.header, "
    "asset.text_asset.text, asset.call_asset.phone_number "
    "FROM asset WHERE asset.id IN ({ids})"
)


def _asset_label(row) -> str:
    for key in (
        "asset.sitelink_asset.link_text",
        "asset.callout_asset.callout_text",
        "asset.structured_snippet_asset.header",
        "asset.text_asset.text",
        "asset.call_asset.phone_number",
        "asset.name",
    ):
        if row.get(key):
            return f'{row["asset.type"]} asset "{row[key]}" ({row["asset.id"]})'
    return f'{row["asset.type"]} asset {row["asset.id"]}'


@marketing.tool(annotations=WRITE)
def link_assets(
    level: Literal["ACCOUNT", "CAMPAIGN", "AD_GROUP"],
    asset_ids: Annotated[list[Id], Field(min_length=1, max_length=20)],
    action: Literal["LINK", "UNLINK"] = "LINK",
    resource_id: Id | None = None,
    field_type: AssetField | None = None,
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose attaching existing assets such as sitelinks, callouts, structured snippets or images to the account, a campaign or an ad group, or detaching them with UNLINK. Create assets with assets_create_asset first. resource_id is the campaign or ad group ID; omit it for ACCOUNT. The field type is read from each asset: images default to AD_IMAGE, and text assets need field_type BUSINESS_NAME. Linked assets can serve at once in enabled campaigns. Require explicit confirmation."""
    if len(set(asset_ids)) != len(asset_ids):
        raise ToolError("List each asset ID once.")
    kind, path, parent, noun = _ASSET_LEVELS[level]
    if (level == "ACCOUNT") != (resource_id is None):
        raise ToolError(
            "Omit resource_id for ACCOUNT. Give the campaign or ad group ID for CAMPAIGN or AD_GROUP."
        )
    cid = account(customer_id)
    rows = {
        str(row["asset.id"]): row
        for row in fetch(
            cid, _ASSET_QUERY.format(ids=", ".join(asset_ids)), len(asset_ids)
        )["rows"]
    }
    missing = [asset for asset in asset_ids if asset not in rows]
    if missing:
        raise ToolError(f"These asset IDs were not found: {', '.join(missing)}.")
    changes, items = [], []
    target = noun if resource_id is None else f"{noun} {resource_id}"
    for asset in asset_ids:
        row = rows[asset]
        allowed = _ASSET_FIELDS.get(row["asset.type"])
        if allowed is None:
            raise ToolError(
                f"{row['asset.type']} assets cannot be linked with this tool."
            )
        if field_type is None and row["asset.type"] in _EXPLICIT_FIELD:
            raise ToolError(
                f"Asset {asset} is a text asset. Pass field_type BUSINESS_NAME to use it as the business name."
            )
        chosen = field_type or allowed[0]
        if chosen not in allowed:
            raise ToolError(
                f"Asset {asset} is {row['asset.type']}; it can be linked as {', '.join(allowed)}, not {chosen}."
            )
        keys = [asset, chosen] if resource_id is None else [resource_id, asset, chosen]
        if action == "UNLINK":
            verb = "remove"
            data = dict(resource_name=f"customers/{cid}/{path}/{'~'.join(keys)}")
        else:
            verb = "create"
            data = dict(asset=f"customers/{cid}/assets/{asset}", field_type=chosen)
            if parent:
                data[noun.replace(" ", "_")] = f"customers/{cid}/{parent}/{resource_id}"
        changes.append((kind, verb, data))
        items.append(
            ChangeItem(
                operation=verb.upper(),
                entity_readable=_asset_label(row),
                primary_key_readable=target,
                field_readable="field_type",
                value_readable=chosen,
            )
        )
    return mutate_many(cid, changes, validate_only, checksum, items)


_INSERTION = re.compile(r"\{([^{}]*)\}")
_INSERTION_TOKEN = re.compile(
    r"^=?[A-Za-z_][\w.]*(?:\(.*\))?(?::(?P<default>.*))?$", re.S
)


def displayed_length(text: str) -> int:
    """Length as Google counts it: insertions such as {KeyWord:Shoes} count their default text."""

    def visible(match):
        token = _INSERTION_TOKEN.match(match.group(1))
        if token is None:
            return match.group(0)
        return token.group("default") or ""

    return len(_INSERTION.sub(visible, text))


def _ad_text(limit: int):
    def check(value: str) -> str:
        if displayed_length(value) > limit:
            raise ValueError(
                f"Text shows more than {limit} characters. Insertions such as "
                "{KeyWord:default} count their default text."
            )
        return value

    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
        AfterValidator(check),
        Field(description=f"Up to {limit} displayed characters."),
    ]


_HTTP_URL = TypeAdapter(HttpUrl)


def _final_url(value: str) -> str:
    """Validate as an HTTP(S) URL but keep the exact text, e.g. {lpurl} placeholders."""
    value = value.strip()
    url = _HTTP_URL.validate_python(value)
    if url.username is not None or url.password is not None:
        raise ValueError("Final URLs must omit login credentials.")
    return value


FinalUrl = Annotated[
    str,
    AfterValidator(_final_url),
    WithJsonSchema({"type": "string", "format": "uri", "minLength": 1, "maxLength": 2083}),
]


class Headline(BaseModel):
    text: _ad_text(30)
    pinned_field: Literal["HEADLINE_1", "HEADLINE_2", "HEADLINE_3"] | None = None


class Description(BaseModel):
    text: _ad_text(90)
    pinned_field: Literal["DESCRIPTION_1", "DESCRIPTION_2"] | None = None


@marketing.tool(annotations=WRITE)
def create_responsive_search_ad(
    ad_group_id: Id,
    headlines: Annotated[list[Headline], Field(min_length=3, max_length=15)],
    descriptions: Annotated[list[Description], Field(min_length=2, max_length=4)],
    final_urls: Annotated[list[FinalUrl], Field(min_length=1)],
    customer_id: str | None = None,
    validate_only: bool = True,
    checksum: str | None = None,
) -> str:
    """Propose a PAUSED responsive search ad. Review text, pins and URLs before confirming."""
    cid = account(customer_id)
    rsa = dict(
        headlines=[h.model_dump(exclude_none=True) for h in headlines],
        descriptions=[d.model_dump(exclude_none=True) for d in descriptions],
    )
    data = dict(
        ad_group=f"customers/{cid}/adGroups/{ad_group_id}",
        status="PAUSED",
        ad=dict(final_urls=list(map(str, final_urls)), responsive_search_ad=rsa),
    )
    return mutate(cid, "ad_group_ad", "create", data, validate_only, checksum)
