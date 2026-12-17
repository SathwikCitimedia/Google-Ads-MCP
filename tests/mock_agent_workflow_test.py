"""Offline Search campaign workflow through the installed MCP's STDIO transport.

Run directly with Python for a human-readable trace, or with pytest for
regression testing. The same file provides the test-only Ads service process.
"""

import asyncio
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials

CUSTOMER = "1234567890"
GEO = 90001
LANGUAGE = 1000
PRODUCT = "3 bhk apartments in gachibowli"
IRRELEVANT = "3 bhk apartments for rent"
NAME = "Offline Hyderabad Search"
KINDS = {
    "campaign_budget": "campaignBudgets",
    "campaign": "campaigns",
    "campaign_criterion": "campaignCriteria",
    "ad_group": "adGroups",
    "ad_group_criterion": "adGroupCriteria",
    "ad_group_ad": "adGroupAds",
}


class OfflineAdsClient(GoogleAdsClient):
    def get_service(self, *args, **kwargs):
        raise AssertionError("Unmocked SDK service access in the offline test")


class FakeAdsAccount:
    def __init__(self):
        self.sdk = OfflineAdsClient(
            credentials=AnonymousCredentials(),
            developer_token="offline-fixture",
            use_proto_plus=True,
        )
        self.resources = {kind: [] for kind in KINDS}
        self.previews = set()

    def message(self, name, **fields):
        message = self.sdk.get_type(name)
        return type(message)(**fields)

    def list_accessible_customers(self):
        return self.message(
            "ListAccessibleCustomersResponse", resource_names=[f"customers/{CUSTOMER}"]
        )

    def suggest_geo_target_constants(self, request, **_):
        assert request.country_code == "IN" and list(request.location_names.names) == [
            "Hyderabad"
        ]
        return self.message(
            "SuggestGeoTargetConstantsResponse",
            geo_target_constant_suggestions=[
                {
                    "search_term": "Hyderabad",
                    "geo_target_constant": {
                        "id": GEO,
                        "name": "Hyderabad",
                        "canonical_name": "Hyderabad, Telangana, India",
                        "target_type": "City",
                        "country_code": "IN",
                        "status": "ENABLED",
                    },
                }
            ],
        )

    def check_targeting(self, request):
        assert request.customer_id == CUSTOMER
        assert list(request.geo_target_constants) == [f"geoTargetConstants/{GEO}"]
        assert request.language == f"languageConstants/{LANGUAGE}"
        assert request.keyword_plan_network.name == "GOOGLE_SEARCH"

    def generate_keyword_ideas(self, request, **_):
        self.check_targeting(request)
        assert list(request.keyword_seed.keywords) == [PRODUCT]
        return self.message(
            "GenerateKeywordIdeaResponse",
            results=[
                {
                    "text": PRODUCT,
                    "keyword_idea_metrics": {"avg_monthly_searches": 1200},
                },
                {
                    "text": IRRELEVANT,
                    "keyword_idea_metrics": {"avg_monthly_searches": 2300},
                },
            ],
        )

    def generate_keyword_historical_metrics(self, request, **_):
        self.check_targeting(request)
        assert list(request.keywords) == [PRODUCT]
        return self.message(
            "GenerateKeywordHistoricalMetricsResponse",
            results=[
                {
                    "text": PRODUCT,
                    "keyword_metrics": {
                        "avg_monthly_searches": 1200,
                        "competition": "HIGH",
                    },
                }
            ],
        )

    def generate_keyword_forecast_metrics(self, request, **_):
        assert request.customer_id == CUSTOMER and request.currency_code == "INR"
        assert list(request.campaign.geo_target_constants) == [
            f"geoTargetConstants/{GEO}"
        ]
        assert list(request.campaign.language_constants) == [
            f"languageConstants/{LANGUAGE}"
        ]
        keyword = request.campaign.ad_groups[0].keywords[0]
        assert keyword.text == PRODUCT and keyword.match_type.name == "PHRASE"
        assert request.forecast_period.end_date > request.forecast_period.start_date
        spend = (
            request.campaign.bidding_strategy.maximize_clicks_bidding_strategy.daily_target_spend_micros
        )
        return self.message(
            "GenerateKeywordForecastMetricsResponse",
            campaign_forecast_metrics={
                "clicks": spend / 25_000_000,
                "average_cpc_micros": 25_000_000,
            },
        )

    def search_stream(self, customer_id, query):
        assert customer_id == CUSTOMER
        fields, resource = re.match(r"SELECT (.*?) FROM (\w+)", query).groups()
        fields = [field.strip() for field in fields.split(",")]
        if resource == "customer":
            records = [
                {
                    "customer": {
                        "id": int(CUSTOMER),
                        "currency_code": "INR",
                        "time_zone": "Asia/Kolkata",
                    }
                }
            ]
        elif resource == "customer_client":
            records = [
                {
                    "customer_client": {
                        "id": int(CUSTOMER),
                        "descriptive_name": "Offline advertiser",
                        "manager": False,
                        "status": "ENABLED",
                        "level": 0,
                        "currency_code": "INR",
                        "time_zone": "Asia/Kolkata",
                        "test_account": True,
                    }
                }
            ]
        elif resource == "language_constant":
            assert "'en'" in query
            records = [
                {
                    "language_constant": {
                        "id": LANGUAGE,
                        "name": "English",
                        "code": "en",
                        "targetable": True,
                    }
                }
            ]
        else:
            records = [{resource: record} for record in self.resources[resource]]
        return [
            self.message(
                "SearchGoogleAdsStreamResponse",
                field_mask={"paths": fields},
                results=[self.message("GoogleAdsRow", **record) for record in records],
            )
        ]

    def mutate(self, request, retry, timeout):
        assert request.customer_id == CUSTOMER and not request.partial_failure
        assert retry is None and timeout > 0
        operations = list(request.mutate_operations)
        fingerprint = tuple(type(op).serialize(op) for op in operations)
        replacements = {}
        pending = []
        for index, op in enumerate(operations, 500):
            kind = type(op).pb(op).WhichOneof("operation").removesuffix("_operation")
            operation = getattr(op, kind + "_operation")
            assert "create" in operation, "This fixture supports creation only"
            entity = type(operation.create)(operation.create)
            if kind in ("campaign", "ad_group", "ad_group_ad"):
                assert entity.status.name == "PAUSED"
            for field in ("campaign_budget", "campaign", "ad_group"):
                if field in type(entity).meta.fields:
                    reference = getattr(entity, field)
                    if reference:
                        setattr(entity, field, replacements[reference])
            name = f"customers/{CUSTOMER}/{KINDS[kind]}/{index}"
            if entity.resource_name:
                assert entity.resource_name.rsplit("/", 1)[-1].startswith("-")
                assert entity.resource_name not in replacements
                replacements[entity.resource_name] = name
            entity.resource_name = name
            if "id" in type(entity).meta.fields:
                entity.id = index
            if kind == "ad_group_ad":
                entity.ad.id = index
            pending.append((kind, entity))

        if request.validate_only:
            self.previews.add(fingerprint)
            return self.message("MutateGoogleAdsResponse")

        assert (
            fingerprint in self.previews
        ), "Commit differs from the validated operation"
        assert not any(self.resources.values()), "Unexpected repeat commit"
        for kind, entity in pending:
            self.resources[kind].append(entity)
        return self.message(
            "MutateGoogleAdsResponse",
            mutate_operation_responses=[
                {kind + "_result": {"resource_name": entity.resource_name}}
                for kind, entity in pending
            ],
        )


