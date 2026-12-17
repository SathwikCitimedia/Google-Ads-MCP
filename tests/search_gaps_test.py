"""Offline tests for keyword status, device bid adjustments and asset linking."""

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials

from ads_mcp import utils
from ads_mcp.server import mcp
from ads_mcp.tools import marketing as mod

CID = "1234567890"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID", "123-456-7890")


@pytest.fixture
def sdk():
    return GoogleAdsClient(
        credentials=AnonymousCredentials(), developer_token="stub", use_proto_plus=True
    )


def keyword_row(**overrides):
    row = {
        "ad_group_criterion.criterion_id": 5,
        "ad_group_criterion.type": "KEYWORD",
        "ad_group_criterion.negative": False,
        "ad_group_criterion.status": "ENABLED",
        "ad_group_criterion.keyword.text": "digital marketing",
        "ad_group_criterion.keyword.match_type": "PHRASE",
    }
    row.update(overrides)
    return row


ASSETS = {
    "11": {"asset.id": 11, "asset.type": "SITELINK", "asset.sitelink_asset.link_text": "Pricing"},
    "12": {"asset.id": 12, "asset.type": "CALLOUT", "asset.callout_asset.callout_text": "Free audit"},
    "13": {"asset.id": 13, "asset.type": "IMAGE", "asset.name": "logo.png"},
    "14": {"asset.id": 14, "asset.type": "TEXT", "asset.text_asset.text": "Citi Media"},
    "15": {"asset.id": 15, "asset.type": "YOUTUBE_VIDEO", "asset.name": "intro"},
}


DEVICE_IDS = {"DESKTOP": 30000, "MOBILE": 30001, "TABLET": 30002}


def fake_reads(keyword=None, campaign=None, devices=()):
    """devices: (device, bid_modifier) pairs; None means Google sent no bid_modifier."""

    def fetch(cid, query, limit):
        assert cid == CID
        if "FROM ad_group_criterion" in query:
            rows = [] if keyword is None else [keyword]
        elif "FROM campaign " in query:
            rows = [] if campaign is None else [campaign]
        elif "FROM asset " in query:
            wanted = query.split("IN (")[1].rstrip(")").split(", ")
            rows = [ASSETS[i] for i in wanted if i in ASSETS]
        else:
            raise AssertionError(query)
        return dict(row_count=len(rows), rows=rows, truncated=False)

    fetch.devices = devices
    return fetch


def device_service(sdk, devices):
    """GoogleAdsService stand-in that streams device criteria as Google does."""

    def search_stream(customer_id, query):
        assert customer_id == CID and "campaign_criterion.type = 'DEVICE'" in query
        response = sdk.get_type("SearchGoogleAdsStreamResponse")
        for device, modifier in devices:
            row = sdk.get_type("GoogleAdsRow")
            criterion = row.campaign_criterion
            criterion.resource_name = f"customers/{CID}/campaignCriteria/9~{DEVICE_IDS[device]}"
            criterion.device.type_ = getattr(sdk.enums.DeviceEnum, device)
            if modifier is not None:
                criterion.bid_modifier = modifier
            response.results.append(row)
        return [response]

    svc = MagicMock()
    svc.search_stream.side_effect = search_stream
    return svc


def run_tool(sdk, name, args, reads, commit=True):
    """Preview, then commit with the returned checksum. Returns (preview, requests)."""

    async def go():
        svc = MagicMock()
        svc.mutate.return_value = sdk.get_type("MutateGoogleAdsResponse")
        with patch.object(utils, "get_googleads_client", return_value=sdk), patch.object(
            utils, "get_googleads_service_from_client", return_value=svc
        ), patch.object(mod, "fetch", side_effect=reads), patch.object(
            utils, "get_googleads_service", return_value=device_service(sdk, reads.devices)
        ):
            async with Client(mcp) as client:
                result = await client.call_tool("google_ads_" + name, args)
                preview = json.loads(result.content[0].text)
                assert preview["status"] == "PROPOSED"
                assert svc.mutate.call_args.kwargs["request"].validate_only
                if commit:
                    done = await client.call_tool(
                        "google_ads_" + name,
                        {**args, "validate_only": False, "checksum": preview["checksum"]},
                    )
                    assert json.loads(done.content[0].text)["status"] == "COMMITTED"
                    assert not svc.mutate.call_args.kwargs["request"].validate_only
                return preview, [c.kwargs["request"] for c in svc.mutate.call_args_list]

    return asyncio.run(go())


