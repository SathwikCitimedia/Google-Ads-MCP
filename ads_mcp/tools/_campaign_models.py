"""Validated inputs for Search campaign setup."""

from collections import defaultdict
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    model_validator,
)

from ads_mcp.tools.keyword_planning import Keyword
from ads_mcp.tools.marketing import Amount, Description, Headline, Id

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
PathText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=15, pattern=r"^[^/?#\s]+$"
    ),
]
KeywordList = Annotated[list[Keyword], Field(max_length=200)]
Days = Literal[
    "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"
]
StartTime = Annotated[
    str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):(?:00|15|30|45)$")
]
EndTime = Annotated[
    str, StringConstraints(pattern=r"^(?:(?:[01][0-9]|2[0-3]):(?:00|15|30|45)|24:00)$")
]
PositiveLocations = Literal["PRESENCE", "PRESENCE_OR_INTEREST"]
PoliticalStatus = Literal[
    "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING", "CONTAINS_EU_POLITICAL_ADVERTISING"
]
CpcRatio = Annotated[float, Field(gt=0, allow_inf_nan=False)]
STRATEGY_FIELDS = {
    "MANUAL_CPC": ("manual_cpc", ("enhanced_cpc_enabled",)),
    "MAXIMIZE_CLICKS": ("target_spend", ("cpc_bid_ceiling_micros",)),
    "MAXIMIZE_CONVERSIONS": ("maximize_conversions", ("target_cpa_micros",)),
    "MAXIMIZE_CONVERSION_VALUE": ("maximize_conversion_value", ("target_roas",)),
    "TARGET_IMPRESSION_SHARE": (
        "target_impression_share",
        ("location", "location_fraction_micros", "cpc_bid_ceiling_micros"),
    ),
    "PORTFOLIO": ("bidding_strategy", ()),
}


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Bidding(InputModel):
    strategy: Literal[
        "MANUAL_CPC",
        "MAXIMIZE_CLICKS",
        "MAXIMIZE_CONVERSIONS",
        "MAXIMIZE_CONVERSION_VALUE",
        "TARGET_IMPRESSION_SHARE",
        "PORTFOLIO",
    ]
    cpc_bid_ceiling_micros: Amount | None = None
    target_cpa_micros: Amount | None = None
    target_roas: CpcRatio | None = None
    location: (
        Literal["ANYWHERE_ON_PAGE", "TOP_OF_PAGE", "ABSOLUTE_TOP_OF_PAGE"] | None
    ) = None
    location_fraction_micros: (
        Annotated[int, Field(gt=0, le=1_000_000, strict=True)] | None
    ) = None
    portfolio_id: Id | None = None

    @model_validator(mode="after")
    def check_fields(self):
        _, fields = STRATEGY_FIELDS[self.strategy]
        allowed = set(fields).intersection(type(self).model_fields)
        if self.strategy == "PORTFOLIO":
            allowed.add("portfolio_id")
        supplied = set(self.model_dump(exclude_none=True)) - {"strategy"}
        if supplied - allowed:
            raise ValueError(
                f"Unsupported bidding settings for {self.strategy}: {', '.join(sorted(supplied - allowed))}."
            )
        if (
            self.strategy in {"PORTFOLIO", "TARGET_IMPRESSION_SHARE"}
            and allowed - supplied
        ):
            raise ValueError(
                f"Missing bidding settings: {', '.join(sorted(allowed - supplied))}."
            )
        return self

    def to_google(self, cid):
        name, fields = STRATEGY_FIELDS[self.strategy]
        if self.portfolio_id is not None:
            return {name: f"customers/{cid}/biddingStrategies/{self.portfolio_id}"}, [
                name
            ]
        values = self.model_dump(exclude_none=True)
        settings = {key: values[key] for key in fields if key in values}
        if name == "manual_cpc":
            settings["enhanced_cpc_enabled"] = False
        return {name: settings}, [f"{name}.{key}" for key in fields]


class ScheduleWindow(InputModel):
    day: Days
    start: StartTime
    end: EndTime

    @model_validator(mode="after")
    def check_bounds(self):
        if self.end <= self.start:
            raise ValueError(
                "Schedule end must be after start. Split overnight windows at midnight."
            )
        return self

    def to_google(self):
        minutes = {"00": "ZERO", "15": "FIFTEEN", "30": "THIRTY", "45": "FORTY_FIVE"}
        start_hour, start_minute = self.start.split(":")
        end_hour, end_minute = self.end.split(":")
        return {
            "day_of_week": self.day,
            "start_hour": int(start_hour),
            "end_hour": int(end_hour),
            "start_minute": minutes[start_minute],
            "end_minute": minutes[end_minute],
        }


Schedule = Annotated[list[ScheduleWindow], Field(max_length=42)]


def check_schedule(windows):
    by_day = defaultdict(list)
    for window in windows:
        by_day[window.day].append(window)
    for day, intervals in by_day.items():
        if len(intervals) > 6:
            raise ValueError(f"{day} has more than six schedule windows.")
        intervals.sort(key=lambda window: window.start)
        if any(left.end > right.start for left, right in zip(intervals, intervals[1:])):
            raise ValueError(f"Schedule windows overlap on {day}.")


