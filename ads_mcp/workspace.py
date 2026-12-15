"""Bind each shared MCP tool call to a Daisy-authorized Google advertiser."""

import base64
from contextvars import ContextVar
import hashlib
import hmac
import json
import os
import re
import time
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from fastmcp.server import dependencies
from fastmcp.server.middleware import Middleware
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Ref = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:@-]{1,160}$")]
Customer = Annotated[str, StringConstraints(pattern=r"^[0-9]{10}$")]
_DISCOVERY = {
    "account_get_connection_status",
    "account_list_manager_advertisers",
    "google_ads_list_accounts",
    "customers_list_accessible_customers",
}
_NO_REMOTE_FILES = {"assets_upload_video_asset"}
_RESOURCE = re.compile(r"\bcustomers/([0-9]+)(?=/|\b)", re.I)


class Workspace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["ads_workspace"] = "ads_workspace"
    actor_id: Ref
    google_subject: Ref | None = None
    workspace_id: Ref
    advertiser_id: Customer | None = None
    manager_id: Customer | None = None
    can_write: bool = False
    max_daily_budget_micros: Annotated[int, Field(strict=True, gt=0)] | None = None
    proposal_id: Ref | None = None
    exp: Annotated[int, Field(strict=True)]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["ads_review"] = "ads_review"
    reviewer_id: Ref
    workspace_id: Ref
    advertiser_id: Customer
    proposal_id: Ref
    checksum: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    decision: Literal["approve", "reject"]
    exp: Annotated[int, Field(strict=True)]


ACTIVE: ContextVar[Workspace | None] = ContextVar("ads_workspace", default=None)
ACTIVE_TOOL: ContextVar[str] = ContextVar("ads_workspace_tool", default="")


def shared_mode():
    return bool(
        os.getenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_ID")
        and os.getenv("GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET")
    )


def _key(name):
    key = os.getenv(name, "")
    if len(key.encode()) < 32:
        raise ToolError(f"Shared server requires {name} with at least 32 bytes.")
    return key.encode()


def sign_claims(claims, key):
    """For trusted backend integration and test fixtures; never an MCP tool."""
    payload = (
        base64.urlsafe_b64encode(
            json.dumps(claims, separators=(",", ":"), sort_keys=True).encode()
        )
        .decode()
        .rstrip("=")
    )
    return payload + "." + hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def verify_claims(token, key_name, model, purpose):
    key = _key(key_name)
    try:
        if not token or len(token) > 4096 or not token.isascii():
            raise ValueError
        payload, signature = token.split(".")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", payload):
            raise ValueError
        expected = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if not isinstance(data, dict) or data.get("purpose") != purpose:
            raise ValueError
        claims = model.model_validate(data)
        now = int(time.time())
        if not now < claims.exp <= now + 300:
            raise ValueError
        return claims
    except (ValueError, TypeError, ValidationError):
        raise ToolError("Invalid or expired Daisy authorization context.") from None


def check_customer(value, *, manager_discovery=False):
    scope = ACTIVE.get()
    if scope is None:
        if shared_mode():
            raise ToolError("No authorized workspace context.")
        return
    target = str(value).replace("-", "")
    allowed = scope.manager_id if manager_discovery else scope.advertiser_id
    if not allowed or target != allowed:
        raise ToolError(
            "Google Ads account does not match this workspace authorization."
        )


def check_references(value, advertiser):
    if isinstance(value, dict):
        for child in value.values():
            check_references(child, advertiser)
    elif isinstance(value, list):
        for child in value:
            check_references(child, advertiser)
    elif isinstance(value, str):
        if any(match != advertiser for match in _RESOURCE.findall(value)):
            raise ToolError(
                "Cross-account resource references are unavailable in a bound workspace."
            )


class WorkspaceMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        if not shared_mode():
            return await call_next(context)
        headers = dependencies.get_http_headers()
        scope = verify_claims(
            headers.get("x-daisy-context"),
            "DAISY_MCP_CONTEXT_KEY",
            Workspace,
            "ads_workspace",
        )
        identity = dependencies.get_access_token()
        verified_subject = getattr(identity, "subject", None)
        name = context.message.name
        if not verified_subject:
            raise ToolError("Google sign-in is required.")
        if scope.google_subject is None:
            if name != "account_get_connection_status" or any(
                (
                    scope.advertiser_id,
                    scope.manager_id,
                    scope.can_write,
                    scope.proposal_id,
                )
            ):
                raise ToolError(
                    "An unpaired sign-in can only report the authenticated Google subject."
                )
            scope = scope.model_copy(update={"google_subject": verified_subject})
        elif not hmac.compare_digest(
            verified_subject.encode(), scope.google_subject.encode()
        ):
            raise ToolError(
                "Workspace context belongs to a different Google connection."
            )
        if name in _NO_REMOTE_FILES:
            raise ToolError(
                "Server-local file uploads are unavailable on the shared MCP."
            )
        if not scope.advertiser_id and name not in _DISCOVERY:
            raise ToolError("Choose an advertiser in Daisy before using this tool.")
        args = context.message.arguments or {}
        if args.get("login_customer_id") is not None:
            if str(args["login_customer_id"]).replace("-", "") != scope.manager_id:
                raise ToolError("Manager path does not match this workspace.")
        if (
            args.get("customer_id") is not None
            and str(args["customer_id"]).replace("-", "") != scope.advertiser_id
        ):
            raise ToolError("Choose this workspace's advertiser.")
        check_references(args, scope.advertiser_id)
        workspace_token = ACTIVE.set(scope)
        tool_token = ACTIVE_TOOL.set(name)
        try:
            return await call_next(context)
        finally:
            ACTIVE_TOOL.reset(tool_token)
            ACTIVE.reset(workspace_token)
