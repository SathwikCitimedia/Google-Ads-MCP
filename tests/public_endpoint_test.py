"""Regression tests for the shared public endpoint fixes. Offline only."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastmcp.exceptions import ToolError
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from google.api_core import exceptions as api_exceptions
from google.auth.credentials import AnonymousCredentials
from pydantic import TypeAdapter, ValidationError

from ads_mcp import account_paths, utils
from ads_mcp.mcp_header_interceptor import LoginCustomerInterceptor
from ads_mcp.tools import _campaign_models as models
from ads_mcp.tools import keyword_planning as planning
from ads_mcp.tools import lifecycle, marketing, optimization, targeting


@pytest.fixture
def sdk():
    return GoogleAdsClient(
        credentials=AnonymousCredentials(), developer_token="stub", use_proto_plus=True
    )


# Final URLs keep their exact text.


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/?src={_lp}",
        "https://example.com/{lpurl}",
        "https://example.com/path?q=a b",
        "https://example.com",
    ],
)
def test_final_url_text_is_kept(url):
    assert TypeAdapter(marketing.FinalUrl).validate_python(url) == url


@pytest.mark.parametrize(
    "url", ["not a url", "ftp://example.com/", "https://user:pw@example.com/"]
)
def test_final_url_rejects_bad_values(url):
    with pytest.raises(ValidationError):
        TypeAdapter(marketing.FinalUrl).validate_python(url)


def test_search_ad_keeps_url_text():
    ad = models.SearchAd(
        headlines=[{"text": f"Headline {n}"} for n in range(3)],
        descriptions=[{"text": f"Description {n}"} for n in range(2)],
        final_urls=["https://example.com/?a={_lp}"],
    )
    assert ad.final_urls == ["https://example.com/?a={_lp}"]


# Ad text limits count what the ad shows.


@pytest.mark.parametrize(
    "text, shown",
    [
        ("Buy {KeyWord:Running Shoes} Now", len("Buy Running Shoes Now")),
        ("{keyword:}", 0),
        ("{=Sale.Price} off", len(" off")),
        ("Save {COUNTDOWN(2026/12/31 00:00:00,5)}", len("Save ")),
        ("Plain text", len("Plain text")),
        ("{not an insertion}", len("{not an insertion}")),
    ],
)
def test_displayed_length(text, shown):
    assert marketing.displayed_length(text) == shown


def test_headline_counts_insertion_default():
    long_raw = "{KeyWord:Running Shoes} Sale Today"
    assert len(long_raw) > 30
    assert marketing.Headline(text=long_raw).text == long_raw
    with pytest.raises(ValidationError):
        marketing.Headline(text="{KeyWord:Very Long Default Keyword Text Here}")
    with pytest.raises(ValidationError):
        marketing.Description(text="x" * 91)


# Keyword Planner limits and timeouts.


def test_keyword_ideas_accept_at_most_twenty_seeds():
    adapter = TypeAdapter(planning.IdeaSeedKeywords)
    assert len(adapter.validate_python([f"shoe {n}" for n in range(20)])) == 20
    with pytest.raises(ValidationError):
        adapter.validate_python([f"shoe {n}" for n in range(21)])


@pytest.mark.parametrize(
    "error",
    [
        api_exceptions.RetryError("gave up", cause=None),
        api_exceptions.DeadlineExceeded("slow"),
    ],
)
def test_planner_timeout_becomes_tool_error(error):
    method = MagicMock(side_effect=error)
    with pytest.raises(ToolError, match="did not answer in time"):
        planning.read_rpc(method, request=object())
    assert method.call_args.kwargs["timeout"] == planning.READ_TIMEOUT


def test_planner_retry_skips_client_errors():
    assert planning.READ_RETRY._predicate(api_exceptions.ServiceUnavailable("x"))
    assert not planning.READ_RETRY._predicate(api_exceptions.DeadlineExceeded("x"))
    assert not planning.READ_RETRY._predicate(api_exceptions.InvalidArgument("x"))


@pytest.mark.parametrize("code", ["en", "zh-CN", "zh_CN", "zh_TW", "pt-BR", "es-419"])
def test_language_codes_accepted(code):
    pattern = r"^[a-z]{2,3}([_-][A-Za-z0-9]{2,8})?$"
    import re

    assert re.fullmatch(pattern, code)
    source = open(planning.__file__, encoding="utf-8").read()
    assert pattern in source


# Clearing an end date sends only the field mask.


def test_clear_end_date_uses_mask_only(monkeypatch, sdk):
    from ads_mcp.tools import campaign_creation

    sent = {}

    def capture(cid, ops, validate_only, checksum):
        sent["ops"] = ops
        return "ok"

    monkeypatch.setattr(campaign_creation, "submit", capture)
    monkeypatch.setattr(campaign_creation, "account", lambda _: "1234567890")
    fn = getattr(campaign_creation.update_campaign, "fn", campaign_creation.update_campaign)
    fn(campaign_id="5", changes=models.CampaignChanges(clear_end_date=True))
    (change,) = sent["ops"]
    assert "end_date_time" in change.update_mask
    assert "end_date_time" not in change.details
    operation = change.operation(sdk).campaign_operation
    assert "end_date_time" in operation.update_mask.paths
    assert "end_date_time" not in operation.update


# Launch readiness ignores ads in removed ad groups.


def test_readiness_ignores_ads_in_removed_groups(monkeypatch):
    monkeypatch.setattr(lifecycle, "query", lambda *a, **k: "groups")
    monkeypatch.setattr(lifecycle, "policy", lambda *a, **k: "ads")
    rows = {
        "groups": [{"ad_group.id": 1, "ad_group.status": "ENABLED"}],
        "ads": [
            {"ad_group.id": 1, "ad_group_ad.ad.id": 10},
            {"ad_group.id": 2, "ad_group_ad.ad.id": 20},
        ],
    }
    monkeypatch.setattr(lifecycle, "complete", lambda result, _: rows[result])
    groups, ads = lifecycle.entities("1234567890", "9")
    assert [ad["ad_group_ad.ad.id"] for ad in ads] == [10]


# Targeting.


def test_location_switch_is_one_atomic_request(monkeypatch):
    # Google accepts removing and re-adding the same location (validated live),
    # and one request keeps the change all-or-nothing.
    monkeypatch.setattr(targeting, "require_search", lambda *a: None)
    monkeypatch.setattr(
        targeting,
        "current",
        lambda *a: [("2356", False, "customers/1/campaignCriteria/9~2356")],
    )
    preview, ops = targeting.diff("1", "9", "LOCATION", "REPLACE", ["2840"], ["2356"])
    assert preview["excluded_after"] == ["2356"]
    assert [op.verb for op in ops] == ["remove", "create", "create"]


def test_location_replace_still_works(monkeypatch):
    monkeypatch.setattr(targeting, "require_search", lambda *a: None)
    monkeypatch.setattr(
        targeting,
        "current",
        lambda *a: [("2356", False, "customers/1/campaignCriteria/9~2356")],
    )
    preview, ops = targeting.diff("1", "9", "LOCATION", "REPLACE", ["2840"], ["2826"])
    assert preview["included_after"] == ["2840"]
    assert preview["excluded_after"] == ["2826"]
    assert len(ops) == 3


def test_audience_settings_use_names(monkeypatch, sdk):
    monkeypatch.setattr(targeting, "query", lambda *a, **k: "result")
    monkeypatch.setattr(
        targeting,
        "one",
        lambda *a, **k: {
            targeting._TARGET_RESTRICTIONS: [
                {"targeting_dimension": 3, "bid_only": True},
                {"targeting_dimension": "AUDIENCE", "bid_only": False},
            ]
        },
    )
    settings = targeting.restrictions("1", "9")
    dims = [item["targeting_dimension"] for item in settings]
    assert all(isinstance(d, str) for d in dims)
    assert "AUDIENCE" in dims


# Negative keyword candidates filter excluded terms in the query.


def test_negative_candidates_filter_in_query(monkeypatch):
    seen = {}

    def capture(cid, resource, fields, conditions, limit, order=None):
        seen["conditions"] = conditions
        return {"rows": [], "row_count": 0, "truncated": False}

    monkeypatch.setattr(optimization, "query", capture)
    monkeypatch.setattr(optimization, "account", lambda _: "1234567890")
    monkeypatch.setattr(optimization, "account_context", lambda cid: {})
    fn = getattr(
        optimization.find_negative_keyword_candidates,
        "fn",
        optimization.find_negative_keyword_candidates,
    )
    from ads_mcp.tools._verified_queries import Period

    period = Period(start="2026-11-01", end="2026-11-30")
    fn(campaign_id="9", period=period, minimum_cost_micros=0)
    assert any(
        "search_term_view.status NOT IN" in c and "EXCLUDED" in c
        for c in seen["conditions"]
    )


# Remote callers never use server credentials, defaults or files.


def test_http_requests_count_as_remote(monkeypatch):
    monkeypatch.delenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET", raising=False)
    assert not utils.serving_http()
    assert not utils.is_remote_oauth_mode()
    with patch.object(utils, "serving_http", return_value=True):
        assert utils.is_remote_oauth_mode()


def test_remote_without_sign_in_fails_closed(monkeypatch):
    for key in ["CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"]:
        monkeypatch.setenv("GOOGLE_ADS_" + key, "server")
    with patch.object(utils, "serving_http", return_value=True):
        with pytest.raises(RuntimeError, match="Sign in with Google"):
            utils._create_credentials()


def test_local_refresh_token_needs_no_developer_token(monkeypatch):
    for key in ["CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"]:
        monkeypatch.setenv("GOOGLE_ADS_" + key, "local")
    monkeypatch.delenv("GOOGLE_ADS_DEVELOPER_TOKEN", raising=False)
    monkeypatch.delenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET", raising=False)
    assert utils._create_credentials().refresh_token == "local"


# Manager (MCC) path per caller.


@pytest.fixture
def paths(monkeypatch):
    account_paths.clear_cache()
    state = {"caller": "sub:alice", "hierarchy_calls": []}
    accessible = {"sub:alice": ["1111111111"], "sub:bob": ["2222222222"]}
    trees = {"1111111111": {"3333333333"}}

    monkeypatch.setattr(account_paths, "caller_key", lambda: state["caller"])
    monkeypatch.setattr(
        account_paths, "accessible_customers", lambda key=None: accessible[key]
    )

    def contains(manager, cid):
        state["hierarchy_calls"].append((manager, cid))
        return cid in trees.get(manager, set())

    monkeypatch.setattr(account_paths, "_hierarchy_contains", contains)
    yield state
    account_paths.clear_cache()


def test_manager_found_for_client(paths):
    assert account_paths.manager_for("333-333-3333") == "1111111111"
    assert account_paths.manager_for("3333333333") == "1111111111"
    assert len(paths["hierarchy_calls"]) == 1  # cached


def test_direct_account_needs_no_manager(paths):
    assert account_paths.manager_for("1111111111") is None
    assert paths["hierarchy_calls"] == []


def test_manager_paths_are_not_shared_between_callers(paths):
    assert account_paths.manager_for("3333333333") == "1111111111"
    paths["caller"] = "sub:bob"
    assert account_paths.manager_for("3333333333") is None


def test_caller_key_never_uses_raw_token():
    token = SimpleNamespace(token="secret-token", subject=None)
    with patch("fastmcp.server.dependencies.get_access_token", return_value=token):
        key = account_paths.caller_key()
    assert key.startswith("tok:") and "secret-token" not in key
    token = SimpleNamespace(token="secret-token", subject="12345")
    with patch("fastmcp.server.dependencies.get_access_token", return_value=token):
        assert account_paths.caller_key() == "sub:12345"
    with patch("fastmcp.server.dependencies.get_access_token", return_value=None):
        assert account_paths.caller_key() == "local"


class _Details(SimpleNamespace):
    def _replace(self, **changes):
        return _Details(**{**vars(self), **changes})


def test_interceptor_adds_manager(monkeypatch):
    monkeypatch.setattr(account_paths, "manager_for", lambda cid: "1111111111")
    seen = {}

    def continuation(details, request):
        seen["metadata"] = details.metadata
        return "response"

    request = SimpleNamespace(customer_id="3333333333")
    result = LoginCustomerInterceptor().intercept_unary_unary(
        continuation, _Details(metadata=None), request
    )
    assert result == "response"
    assert ("login-customer-id", "1111111111") in seen["metadata"]


def test_interceptor_keeps_explicit_manager_and_survives_lookup_errors(monkeypatch):
    calls = []
    monkeypatch.setattr(account_paths, "manager_for", lambda cid: calls.append(cid))
    seen = {}

    def continuation(details, request):
        seen["metadata"] = details.metadata
        return "response"

    explicit = _Details(metadata=[("login-customer-id", "9999999999")])
    LoginCustomerInterceptor().intercept_unary_stream(
        continuation, explicit, SimpleNamespace(customer_id="3333333333")
    )
    assert calls == [] and seen["metadata"] == [("login-customer-id", "9999999999")]

    def broken(cid):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(account_paths, "manager_for", broken)
    LoginCustomerInterceptor().intercept_unary_unary(
        continuation, _Details(metadata=None), SimpleNamespace(customer_id="3333333333")
    )
    assert not seen["metadata"]


# Account list shows clients under managers.


def test_list_accounts_includes_manager_clients(monkeypatch):
    monkeypatch.setattr(marketing, "list_accessible_customers", lambda: ["1111111111"])

    def tree(cid, query, limit):
        assert "customer_client" in query
        rows = [
            {
                "customer_client.id": 1111111111,
                "customer_client.descriptive_name": "Manager",
                "customer_client.manager": True,
                "customer_client.status": "ENABLED",
                "customer_client.currency_code": "INR",
                "customer_client.time_zone": "Asia/Calcutta",
                "customer_client.test_account": False,
            },
            {
                "customer_client.id": 3333333333,
                "customer_client.descriptive_name": "Client",
                "customer_client.manager": False,
                "customer_client.status": "ENABLED",
                "customer_client.currency_code": "INR",
                "customer_client.time_zone": "Asia/Calcutta",
                "customer_client.test_account": False,
            },
        ]
        return {"rows": rows, "row_count": 2, "truncated": False}

    monkeypatch.setattr(marketing, "fetch", tree)
    fn = getattr(marketing.list_accounts, "fn", marketing.list_accounts)
    result = fn()
    by_id = {a["customer_id"]: a for a in result["accounts"]}
    assert by_id["1111111111"]["access"] == "direct"
    assert by_id["3333333333"]["access"] == "via_manager"
    assert by_id["3333333333"]["manager_id"] == "1111111111"
    assert result["unavailable"] == [] and result["truncated"] is False


# Error hints.


def _ads_error(sdk, message, **code):
    failure = sdk.get_type("GoogleAdsFailure")
    error = sdk.get_type("GoogleAdsError")
    error.message = message
    for field, value in code.items():
        setattr(error.error_code, field, value)
    failure.errors.append(error)
    return GoogleAdsException(None, None, failure, "request-id")


def test_error_hints(sdk):
    explorer = _ads_error(
        sdk, "The developer token is not allowed for use with explorer access."
    )
    assert "Basic or Standard access" in utils.format_google_ads_error(explorer)
    denied = _ads_error(
        sdk,
        "User doesn't have permission to access customer.",
        authorization_error=sdk.get_type("AuthorizationErrorEnum").AuthorizationError.USER_PERMISSION_DENIED,
    )
    assert "list_accounts tool" in utils.format_google_ads_error(denied)
    plain = _ads_error(sdk, "Something else.")
    assert "Hint" not in utils.format_google_ads_error(plain)


def test_recommendation_query_selects_whole_impact():
    # Google rejects sub-fields of recommendation.impact (validated live).
    fields = [f.strip() for f in marketing.FIELDS["recommendation"].split(",")]
    assert "recommendation.impact" in fields
    assert not any(f.startswith("recommendation.impact.") for f in fields)
