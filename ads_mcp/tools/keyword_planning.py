"""Read-only Google Ads Keyword Planner and targeting lookup tools."""

from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic, sleep
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import proto
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from google.ads.googleads.errors import GoogleAdsException
from google.api_core import exceptions, retry
from pydantic import BaseModel, Field, HttpUrl, StringConstraints, model_validator

from ads_mcp import utils
from ads_mcp.tools.marketing import Amount, Id, READ, account, fetch

planning = FastMCP("keyword_planning")
KeywordText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
GeoIds = Annotated[list[Id], Field(min_length=1, max_length=10)]
SeedKeywords = Annotated[list[KeywordText], Field(min_length=1, max_length=100)]
# Google accepts at most 20 seed keywords for keyword ideas.
IdeaSeedKeywords = Annotated[list[KeywordText], Field(min_length=1, max_length=20)]
Network = Literal["GOOGLE_SEARCH", "GOOGLE_SEARCH_AND_PARTNERS"]
MatchType = Literal["EXACT", "PHRASE", "BROAD"]
LookupLimit = Annotated[int, Field(ge=1, le=200)]
PageToken = Annotated[str, StringConstraints(min_length=1, max_length=4096)]

# Rate limiting is managed by Google. Allow a bounded retry for transient reads.
# Planner requests (URL and site seeds, forecasts) can take tens of seconds, so
# each attempt gets a generous deadline and timeouts are not retried.
READ_TIMEOUT = 60
READ_RETRY = retry.Retry(
    predicate=retry.if_exception_type(
        exceptions.ServiceUnavailable,
        exceptions.InternalServerError,
    ),
    initial=1,
    maximum=4,
    timeout=90,
)


# Share one conservative call rate across planning tools in this process.
# No credentials or result data are cached.
_rate_lock = Lock()
_last_planner_call: dict[str, float] = {}


def planner_rpc(method, request):
    customer_id = request.customer_id
    while True:
        with _rate_lock:
            now = monotonic()
            wait = 1.05 - (now - _last_planner_call.get(customer_id, float("-inf")))
            if wait <= 0:
                expired = [
                    key
                    for key, timestamp in _last_planner_call.items()
                    if now - timestamp > 60
                ]
                for key in expired:
                    del _last_planner_call[key]
                _last_planner_call[customer_id] = now
                break
        sleep(wait)
    return read_rpc(method, request)


def read_rpc(method, request):
    try:
        return method(request=request, timeout=READ_TIMEOUT, retry=READ_RETRY)
    except GoogleAdsException as exc:
        raise ToolError(utils.format_google_ads_error(exc)) from exc
    except (exceptions.RetryError, exceptions.DeadlineExceeded) as exc:
        raise ToolError(
            "Google Ads did not answer in time. Try again, or narrow the request."
        ) from exc
    except exceptions.ResourceExhausted as exc:
        raise ToolError(
            "Google Ads quota or rate limit reached. Wait before requesting more planning data."
        ) from exc
    except exceptions.GoogleAPICallError as exc:
        raise ToolError(
            f"Google Ads request failed ({type(exc).__name__}). Check credentials, account access and service availability."
        ) from exc


def read_query(customer_id, query, limit):
    try:
        return fetch(customer_id, query, limit)
    except GoogleAdsException as exc:
        raise ToolError(utils.format_google_ads_error(exc)) from exc


def unique(values):
    return list(dict.fromkeys(values))


def clean_keywords(keywords):
    result = []
    seen = set()
    for keyword in keywords:
        clean = " ".join(keyword.split())
        if len(clean.split()) > 10:
            raise ToolError(f"Keyword exceeds Google's 10-word limit: {clean}")
        key = clean.casefold()
        if key not in seen:
            result.append(clean)
            seen.add(key)
    return result


def targeting_fields(geo_ids, language_id, network):
    return {
        "geo_target_constants": [
            f"geoTargetConstants/{value}" for value in unique(geo_ids)
        ],
        "language": f"languageConstants/{language_id}",
        "keyword_plan_network": network,
        "include_adult_keywords": False,
    }


def account_context(customer_id):
    result = read_query(
        customer_id,
        "SELECT customer.currency_code, customer.time_zone FROM customer LIMIT 1",
        1,
    )
    if not result["rows"]:
        raise ToolError(
            "Google Ads returned no customer metadata. Check the advertiser ID and permissions."
        )
    row = result["rows"][0]
    return {
        "currency_code": row["customer.currency_code"],
        "time_zone": row["customer.time_zone"],
    }


