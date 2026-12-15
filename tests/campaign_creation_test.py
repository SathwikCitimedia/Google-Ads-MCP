"""MCP calls and real v26 mutation messages with isolated Google API responses."""

import asyncio
from copy import deepcopy
import json
from unittest.mock import MagicMock

from fastmcp import Client
from fastmcp.exceptions import ToolError
from google.ads.googleads.client import GoogleAdsClient
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
import pytest

from ads_mcp import utils
from ads_mcp.server import mcp
from ads_mcp.tools import campaign_creation, _campaign_clone

CID = "1234567890"
EU = "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"
BIDDING = {"strategy": "MANUAL_CPC"}
KEYWORD = {"text": "running shoes", "match_type": "PHRASE"}
WINDOW = {"day": "MONDAY", "start": "08:15", "end": "24:00"}
CAMPAIGN = {
    "name": "Demo Search",
    "eu_political_advertising": EU,
    "bidding": BIDDING,
    "search_partners": True,
    "geo_ids": ["2356"],
    "excluded_geo_ids": ["2840"],
    "language_ids": ["1000"],
    "schedule": [WINDOW],
    "negative_keywords": [{"text": "jobs", "match_type": "BROAD"}],
    "start_date": "2030-06-01",
    "end_date": "2030-07-01",
}
AD = {
    "headlines": [
        {"text": "Run With Us", "pinned_field": "HEADLINE_1"},
        {"text": "Find Your Trainers"},
        {"text": "Shop Running Shoes"},
    ],
    "descriptions": [
        {"text": "Discover our range of running shoes."},
        {"text": "Browse trainers and pick a pair."},
    ],
    "final_urls": ["https://example.com/running"],
    "path1": "running",
}
GROUP = {
    "name": "Trainers",
    "cpc_bid_micros": 3_000_000,
    "keywords": [KEYWORD],
    "negative_keywords": [{"text": "used", "match_type": "PHRASE"}],
    "ads": [AD],
}
BUNDLE = {
    "campaign": CAMPAIGN,
    "daily_budget_micros": 1_000_000_000,
    "ad_groups": [GROUP, {**GROUP, "name": "Running shoes"}],
}


@pytest.fixture
def rpc(monkeypatch):
    sdk = GoogleAdsClient(
        credentials=AnonymousCredentials(), developer_token="stub", use_proto_plus=True
    )
    service = MagicMock()
    calls = []

    def mutate(request, retry, timeout):
        calls.append(type(request).deserialize(type(request).serialize(request)))
        assert retry is None
        assert timeout == 60
        response = sdk.get_type("MutateGoogleAdsResponse")
        if not request.validate_only:
            for index, op in enumerate(request.mutate_operations, 10):
                name = (
                    type(op).pb(op).WhichOneof("operation").removesuffix("_operation")
                )
                result = sdk.get_type("MutateOperationResponse")
                setattr(
                    result,
                    name + "_result",
                    {"resource_name": f"customers/{CID}/example/{index}"},
                )
                response.mutate_operation_responses.append(result)
        return response

    service.mutate.side_effect = mutate
    monkeypatch.setattr(utils, "get_googleads_client", lambda: sdk)
    monkeypatch.setattr(utils, "get_googleads_service_from_client", lambda *_: service)
    monkeypatch.setenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID", CID)
    return service.mutate, calls


def call(name, params):
    async def invoke():
        async with Client(mcp) as client:
            result = await client.call_tool("campaign_creation_" + name, params)
            return json.loads(result.content[0].text)

    return asyncio.run(invoke())


def propose_commit(name, params):
    proposal = call(name, params)
    assert proposal["status"] == "PROPOSED" and proposal["change_items"]
    result = call(
        name, {**params, "validate_only": False, "checksum": proposal["checksum"]}
    )
    assert result["status"] == "COMMITTED" and result["results"]
    return result


