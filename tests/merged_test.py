"""Offline integration tests. No network requests or developer token required."""

import asyncio, json, os
from unittest.mock import MagicMock, patch
import pytest
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials
from fastmcp import Client
from fastmcp.exceptions import ToolError
from ads_mcp.server import mcp
from ads_mcp.tools import marketing as mod
from ads_mcp import utils


@pytest.fixture
def sdk():
    return GoogleAdsClient(
        credentials=AnonymousCredentials(), developer_token="stub", use_proto_plus=True
    )


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID", "123-456-7890")


def test_fields_exist(sdk):
    for fields in mod.FIELDS.values():
        for field in fields.split(", "):
            obj = sdk.get_type("GoogleAdsRow")
            for path in field.split("."):
                obj = getattr(obj, path)


@pytest.mark.parametrize(
    "name,inputs,kind,verb",
    [
        (
            "update_campaign_budget",
            dict(campaign_budget_id="7", new_daily_budget_micros=2000000),
            "campaign_budget",
            "update",
        ),
        (
            "update_campaign_status",
            dict(campaign_id="9", status="PAUSED"),
            "campaign",
            "update",
        ),
        (
            "update_ad_group_status",
            dict(ad_group_id="9", status="ENABLED"),
            "ad_group",
            "update",
        ),
        (
            "update_ad_group_status",
            dict(ad_group_id="9", status="REMOVED"),
            "ad_group",
            "remove",
        ),
        (
            "update_campaign_status",
            dict(campaign_id="9", status="REMOVED"),
            "campaign",
            "remove",
        ),
        (
            "update_keyword_bid",
            dict(ad_group_id="2", criterion_id="5", new_cpc_bid_micros=5),
            "ad_group_criterion",
            "update",
        ),
        (
            "create_responsive_search_ad",
            dict(
                ad_group_id="3",
                headlines=[
                    {"text": "First", "pinned_field": "HEADLINE_1"},
                    {"text": "Second"},
                    {"text": "Third"},
                ],
                descriptions=[{"text": "Description one"}, {"text": "Description two"}],
                final_urls=["https://example.com"],
            ),
            "ad_group_ad",
            "create",
        ),
    ],
)
def test_write(sdk, name, inputs, kind, verb):
    async def run():
        svc = MagicMock()
        svc.mutate.return_value = sdk.get_type("MutateGoogleAdsResponse")
        with patch.object(
            utils, "get_googleads_client", return_value=sdk
        ), patch.object(utils, "get_googleads_service_from_client", return_value=svc):
            async with Client(mcp) as client:

                async def call(**extra):
                    result = await client.call_tool(
                        "google_ads_" + name, {**inputs, **extra}
                    )
                    return json.loads(result.content[0].text)

                proposed = await call()
                assert proposed["status"] == "PROPOSED"
                req = svc.mutate.call_args.kwargs["request"]
                assert req.validate_only and req.customer_id == "1234567890"
                op = getattr(req.mutate_operations[0], kind + "_operation")
                data = getattr(op, verb)
                if verb == "remove":
                    assert data.startswith("customers/1234567890/")
                elif verb == "create":
                    assert data.status.name == "PAUSED"
                    assert (
                        data.ad.responsive_search_ad.headlines[0].pinned_field.name
                        == "HEADLINE_1"
                    )
                else:
                    assert data.resource_name.startswith("customers/1234567890/")
                    assert list(op.update_mask.paths) == [
                        {
                            "campaign_budget": "amount_micros",
                            "ad_group_criterion": "cpc_bid_micros",
                        }.get(kind, "status")
                    ]
                auth = dict(validate_only=False, checksum=proposed["checksum"])
                with pytest.raises(ToolError):
                    await call(validate_only=False)
                with pytest.raises(ToolError):
                    await call(customer_id="3333333333", **auth)
                if kind == "campaign_budget":
                    with pytest.raises(ToolError):
                        await call(new_daily_budget_micros=3, **auth)
                assert svc.mutate.call_count == 1
                assert (await call(**auth))["status"] == "COMMITTED"
                assert not svc.mutate.call_args.kwargs["request"].validate_only

    asyncio.run(run())


