"""Evidence-based recommendations. Commit actions through the mutation tools."""

from typing import Annotated
from pydantic import Field
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from ads_mcp.tools._verified_queries import (
    Count,
    Period,
    campaign_scope,
    complete,
    query,
)
from ads_mcp.tools.keyword_planning import account_context
from ads_mcp.tools.marketing import Amount, Id, READ, account
from ads_mcp.tools.reporting import compare_performance_periods

optimization = FastMCP("optimization")
CampaignIds = Annotated[list[Id], Field(min_length=2, max_length=20)]


@optimization.tool(annotations=READ)
def find_negative_keyword_candidates(
    campaign_id: Id,
    period: Period,
    minimum_cost_micros: Amount,
    customer_id: str | None = None,
    limit: Count = 100,
) -> dict:
    """Suggest exact negatives for reported searches above a spend threshold with no attributed conversions. Review intent and conversion lag."""
    cid = account(customer_id)
    found = query(
        cid,
        "search_term_view",
        [
            "search_term_view.search_term",
            "search_term_view.status",
            "ad_group.id",
            "metrics.clicks",
            "metrics.cost_micros",
            "metrics.conversions",
        ],
        [
            *campaign_scope(campaign_id),
            period.where(),
            f"metrics.cost_micros >= {minimum_cost_micros}",
            "metrics.conversions = 0",
            # Filter in the query so excluded terms do not use up the limit.
            "search_term_view.status NOT IN ('EXCLUDED', 'ADDED_EXCLUDED')",
        ],
        limit,
        "metrics.cost_micros DESC",
    )
    candidates = [
        {
            "text": row["search_term_view.search_term"],
            "match_type": "EXACT",
            "ad_group_id": row["ad_group.id"],
            "cost_micros": row["metrics.cost_micros"],
            "clicks": row["metrics.clicks"],
        }
        for row in found["rows"]
        if row["search_term_view.status"] not in ("EXCLUDED", "ADDED_EXCLUDED")
    ]
    return {
        **account_context(cid),
        "candidates": candidates,
        "truncated": found["truncated"],
        "caveat": "Observed spend only. Confirm business relevance, conversion delay and negative conflicts before proposing a change.",
    }


@optimization.tool(annotations=READ)
def recommend_budget_reallocation(
    campaign_ids: CampaignIds,
    period: Period,
    transfer_micros: Amount,
    target_cpa_micros: Amount,
    customer_id: str | None = None,
) -> dict:
    """Recommend one capped, budget-neutral move between dedicated Search budgets with enough measured conversions. Advisory only."""
    cid = account(customer_id)
    ids = sorted(set(campaign_ids))
    if len(ids) < 2:
        raise ToolError("Choose at least two different campaigns.")
    rows = complete(
        query(
            cid,
            "campaign",
            [
                "campaign.id",
                "campaign.name",
                "campaign_budget.id",
                "campaign_budget.amount_micros",
                "campaign_budget.explicitly_shared",
                "campaign_budget.period",
                "metrics.cost_micros",
                "metrics.conversions",
            ],
            [
                f"campaign.id IN ({', '.join(ids)})",
                "campaign.advertising_channel_type = 'SEARCH'",
                "campaign.status = 'ENABLED'",
                period.where(),
            ],
            20,
        ),
        "Budget comparison",
    )
    evidence = []
    for row in rows:
        if (
            row["campaign_budget.explicitly_shared"]
            or row["campaign_budget.period"] != "DAILY"
            or row["metrics.conversions"] < 5
        ):
            continue
        evidence.append(
            {
                "campaign_id": str(row["campaign.id"]),
                "budget_id": str(row["campaign_budget.id"]),
                "budget_micros": int(row["campaign_budget.amount_micros"]),
                "conversions": row["metrics.conversions"],
                "observed_cpa_micros": row["metrics.cost_micros"]
                / row["metrics.conversions"],
            }
        )
    donors = sorted(
        (
            row
            for row in evidence
            if row["observed_cpa_micros"] > target_cpa_micros
            and row["budget_micros"] > transfer_micros
        ),
        key=lambda row: -row["observed_cpa_micros"],
    )
    receivers = sorted(
        (row for row in evidence if row["observed_cpa_micros"] <= target_cpa_micros),
        key=lambda row: row["observed_cpa_micros"],
    )
    suggested = None
    if donors and receivers and donors[0]["budget_id"] != receivers[0]["budget_id"]:
        left, right = donors[0], receivers[0]
        suggested = {
            "from": {
                **left,
                "proposed_budget_micros": left["budget_micros"] - transfer_micros,
            },
            "to": {
                **right,
                "proposed_budget_micros": right["budget_micros"] + transfer_micros,
            },
        }
    return {
        **account_context(cid),
        "evidence": evidence,
        "suggested_transfer": suggested,
        "caveat": "Compare conversion goals, attribution and demand before approving. CPA differences do not predict marginal returns.",
    }


@optimization.tool(annotations=READ)
def build_change_plan(
    campaign_id: Id,
    baseline: Period,
    comparison: Period,
    minimum_cost_micros: Amount,
    customer_id: str | None = None,
) -> dict:
    """Combine dated performance evidence with exact negative review candidates. Returns advisory actions only."""
    cid = account(customer_id)
    return {
        "campaign_id": campaign_id,
        "comparison": compare_performance_periods(
            baseline, comparison, campaign_id, cid
        ),
        "negative_review": find_negative_keyword_candidates(
            campaign_id, comparison, minimum_cost_micros, cid, 25
        ),
        "execution": "Review the evidence and obtain separate approval through the selected mutation tool.",
    }