@pytest.mark.parametrize(
    "name, params, resource, mask",
    [
        (
            "create_campaign_budget",
            {"name": "Budget", "daily_budget_micros": 1000000},
            "campaign_budget",
            [],
        ),
        (
            "create_search_campaign",
            {"campaign": CAMPAIGN, "budget_id": "5"},
            "campaign",
            [],
        ),
        ("create_ad_group", {"campaign_id": "6", "ad_group": GROUP}, "ad_group", []),
        (
            "add_keywords",
            {"ad_group_id": "7", "keywords": [KEYWORD]},
            "ad_group_criterion",
            [],
        ),
        (
            "update_campaign",
            {
                "campaign_id": "6",
                "changes": {
                    "clear_end_date": True,
                    "search_partners": False,
                    "budget_id": "5",
                },
            },
            "campaign",
            [
                "end_date_time",
                "network_settings.target_search_network",
                "campaign_budget",
            ],
        ),
        (
            "update_ad_group",
            {"ad_group_id": "7", "name": "Updated", "cpc_bid_micros": 10000},
            "ad_group",
            ["name", "cpc_bid_micros"],
        ),
        (
            "update_ad_status",
            {"ad_group_id": "7", "ad_id": "8", "status": "PAUSED"},
            "ad_group_ad",
            ["status"],
        ),
        (
            "update_ad_status",
            {"ad_group_id": "7", "ad_id": "8", "status": "REMOVED"},
            "ad_group_ad",
            [],
        ),
        (
            "configure_bidding_strategy",
            {"campaign_id": "6", "bidding": {"strategy": "MAXIMIZE_CONVERSIONS"}},
            "campaign",
            ["maximize_conversions.target_cpa_micros"],
        ),
        (
            "configure_bidding_strategy",
            {
                "campaign_id": "6",
                "bidding": {"strategy": "PORTFOLIO", "portfolio_id": "123"},
            },
            "campaign",
            ["bidding_strategy"],
        ),
    ],
)
def test_individual_operations(rpc, name, params, resource, mask):
    _, calls = rpc
    propose_commit(name, params)
    assert [request.validate_only for request in calls] == [True, False]
    assert all(
        request.customer_id == CID and request.partial_failure is False
        for request in calls
    )
    operation = getattr(calls[0].mutate_operations[0], resource + "_operation")
    assert list(operation.update_mask.paths) == mask
    if name == "update_campaign":
        assert operation.update.end_date_time == ""
        assert operation.update.network_settings.target_search_network is False
    if name == "update_ad_status" and params["status"] == "REMOVED":
        assert operation.remove == f"customers/{CID}/adGroupAds/7~8"
    if name == "configure_bidding_strategy":
        field = (
            "bidding_strategy"
            if params["bidding"]["strategy"] == "PORTFOLIO"
            else "maximize_conversions"
        )
        assert field in operation.update


def test_validate_and_commit_bundle(rpc):
    _, calls = rpc
    params = {"bundle": BUNDLE}
    proposal = call("validate_campaign", params)
    request = calls[0]
    ops = request.mutate_operations
    assert (
        proposal["status"] == "PROPOSED"
        and request.validate_only
        and not request.partial_failure
    )
    assert ops[0].campaign_budget_operation.create.amount_micros == 1_000_000_000
    assert not ops[0].campaign_budget_operation.create.explicitly_shared
    campaign = ops[1].campaign_operation.create
    assert (
        campaign.status.name == "PAUSED"
        and campaign.advertising_channel_type.name == "SEARCH"
    )
    assert campaign.campaign_budget == f"customers/{CID}/campaignBudgets/-1"
    assert (
        campaign.start_date_time == "2030-06-01 00:00:00"
        and campaign.end_date_time == "2030-07-01 23:59:59"
    )
    assert campaign.network_settings.target_google_search is True
    assert campaign.network_settings.target_search_network is True
    assert campaign.network_settings.target_content_network is False
    assert campaign.contains_eu_political_advertising.name == EU
    criteria = [
        op.campaign_criterion_operation.create
        for op in ops
        if "campaign_criterion_operation" in op
    ]
    assert [criterion.negative for criterion in criteria] == [
        False,
        True,
        False,
        False,
        True,
    ]
    assert (
        criteria[3].ad_schedule.start_minute.name == "FIFTEEN"
        and criteria[3].ad_schedule.end_hour == 24
    )
    groups = [op.ad_group_operation.create for op in ops if "ad_group_operation" in op]
    ads = [
        op.ad_group_ad_operation.create for op in ops if "ad_group_ad_operation" in op
    ]
    assert {item.resource_name for item in groups} == {
        f"customers/{CID}/adGroups/-3",
        f"customers/{CID}/adGroups/-4",
    }
    assert all(
        group.status.name == "PAUSED"
        and group.type_.name == "SEARCH_STANDARD"
        and group.campaign == campaign.resource_name
        for group in groups
    )
    assert {item.ad_group for item in ads} == {group.resource_name for group in groups}
    assert all(
        ad.status.name == "PAUSED"
        and ad.ad.responsive_search_ad.headlines[0].pinned_field.name == "HEADLINE_1"
        for ad in ads
    )

    approval = {"validate_only": False, "checksum": proposal["checksum"]}
    with pytest.raises(ToolError):
        call("create_campaign_bundle", {**params, "validate_only": False})
    with pytest.raises(ToolError):
        call(
            "create_campaign_bundle",
            {**params, "customer_id": "4444444444", **approval},
        )
    with pytest.raises(ToolError):
        call(
            "create_campaign_bundle",
            {"bundle": {**BUNDLE, "daily_budget_micros": 2000}, **approval},
        )
    assert len(calls) == 1
    result = call("create_campaign_bundle", {**params, **approval})
    assert len(result["results"]) == len(ops)
    assert calls[1].mutate_operations == ops and not calls[1].validate_only


