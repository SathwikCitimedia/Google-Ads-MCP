"""Exercise every v0.3 tool over MCP with real Google Ads SDK message types."""

import asyncio
from datetime import date, timedelta
import json
from unittest.mock import MagicMock

from fastmcp import Client
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials
from google.ads.googleads.util import get_nested_attr
import pytest

from ads_mcp import utils
from ads_mcp.server import mcp

CID = "1234567890"
ROOT = f"customers/{CID}"
PERIOD = {"start": "2025-01-01", "end": "2025-01-07"}
BASELINE = {"start": "2024-12-25", "end": "2024-12-31"}


class FakeAds:
    def __init__(self):
        self.sdk = GoogleAdsClient(
            credentials=AnonymousCredentials(),
            developer_token="dummy",
            use_proto_plus=True,
        )
        self.requests = []
        self.queries = []

    def msg(self, name, **values):
        return type(self.sdk.get_type(name))(**values)

    def row(self, **values):
        return self.msg("GoogleAdsRow", **values)

    def search_stream(self, customer_id, query):
        import re

        self.queries.append((customer_id, query))
        fields, kind = re.match(r"SELECT (.*?) FROM (\w+)", query).groups()
        fields = [field.strip() for field in fields.split(",")]
        rows = self.rows(kind, query)
        for field in fields:
            # Even empty responses must use SDK-known GAQL fields.
            get_nested_attr(self.row(), field)
        return [
            self.msg(
                "SearchGoogleAdsStreamResponse",
                results=rows,
                field_mask={"paths": fields},
            )
        ]

    def rows(self, kind, query):
        if kind == "customer":
            return [
                self.row(
                    customer={
                        "id": int(CID),
                        "descriptive_name": "Builder test",
                        "currency_code": "INR",
                        "time_zone": "Asia/Kolkata",
                        "test_account": True,
                    }
                )
            ]
        if kind == "customer_client":
            return [
                self.row(
                    customer_client={
                        "id": int(CID),
                        "descriptive_name": "Builder test",
                        "level": 1,
                        "currency_code": "INR",
                        "time_zone": "Asia/Kolkata",
                        "status": "ENABLED",
                    }
                )
            ]
        if kind in ("campaign", "geographic_view"):
            campaign = {
                "id": 7,
                "name": "Search",
                "advertising_channel_type": "SEARCH",
                "status": "PAUSED",
                "primary_status": "PAUSED",
                "bidding_strategy_type": "MANUAL_CPC",
                "geo_target_type_setting": {
                    "positive_geo_target_type": "PRESENCE",
                    "negative_geo_target_type": "PRESENCE",
                },
                "targeting_setting": {
                    "target_restrictions": [
                        {"targeting_dimension": "KEYWORD", "bid_only": False}
                    ]
                },
            }
            budget = {"id": 3, "amount_micros": 500_000_000, "period": "DAILY"}
            metrics = {
                "cost_micros": 200_000_000,
                "impressions": 100,
                "clicks": 20,
                "conversions": 5,
                "conversions_value": 1500,
                "all_conversions": 6,
            }
            segments = {
                "date": "2025-01-05",
                "device": "MOBILE",
                "conversion_action": f"{ROOT}/conversionActions/42",
                "conversion_action_name": "Lead",
            }
            result = [
                self.row(
                    campaign=campaign,
                    campaign_budget=budget,
                    metrics=metrics,
                    segments=segments,
                    geographic_view={"country_criterion_id": 2356},
                )
            ]
            if "campaign.id IN" in query:
                result += [
                    self.row(
                        campaign={**campaign, "id": 8},
                        campaign_budget={**budget, "id": 4},
                        metrics={**metrics, "cost_micros": 800_000_000},
                    )
                ]
            return result
        if kind == "campaign_budget":
            return [
                self.row(
                    campaign_budget={
                        "id": 33,
                        "resource_name": f"{ROOT}/campaignBudgets/33",
                        "status": "ENABLED",
                        "amount_micros": 500_000_000,
                    }
                )
            ]
        if kind == "ad_group":
            return [self.row(ad_group={"id": 17, "status": "PAUSED"})]
        if kind == "ad_group_ad":
            return [
                self.row(
                    ad_group={"id": 17},
                    ad_group_ad={
                        "ad": {"id": 27},
                        "status": "PAUSED",
                        "policy_summary": {
                            "approval_status": "APPROVED",
                            "review_status": "REVIEWED",
                        },
                    },
                )
            ]
        if kind == "campaign_criterion":
            from re import search

            criterion = search(r"campaign_criterion.type = '(\w+)'", query)[1]
            payload = {
                "LOCATION": {
                    "location": {"geo_target_constant": "geoTargetConstants/88"}
                },
                "LANGUAGE": {
                    "language": {"language_constant": "languageConstants/1000"}
                },
                "USER_LIST": {"user_list": {"user_list": f"{ROOT}/userLists/55"}},
            }[criterion]
            return [
                self.row(
                    campaign_criterion={
                        "resource_name": f"{ROOT}/campaignCriteria/7~99",
                        **payload,
                    }
                )
            ]
        if kind == "user_list":
            return [
                self.row(
                    user_list={
                        "id": 55,
                        "name": "Fixture audience",
                        "eligible_for_search": True,
                        "membership_status": "OPEN",
                        "type_": "REMARKETING",
                    }
                )
            ]
        if kind == "conversion_action":
            return [
                self.row(
                    conversion_action={
                        "id": 42,
                        "name": "Lead",
                        "owner_customer": ROOT,
                        "type_": "WEBPAGE",
                        "origin": "WEBSITE",
                        "status": "ENABLED",
                        "category": "SUBMIT_LEAD_FORM",
                        "primary_for_goal": True,
                    }
                )
            ]
        if kind == "conversion_goal_campaign_config":
            return [
                self.row(
                    conversion_goal_campaign_config={"goal_config_level": "CUSTOMER"}
                )
            ]
        if kind == "campaign_conversion_goal":
            return [
                self.row(
                    campaign_conversion_goal={
                        "resource_name": f"{ROOT}/campaignConversionGoals/7~SUBMIT_LEAD_FORM~WEBSITE",
                        "category": "SUBMIT_LEAD_FORM",
                        "origin": "WEBSITE",
                        "biddable": True,
                    }
                )
            ]
        if kind == "search_term_view":
            return [
                self.row(
                    search_term_view={"search_term": "rental flats", "status": "NONE"},
                    ad_group={"id": 17},
                    metrics={"cost_micros": 90_000_000, "clicks": 40},
                )
            ]
        raise AssertionError(query)

    def mutate(self, request, retry, timeout):
        assert (
            request.customer_id == CID and not request.partial_failure and retry is None
        )
        self.requests.append(
            type(request).deserialize(type(request).serialize(request))
        )
        results = []
        if not request.validate_only:
            for op in request.mutate_operations:
                kind = (
                    type(op).pb(op).WhichOneof("operation").removesuffix("_operation")
                )
                response_name = (
                    f"{ROOT}/campaignBudgets/33"
                    if kind == "campaign_budget"
                    else f"{ROOT}/{kind}/33"
                )
                results.append({kind + "_result": {"resource_name": response_name}})
        return self.msg("MutateGoogleAdsResponse", mutate_operation_responses=results)


