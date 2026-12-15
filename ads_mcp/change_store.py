"""Durable proposal and execution state for a single shared MCP deployment."""

from contextlib import contextmanager
import json
import os
import sqlite3
import time
import uuid

from fastmcp.exceptions import ToolError

from ads_mcp.workspace import ACTIVE, ACTIVE_TOOL, check_customer

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ads_changes (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    advertiser TEXT NOT NULL,
    manager TEXT NOT NULL,
    actor TEXT NOT NULL,
    google_subject TEXT NOT NULL,
    tool TEXT NOT NULL,
    checksum TEXT NOT NULL,
    state TEXT NOT NULL,
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    reviewer TEXT,
    preview TEXT NOT NULL,
    result TEXT
);
CREATE INDEX IF NOT EXISTS by_workspace ON ads_changes(workspace, advertiser, created);
"""
_ALIASES = {
    "campaign_creation_validate_campaign": "campaign_creation_create_campaign_bundle"
}


@contextmanager
def storage():
    path = os.getenv("DAISY_MCP_OPERATION_DB")
    if not path or path == ":memory:":
        raise ToolError("Set DAISY_MCP_OPERATION_DB to a durable SQLite path.")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(_SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def _scope():
    scope = ACTIVE.get()
    if scope is None or not scope.advertiser_id:
        raise ToolError("Select an advertiser with a signed Daisy workspace context.")
    return scope


def _filter(scope):
    return scope.workspace_id, scope.advertiser_id, scope.manager_id or ""


def create_record(customer_id, checksum, preview):
    scope = _scope()
    check_customer(customer_id)
    now = int(time.time())
    proposal_id = uuid.uuid4().hex
    tool = ACTIVE_TOOL.get()
    with storage() as db:
        db.execute(
            """INSERT INTO ads_changes(id,workspace,advertiser,manager,actor,google_subject,tool,checksum,
            state,created,expires,preview) VALUES(?,?,?,?,?,?,?,?,'PENDING',?,?,?)""",
            (
                proposal_id,
                *_filter(scope),
                scope.actor_id,
                scope.google_subject,
                _ALIASES.get(tool, tool),
                checksum,
                now,
                now + 1800,
                json.dumps(preview),
            ),
        )
    return proposal_id


def _public(row):
    data = dict(row)
    data["preview"] = json.loads(data["preview"])
    if data["result"] is not None:
        data["result"] = json.loads(data["result"])
    if data["state"] in ("PENDING", "APPROVED") and data["expires"] <= int(time.time()):
        data["state"] = "EXPIRED"
    data.pop("google_subject")
    return data


def get_record(proposal_id):
    scope = _scope()
    with storage() as db:
        row = db.execute(
            "SELECT * FROM ads_changes WHERE id=? AND workspace=? AND advertiser=? AND manager=?",
            (proposal_id, *_filter(scope)),
        ).fetchone()
    if row is None:
        raise ToolError("No change with that ID in this workspace.")
    return _public(row)


def list_records(pending, limit):
    scope = _scope()
    where = " AND state='PENDING' AND expires>?" if pending else ""
    with storage() as db:
        rows = db.execute(
            "SELECT * FROM ads_changes WHERE workspace=? AND advertiser=? AND manager=?"
            + where
            + " ORDER BY created DESC, id DESC LIMIT ?",
            (*_filter(scope), *((int(time.time()),) if pending else ()), limit),
        ).fetchall()
    return [_public(row) for row in rows]


def cancel(proposal_id):
    scope = _scope()
    with storage() as db:
        result = db.execute(
            """UPDATE ads_changes SET state='CANCELLED' WHERE id=? AND workspace=? AND advertiser=?
            AND manager=? AND actor=? AND google_subject=? AND state IN ('PENDING','APPROVED') AND expires>?""",
            (
                proposal_id,
                *_filter(scope),
                scope.actor_id,
                scope.google_subject,
                int(time.time()),
            ),
        )
        if result.rowcount != 1:
            raise ToolError(
                "The requester can cancel only their own unexpired, unexecuted change."
            )
    return get_record(proposal_id)


def review(claims):
    state = "APPROVED" if claims.decision == "approve" else "REJECTED"
    with storage() as db:
        result = db.execute(
            """UPDATE ads_changes SET state=?,reviewer=? WHERE id=? AND workspace=? AND advertiser=?
            AND checksum=? AND state='PENDING' AND expires>?""",
            (
                state,
                claims.reviewer_id,
                claims.proposal_id,
                claims.workspace_id,
                claims.advertiser_id,
                claims.checksum,
                int(time.time()),
            ),
        )
        if result.rowcount != 1:
            raise ToolError(
                "The selected proposal is unavailable, expired or already reviewed."
            )
    return {"proposal_id": claims.proposal_id, "status": state}


def claim(customer_id, checksum):
    scope = _scope()
    check_customer(customer_id)
    if not scope.can_write or not scope.proposal_id:
        raise ToolError(
            "The Daisy backend must authorize a write with an approved proposal ID."
        )
    tool = ACTIVE_TOOL.get()
    with storage() as db:
        result = db.execute(
            """UPDATE ads_changes SET state='EXECUTING' WHERE id=? AND workspace=? AND advertiser=?
            AND manager=? AND actor=? AND google_subject=? AND tool=? AND checksum=? AND state='APPROVED' AND expires>?""",
            (
                scope.proposal_id,
                *_filter(scope),
                scope.actor_id,
                scope.google_subject,
                tool,
                checksum,
                int(time.time()),
            ),
        )
        if result.rowcount != 1:
            raise ToolError(
                "No matching unused approval for this user, advertiser, tool and payload."
            )
    return scope.proposal_id


def finish(proposal_id, state, result=None):
    with storage() as db:
        updated = db.execute(
            "UPDATE ads_changes SET state=?, result=? WHERE id=? AND state='EXECUTING'",
            (state, json.dumps(result), proposal_id),
        )
        if updated.rowcount != 1:
            raise ToolError(
                "Execution record could not be finalized. Reconcile the advertiser before retrying."
            )