def as_data(message):
    return proto.Message.to_dict(message, use_integers_for_enums=False)


@planning.tool(annotations=READ)
def resolve_targeting(
    location_names: (
        Annotated[
            list[
                Annotated[
                    str,
                    StringConstraints(
                        strip_whitespace=True, min_length=1, max_length=120
                    ),
                ]
            ],
            Field(max_length=10),
        ]
        | None
    ) = None,
    country_code: (
        Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None
    ) = None,
    language_codes: (
        Annotated[
            list[
                Annotated[
                    str, StringConstraints(pattern=r"^[a-z]{2,3}([_-][A-Za-z0-9]{2,8})?$")
                ]
            ],
            Field(max_length=10),
        ]
        | None
    ) = None,
    customer_id: str | None = None,
    limit: LookupLimit = 50,
) -> dict:
    """Resolve location names and language codes to official targeting IDs. Review suggested locations before using them."""
    if not location_names and not language_codes:
        raise ToolError("Provide location_names or language_codes.")
    cid = account(customer_id)
    suggestions = []
    if location_names:
        service = utils.get_googleads_service("GeoTargetConstantService")
        request = utils.get_googleads_type("SuggestGeoTargetConstantsRequest")
        request.locale = "en"
        if country_code:
            request.country_code = country_code
        request.location_names.names.extend(unique(location_names))
        response = read_rpc(service.suggest_geo_target_constants, request)
        for suggestion in response.geo_target_constant_suggestions:
            geo = suggestion.geo_target_constant
            suggestions.append(
                {
                    "search_term": suggestion.search_term,
                    "id": str(geo.id),
                    "name": geo.name,
                    "canonical_name": geo.canonical_name,
                    "country_code": geo.country_code,
                    "target_type": geo.target_type,
                    "status": geo.status.name,
                }
            )
    languages = {"rows": [], "truncated": False}
    if language_codes:
        # Google writes some codes with an underscore (zh_CN, zh_TW); accept
        # either separator and query both spellings.
        variants = []
        for code in language_codes:
            variants += [code, code.replace("-", "_"), code.replace("_", "-")]
        codes = ", ".join(f"'{code}'" for code in unique(variants))
        languages = read_query(
            cid,
            "SELECT language_constant.id, language_constant.code, language_constant.name "
            "FROM language_constant "
            f"WHERE language_constant.targetable = TRUE AND language_constant.code IN ({codes}) "
            f"LIMIT {limit + 1}",
            limit,
        )
    return {
        "customer_id": cid,
        "locations": suggestions[:limit],
        "locations_truncated": len(suggestions) > limit,
        "languages": languages["rows"],
        "languages_truncated": languages["truncated"],
    }


def ideas(customer_id, targeting, seeds, page_size, page_token):
    cid = account(customer_id)
    request = utils.get_googleads_type("GenerateKeywordIdeasRequest")
    request = type(request)(customer_id=cid, page_size=page_size, **targeting, **seeds)
    if page_token:
        request.page_token = page_token
    context = account_context(cid)
    service = utils.get_googleads_service("KeywordPlanIdeaService")
    pager = planner_rpc(service.generate_keyword_ideas, request)
    # A GAPIC pager exposes the first response's fields directly. Iterating it
    # would silently fetch subsequent pages and consume the account's quota.
    return {
        "source": "google_ads_keyword_planner",
        "customer_id": cid,
        **context,
        "targeting": targeting,
        "ideas": [as_data(row) for row in pager.results],
        "next_page_token": pager.next_page_token or None,
    }


@planning.tool(annotations=READ)
def generate_keyword_ideas(
    keywords: IdeaSeedKeywords,
    geo_ids: GeoIds,
    language_id: Id,
    customer_id: str | None = None,
    landing_page: HttpUrl | None = None,
    network: Network = "GOOGLE_SEARCH",
    page_size: LookupLimit = 50,
    page_token: PageToken | None = None,
) -> dict:
    """Discover related Search keywords and historical estimates using keyword seeds and an optional public landing page. Repeat identical inputs with next_page_token for more results."""
    seeds = clean_keywords(keywords)
    if landing_page:
        mode = {
            "keyword_and_url_seed": {"keywords": seeds, "url": public_url(landing_page)}
        }
    else:
        mode = {"keyword_seed": {"keywords": seeds}}
    return ideas(
        customer_id,
        targeting_fields(geo_ids, language_id, network),
        mode,
        page_size,
        page_token,
    )