@pytest.fixture
def ads(monkeypatch):
    fake = FakeAds()
    monkeypatch.setenv("GOOGLE_ADS_DEFAULT_CUSTOMER_ID", CID)
    monkeypatch.setattr(utils, "get_googleads_client", lambda *a, **kw: fake.sdk)
    monkeypatch.setattr(utils, "get_googleads_service_from_client", lambda *a: fake)
    monkeypatch.setattr(utils, "get_googleads_service", lambda *a: fake)
    return fake


async def call(client, name, params=None, fail=False):
    result = await client.call_tool(name, params or {}, raise_on_error=False)
    assert result.is_error is fail, (name, result.content)
    if fail:
        return result.content[0].text
    contents = result.structured_content
    if contents is not None and set(contents) != {"result"}:
        return contents
    text = contents["result"] if contents is not None else result.content[0].text
    return json.loads(text) if isinstance(text, str) else text


READ_CASES = [
    ("account_get_connection_status", {}, "mode", "local"),
    ("account_list_manager_advertisers", {"manager_id": "4444444444"}, "row_count", 1),
    ("account_get_advertiser_details", {}, "customer_id", CID),
    ("conversions_list_actions", {}, "row_count", 1),
    ("conversions_get_campaign_goals", {"campaign_id": "7"}, "row_count", 1),
    (
        "conversions_get_performance_by_action",
        {"period": PERIOD, "campaign_id": "7"},
        "row_count",
        1,
    ),
    ("conversions_audit_tracking", {"period": PERIOD, "campaign_id": "7"}, "flags", []),
    (
        "targeting_get_campaign_settings",
        {"campaign_id": "7"},
        "location_criteria",
        [["88", False, f"{ROOT}/campaignCriteria/7~99"]],
    ),
    (
        "targeting_preview_changes",
        {"campaign_id": "7", "kind": "LOCATION", "included_ids": ["99"]},
        "included_after",
        ["88", "99"],
    ),
    ("targeting_list_audience_segments", {}, "row_count", 1),
    (
        "targeting_get_audience_settings",
        {"campaign_id": "7"},
        "user_list_criteria",
        [["55", False, f"{ROOT}/campaignCriteria/7~99"]],
    ),
    ("reporting_get_campaign_health", {"campaign_id": "7"}, "observed_ad_count", 1),
    (
        "reporting_get_spend_pacing",
        {"campaign_id": "7", "period": PERIOD},
        "baseline_micros",
        3_500_000_000,
    ),
    (
        "reporting_compare_performance_periods",
        {"campaign_id": "7", "baseline": BASELINE, "comparison": PERIOD},
        "currency_code",
        "INR",
    ),
    (
        "reporting_get_performance_breakdown",
        {"period": PERIOD, "dimension": "COUNTRY"},
        "row_count",
        1,
    ),
    ("reporting_get_policy_diagnostics", {"campaign_id": "7"}, "row_count", 1),
    (
        "optimization_find_negative_keyword_candidates",
        {"campaign_id": "7", "period": PERIOD, "minimum_cost_micros": 20_000_000},
        "truncated",
        False,
    ),
    (
        "optimization_recommend_budget_reallocation",
        {
            "campaign_ids": ["7", "8"],
            "period": PERIOD,
            "transfer_micros": 50_000_000,
            "target_cpa_micros": 80_000_000,
        },
        "currency_code",
        "INR",
    ),
    (
        "optimization_build_change_plan",
        {
            "campaign_id": "7",
            "baseline": BASELINE,
            "comparison": PERIOD,
            "minimum_cost_micros": 20_000_000,
        },
        "campaign_id",
        "7",
    ),
    ("lifecycle_validate_launch_readiness", {"campaign_id": "7"}, "blockers", []),
]


