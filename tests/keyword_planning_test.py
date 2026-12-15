"""Exercise planning tool schemas with real v26 messages and mocked API calls."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastmcp import Client
from fastmcp.exceptions import ToolError
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials
import pytest

from ads_mcp import utils
from ads_mcp.server import mcp
from ads_mcp.tools import keyword_planning as planning
from ads_mcp.tools import _keyword_audits as audits


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(planning, "planner_rpc", planning.read_rpc)
    sdk = GoogleAdsClient(
        credentials=AnonymousCredentials(), developer_token="stub", use_proto_plus=True
    )
    services = MagicMock()
    monkeypatch.setattr(utils, "get_googleads_type", sdk.get_type)
    monkeypatch.setattr(
        utils, "get_googleads_service", lambda name: getattr(services, name)
    )
    monkeypatch.setenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID", "123-456-7890")
    ads = services.GoogleAdsService

    def search(customer_id, query):
        row = sdk.get_type("GoogleAdsRow")
        row.customer.currency_code = "INR"
        row.customer.time_zone = "Asia/Kolkata"
        batch = sdk.get_type("SearchGoogleAdsStreamResponse")
        batch.results.append(row)
        batch.field_mask.paths.extend(["customer.currency_code", "customer.time_zone"])
        return [batch]

    ads.search_stream.side_effect = search
    return sdk, services


def invoke(name, **kwargs):
    async def run():
        async with Client(mcp) as client:
            result = await client.call_tool("keyword_planning_" + name, kwargs)
            return result.structured_content

    return asyncio.run(run())


TARGETS = {"geo_ids": ["2356"], "language_id": "1000"}


@pytest.mark.parametrize(
    "tool,parameters,expected",
    [
        (
            "generate_keyword_ideas",
            dict(keywords=["  running shoes  ", "Running Shoes"]),
            "keyword_seed",
        ),
        (
            "generate_keyword_ideas",
            dict(keywords=["running shoes"], landing_page="https://example.com/shoes"),
            "keyword_and_url_seed",
        ),
        (
            "get_keywords_from_website",
            dict(scope="PAGE", url="https://example.com/shoes"),
            "url_seed",
        ),
        (
            "get_keywords_from_website",
            dict(scope="SITE", url="https://example.com/"),
            "site_seed",
        ),
    ],
)
def test_ideas_one_page(setup, tool, parameters, expected):
    sdk, services = setup
    service = services.KeywordPlanIdeaService
    page = sdk.get_type("GenerateKeywordIdeaResponse")
    page.results.append(
        {
            "text": "running sneakers",
            "keyword_idea_metrics": {"avg_monthly_searches": 0},
        }
    )
    page.next_page_token = "next"
    result = MagicMock(spec=["results", "next_page_token"])
    result.results = page.results
    result.next_page_token = page.next_page_token
    service.generate_keyword_ideas.return_value = result
    data = invoke(tool, **TARGETS, **parameters, page_size=4, page_token="start")
    request = service.generate_keyword_ideas.call_args.kwargs["request"]
    assert type(request).pb(request).WhichOneof("seed") == expected
    assert request.customer_id == "1234567890" and request.page_token == "start"
    assert (
        request.page_size == 4 and request.keyword_plan_network.name == "GOOGLE_SEARCH"
    )
    if expected == "keyword_seed":
        assert list(request.keyword_seed.keywords) == ["running shoes"]
    assert list(request.geo_target_constants) == ["geoTargetConstants/2356"]
    assert data["next_page_token"] == "next" and data["currency_code"] == "INR"
    assert data["ideas"][0]["text"] == "running sneakers"
    assert int(data["ideas"][0]["keyword_idea_metrics"]["avg_monthly_searches"]) == 0


def test_historical_grouped_and_missing(setup):
    sdk, services = setup
    rpc = services.KeywordPlanIdeaService.generate_keyword_historical_metrics
    response = sdk.get_type("GenerateKeywordHistoricalMetricsResponse")
    response.results.append(
        {
            "text": "running shoes",
            "close_variants": ["running shoe"],
            "keyword_metrics": {"competition": "LOW"},
        }
    )
    rpc.return_value = response
    result = invoke(
        "get_keyword_historical_metrics",
        keywords=["running shoes", "running shoe", "trail shoes"],
        **TARGETS
    )
    assert result["keywords_without_results"] == ["trail shoes"]
    assert result["results"][0]["keyword_metrics"]["competition"] == "LOW"
    assert "avg_monthly_searches" not in result["results"][0]["keyword_metrics"]
    assert list(rpc.call_args.kwargs["request"].keywords) == [
        "running shoes",
        "running shoe",
        "trail shoes",
    ]


def test_geo_and_themes(setup):
    sdk, services = setup
    geo = sdk.get_type("SuggestGeoTargetConstantsResponse")
    geo.geo_target_constant_suggestions.append(
        {
            "search_term": "Hyderabad",
            "geo_target_constant": {
                "id": 123,
                "name": "Hyderabad",
                "status": "ENABLED",
            },
        }
    )
    services.GeoTargetConstantService.suggest_geo_target_constants.return_value = geo
    assert (
        invoke("resolve_targeting", location_names=["Hyderabad"], country_code="IN")[
            "locations"
        ][0]["id"]
        == "123"
    )
    assert list(
        services.GeoTargetConstantService.suggest_geo_target_constants.call_args.kwargs[
            "request"
        ].location_names.names
    ) == ["Hyderabad"]
    themes = sdk.get_type("GenerateAdGroupThemesResponse")
    themes.ad_group_keyword_suggestions.append(
        {
            "keyword_text": "trainers",
            "suggested_match_type": "EXACT",
            "suggested_ad_group": "customers/1234567890/adGroups/7",
        }
    )
    rpc = services.KeywordPlanIdeaService.generate_ad_group_themes
    rpc.return_value = themes
    assert (
        invoke("generate_ad_group_themes", keywords=["trainers"], ad_group_ids=["7"])[
            "ad_group_keyword_suggestions"
        ][0]["keyword_text"]
        == "trainers"
    )
    assert list(rpc.call_args.kwargs["request"].ad_groups) == [
        "customers/1234567890/adGroups/7"
    ]


def test_forecasts(setup):
    sdk, services = setup
    response = sdk.get_type("GenerateKeywordForecastMetricsResponse")
    response.campaign_forecast_metrics.clicks = 12.5
    rpc = services.KeywordPlanIdeaService.generate_keyword_forecast_metrics
    rpc.return_value = response
    today = datetime.now(planning.ZoneInfo("Asia/Kolkata")).date()
    settings = {
        "geo_ids": ["2356"],
        "language_ids": ["1000"],
        "start_date": str(today + timedelta(days=1)),
        "end_date": str(today + timedelta(days=14)),
        "ad_groups": [
            {"keywords": [{"text": "running shoes", "match_type": "PHRASE"}]}
        ],
    }
    scenarios = [
        {
            "name": "manual",
            "strategy": "MANUAL_CPC",
            "daily_budget_micros": 100000000,
            "max_cpc_micros": 5000000,
        },
        {
            "name": "clicks",
            "strategy": "MAXIMIZE_CLICKS",
            "daily_budget_micros": 120000000,
            "max_cpc_micros": 5500000,
        },
        {
            "name": "leads",
            "strategy": "MAXIMIZE_CONVERSIONS",
            "daily_budget_micros": 140000000,
        },
    ]
    single = invoke(
        "forecast_keyword_performance", settings=settings, scenario=scenarios[0]
    )
    assert single["scenario"]["metrics"] == {"clicks": 12.5}
    rpc.reset_mock()
    result = invoke("compare_keyword_forecasts", settings=settings, scenarios=scenarios)
    assert len(result["scenarios"]) == 3
    requests = [call.kwargs["request"] for call in rpc.call_args_list]
    assert (
        requests[
            0
        ].campaign.bidding_strategy.manual_cpc_bidding_strategy.max_cpc_bid_micros
        == 5000000
    )
    assert (
        requests[
            1
        ].campaign.bidding_strategy.maximize_clicks_bidding_strategy.max_cpc_bid_ceiling_micros
        == 5500000
    )
    assert (
        requests[
            2
        ].campaign.bidding_strategy.maximize_conversions_bidding_strategy.daily_target_spend_micros
        == 140000000
    )
    assert all(
        r.currency_code == "INR" and r.forecast_period.end_date == settings["end_date"]
        for r in requests
    )
    assert all(r.campaign.ad_groups == requests[0].campaign.ad_groups for r in requests)
    with pytest.raises(ToolError):
        invoke(
            "forecast_keyword_performance",
            settings={**settings, "start_date": str(today)},
            scenario=scenarios[0],
        )
    with pytest.raises(ToolError):
        invoke(
            "forecast_keyword_performance",
            settings=settings,
            scenario={**scenarios[0], "max_cpc_micros": None},
        )
    assert rpc.call_count == 3


def test_keyword_inventory(monkeypatch):
    queries = []

    def read(cid, query, limit):
        queries.append(query)
        if "FROM campaign WHERE" in query:
            return {"rows": [{"campaign.advertising_channel_type": "SEARCH"}]}
        if "FROM ad_group WHERE" in query:
            return {"rows": [{"ad_group.id": 7}]}
        if "FROM campaign_shared_set" in query:
            return {
                "rows": [
                    {
                        "campaign_shared_set.shared_set": "customers/1234567890/sharedSets/12"
                    },
                    {
                        "campaign_shared_set.shared_set": "customers/9999999999/sharedSets/42"
                    },
                ],
                "truncated": False,
            }
        if "FROM customer_negative_criterion" in query:
            return {
                "rows": [
                    {
                        "customer_negative_criterion.negative_keyword_list.shared_set": "customers/1234567890/sharedSets/11"
                    }
                ],
                "truncated": False,
            }
        if "FROM shared_criterion" in query:
            return {
                "rows": [
                    {
                        "shared_criterion.keyword.text": "rent",
                        "shared_criterion.keyword.match_type": "BROAD",
                        "shared_criterion.resource_name": "example",
                    }
                ],
                "truncated": False,
            }
        return {"rows": [], "truncated": "negative = FALSE" in query}

    monkeypatch.setattr(audits, "read_query", read)
    result = invoke(
        "get_keyword_inventory",
        customer_id="1234567890",
        campaign_id="1",
        ad_group_id="7",
    )
    assert result["incomplete_sources"] == [
        "POSITIVE_KEYWORDS",
        "CAMPAIGN_NEGATIVE_LIST:customers/9999999999/sharedSets/42",
    ]
    assert [n["source"] for n in result["negative_keywords"]] == [
        "CAMPAIGN_NEGATIVE_LIST",
        "ACCOUNT_NEGATIVE_LIST",
    ]
    assert not any("9999999999" in query for query in queries)


def test_audits():
    def kw(text, match_type):
        return {"text": text, "match_type": match_type}

    candidates = [
        kw("Red running shoes", "EXACT"),
        kw("red  running SHOES", "EXACT"),
        kw("red running shoes", "PHRASE"),
    ]
    negatives = [
        kw("shoes red", "BROAD"),
        kw("running shoes", "PHRASE"),
        kw("shoes running", "PHRASE"),
        kw("running shoes", "EXACT"),
    ]
    result = invoke(
        "find_keyword_conflicts",
        candidates=candidates,
        negative_keywords=negatives,
        limit=1,
    )
    assert result["match_count"] == 6 and result["truncated"]
    output = invoke("find_duplicate_keywords", candidates=candidates)
    assert output["finding_count"] == 2


def test_invalid_seed_rejected(setup):
    _, services = setup
    with pytest.raises(ToolError):
        invoke(
            "get_keywords_from_website",
            url="https://example.com/not-root",
            scope="SITE",
            **TARGETS
        )
    with pytest.raises(ToolError):
        invoke(
            "generate_keyword_ideas",
            keywords=[" shoes"],
            landing_page="https://user:password@example.com",
            **TARGETS
        )
    services.KeywordPlanIdeaService.generate_keyword_ideas.assert_not_called()


def test_rate_spacing(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(planning, "_last_planner_call", {})
    monkeypatch.setattr(planning, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        planning,
        "sleep",
        lambda duration: clock.__setitem__(0, clock[0] + duration + 0.001),
    )
    monkeypatch.setattr(planning, "read_rpc", lambda method, request: clock[0])
    request = SimpleNamespace(customer_id="1234567890")
    first = planning.planner_rpc(None, request)
    second = planning.planner_rpc(None, request)
    other = planning.planner_rpc(None, SimpleNamespace(customer_id="5555555555"))
    assert second - first >= 1.05 and other == second