def public_url(url):
    if url.username is not None or url.password is not None:
        raise ToolError("Use a public URL without credentials.")
    return str(url)


@planning.tool(annotations=READ)
def get_keywords_from_website(
    url: HttpUrl,
    scope: Literal["PAGE", "SITE"],
    geo_ids: GeoIds,
    language_id: Id,
    customer_id: str | None = None,
    network: Network = "GOOGLE_SEARCH",
    page_size: LookupLimit = 50,
    page_token: PageToken | None = None,
) -> dict:
    """Discover ideas from a public landing page or a whole site via Google Keyword Planner. URLs are sent to Google Ads."""
    public_url(url)
    if scope == "SITE" and (
        url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.port not in (80, 443)
    ):
        raise ToolError(
            "SITE scope requires a site root URL. Choose PAGE for a specific URL."
        )
    seeds = (
        {"site_seed": {"site": url.host}}
        if scope == "SITE"
        else {"url_seed": {"url": str(url)}}
    )
    return ideas(
        customer_id,
        targeting_fields(geo_ids, language_id, network),
        seeds,
        page_size,
        page_token,
    )


@planning.tool(annotations=READ)
def get_keyword_historical_metrics(
    keywords: SeedKeywords,
    geo_ids: GeoIds,
    language_id: Id,
    customer_id: str | None = None,
    network: Network = "GOOGLE_SEARCH",
) -> dict:
    """Get Google's historical volumes, competition and available bid estimates. Google may group close variants and omit unavailable metrics."""
    cid = account(customer_id)
    targeting = targeting_fields(geo_ids, language_id, network)
    requested = clean_keywords(keywords)
    context = account_context(cid)
    request = utils.get_googleads_type("GenerateKeywordHistoricalMetricsRequest")
    request = type(request)(customer_id=cid, keywords=requested, **targeting)
    service = utils.get_googleads_service("KeywordPlanIdeaService")
    response = planner_rpc(service.generate_keyword_historical_metrics, request)
    represented = {
        " ".join(value.split()).casefold()
        for row in response.results
        for value in (row.text, *row.close_variants)
    }
    return {
        "source": "google_ads_keyword_planner",
        "customer_id": cid,
        **context,
        "targeting": targeting,
        "results": [as_data(row) for row in response.results],
        "keywords_without_results": [
            term for term in requested if term.casefold() not in represented
        ],
    }


class Keyword(BaseModel):
    text: KeywordText
    match_type: MatchType


class ForecastAdGroup(BaseModel):
    keywords: Annotated[list[Keyword], Field(min_length=1, max_length=100)]


class ForecastSettings(BaseModel):
    geo_ids: GeoIds
    language_ids: Annotated[list[Id], Field(min_length=1, max_length=10)]
    ad_groups: Annotated[list[ForecastAdGroup], Field(min_length=1, max_length=20)]
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def check_total(self):
        if sum(len(group.keywords) for group in self.ad_groups) > 500:
            raise ValueError(
                "A forecast accepts up to 500 keywords across all ad groups."
            )
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date.")
        return self


class BudgetScenario(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
    ]
    strategy: Literal["MANUAL_CPC", "MAXIMIZE_CLICKS", "MAXIMIZE_CONVERSIONS"]
    daily_budget_micros: Amount
    max_cpc_micros: Amount | None = None

    @model_validator(mode="after")
    def check_bid(self):
        if self.strategy == "MANUAL_CPC" and self.max_cpc_micros is None:
            raise ValueError("MANUAL_CPC requires max_cpc_micros.")
        if self.strategy == "MAXIMIZE_CONVERSIONS" and self.max_cpc_micros is not None:
            raise ValueError("MAXIMIZE_CONVERSIONS does not support max_cpc_micros.")
        return self

    def bidding_payload(self):
        if self.strategy == "MANUAL_CPC":
            return {
                "manual_cpc_bidding_strategy": {
                    "daily_budget_micros": self.daily_budget_micros,
                    "max_cpc_bid_micros": self.max_cpc_micros,
                }
            }
        if self.strategy == "MAXIMIZE_CLICKS":
            config = {"daily_target_spend_micros": self.daily_budget_micros}
            if self.max_cpc_micros is not None:
                config["max_cpc_bid_ceiling_micros"] = self.max_cpc_micros
            return {"maximize_clicks_bidding_strategy": config}
        return {
            "maximize_conversions_bidding_strategy": {
                "daily_target_spend_micros": self.daily_budget_micros,
            }
        }