def test_reports_and_aliases(sdk):
    async def run():
        svc = MagicMock()
        svc.list_accessible_customers.return_value.resource_names = [
            "customers/1234567890"
        ]
        svc.search_stream.return_value = []
        with patch.object(
            utils, "get_googleads_service", return_value=svc
        ), patch.object(mod, "manage_negative_keywords", return_value="ok") as neg:
            async with Client(mcp) as c:
                names = [t.name for t in await c.list_tools()]
                assert len(names) == len(set(names)) == 82
                assert len([n for n in names if n.startswith("google_ads_")]) == 18
                await c.call_tool("google_ads_list_accounts", {})
                svc.list_accessible_customers.assert_called_once()
                for tool, resource in zip(
                    [
                        "campaign_performance",
                        "ad_group_performance",
                        "keyword_performance",
                        "search_terms",
                        "ads",
                        "recommendations",
                        "change_history",
                    ],
                    mod.FIELDS,
                ):
                    await c.call_tool("google_ads_get_" + tool, {})
                    query = svc.search_stream.call_args.kwargs["query"]
                    assert f" FROM {resource} " in query and " LIMIT " in query
                await c.call_tool(
                    "google_ads_run_query",
                    {"query": "SELECT campaign.id FROM campaign"},
                )
                await c.call_tool(
                    "google_ads_add_negative_keywords",
                    {
                        "level": "AD_GROUP",
                        "resource_id": "5",
                        "keywords": [{"text": "rent", "match_type": "EXACT"}],
                    },
                )
                assert neg.call_args.kwargs["validate_only"] is True
                for tool, args in [
                    ("get_ads", {"campaign_id": "1 OR 1"}),
                    ("get_ads", {"customer_id": "bad"}),
                    ("run_query", {"query": "DELETE"}),
                    (
                        "update_campaign_budget",
                        {"campaign_budget_id": "1", "new_daily_budget_micros": -1},
                    ),
                ]:
                    with pytest.raises(ToolError):
                        await c.call_tool("google_ads_" + tool, args)

    asyncio.run(run())


def test_refresh_and_isolation(monkeypatch):
    for key in ["CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN", "DEVELOPER_TOKEN"]:
        monkeypatch.setenv("GOOGLE_ADS_" + key, "local")
    assert utils._create_credentials().refresh_token == "local"
    with patch.object(utils, "is_remote_oauth_mode", return_value=True):
        with pytest.raises(RuntimeError):
            utils._create_credentials()
        with pytest.raises(ValueError):
            mod.account(None)


def test_real_sdk_row_and_limit(sdk):
    batch = sdk.get_type("SearchGoogleAdsStreamResponse")
    batch.field_mask.paths.extend(["campaign.id", "campaign.name"])
    row = sdk.get_type("GoogleAdsRow")
    row.campaign.id = 111
    row.campaign.name = "Demo"
    batch.results.extend([row, row])
    with patch.object(utils, "get_googleads_service") as get:
        get.return_value.search_stream.return_value = [batch]
        result = mod.run_query(
            "SELECT campaign.id, campaign.name FROM campaign", limit=1
        )
        assert result == dict(
            row_count=1,
            truncated=True,
            rows=[{"campaign.id": 111, "campaign.name": "Demo"}],
        )


def test_oauth_setup_writes_only_to_env(monkeypatch, tmp_path, capsys):
    from ads_mcp import token_setup

    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".env"
    path.write_text("GOOGLE_ADS_CLIENT_ID=sample\nGOOGLE_ADS_CLIENT_SECRET=example\n")
    with patch.object(token_setup.InstalledAppFlow, "run_local_server") as consent:
        consent.return_value.refresh_token = "offline-sample"
        token_setup.main()
        assert "offline-sample" in path.read_text()
        assert "offline-sample" not in capsys.readouterr().out