def expect_error(sdk, name, args, reads, text):
    async def go():
        svc = MagicMock()
        with patch.object(utils, "get_googleads_client", return_value=sdk), patch.object(
            utils, "get_googleads_service_from_client", return_value=svc
        ), patch.object(mod, "fetch", side_effect=reads), patch.object(
            utils, "get_googleads_service", return_value=device_service(sdk, reads.devices)
        ):
            async with Client(mcp) as client:
                with pytest.raises(ToolError, match=text):
                    await client.call_tool("google_ads_" + name, args)
        svc.mutate.assert_not_called()

    asyncio.run(go())


# Keyword status


def test_pause_keyword(sdk):
    preview, reqs = run_tool(
        sdk,
        "update_keyword_status",
        {"ad_group_id": "2", "criterion_id": "5", "status": "PAUSED"},
        fake_reads(keyword=keyword_row()),
    )
    op = reqs[0].mutate_operations[0].ad_group_criterion_operation
    assert op.update.resource_name == f"customers/{CID}/adGroupCriteria/2~5"
    assert op.update.status.name == "PAUSED"
    assert list(op.update_mask.paths) == ["status"]
    item = preview["change_items"][0]
    assert item["entity_readable"] == 'keyword "digital marketing" (PHRASE)'
    assert (item["original_value_readable"], item["value_readable"]) == ("ENABLED", "PAUSED")


def test_remove_keyword(sdk):
    _, reqs = run_tool(
        sdk,
        "update_keyword_status",
        {"ad_group_id": "2", "criterion_id": "5", "status": "REMOVED"},
        fake_reads(keyword=keyword_row(**{"ad_group_criterion.status": "PAUSED"})),
        commit=False,
    )
    op = reqs[0].mutate_operations[0].ad_group_criterion_operation
    assert op.remove == f"customers/{CID}/adGroupCriteria/2~5"


@pytest.mark.parametrize(
    "row,text",
    [
        (None, "has no keyword"),
        (keyword_row(**{"ad_group_criterion.negative": True}), "not a positive keyword"),
        (keyword_row(**{"ad_group_criterion.type": "AGE_RANGE"}), "not a positive keyword"),
        (keyword_row(**{"ad_group_criterion.status": "REMOVED"}), "already removed"),
    ],
)
def test_keyword_status_refusals(sdk, row, text):
    expect_error(
        sdk,
        "update_keyword_status",
        {"ad_group_id": "2", "criterion_id": "5", "status": "ENABLED"},
        fake_reads(keyword=row),
        text,
    )


# Device bid adjustments

CAMPAIGN = {
    "campaign.id": 9,
    "campaign.name": "Brand",
    "campaign.status": "PAUSED",
    "campaign.bidding_strategy_type": "MANUAL_CPC",
}
MOBILE = ("MOBILE", 0.9)


def test_device_adjustments_update_and_create(sdk):
    preview, reqs = run_tool(
        sdk,
        "set_device_bid_adjustments",
        {
            "campaign_id": "9",
            "adjustments": [
                {"device": "MOBILE", "percent": 20},
                {"device": "TABLET", "percent": -100},
                {"device": "DESKTOP", "percent": 0},
            ],
        },
        fake_reads(campaign=CAMPAIGN, devices=[MOBILE]),
    )
    ops = reqs[0].mutate_operations
    assert len(ops) == 3 and len(reqs) == 2  # one atomic request each for preview and commit
    mobile, tablet, desktop = (op.campaign_criterion_operation for op in ops)
    assert mobile.update.resource_name.endswith("/campaignCriteria/9~30001")
    assert mobile.update.bid_modifier == pytest.approx(1.2)
    assert list(mobile.update_mask.paths) == ["bid_modifier"]
    assert tablet.create.campaign == f"customers/{CID}/campaigns/9"
    assert tablet.create.device.type_.name == "TABLET"
    assert type(tablet.create).pb(tablet.create).HasField("bid_modifier")
    assert tablet.create.bid_modifier == 0.0
    assert desktop.create.bid_modifier == 1.0
    values = [(i["original_value_readable"], i["value_readable"]) for i in preview["change_items"]]
    assert values == [
        ("-10%", "+20%"),
        ("no adjustment", "-100% (device excluded)"),
        ("no adjustment", "no adjustment"),
    ]