def forecast_payload(settings, context):
    today = datetime.now(ZoneInfo(context["time_zone"])).date()
    try:
        last_date = today.replace(year=today.year + 1)
    except ValueError:  # February 29
        last_date = today.replace(year=today.year + 1, day=28)
    if settings.start_date <= today or settings.end_date > last_date:
        raise ToolError(
            f"Forecast dates must start after {today} and end by {last_date} in the advertiser's time zone."
        )
    return {
        "language_constants": [
            f"languageConstants/{value}" for value in unique(settings.language_ids)
        ],
        "geo_target_constants": [
            f"geoTargetConstants/{value}" for value in unique(settings.geo_ids)
        ],
        "ad_groups": [
            {
                "keywords": [
                    {
                        "text": clean_keywords([keyword.text])[0],
                        "match_type": keyword.match_type,
                    }
                    for keyword in group.keywords
                ]
            }
            for group in settings.ad_groups
        ],
    }


def run_forecast(service, cid, context, settings, campaign, scenario):
    request = utils.get_googleads_type("GenerateKeywordForecastMetricsRequest")
    request = type(request)(
        customer_id=cid,
        currency_code=context["currency_code"],
        forecast_period={
            "start_date": settings.start_date.isoformat(),
            "end_date": settings.end_date.isoformat(),
        },
        campaign={**campaign, "bidding_strategy": scenario.bidding_payload()},
    )
    response = planner_rpc(service.generate_keyword_forecast_metrics, request)
    return {
        **scenario.model_dump(exclude_none=True),
        "metrics": as_data(response.campaign_forecast_metrics),
    }


def forecast_response(cid, settings, context):
    return {
        "customer_id": cid,
        "source": "google_ads_keyword_planner",
        "estimate": True,
        "network": "GOOGLE_SEARCH",
        **context,
        "start_date": settings.start_date.isoformat(),
        "end_date": settings.end_date.isoformat(),
        "notes": "Metrics are returned as supplied by Google and can vary by strategy. This API version does not model negative keywords.",
    }


@planning.tool(annotations=READ)
def forecast_keyword_performance(
    settings: ForecastSettings, scenario: BudgetScenario, customer_id: str | None = None
) -> dict:
    """Forecast one Search scenario. Uses account currency micros and future dates in the account time zone. Estimates vary by bidding strategy."""
    cid = account(customer_id)
    context = account_context(cid)
    campaign = forecast_payload(settings, context)
    service = utils.get_googleads_service("KeywordPlanIdeaService")
    return {
        **forecast_response(cid, settings, context),
        "scenario": run_forecast(service, cid, context, settings, campaign, scenario),
    }


@planning.tool(annotations=READ)
def compare_keyword_forecasts(
    settings: ForecastSettings,
    scenarios: Annotated[list[BudgetScenario], Field(min_length=2, max_length=5)],
    customer_id: str | None = None,
) -> dict:
    """Compare two to five budget or bid scenarios with identical targeting, date range and keywords. Each scenario consumes one Google Ads forecast call."""
    if len({scenario.name.casefold() for scenario in scenarios}) != len(scenarios):
        raise ToolError("Give each scenario a distinct name.")
    cid = account(customer_id)
    context = account_context(cid)
    campaign = forecast_payload(settings, context)
    service = utils.get_googleads_service("KeywordPlanIdeaService")
    return {
        **forecast_response(cid, settings, context),
        "scenarios": [
            run_forecast(service, cid, context, settings, campaign, scenario)
            for scenario in scenarios
        ],
    }


@planning.tool(annotations=READ)
def generate_ad_group_themes(
    keywords: SeedKeywords,
    ad_group_ids: Annotated[list[Id], Field(min_length=1, max_length=20)],
    customer_id: str | None = None,
) -> dict:
    """Get Google's ad group and match type suggestions for candidate keywords against existing ad groups."""
    cid = account(customer_id)
    request = utils.get_googleads_type("GenerateAdGroupThemesRequest")
    request = type(request)(
        customer_id=cid,
        keywords=clean_keywords(keywords),
        ad_groups=[
            f"customers/{cid}/adGroups/{value}" for value in unique(ad_group_ids)
        ],
    )
    service = utils.get_googleads_service("KeywordPlanIdeaService")
    response = planner_rpc(service.generate_ad_group_themes, request)
    return {
        "source": "google_ads_keyword_planner",
        "customer_id": cid,
        **as_data(response),
    }
