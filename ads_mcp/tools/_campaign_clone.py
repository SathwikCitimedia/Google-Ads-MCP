"""Read the supported settings of a Search campaign for a paused copy."""

from collections import defaultdict

from fastmcp.exceptions import ToolError
from pydantic import ValidationError

from ads_mcp.tools._campaign_models import Bidding, CampaignBundle, STRATEGY_FIELDS
from ads_mcp.tools.keyword_planning import read_query

STRATEGY_MAP = {
    "MANUAL_CPC": "MANUAL_CPC",
    "TARGET_SPEND": "MAXIMIZE_CLICKS",
    "MAXIMIZE_CONVERSIONS": "MAXIMIZE_CONVERSIONS",
    "MAXIMIZE_CONVERSION_VALUE": "MAXIMIZE_CONVERSION_VALUE",
    "TARGET_IMPRESSION_SHARE": "TARGET_IMPRESSION_SHARE",
}


def campaign_rows(cid, campaign_id, resource, fields, predicates=(), limit=1000):
    clauses = " AND ".join((f"campaign.id = {campaign_id}", *predicates))
    query = (
        f"SELECT {','.join(fields)} FROM {resource} WHERE {clauses} LIMIT {limit + 1}"
    )
    result = read_query(cid, query, limit)
    if result["truncated"]:
        raise ToolError(f"The source has too many {resource} rows for a single copy.")
    return result["rows"]


def original_bidding(row, cid):
    strategy = row["campaign.bidding_strategy_type"]
    portfolio = row["campaign.bidding_strategy"]
    if portfolio:
        parts = portfolio.split("/")
        if len(parts) == 4 and parts[:3] == ["customers", cid, "biddingStrategies"]:
            return Bidding(strategy="PORTFOLIO", portfolio_id=parts[-1])
        raise ToolError(
            "The source uses a cross-account portfolio. Supply a supported bidding override for the copy."
        )
    mapped = STRATEGY_MAP.get(strategy)
    if mapped is None:
        raise ToolError(
            f"Source bidding strategy {strategy} requires a supported bidding override."
        )
    name, fields = STRATEGY_FIELDS[mapped]
    values = {}
    for field in fields:
        if field == "enhanced_cpc_enabled":
            continue
        value = row[f"campaign.{name}.{field}"]
        if value and value not in ("UNKNOWN", "UNSPECIFIED"):
            values[field] = value
    return Bidding(strategy=mapped, **values)