def test_device_adjustment_reads_field_presence(sdk):
    # Google omits bid_modifier when no adjustment is set; 0 means the device is excluded.
    preview, reqs = run_tool(
        sdk,
        "set_device_bid_adjustments",
        {"campaign_id": "9", "adjustments": [{"device": "MOBILE", "percent": 15}, {"device": "TABLET", "percent": 0}]},
        fake_reads(campaign=CAMPAIGN, devices=[("MOBILE", None), ("TABLET", 0.0), ("DESKTOP", None)]),
        commit=False,
    )
    ops = [op.campaign_criterion_operation for op in reqs[0].mutate_operations]
    assert [op.update.resource_name.split("~")[-1] for op in ops] == ["30001", "30002"]
    assert [op.update.bid_modifier for op in ops] == [pytest.approx(1.15), 1.0]
    values = [(i["original_value_readable"], i["value_readable"]) for i in preview["change_items"]]
    assert values == [("no adjustment", "+15%"), ("-100% (device excluded)", "no adjustment")]


def test_device_adjustments_note_smart_bidding(sdk):
    smart = {**CAMPAIGN, "campaign.bidding_strategy_type": "MAXIMIZE_CONVERSIONS"}
    preview, _ = run_tool(
        sdk,
        "set_device_bid_adjustments",
        {"campaign_id": "9", "adjustments": [{"device": "MOBILE", "percent": 30}, {"device": "TABLET", "percent": -100}]},
        fake_reads(campaign=smart, devices=[MOBILE]),
        commit=False,
    )
    assert "ignored" in preview["change_items"][0]["value_readable"]
    assert "ignored" not in preview["change_items"][1]["value_readable"]


@pytest.mark.parametrize(
    "adjustments,campaign,text",
    [
        ([{"device": "MOBILE", "percent": -95}], CAMPAIGN, "-100 to exclude"),
        ([{"device": "MOBILE", "percent": 901}], CAMPAIGN, "less than or equal"),
        ([{"device": "CONNECTED_TV", "percent": 10}], CAMPAIGN, "MOBILE"),
        ([{"device": "MOBILE", "percent": 10}, {"device": "MOBILE", "percent": 5}], CAMPAIGN, "each device once"),
        ([{"device": "MOBILE", "percent": 10}], None, "not found"),
        ([{"device": "MOBILE", "percent": 10}], {**CAMPAIGN, "campaign.status": "REMOVED"}, "not found"),
    ],
)
def test_device_adjustment_refusals(sdk, adjustments, campaign, text):
    expect_error(
        sdk,
        "set_device_bid_adjustments",
        {"campaign_id": "9", "adjustments": adjustments},
        fake_reads(campaign=campaign, devices=[MOBILE]),
        text,
    )