def test_validate_refuses_commit_parameter(rpc):
    # Even a caller supplying unknown options cannot choose a write in this tool.
    _, calls = rpc
    try:
        call("validate_campaign", {"bundle": BUNDLE, "validate_only": False})
    except ToolError:
        pass
    assert all(request.validate_only for request in calls)


@pytest.mark.parametrize(
    "mutate_bundle",
    [
        lambda draft: draft["campaign"].update(
            schedule=[WINDOW, {"day": "MONDAY", "start": "10:00", "end": "11:00"}]
        ),
        lambda draft: draft["campaign"].update(excluded_geo_ids=["2356"]),
        lambda draft: draft["campaign"].update(
            bidding={"strategy": "MANUAL_CPC", "target_cpa_micros": 2}
        ),
        lambda draft: draft["campaign"].update(
            bidding={"strategy": "TARGET_IMPRESSION_SHARE", "location": "TOP_OF_PAGE"}
        ),
        lambda draft: draft.update(existing_budget_id="10"),
        lambda draft: draft["ad_groups"][0].update(keywords=[KEYWORD, KEYWORD]),
        lambda draft: draft["ad_groups"][0]["ads"][0].update(
            final_urls=["https://user:pw@example.com/"]
        ),
    ],
)
def test_input_errors_do_not_send_rpc(rpc, mutate_bundle):
    _, calls = rpc
    bundle = deepcopy(BUNDLE)
    mutate_bundle(bundle)
    with pytest.raises(ToolError):
        call("validate_campaign", {"bundle": bundle})
    assert not calls


def schedule_row(resource_suffix="5", start_hour=8, end_hour=11):
    key = "campaign_criterion.ad_schedule."
    return {
        "campaign_criterion.resource_name": f"customers/{CID}/campaignCriteria/6~{resource_suffix}",
        key + "day_of_week": "MONDAY",
        key + "start_hour": start_hour,
        key + "end_hour": end_hour,
        key + "start_minute": "FIFTEEN",
        key + "end_minute": "ZERO",
    }


def test_schedule_atomic_replace_and_drift(rpc, monkeypatch):
    _, calls = rpc
    items = [schedule_row()]
    monkeypatch.setattr(
        campaign_creation, "read_query", lambda *_: {"rows": items, "truncated": False}
    )
    params = {"campaign_id": "6", "windows": [WINDOW]}
    proposal = call("configure_ad_schedule", params)
    first, second = calls[0].mutate_operations
    assert first.campaign_criterion_operation.remove.endswith("6~5")
    assert second.campaign_criterion_operation.create.ad_schedule.end_hour == 24
    items[:] = [schedule_row("7")]
    with pytest.raises(ToolError):
        call(
            "configure_ad_schedule",
            {**params, "validate_only": False, "checksum": proposal["checksum"]},
        )
    assert len(calls) == 1
    propose_commit("configure_ad_schedule", params)
    propose_commit("configure_ad_schedule", {"campaign_id": "6", "windows": []})
    assert len(calls[-1].mutate_operations) == 1