def check_keywords(keywords):
    keys = [
        (" ".join(keyword.text.split()).casefold(), keyword.match_type)
        for keyword in keywords
    ]
    if any(len(text.split()) > 10 for text, _ in keys):
        raise ValueError("A keyword may contain up to ten words.")
    if len(set(keys)) != len(keys):
        raise ValueError("Remove duplicate keyword text and match-type pairs.")


class SearchAd(InputModel):
    headlines: Annotated[list[Headline], Field(min_length=3, max_length=15)]
    descriptions: Annotated[list[Description], Field(min_length=2, max_length=4)]
    final_urls: Annotated[list[HttpUrl], Field(min_length=1, max_length=10)]
    path1: PathText | None = None
    path2: PathText | None = None

    @model_validator(mode="after")
    def check_urls_and_paths(self):
        if self.path2 and not self.path1:
            raise ValueError("path2 requires path1.")
        if any(
            url.username is not None or url.password is not None
            for url in self.final_urls
        ):
            raise ValueError("Final URLs must omit login credentials.")
        return self

    def to_google(self, group):
        data = self.model_dump(mode="json", exclude_none=True)
        urls = data.pop("final_urls")
        return {
            "ad_group": group,
            "status": "PAUSED",
            "ad": {"final_urls": urls, "responsive_search_ad": data},
        }


class AdGroupDraft(InputModel):
    name: Name
    cpc_bid_micros: Amount | None = None
    keywords: KeywordList = Field(default_factory=list)
    negative_keywords: KeywordList = Field(default_factory=list)
    ads: Annotated[list[SearchAd], Field(max_length=10)] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_entries(self):
        check_keywords(self.keywords)
        check_keywords(self.negative_keywords)
        return self

    def to_google(self, campaign):
        result = {
            "campaign": campaign,
            "name": self.name,
            "type_": "SEARCH_STANDARD",
            "status": "PAUSED",
        }
        if self.cpc_bid_micros is not None:
            result["cpc_bid_micros"] = self.cpc_bid_micros
        return result


class SearchCampaign(InputModel):
    name: Name
    eu_political_advertising: PoliticalStatus
    bidding: Bidding
    search_partners: bool = False
    positive_geo_target_type: PositiveLocations = "PRESENCE"
    start_date: date | None = None
    end_date: date | None = None
    geo_ids: Annotated[list[Id], Field(max_length=100)] = Field(default_factory=list)
    excluded_geo_ids: Annotated[list[Id], Field(max_length=100)] = Field(
        default_factory=list
    )
    language_ids: Annotated[list[Id], Field(max_length=50)] = Field(
        default_factory=list
    )
    schedule: Schedule = Field(default_factory=list)
    negative_keywords: KeywordList = Field(default_factory=list)

    @model_validator(mode="after")
    def check_campaign(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date.")
        if set(self.geo_ids) & set(self.excluded_geo_ids):
            raise ValueError("A location cannot be both included and excluded.")
        check_schedule(self.schedule)
        check_keywords(self.negative_keywords)
        return self

    def to_google(self, cid, budget):
        bidding, _ = self.bidding.to_google(cid)
        fields = {
            "name": self.name,
            "campaign_budget": budget,
            "advertising_channel_type": "SEARCH",
            "status": "PAUSED",
            "contains_eu_political_advertising": self.eu_political_advertising,
            "network_settings": {
                "target_google_search": True,
                "target_search_network": self.search_partners,
                "target_content_network": False,
            },
            "geo_target_type_setting": {
                "positive_geo_target_type": self.positive_geo_target_type,
                "negative_geo_target_type": "PRESENCE",
            },
            **bidding,
        }
        if self.start_date:
            fields["start_date_time"] = f"{self.start_date} 00:00:00"
        if self.end_date:
            fields["end_date_time"] = f"{self.end_date} 23:59:59"
        return fields


class CampaignBundle(InputModel):
    campaign: SearchCampaign
    daily_budget_micros: Amount | None = None
    existing_budget_id: Id | None = None
    budget_name: Name | None = None
    ad_groups: Annotated[list[AdGroupDraft], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def check_bundle(self):
        if (self.daily_budget_micros is None) == (self.existing_budget_id is None):
            raise ValueError("Supply either daily_budget_micros or existing_budget_id.")
        if self.existing_budget_id and self.budget_name:
            raise ValueError(
                "budget_name is only available when creating a new budget."
            )
        if len({group.name.casefold() for group in self.ad_groups}) != len(
            self.ad_groups
        ):
            raise ValueError("Use distinct ad group names in a campaign.")
        return self


class CampaignChanges(InputModel):
    name: Name | None = None
    end_date: date | None = None
    clear_end_date: bool = False
    search_partners: bool | None = None
    positive_geo_target_type: PositiveLocations | None = None
    budget_id: Id | None = None

    @model_validator(mode="after")
    def check_end(self):
        if self.clear_end_date and self.end_date is not None:
            raise ValueError("Choose end_date or clear_end_date.")
        return self