def test_device_checksum_is_bound_to_values(sdk):
    async def go():
        svc = MagicMock()
        svc.mutate.return_value = sdk.get_type("MutateGoogleAdsResponse")
        reads = fake_reads(campaign=CAMPAIGN, devices=[MOBILE])
        args = {"campaign_id": "9", "adjustments": [{"device": "MOBILE", "percent": 20}]}
        with patch.object(utils, "get_googleads_client", return_value=sdk), patch.object(
            utils, "get_googleads_service_from_client", return_value=svc
        ), patch.object(mod, "fetch", side_effect=reads), patch.object(
            utils, "get_googleads_service", return_value=device_service(sdk, reads.devices)
        ):
            async with Client(mcp) as client:
                result = await client.call_tool("google_ads_set_device_bid_adjustments", args)
                checksum = json.loads(result.content[0].text)["checksum"]
                changed = {"campaign_id": "9", "adjustments": [{"device": "MOBILE", "percent": 90}]}
                with pytest.raises(ToolError, match="checksum"):
                    await client.call_tool(
                        "google_ads_set_device_bid_adjustments",
                        {**changed, "validate_only": False, "checksum": checksum},
                    )
        assert svc.mutate.call_count == 1

    asyncio.run(go())


# Asset linking


def test_link_assets_to_campaign(sdk):
    preview, reqs = run_tool(
        sdk,
        "link_assets",
        {"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["11", "12", "13"]},
        fake_reads(),
    )
    ops = [op.campaign_asset_operation.create for op in reqs[0].mutate_operations]
    assert [op.asset for op in ops] == [f"customers/{CID}/assets/{i}" for i in ("11", "12", "13")]
    assert {op.campaign for op in ops} == {f"customers/{CID}/campaigns/9"}
    assert [op.field_type.name for op in ops] == ["SITELINK", "CALLOUT", "AD_IMAGE"]
    labels = [i["entity_readable"] for i in preview["change_items"]]
    assert labels[0] == 'SITELINK asset "Pricing" (11)'
    assert preview["change_items"][0]["primary_key_readable"] == "campaign 9"


def test_link_assets_to_account_and_ad_group(sdk):
    _, reqs = run_tool(
        sdk,
        "link_assets",
        {"level": "ACCOUNT", "asset_ids": ["13"], "field_type": "BUSINESS_LOGO"},
        fake_reads(),
        commit=False,
    )
    op = reqs[0].mutate_operations[0].customer_asset_operation.create
    assert op.asset == f"customers/{CID}/assets/13" and op.field_type.name == "BUSINESS_LOGO"
    _, reqs = run_tool(
        sdk,
        "link_assets",
        {"level": "AD_GROUP", "resource_id": "4", "asset_ids": ["14"], "field_type": "BUSINESS_NAME"},
        fake_reads(),
        commit=False,
    )
    op = reqs[0].mutate_operations[0].ad_group_asset_operation.create
    assert op.ad_group == f"customers/{CID}/adGroups/4" and op.field_type.name == "BUSINESS_NAME"


def test_unlink_assets(sdk):
    _, reqs = run_tool(
        sdk,
        "link_assets",
        {"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["11"], "action": "UNLINK"},
        fake_reads(),
    )
    assert reqs[0].mutate_operations[0].campaign_asset_operation.remove == (
        f"customers/{CID}/campaignAssets/9~11~SITELINK"
    )
    _, reqs = run_tool(
        sdk,
        "link_assets",
        {"level": "ACCOUNT", "asset_ids": ["12"], "action": "UNLINK"},
        fake_reads(),
        commit=False,
    )
    assert reqs[0].mutate_operations[0].customer_asset_operation.remove == (
        f"customers/{CID}/customerAssets/12~CALLOUT"
    )


@pytest.mark.parametrize(
    "args,text",
    [
        ({"level": "ACCOUNT", "resource_id": "9", "asset_ids": ["11"]}, "Omit resource_id"),
        ({"level": "CAMPAIGN", "asset_ids": ["11"]}, "Omit resource_id"),
        ({"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["11", "11"]}, "each asset ID once"),
        ({"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["11", "99"]}, "not found: 99"),
        ({"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["14"]}, "BUSINESS_NAME"),
        ({"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["15"]}, "cannot be linked"),
        (
            {"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["12"], "field_type": "BUSINESS_LOGO"},
            "not BUSINESS_LOGO",
        ),
        ({"level": "CAMPAIGN", "resource_id": "9", "asset_ids": ["11 OR 1"]}, "pattern"),
    ],
)
def test_link_assets_refusals(sdk, args, text):
    expect_error(sdk, "link_assets", args, fake_reads(), text)