@pytest.mark.parametrize("name,args,field,expected", READ_CASES)
def test_reads_through_mcp(ads, name, args, field, expected):
    async def run():
        async with Client(mcp) as client:
            response = await call(client, name, args)
            assert response[field] == expected
            if name == "optimization_recommend_budget_reallocation":
                assert response["suggested_transfer"]["from"]["campaign_id"] == "8"
                assert response["suggested_transfer"]["to"]["campaign_id"] == "7"

    asyncio.run(run())
    assert not ads.requests


WRITE_CASES = [
    (
        "conversions_create_action",
        {"name": "Site visit", "category": "SUBMIT_LEAD_FORM"},
        "conversion_action",
        "create",
    ),
    (
        "conversions_update_action",
        {"action_id": "42", "primary_for_goal": False},
        "conversion_action",
        "update",
    ),
    (
        "conversions_update_campaign_goals",
        {
            "campaign_id": "7",
            "goals": [
                {"category": "SUBMIT_LEAD_FORM", "origin": "WEBSITE", "biddable": False}
            ],
        },
        "campaign_conversion_goal",
        "update",
    ),
    (
        "targeting_update_campaign_locations",
        {"campaign_id": "7", "included_ids": ["66"], "mode": "REPLACE"},
        "campaign_criterion",
        "remove",
    ),
    (
        "targeting_update_campaign_languages",
        {"campaign_id": "7", "language_ids": ["1001"]},
        "campaign_criterion",
        "create",
    ),
    (
        "targeting_update_audience_targeting",
        {"campaign_id": "7", "user_list_ids": ["56"], "application": "OBSERVATION"},
        "campaign_criterion",
        "create",
    ),
    (
        "lifecycle_propose_status_bundle",
        {
            "campaign_id": "7",
            "status": "ENABLED",
            "ad_group_ids": ["17"],
            "ads": [{"ad_group_id": "17", "ad_id": "27"}],
        },
        "campaign",
        "update",
    ),
]