def serve_mock_account():
    # Ignore any real connection environment inherited from the machine.
    for key in list(os.environ):
        if key.startswith(("GOOGLE_", "FASTMCP_")):
            os.environ.pop(key)
    os.environ["GOOGLE_ADS_ALLOW_WRITES"] = "true"
    os.environ["FASTMCP_SHOW_SERVER_BANNER"] = "false"
    fixture = FakeAdsAccount()
    from ads_mcp import utils
    from ads_mcp.launch import main

    def service(name):
        assert name in {
            "CustomerService",
            "GeoTargetConstantService",
            "KeywordPlanIdeaService",
            "GoogleAdsService",
        }
        return fixture

    utils.get_googleads_client = lambda *args, **kwargs: fixture.sdk
    utils.get_googleads_type = fixture.sdk.get_type
    utils.get_googleads_service = service
    utils.get_googleads_service_from_client = lambda client, name: service(name)
    main()


async def run_agent(cwd):
    transport = StdioTransport(
        command=sys.executable,
        args=[str(Path(__file__).resolve()), "--mock-server"],
        cwd=str(cwd),
        env={"FASTMCP_SHOW_SERVER_BANNER": "false"},
        keep_alive=False,
    )
    async with Client(transport) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert len(names) == 82
        calls = []

        async def tool(name, arguments=None, expect_failure=False):
            response = await client.call_tool(
                name, arguments or {}, raise_on_error=False
            )
            assert response.is_error == expect_failure, (name, response.content)
            calls.append(
                {
                    "tool": name,
                    "result": "rejected as expected" if expect_failure else "passed",
                }
            )
            if expect_failure:
                return response.content[0].text
            structured = response.structured_content
            if structured is not None and set(structured) != {"result"}:
                return structured
            # Across the transport FastMCP may wrap a JSON-encoded string.
            value = (
                structured["result"]
                if structured is not None
                else response.content[0].text
            )
            return json.loads(value) if isinstance(value, str) else value

        accounts = await tool("google_ads_list_accounts")
        (cid,) = accounts["accessible_customers"]
        assert cid == CUSTOMER
        assert [(a["customer_id"], a["access"]) for a in accounts["accounts"]] == [
            (CUSTOMER, "direct")
        ]
        targeting = await tool(
            "keyword_planning_resolve_targeting",
            {
                "location_names": ["Hyderabad"],
                "country_code": "IN",
                "language_codes": ["en"],
                "customer_id": cid,
            },
        )
        (geo,) = targeting["locations"]
        (language,) = targeting["languages"]
        plan_args = {
            "customer_id": cid,
            "geo_ids": [geo["id"]],
            "language_id": str(language["language_constant.id"]),
        }
        ideas = await tool(
            "keyword_planning_generate_keyword_ideas",
            {"keywords": [PRODUCT], **plan_args},
        )
        candidates = [
            {"text": row["text"], "match_type": "PHRASE"} for row in ideas["ideas"]
        ]
        negatives = [{"text": "rent", "match_type": "BROAD"}]
        audit = await tool(
            "keyword_planning_find_keyword_conflicts",
            {"candidates": candidates, "negative_keywords": negatives},
        )
        assert audit["match_count"] == 1
        assert audit["matches"][0]["candidate"]["text"] == IRRELEVANT
        rejected = {item["candidate_index"] for item in audit["matches"]}
        shortlist = [
            keyword for index, keyword in enumerate(candidates) if index not in rejected
        ]
        history = await tool(
            "keyword_planning_get_keyword_historical_metrics",
            {
                "keywords": [keyword["text"] for keyword in shortlist],
                **plan_args,
            },
        )
        assert (
            int(history["results"][0]["keyword_metrics"]["avg_monthly_searches"])
            == 1200
        )

        settings = {
            "geo_ids": plan_args["geo_ids"],
            "language_ids": [plan_args["language_id"]],
            "ad_groups": [{"keywords": shortlist}],
        }
        today = datetime.now(ZoneInfo(history["time_zone"])).date()
        forecast = await tool(
            "keyword_planning_compare_keyword_forecasts",
            {
                "customer_id": cid,
                "settings": {
                    **settings,
                    "start_date": str(today + timedelta(days=1)),
                    "end_date": str(today + timedelta(days=7)),
                },
                "scenarios": [
                    {
                        "name": "standard",
                        "strategy": "MAXIMIZE_CLICKS",
                        "daily_budget_micros": 500_000_000,
                    },
                    {
                        "name": "expanded",
                        "strategy": "MAXIMIZE_CLICKS",
                        "daily_budget_micros": 750_000_000,
                    },
                ],
            },
        )
        assert forecast["currency_code"] == "INR"
        assert [
            scenario["metrics"]["clicks"] for scenario in forecast["scenarios"]
        ] == [20.0, 30.0]
        # The scripted brief includes a daily cap of INR 500.
        allowed = [
            item
            for item in forecast["scenarios"]
            if item["daily_budget_micros"] <= 500_000_000
        ]
        selected = max(allowed, key=lambda item: item["metrics"]["clicks"])
        arguments = {
            "customer_id": cid,
            "bundle": {
                "daily_budget_micros": selected["daily_budget_micros"],
                "campaign": {
                    "name": NAME,
                    "eu_political_advertising": "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
                    "bidding": {"strategy": selected["strategy"]},
                    "geo_ids": plan_args["geo_ids"],
                    "language_ids": settings["language_ids"],
                    "negative_keywords": negatives,
                },
                "ad_groups": [
                    {
                        "name": "3 BHK Apartments",
                        "keywords": shortlist,
                        "ads": [
                            {
                                "headlines": [
                                    {"text": "Explore 3 BHK Homes"},
                                    {"text": "Flats in Hyderabad"},
                                    {"text": "Book a Site Visit"},
                                ],
                                "descriptions": [
                                    {"text": "Explore floor plans and amenities."},
                                    {"text": "Schedule a site visit in Hyderabad."},
                                ],
                                "final_urls": ["https://example.com/apartments"],
                            }
                        ],
                    }
                ],
            },
        }
        proposal = await tool("campaign_creation_validate_campaign", arguments)
        assert proposal["status"] == "PROPOSED" and len(proposal["change_items"]) == 8

        async def query(statement):
            return (
                await tool(
                    "google_ads_run_query", {"customer_id": cid, "query": statement}
                )
            )["rows"]

        statement = "SELECT campaign.id, campaign.name, campaign.status FROM campaign"
        assert await query(statement) == []
        failure = await tool(
            "campaign_creation_create_campaign_bundle",
            {**arguments, "validate_only": False},
            expect_failure=True,
        )
        assert "checksum" in failure.lower()
        assert await query(statement) == []

        # Explicit simulated human approval of the earlier unchanged proposal.
        committed = await tool(
            "campaign_creation_create_campaign_bundle",
            {**arguments, "validate_only": False, "checksum": proposal["checksum"]},
        )
        assert committed["status"] == "COMMITTED" and len(committed["results"]) == 8
        campaigns = await query(statement)
        budgets = await query(
            "SELECT campaign_budget.id, campaign_budget.amount_micros FROM campaign_budget"
        )
        groups = await query("SELECT ad_group.id, ad_group.status FROM ad_group")
        ads = await query(
            "SELECT ad_group_ad.ad.id, ad_group_ad.status FROM ad_group_ad"
        )
        keywords = await query(
            "SELECT ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type FROM ad_group_criterion"
        )
        criteria = await query(
            "SELECT campaign_criterion.negative, campaign_criterion.keyword.text, campaign_criterion.location.geo_target_constant, campaign_criterion.language.language_constant FROM campaign_criterion"
        )
        assert len(campaigns) == len(groups) == len(ads) == len(budgets) == 1
        assert campaigns[0]["campaign.name"] == NAME
        assert (
            budgets[0]["campaign_budget.amount_micros"]
            == selected["daily_budget_micros"]
        )
        assert all(
            records[0][column] == "PAUSED"
            for records, column in (
                (campaigns, "campaign.status"),
                (groups, "ad_group.status"),
                (ads, "ad_group_ad.status"),
            )
        )
        assert keywords == [
            {
                "ad_group_criterion.keyword.text": PRODUCT,
                "ad_group_criterion.keyword.match_type": "PHRASE",
            }
        ]
        assert {
            row["campaign_criterion.location.geo_target_constant"] for row in criteria
        } == {"", f"geoTargetConstants/{GEO}"}
        assert {
            row["campaign_criterion.language.language_constant"] for row in criteria
        } == {"", f"languageConstants/{LANGUAGE}"}
        assert [
            row["campaign_criterion.keyword.text"]
            for row in criteria
            if row["campaign_criterion.negative"]
        ] == ["rent"]
        return {
            "source": "simulated Google Ads service",
            "tools_discovered": len(names),
            "tool_calls": calls,
            "keyword_retained": PRODUCT,
            "keyword_excluded": IRRELEVANT,
            "illustrative_daily_budget_inr": selected["daily_budget_micros"]
            // 1_000_000,
            "resources_created": len(committed["results"]),
            "campaign_status": campaigns[0]["campaign.status"],
            "ad_group_status": groups[0]["ad_group.status"],
            "ad_status": ads[0]["ad_group_ad.status"],
        }


def test_agent_researches_and_creates_paused_campaign(tmp_path):
    trace = asyncio.run(run_agent(tmp_path))
    assert len(trace["tool_calls"]) == 17
    assert trace["resources_created"] == 8


if __name__ == "__main__":
    if sys.argv[1:] == ["--mock-server"]:
        serve_mock_account()
    else:
        with tempfile.TemporaryDirectory() as directory:
            print(json.dumps(asyncio.run(run_agent(directory)), indent=2))
