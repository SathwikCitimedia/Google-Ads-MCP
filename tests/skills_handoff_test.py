"""Validate every shipped skill against the released tool schemas and approval model."""

import json
from pathlib import Path
import re

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "google-ads-skills"
EXPECTED = {
    "campaign-architect": "lifecycle_validate_launch_readiness",
    "competitor-teardown": "account_get_connection_status",
    "keyword-researcher": "keyword_planning_resolve_targeting",
    "metric-detective": "reporting_compare_performance_periods",
    "negative-keywords": "keyword_planning_find_keyword_conflicts",
    "pmax-decoder": "google_ads_run_query",
    "quality-score-doctor": "google_ads_get_keyword_performance",
    "report-writer": "conversions_get_performance_by_action",
    "rsa-writer": "google_ads_create_responsive_search_ad",
    "search-term-auditor": "optimization_find_negative_keyword_candidates",
}
NAMESPACES = (
    "google_ads",
    "account",
    "changes",
    "conversions",
    "targeting",
    "reporting",
    "optimization",
    "lifecycle",
    "keyword_planning",
    "campaign_creation",
    "criteria",
    "search",
    "assets",
    "labels",
    "customers",
)
TOOL_REF = re.compile(r"`((?:" + "|".join(NAMESPACES) + r")_[a-z_]+)`")
TOOLS = {
    tool["name"]
    for tool in json.loads(
        (ROOT / "tests" / "smoke" / "golden_tools_list.json").read_text()
    )["tools"]
}


@pytest.mark.parametrize("skill,expected", EXPECTED.items())
def test_skill_contract(skill, expected):
    path = SKILLS / "skills" / skill / "SKILL.md"
    text = path.read_text()
    _, front, body = text.split("---", 2)
    data = yaml.safe_load(front)
    assert data["name"] == skill and data["description"].strip()
    assert "## Shared Daisy workflow" in body
    refs = set(TOOL_REF.findall(body))
    assert "account_get_connection_status" in refs and expected in refs
    assert refs <= TOOLS, sorted(refs - TOOLS)


def test_skill_workflows_require_real_shared_approval():
    assert {p.parent.name for p in SKILLS.glob("skills/*/SKILL.md")} == set(EXPECTED)
    for path in [
        SKILLS / "mcp" / "google-ads.md",
        *SKILLS.glob(".claude/commands/*.md"),
    ]:
        body = path.read_text()
        assert set(TOOL_REF.findall(body)) <= TOOLS
    loop = (SKILLS / ".claude" / "commands" / "loop.md").read_text()
    assert "Daisy records the approval" in loop
    assert "pre-authorized" not in loop
    launch = (SKILLS / "skills" / "campaign-architect" / "SKILL.md").read_text()
    assert "They start paused" in launch and "Daisy records" in launch