@pytest.mark.parametrize("name,args,kind,verb", WRITE_CASES)
def test_mutation_builders(ads, name, args, kind, verb):
    async def run():
        async with Client(mcp) as client:
            result = await call(client, name, args)
            assert result["status"] == "PROPOSED"
            assert ads.requests[0].validate_only
            assert verb in getattr(
                ads.requests[0].mutate_operations[0], kind + "_operation"
            )
            await call(client, name, {**args, "validate_only": False}, fail=True)
            await call(
                client,
                name,
                {**args, "validate_only": False, "checksum": result["checksum"]},
            )
            assert [request.validate_only for request in ads.requests] == [True, False]
            assert (
                ads.requests[0].mutate_operations == ads.requests[1].mutate_operations
            )
            if name == "targeting_update_audience_targeting":
                settings = (
                    ads.requests[0]
                    .mutate_operations[-1]
                    .campaign_operation.update.targeting_setting.target_restrictions
                )
                assert [setting.targeting_dimension.name for setting in settings] == [
                    "KEYWORD",
                    "AUDIENCE",
                ]
                assert settings[-1].bid_only
            if name == "lifecycle_propose_status_bundle":
                assert len(ads.requests[0].mutate_operations) == 3

    asyncio.run(run())


CTX = "test-context-key-only-123456789012345678"
REV = "test-review-key-only-1234567890123456789"


@pytest.fixture
def shared(monkeypatch, tmp_path, ads):
    from fastmcp.server.auth import AccessToken
    from fastmcp.server import dependencies
    import time
    from ads_mcp.workspace import sign_claims

    for key, value in {
        "GOOGLE_ADS_MCP_OAUTH_CLIENT_ID": "fixture",
        "GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET": "fixture",
        "DAISY_MCP_OPERATION_DB": str(tmp_path / "operations.sqlite"),
        "DAISY_MCP_CONTEXT_KEY": CTX,
        "DAISY_MCP_REVIEW_KEY": REV,
    }.items():
        monkeypatch.setenv(key, value)
    identity = AccessToken(
        token="fixture",
        client_id="fixture-client",
        subject="google-A",
        scopes=["https://www.googleapis.com/auth/adwords"],
    )
    headers = {}
    monkeypatch.setattr(dependencies, "get_access_token", lambda: identity)
    monkeypatch.setattr(dependencies, "get_http_headers", lambda: headers)

    def authorize(**overrides):
        payload = {
            "purpose": "ads_workspace",
            "workspace_id": "workspace-A",
            "actor_id": "actor-A",
            "google_subject": "google-A",
            "advertiser_id": CID,
            "can_write": True,
            "exp": int(time.time()) + 180,
        }
        headers["x-daisy-context"] = sign_claims({**payload, **overrides}, CTX.encode())

    authorize()
    return authorize, identity, headers


def test_workspace_isolation_and_manager_discovery(ads, shared):
    authorize, identity, headers = shared

    async def run():
        async with Client(mcp) as client:
            status = await call(client, "account_get_connection_status")
            assert status["advertiser_id"] == CID and status["oauth_present"]
            await call(client, "account_get_advertiser_details")
            await call(
                client,
                "account_get_advertiser_details",
                {"customer_id": "4444444444"},
                fail=True,
            )
            await call(
                client,
                "google_ads_run_query",
                {
                    "query": "SELECT campaign.id FROM campaign WHERE campaign.resource_name = 'customers/4444444444/campaigns/2'"
                },
                fail=True,
            )
            await call(
                client,
                "account_list_manager_advertisers",
                {"manager_id": "4444444444"},
                fail=True,
            )
            count = len(ads.queries)
            identity.subject = "google-B"
            await call(client, "account_get_advertiser_details", fail=True)
            identity.subject = "google-A"
            authorize(exp=1)
            await call(client, "account_get_advertiser_details", fail=True)
            authorize()
            headers["x-daisy-context"] += "0"
            await call(client, "account_get_advertiser_details", fail=True)
            assert len(ads.queries) == count
            authorize(advertiser_id=None, google_subject=None, can_write=False)
            assert (await call(client, "account_get_connection_status"))[
                "google_subject"
            ] == "google-A"
            await call(client, "google_ads_list_accounts", fail=True)
            authorize(advertiser_id=None, manager_id="4444444444")
            assert (
                await call(
                    client,
                    "account_list_manager_advertisers",
                    {"manager_id": "4444444444"},
                )
            )["row_count"] == 1
            await call(client, "google_ads_get_ads", fail=True)

    asyncio.run(run())


