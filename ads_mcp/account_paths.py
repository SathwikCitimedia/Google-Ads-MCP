"""Find how each signed-in caller reaches a Google Ads account.

Unified fork. A client account under a manager (MCC) is only reachable when the
request carries the manager as login-customer-id. This module finds that
manager among the caller's own directly accessible accounts. Results are cached
per caller identity and never shared between callers.
"""

import hashlib
import threading
import time

from google.ads.googleads.errors import GoogleAdsException
from google.api_core import exceptions as api_exceptions

_TTL = 600
_MISS_TTL = 60
_MAX_MANAGERS = 50
_MAX_ENTRIES = 20_000
_lock = threading.Lock()
_paths: dict[tuple[str, str], tuple[float, str | None]] = {}
_accessible: dict[str, tuple[float, list[str]]] = {}


def caller_key() -> str:
    """Identity of the current caller, used only as a cache key."""
    from fastmcp.server.dependencies import get_access_token

    token = get_access_token()
    if token is None or not token.token:
        return "local"
    if token.subject:
        return "sub:" + token.subject
    return "tok:" + hashlib.sha256(token.token.encode()).hexdigest()


def _clean(customer_id) -> str:
    return "".join(ch for ch in str(customer_id) if ch.isdigit())


def _prune(now):
    if len(_paths) > _MAX_ENTRIES:
        for key in [k for k, (expires, _) in _paths.items() if expires <= now]:
            del _paths[key]
    if len(_accessible) > _MAX_ENTRIES:
        for key in [k for k, (expires, _) in _accessible.items() if expires <= now]:
            del _accessible[key]


def accessible_customers(key: str | None = None) -> list[str]:
    """The caller's directly accessible customer IDs (cached per caller)."""
    from ads_mcp import utils

    key = key or caller_key()
    now = time.monotonic()
    with _lock:
        hit = _accessible.get(key)
        if hit and hit[0] > now:
            return hit[1]
    client = utils.get_googleads_client()
    service = utils.get_googleads_service_from_client(client, "CustomerService")
    ids = [
        name.removeprefix("customers/")
        for name in service.list_accessible_customers().resource_names
    ]
    with _lock:
        _prune(now)
        _accessible[key] = (now + _TTL, ids)
    return ids


def _hierarchy_contains(manager: str, customer_id: str) -> bool:
    from ads_mcp import utils

    client = utils.get_googleads_client(login_customer_id=manager)
    service = utils.get_googleads_service_from_client(client, "GoogleAdsService")
    query = (
        "SELECT customer_client.id FROM customer_client "
        f"WHERE customer_client.id = {customer_id} LIMIT 1"
    )
    try:
        for batch in service.search_stream(customer_id=manager, query=query):
            if len(batch.results):
                return True
    except (GoogleAdsException, api_exceptions.GoogleAPICallError):
        return False
    return False


def manager_for(customer_id) -> str | None:
    """Manager to use as login-customer-id, or None for direct access."""
    cid = _clean(customer_id)
    if not cid:
        return None
    key = caller_key()
    now = time.monotonic()
    with _lock:
        hit = _paths.get((key, cid))
        if hit and hit[0] > now:
            return hit[1]
    accessible = accessible_customers(key)
    found = None
    if cid not in accessible:
        for candidate in accessible[:_MAX_MANAGERS]:
            if candidate != cid and _hierarchy_contains(candidate, cid):
                found = candidate
                break
    ttl = _TTL if (found or cid in accessible) else _MISS_TTL
    with _lock:
        _prune(now)
        _paths[(key, cid)] = (now + ttl, found)
    return found


def clear_cache() -> None:
    with _lock:
        _paths.clear()
        _accessible.clear()
