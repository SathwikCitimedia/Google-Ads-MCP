"""Helpers for bounded account-scoped GAQL queries."""

from datetime import date
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field, model_validator

from ads_mcp.tools.keyword_planning import read_query

Count = Annotated[int, Field(ge=1, le=1000)]


class Period(BaseModel):
    start: date
    end: date

    @model_validator(mode="after")
    def validate_range(self):
        if self.end < self.start or (self.end - self.start).days > 366:
            raise ValueError("Supply an ordered date range spanning at most 367 days.")
        return self

    def where(self):
        return f"segments.date BETWEEN '{self.start.isoformat()}' AND '{self.end.isoformat()}'"


def query(cid, resource, fields, conditions=(), limit=100, order=None):
    clause = f"SELECT {', '.join(fields)} FROM {resource}"
    if conditions:
        clause += " WHERE " + " AND ".join(conditions)
    if order:
        clause += " ORDER BY " + order
    return read_query(cid, f"{clause} LIMIT {limit + 1}", limit)


def complete(result, label):
    if result["truncated"]:
        raise ToolError(f"{label} exceeds the supported row limit. Narrow the scope.")
    return result["rows"]


def one(result, label):
    rows = complete(result, label)
    if len(rows) != 1:
        raise ToolError(f"{label} is unavailable for this advertiser.")
    return rows[0]


def campaign_scope(campaign_id=None):
    return [f"campaign.id = {campaign_id}"] if campaign_id else []


def require_search(cid, campaign_id):
    row = one(
        query(
            cid,
            "campaign",
            ["campaign.advertising_channel_type", "campaign.status"],
            campaign_scope(campaign_id),
            1,
        ),
        "Campaign",
    )
    if (
        row["campaign.advertising_channel_type"] != "SEARCH"
        or row["campaign.status"] == "REMOVED"
    ):
        raise ToolError("Select a non-removed Search campaign.")