def copy_source(
    cid,
    campaign_id,
    name,
    eu_political_advertising,
    daily_budget_micros,
    existing_budget_id,
    bidding,
    schedule_from_row,
):
    fields = [
        "campaign.advertising_channel_type",
        "campaign.bidding_strategy",
        "campaign.bidding_strategy_type",
        "campaign.network_settings.target_search_network",
        "campaign.geo_target_type_setting.positive_geo_target_type",
    ]
    if bidding is None:
        fields.extend(
            f"campaign.{kind}.{field}"
            for kind, fields_for_strategy in STRATEGY_FIELDS.values()
            for field in fields_for_strategy
            if field != "enhanced_cpc_enabled"
        )
    source = campaign_rows(
        cid, campaign_id, "campaign", fields, ("campaign.status != 'REMOVED'",), 1
    )
    if not source or source[0]["campaign.advertising_channel_type"] != "SEARCH":
        raise ToolError("Select an existing Search campaign in the advertiser account.")
    row = source[0]
    spec = {
        "name": name,
        "eu_political_advertising": eu_political_advertising,
        "bidding": bidding or original_bidding(row, cid),
        "search_partners": row["campaign.network_settings.target_search_network"],
        "positive_geo_target_type": row[
            "campaign.geo_target_type_setting.positive_geo_target_type"
        ],
        "geo_ids": [],
        "excluded_geo_ids": [],
        "language_ids": [],
        "schedule": [],
        "negative_keywords": [],
    }
    criteria = campaign_rows(
        cid,
        campaign_id,
        "campaign_criterion",
        [
            "campaign_criterion.type",
            "campaign_criterion.negative",
            "campaign_criterion.location.geo_target_constant",
            "campaign_criterion.language.language_constant",
            "campaign_criterion.keyword.text",
            "campaign_criterion.keyword.match_type",
            *[
                f"campaign_criterion.ad_schedule.{field}"
                for field in (
                    "day_of_week",
                    "start_hour",
                    "start_minute",
                    "end_hour",
                    "end_minute",
                )
            ],
        ],
        (
            "campaign_criterion.status = 'ENABLED'",
            "campaign_criterion.type IN ('LOCATION','LANGUAGE','KEYWORD','AD_SCHEDULE')",
        ),
    )
    for criterion in criteria:
        kind = criterion["campaign_criterion.type"]
        negative = criterion["campaign_criterion.negative"]
        if kind == "LOCATION":
            key = "excluded_geo_ids" if negative else "geo_ids"
            spec[key].append(
                criterion["campaign_criterion.location.geo_target_constant"].rsplit(
                    "/", 1
                )[-1]
            )
        elif kind == "LANGUAGE" and not negative:
            spec["language_ids"].append(
                criterion["campaign_criterion.language.language_constant"].rsplit(
                    "/", 1
                )[-1]
            )
        elif kind == "KEYWORD" and negative:
            spec["negative_keywords"].append(
                {
                    "text": criterion["campaign_criterion.keyword.text"],
                    "match_type": criterion["campaign_criterion.keyword.match_type"],
                }
            )
        elif kind == "AD_SCHEDULE":
            spec["schedule"].append(schedule_from_row(criterion))

    groups = campaign_rows(
        cid,
        campaign_id,
        "ad_group",
        ["ad_group.id", "ad_group.name", "ad_group.cpc_bid_micros"],
        ("ad_group.status != 'REMOVED'", "ad_group.type = 'SEARCH_STANDARD'"),
        20,
    )
    if not groups:
        raise ToolError("The source campaign has no Search Standard ad group to copy.")
    wanted_ids = ", ".join(str(group["ad_group.id"]) for group in groups)
    group_filter = f"ad_group.id IN ({wanted_ids})"
    keywords_by_group = defaultdict(list)
    for keyword in campaign_rows(
        cid,
        campaign_id,
        "ad_group_criterion",
        [
            "ad_group.id",
            "ad_group_criterion.negative",
            "ad_group_criterion.keyword.text",
            "ad_group_criterion.keyword.match_type",
        ],
        (
            group_filter,
            "ad_group_criterion.type = 'KEYWORD'",
            "ad_group_criterion.status = 'ENABLED'",
        ),
    ):
        keywords_by_group[keyword["ad_group.id"]].append(keyword)

    ads_by_group = defaultdict(list)
    rsa = "ad_group_ad.ad.responsive_search_ad."
    for ad in campaign_rows(
        cid,
        campaign_id,
        "ad_group_ad",
        [
            "ad_group.id",
            "ad_group_ad.ad.final_urls",
            *[rsa + field for field in ("headlines", "descriptions", "path1", "path2")],
        ],
        (
            group_filter,
            "ad_group_ad.status != 'REMOVED'",
            "ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'",
        ),
    ):
        ads_by_group[ad["ad_group.id"]].append(
            {
                "headlines": [
                    extract_asset(asset, ["HEADLINE_1", "HEADLINE_2", "HEADLINE_3"])
                    for asset in ad[rsa + "headlines"]
                ],
                "descriptions": [
                    extract_asset(asset, ["DESCRIPTION_1", "DESCRIPTION_2"])
                    for asset in ad[rsa + "descriptions"]
                ],
                "path1": ad[rsa + "path1"] or None,
                "path2": ad[rsa + "path2"] or None,
                "final_urls": ad["ad_group_ad.ad.final_urls"],
            }
        )
    drafts = []
    for group in sorted(groups, key=lambda row: row["ad_group.id"]):
        gid = group["ad_group.id"]
        draft = {
            "name": group["ad_group.name"],
            "ads": ads_by_group[gid],
            "cpc_bid_micros": (
                (group["ad_group.cpc_bid_micros"] or None)
                if spec["bidding"].strategy == "MANUAL_CPC"
                else None
            ),
            "keywords": [],
            "negative_keywords": [],
        }
        for keyword in keywords_by_group[gid]:
            list_name = (
                "negative_keywords"
                if keyword["ad_group_criterion.negative"]
                else "keywords"
            )
            draft[list_name].append(
                {
                    "text": keyword["ad_group_criterion.keyword.text"],
                    "match_type": keyword["ad_group_criterion.keyword.match_type"],
                }
            )
        drafts.append(draft)
    # API row order is not guaranteed. Sort unordered sets before checksumming
    # so a fresh read of the same source builds the same mutation.
    for key in ("geo_ids", "excluded_geo_ids", "language_ids"):
        spec[key] = sorted(spec[key], key=int)
    spec["schedule"].sort(key=lambda window: (window.day, window.start, window.end))
    for obj in (spec, *drafts):
        for key in ("negative_keywords", "keywords"):
            if key in obj:
                obj[key].sort(key=lambda entry: (entry["text"], entry["match_type"]))
    for draft in drafts:
        draft["ads"].sort(
            key=lambda ad: (
                ad["final_urls"],
                str(ad["headlines"]),
                str(ad["descriptions"]),
                ad["path1"] or "",
                ad["path2"] or "",
            )
        )
    try:
        return CampaignBundle(
            campaign=spec,
            daily_budget_micros=daily_budget_micros,
            existing_budget_id=existing_budget_id,
            ad_groups=drafts,
        )
    except ValidationError as exc:
        raise ToolError(
            f"The source settings exceed the supported copy limits or contain unsupported data: {exc.error_count()} validation issue(s). Review the source or submit a campaign bundle directly."
        ) from exc


def extract_asset(asset, supported_pins):
    pins = {
        2: "HEADLINE_1",
        3: "HEADLINE_2",
        4: "HEADLINE_3",
        5: "DESCRIPTION_1",
        6: "DESCRIPTION_2",
    }
    value = asset.get("pinned_field")
    pin = pins.get(value, value)
    if pin in (None, 0, 1, "UNSPECIFIED", "UNKNOWN"):
        pin = None
    if pin is not None and pin not in supported_pins:
        raise ToolError("Source ad has an unsupported text pin.")
    return {"text": asset["text"], "pinned_field": pin}
