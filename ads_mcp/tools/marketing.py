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


def mutate(cid, kind, verb, data, validate_only, checksum):
    # Build a typed GoogleAdsService operation so all edits share a single RPC.
    client = utils.get_googleads_client()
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

    def send(check):
        svc = utils.get_googleads_service_from_client(client, "GoogleAdsService")
        req = client.get_type("MutateGoogleAdsRequest")
        req.customer_id = cid
        req.mutate_operations.append(op)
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
        operation_payload=[op],
        change_items=[
            ChangeItem(
                operation=verb.upper(),
                entity_readable=kind,
                primary_key_readable=data.get(
                    "resource_name", data.get("ad_group", "")
                ),
                value_readable=json.dumps(data, ensure_ascii=False),
            )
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