def test_review_lifecycle_over_mcp_and_http(ads, shared):
    import httpx2
    import time
    from ads_mcp.workspace import sign_claims

    authorize, identity, headers = shared

    async def run():
        async with Client(mcp) as client, httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=mcp.http_app()),
            base_url="http://test",
        ) as reviewer:
            tool = "campaign_creation_create_campaign_budget"
            args = {"name": "Test budget", "daily_budget_micros": 500_000_000}
            proposal = await call(client, tool, args)
            pid = proposal["proposal_id"]
            assert [request.validate_only for request in ads.requests] == [True]
            assert (await call(client, "changes_get_proposal", {"proposal_id": pid}))[
                "state"
            ] == "PENDING"
            assert (await call(client, "changes_list_pending"))["pending"][0][
                "id"
            ] == pid
            authorize(proposal_id=pid)
            commit = {**args, "validate_only": False, "checksum": proposal["checksum"]}
            await call(client, tool, commit, fail=True)
            assert len(ads.requests) == 1
            await call(
                client,
                tool,
                {
                    **args,
                    "daily_budget_micros": 600_000_000,
                    "validate_only": False,
                    "checksum": proposal["checksum"],
                },
                fail=True,
            )
            assert (await reviewer.post("/daisy/review")).status_code == 401
            claims = {
                "purpose": "ads_review",
                "reviewer_id": "reviewer-A",
                "workspace_id": "workspace-A",
                "advertiser_id": CID,
                "proposal_id": pid,
                "checksum": proposal["checksum"],
                "decision": "approve",
                "exp": int(time.time()) + 180,
            }
            signer = lambda values: {
                "x-daisy-review": sign_claims(values, REV.encode())
            }
            assert (
                await reviewer.post(
                    "/daisy/review",
                    headers=signer({**claims, "workspace_id": "workspace-B"}),
                )
            ).status_code == 409
            assert (
                await reviewer.post("/daisy/review", headers=signer(claims))
            ).status_code == 200
            assert (
                await reviewer.post("/daisy/review", headers=signer(claims))
            ).status_code == 409
            authorize(proposal_id=pid, workspace_id="workspace-B")
            await call(client, "changes_get_proposal", {"proposal_id": pid}, fail=True)
            await call(client, tool, commit, fail=True)
            authorize(proposal_id=pid, can_write=False)
            await call(client, tool, commit, fail=True)
            authorize(proposal_id=pid, max_daily_budget_micros=400_000_000)
            await call(client, tool, commit, fail=True)
            authorize(proposal_id=pid)
            await call(client, tool, commit)
            await call(client, tool, commit, fail=True)
            assert (
                await call(client, "changes_get_operation_status", {"proposal_id": pid})
            )["state"] == "COMPLETED"
            assert (await call(client, "changes_list_operation_history"))["operations"][
                0
            ]["id"] == pid
            verified = await call(client, "changes_verify_result", {"proposal_id": pid})
            assert verified["resources"][0]["verification"] == "VISIBLE"
            assert [request.validate_only for request in ads.requests] == [True, False]
            cancel_record = await call(client, tool, {**args, "name": "Cancel test"})
            cancel_id = cancel_record["proposal_id"]
            await call(client, "changes_cancel_proposal", {"proposal_id": cancel_id})
            await call(
                client,
                "changes_cancel_proposal",
                {"proposal_id": cancel_id, "validate_only": False},
                fail=True,
            )
            assert (
                await call(
                    client,
                    "changes_cancel_proposal",
                    {
                        "proposal_id": cancel_id,
                        "validate_only": False,
                        "checksum": cancel_record["checksum"],
                    },
                )
            )["state"] == "CANCELLED"

    asyncio.run(run())