def test_commit_timeout_reports_unknown_and_never_retries(rpc):
    service, calls = rpc
    params = {"name": "Budget", "daily_budget_micros": 1000000}
    proposal = call("create_campaign_budget", params)
    service.side_effect = DeadlineExceeded("simulated timeout")
    with pytest.raises(ToolError, match="outcome is uncertain"):
        call(
            "create_campaign_budget",
            {**params, "validate_only": False, "checksum": proposal["checksum"]},
        )
    assert len(calls) == 1 and service.call_count == 2


def test_duplicate_campaign(rpc, monkeypatch):
    _, calls = rpc

    def read(cid, query, limit):
        if "FROM campaign WHERE" in query:
            rows = [
                {
                    "campaign.advertising_channel_type": "SEARCH",
                    "campaign.bidding_strategy": "",
                    "campaign.bidding_strategy_type": "MANUAL_CPC",
                    "campaign.network_settings.target_search_network": False,
                    "campaign.geo_target_type_setting.positive_geo_target_type": "PRESENCE",
                }
            ]
        elif "FROM campaign_criterion" in query:
            rows = [
                {
                    **schedule_row(),
                    "campaign_criterion.type": "AD_SCHEDULE",
                    "campaign_criterion.negative": False,
                },
                {
                    "campaign_criterion.type": "LOCATION",
                    "campaign_criterion.negative": False,
                    "campaign_criterion.location.geo_target_constant": "geoTargetConstants/2356",
                },
            ]
        elif "FROM ad_group WHERE" in query:
            rows = [
                {
                    "ad_group.id": 7,
                    "ad_group.name": "Shoes",
                    "ad_group.cpc_bid_micros": 2000000,
                }
            ]
        elif "FROM ad_group_criterion" in query:
            rows = [
                {
                    "ad_group.id": 7,
                    "ad_group_criterion.negative": False,
                    "ad_group_criterion.keyword.text": "trail shoes",
                    "ad_group_criterion.keyword.match_type": "EXACT",
                }
            ]
        elif "FROM ad_group_ad" in query:
            key = "ad_group_ad.ad.responsive_search_ad."
            rows = [
                {
                    "ad_group.id": 7,
                    "ad_group_ad.ad.final_urls": ["https://example.com"],
                    key
                    + "headlines": [
                        {"text": "Run", "pinned_field": 2},
                        {"text": "Shop"},
                        {"text": "Try"},
                    ],
                    key + "descriptions": [{"text": "About."}, {"text": "Go."}],
                    key + "path1": "trail",
                    key + "path2": "",
                }
            ]
        else:
            raise AssertionError(query)
        return {"rows": rows, "truncated": False}

    monkeypatch.setattr(_campaign_clone, "read_query", read)
    params = {
        "source_campaign_id": "9",
        "name": "New campaign",
        "daily_budget_micros": 50_000_000,
        "eu_political_advertising": EU,
    }
    assert "copy_scope" in propose_commit("duplicate_campaign", params)
    campaign = calls[0].mutate_operations[1].campaign_operation.create
    assert campaign.status.name == "PAUSED" and campaign.name == "New campaign"
    ad = calls[-1].mutate_operations[-1].ad_group_ad_operation.create
    assert (
        ad.status.name == "PAUSED"
        and ad.ad.responsive_search_ad.headlines[0].pinned_field.name == "HEADLINE_1"
    )


def test_incomplete_commit_receipt_warns_instead_of_telling_agent_to_retry(rpc):
    service, calls = rpc
    params = {"name": "Budget", "daily_budget_micros": 1000000}
    proposal = call("create_campaign_budget", params)
    from google.ads.googleads.v26.services.types.google_ads_service import (
        MutateGoogleAdsResponse,
    )

    service.side_effect = None
    service.return_value = MutateGoogleAdsResponse()
    result = call(
        "create_campaign_budget",
        {**params, "validate_only": False, "checksum": proposal["checksum"]},
    )
    assert result["status"] == "COMMITTED"
    assert "Verify the result" in result["warning"]
    assert service.call_count == 2
