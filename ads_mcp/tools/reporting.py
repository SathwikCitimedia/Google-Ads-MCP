"""Read-only Search diagnostics and reporting using account data."""

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from ads_mcp.tools._verified_queries import (
    Count,
    Period,
    campaign_scope,
    complete,
    one,
    query,
)
from ads_mcp.tools.keyword_planning import account_context
from ads_mcp.tools.marketing import READ, Id, account

reporting = FastMCP("reporting")
METRICS = [
    "metrics.impressions",
    "metrics.clicks",
    "metrics.cost_micros",
    "metrics.conversions",
    "metrics.conversions_value",
]
CAMPAIGN_HEALTH = [
    "campaign.id",
    "campaign.name",
    "campaign.status",
    "campaign.primary_status",
    "campaign.primary_status_reasons",
    "campaign.bidding_strategy_type",
    "campaign_budget.id",
    "campaign_budget.amount_micros",
    "campaign_budget.explicitly_shared",
]
POLICY_FIELDS = [
    "ad_group_ad.ad.id",
    "ad_group.id",
    "ad_group_ad.status",
    "ad_group_ad.policy_summary.approval_status",
    "ad_group_ad.policy_summary.review_status",
    "ad_group_ad.policy_summary.policy_topic_entries",
]


def policy(cid, campaign_id, limit):
    return query(
        cid,
        "ad_group_ad",
        POLICY_FIELDS,
        [*campaign_scope(campaign_id), "ad_group_ad.status != 'REMOVED'"],
        limit,
    )


def totals(rows):
    impressions = sum(int(row["metrics.impressions"]) for row in rows)
    clicks = sum(int(row["metrics.clicks"]) for row in rows)
    cost = sum(int(row["metrics.cost_micros"]) for row in rows)
    conversions = sum(float(row["metrics.conversions"]) for row in rows)
    value = sum(float(row["metrics.conversions_value"]) for row in rows)
    return {
        "impressions": impressions,
        "clicks": clicks,
        "cost_micros": cost,
        "conversions": conversions,
        "conversion_value": value,
        "ctr": clicks / impressions if impressions else None,
        "average_cpc_micros": cost / clicks if clicks else None,
        "cost_per_conversion_micros": cost / conversions if conversions else None,
        "roas": value / (cost / 1_000_000) if cost else None,
    }


def campaign_metrics(cid, campaign_id, period):
    return complete(
        query(
            cid,
            "campaign",
            METRICS,
            [*campaign_scope(campaign_id), period.where()],
            1000,
        ),
        "Campaign metrics",
    )


@reporting.tool(annotations=READ)
def get_campaign_health(
    campaign_id: Id, customer_id: str | None = None, limit: Count = 100
) -> dict:
    """Summarize Google delivery status, bidding, budget and observed non-approved ads."""
    cid = account(customer_id)
    campaign = one(
        query(cid, "campaign", CAMPAIGN_HEALTH, campaign_scope(campaign_id), 1),
        "Campaign",
    )
    ads = policy(cid, campaign_id, limit)
    flagged = [
        row
        for row in ads["rows"]
        if row["ad_group_ad.policy_summary.approval_status"] != "APPROVED"
    ]
    return {
        "campaign": campaign,
        "observed_ad_count": len(ads["rows"]),
        "policy_flags": flagged,
        "ads_truncated": ads["truncated"],
        "conversion_check": "Use conversions_audit_tracking for measurement diagnostics.",
    }


@reporting.tool(annotations=READ)
def get_spend_pacing(
    campaign_id: Id, period: Period, customer_id: str | None = None
) -> dict:
    """Compare reported campaign cost with a baseline based on the current average daily budget. Not a spend cap or historical budget reconstruction."""
    cid = account(customer_id)
    context = account_context(cid)
    budget = one(
        query(
            cid,
            "campaign",
            [
                "campaign_budget.amount_micros",
                "campaign_budget.explicitly_shared",
                "campaign_budget.period",
            ],
            campaign_scope(campaign_id),
            1,
        ),
        "Campaign budget",
    )
    today = datetime.now(ZoneInfo(context["time_zone"])).date()
    yesterday = today - timedelta(days=1)
    end = min(period.end, yesterday)
    count = max(0, (end - period.start).days + 1)
    metrics = (
        campaign_metrics(cid, campaign_id, Period(start=period.start, end=end))
        if count
        else []
    )
    cost = totals(metrics)["cost_micros"]
    baseline = (
        int(budget["campaign_budget.amount_micros"]) * count
        if (
            budget["campaign_budget.period"] == "DAILY"
            and not budget["campaign_budget.explicitly_shared"]
        )
        else None
    )
    return {
        **context,
        "cost_micros": cost,
        "completed_days": count,
        "budget": budget,
        "baseline_micros": baseline,
        "pacing_ratio": cost / baseline if baseline else None,
        "coverage": "Completed account-local dates. Baseline assumes the current daily budget applied throughout; excluded for shared budgets.",
    }


@reporting.tool(annotations=READ)
def compare_performance_periods(
    baseline: Period,
    comparison: Period,
    campaign_id: Id | None = None,
    customer_id: str | None = None,
) -> dict:
    """Compare independently aggregated metrics and percentage changes. Report ratios only when the baseline has a denominator."""
    cid = account(customer_id)
    if baseline.end >= comparison.start:
        raise ToolError("Use separate periods with the baseline before the comparison.")
    first = totals(campaign_metrics(cid, campaign_id, baseline))
    second = totals(campaign_metrics(cid, campaign_id, comparison))
    change = {
        key: (
            (second[key] - value) / value * 100
            if value and second[key] is not None
            else None
        )
        for key, value in first.items()
    }
    return {
        **account_context(cid),
        "baseline": baseline.model_dump(mode="json"),
        "comparison": comparison.model_dump(mode="json"),
        "baseline_metrics": first,
        "comparison_metrics": second,
        "percent_change": change,
        "notes": "Unequal periods and recent conversion lag can affect interpretation.",
    }


@reporting.tool(annotations=READ)
def get_performance_breakdown(
    period: Period,
    dimension: Literal["DAY", "DEVICE", "COUNTRY"],
    campaign_id: Id | None = None,
    customer_id: str | None = None,
    limit: Count = 250,
) -> dict:
    """Break down traffic, spend and conversions by day, device or country criterion."""
    cid = account(customer_id)
    resource, column = {
        "DAY": ("campaign", "segments.date"),
        "DEVICE": ("campaign", "segments.device"),
        "COUNTRY": ("geographic_view", "geographic_view.country_criterion_id"),
    }[dimension]
    result = query(
        cid,
        resource,
        ["campaign.id", column, *METRICS],
        [*campaign_scope(campaign_id), period.where()],
        limit,
        "metrics.cost_micros DESC",
    )
    return {"dimension": dimension, **account_context(cid), **result}


@reporting.tool(annotations=READ)
def get_policy_diagnostics(
    campaign_id: Id, customer_id: str | None = None, limit: Count = 200
) -> dict:
    """Read available review state, approval status and policy topic entries for ads."""
    return policy(account(customer_id), campaign_id, limit)