def test_atomic_approval_consumption(ads, shared):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from ads_mcp.workspace import ACTIVE, ACTIVE_TOOL, Workspace
    from ads_mcp import change_store
    from fastmcp.exceptions import ToolError
    import time

    owner = Workspace(
        workspace_id="workspace-A",
        actor_id="actor-A",
        google_subject="google-A",
        advertiser_id=CID,
        can_write=True,
        exp=int(time.time()) + 180,
    )
    scope = ACTIVE.set(owner)
    tool = ACTIVE_TOOL.set("fixture")
    try:
        fingerprint = "a" * 64
        pid = change_store.create_record(CID, fingerprint, {})
        change_store.review(
            SimpleNamespace(
                decision="approve",
                proposal_id=pid,
                reviewer_id="reviewer",
                workspace_id=owner.workspace_id,
                advertiser_id=CID,
                checksum=fingerprint,
            )
        )

        def try_claim(_):
            scope = ACTIVE.set(owner.model_copy(update={"proposal_id": pid}))
            tool = ACTIVE_TOOL.set("fixture")
            try:
                return change_store.claim(CID, fingerprint)
            except ToolError:
                return None
            finally:
                ACTIVE.reset(scope)
                ACTIVE_TOOL.reset(tool)

        with ThreadPoolExecutor(max_workers=8) as pool:
            assert list(pool.map(try_claim, range(20))).count(pid) == 1
        change_store.finish(pid, "UNKNOWN", {"error_type": "DeadlineExceeded"})
        assert change_store.get_record(pid)["state"] == "UNKNOWN"
    finally:
        ACTIVE.reset(scope)
        ACTIVE_TOOL.reset(tool)


def test_grpc_interceptor_enforces_account_and_resource_scopes(ads, shared):
    from ads_mcp.workspace import ACTIVE, Workspace
    from ads_mcp.mcp_header_interceptor import WorkspaceInterceptor
    from fastmcp.exceptions import ToolError
    import time

    ctx = ACTIVE.set(
        Workspace(
            actor_id="actor",
            google_subject="subject",
            workspace_id="workspace",
            advertiser_id=CID,
            exp=int(time.time()) + 180,
        )
    )
    try:
        request = ads.msg(
            "SearchGoogleAdsRequest",
            customer_id=CID,
            query="SELECT campaign.name FROM campaign",
        )
        invoke = MagicMock(return_value="sent")
        guard = WorkspaceInterceptor("GoogleAdsService")
        assert guard.intercept_unary_stream(invoke, None, request) == "sent"
        request.customer_id = "4444444444"
        with pytest.raises(ToolError):
            guard.intercept_unary_stream(invoke, None, request)
        request.customer_id = CID
        request.query = "SELECT campaign.name FROM campaign WHERE campaign.resource_name = 'customers/4444444444/campaigns/2'"
        with pytest.raises(ToolError):
            guard.intercept_unary_stream(invoke, None, request)
        invoke.assert_called_once()
    finally:
        ACTIVE.reset(ctx)


def test_telemetry_never_retries_an_ambiguous_call(ads):
    from collections import namedtuple
    from ads_mcp.mcp_header_interceptor import MCPHeaderInterceptor

    details = namedtuple("Details", ["metadata"])(None)
    next_call = MagicMock(side_effect=RuntimeError("unknown network outcome"))
    with pytest.raises(RuntimeError, match="network outcome"):
        MCPHeaderInterceptor().intercept_unary_unary(
            next_call, details, ads.msg("MutateGoogleAdsRequest")
        )
    next_call.assert_called_once()


def test_shared_commit_timeout_cannot_be_replayed(ads, shared, monkeypatch):
    import time
    from google.api_core.exceptions import DeadlineExceeded
    from ads_mcp import change_store
    from ads_mcp.workspace import Review

    authorize, _, _ = shared
    tool = "campaign_creation_create_campaign_budget"
    args = {"name": "Timeout fixture", "daily_budget_micros": 500_000_000}

    async def run():
        async with Client(mcp) as client:
            proposal = await call(client, tool, args)
            proposal_id = proposal["proposal_id"]
            change_store.review(
                Review(
                    reviewer_id="reviewer",
                    workspace_id="workspace-A",
                    advertiser_id=CID,
                    proposal_id=proposal_id,
                    checksum=proposal["checksum"],
                    decision="approve",
                    exp=int(time.time()) + 120,
                )
            )
            authorize(proposal_id=proposal_id)
            failed = MagicMock(
                side_effect=DeadlineExceeded("simulated timeout after dispatch")
            )
            monkeypatch.setattr(ads, "mutate", failed)
            commit = {**args, "validate_only": False, "checksum": proposal["checksum"]}
            error = await call(client, tool, commit, fail=True)
            assert "outcome is uncertain" in error
            assert (
                await call(
                    client, "changes_get_operation_status", {"proposal_id": proposal_id}
                )
            )["state"] == "UNKNOWN"
            await call(client, tool, commit, fail=True)
            await call(
                client, "changes_verify_result", {"proposal_id": proposal_id}, fail=True
            )
            failed.assert_called_once()

    asyncio.run(run())
