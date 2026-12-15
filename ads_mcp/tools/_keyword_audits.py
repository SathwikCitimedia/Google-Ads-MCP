"""Search keyword inventory and deterministic planning checks."""

from collections import defaultdict
import re
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import Field

from ads_mcp.tools.keyword_planning import Keyword, planning as _planning, read_query
from ads_mcp.tools.marketing import Id, READ, account

# Register on the same sub-server as Keyword Planner. The coordinator discovers
# FastMCP instances by reflection, so the shared instance mounts only once.
InventoryLimit = Annotated[int, Field(ge=1, le=1000)]
CandidateList = Annotated[list[Keyword], Field(min_length=1, max_length=500)]


@_planning.tool(annotations=READ)
def get_keyword_inventory(
    campaign_id: Id,
    ad_group_id: Id | None = None,
    customer_id: str | None = None,
    limit: InventoryLimit = 250,
) -> dict:
    """Load Search keyword criteria for a campaign and the applicable negatives for one destination ad group. With no ad_group_id, ad-group negatives are omitted. Review incomplete_sources before drawing conclusions."""
    cid = account(customer_id)
    incomplete = []
    positives, negatives = [], []
    campaign = read_query(
        cid,
        "SELECT campaign.id, campaign.advertising_channel_type FROM campaign "
        f"WHERE campaign.id = {campaign_id} LIMIT 1",
        1,
    )
    if (
        not campaign["rows"]
        or campaign["rows"][0]["campaign.advertising_channel_type"] != "SEARCH"
    ):
        raise ToolError("Select a Search campaign visible to the advertiser.")
    if ad_group_id:
        group = read_query(
            cid,
            "SELECT ad_group.id FROM ad_group "
            f"WHERE campaign.id = {campaign_id} AND ad_group.id = {ad_group_id} LIMIT 1",
            1,
        )
        if not group["rows"]:
            raise ToolError(
                "The destination ad group does not belong to this campaign."
            )

    def rows(name, query):
        result = read_query(cid, query + f" LIMIT {limit + 1}", limit)
        if result["truncated"]:
            incomplete.append(name)
        return result["rows"]

    def load_keywords(kind, name, fields, where, output):
        selected = ", ".join(
            f"{kind}.{key}"
            for key in ("keyword.text", "keyword.match_type", "resource_name")
        )
        for row in rows(name, f"SELECT {selected}{fields} FROM {kind} WHERE {where}"):
            match_type = row[f"{kind}.keyword.match_type"]
            if match_type not in ("EXACT", "PHRASE", "BROAD"):
                incomplete.append(name)
                continue
            output.append(
                {
                    "text": row[f"{kind}.keyword.text"],
                    "match_type": match_type,
                    "resource_name": row[f"{kind}.resource_name"],
                    "source": name,
                    **(
                        {"ad_group_id": str(row["ad_group.id"])}
                        if "ad_group.id" in row
                        else {}
                    ),
                    **(
                        {"status": row[f"{kind}.status"]}
                        if f"{kind}.status" in row
                        else {}
                    ),
                }
            )

    group_criteria = (
        f"campaign.id = {campaign_id} AND ad_group_criterion.type = 'KEYWORD' "
        "AND ad_group_criterion.status IN ('ENABLED', 'PAUSED') AND ad_group.status != 'REMOVED'"
    )
    load_keywords(
        "ad_group_criterion",
        "POSITIVE_KEYWORDS",
        ", ad_group.id, ad_group_criterion.status",
        group_criteria + " AND ad_group_criterion.negative = FALSE",
        positives,
    )
    if ad_group_id:
        load_keywords(
            "ad_group_criterion",
            "AD_GROUP_NEGATIVES",
            ", ad_group.id",
            group_criteria + f" AND ad_group.id = {ad_group_id} "
            "AND ad_group_criterion.negative = TRUE AND ad_group_criterion.status = 'ENABLED'",
            negatives,
        )
    load_keywords(
        "campaign_criterion",
        "CAMPAIGN_NEGATIVES",
        "",
        f"campaign.id = {campaign_id} AND campaign_criterion.type = 'KEYWORD' "
        "AND campaign_criterion.negative = TRUE AND campaign_criterion.status = 'ENABLED'",
        negatives,
    )

    campaign_lists = [
        row["campaign_shared_set.shared_set"]
        for row in rows(
            "CAMPAIGN_LIST_LINKS",
            "SELECT campaign_shared_set.shared_set FROM campaign_shared_set "
            f"WHERE campaign_shared_set.campaign = 'customers/{cid}/campaigns/{campaign_id}' "
            "AND campaign_shared_set.status = 'ENABLED' AND shared_set.type = 'NEGATIVE_KEYWORDS' "
            "AND shared_set.status = 'ENABLED'",
        )
    ]
    account_lists = [
        row["customer_negative_criterion.negative_keyword_list.shared_set"]
        for row in rows(
            "ACCOUNT_LIST_LINKS",
            "SELECT customer_negative_criterion.negative_keyword_list.shared_set FROM customer_negative_criterion "
            "WHERE customer_negative_criterion.type = 'NEGATIVE_KEYWORD_LIST'",
        )
    ]
    for name, lists in (
        ("CAMPAIGN_NEGATIVE_LIST", campaign_lists),
        ("ACCOUNT_NEGATIVE_LIST", account_lists),
    ):
        refs = []
        for ref in lists:
            if not re.fullmatch(rf"customers/{cid}/sharedSets/[0-9]+", ref):
                # Manager-owned lists require an authorized manager context of
                # their own. Surface the gap instead of claiming full coverage.
                incomplete.append(f"{name}:{ref}")
            else:
                refs.append(f"'{ref}'")
        if refs:
            joined = ", ".join(dict.fromkeys(refs))
            load_keywords(
                "shared_criterion",
                name,
                "",
                f"shared_criterion.shared_set IN ({joined}) AND shared_criterion.type = 'KEYWORD'",
                negatives,
            )
    return {
        "customer_id": cid,
        "campaign_id": campaign_id,
        "ad_group_id": ad_group_id,
        "positive_keywords": positives,
        "negative_keywords": negatives,
        "ad_group_negatives_included": ad_group_id is not None,
        "incomplete_sources": list(dict.fromkeys(incomplete)),
    }


def words(text):
    # Preserve punctuation, accents and apostrophes. This intentionally models
    # literal whitespace-separated terms, not Google's full serving logic.
    return tuple(text.casefold().split())


def literal_negative_match(text, negative, match_type):
    if match_type == "EXACT":
        return text == negative
    if match_type == "BROAD":
        return set(negative).issubset(text)
    width = len(negative)
    return any(
        text[start : start + width] == negative
        for start in range(len(text) - width + 1)
    )


@_planning.tool(annotations=READ)
def find_keyword_conflicts(
    candidates: CandidateList,
    negative_keywords: Annotated[list[Keyword], Field(max_length=1000)],
    limit: InventoryLimit = 100,
) -> dict:
    """Find literal negative matches for candidate keyword text. Pass only the exclusions that apply to the destination. This heuristic cannot predict Google serving or positive close variants."""
    groups = defaultdict(list)
    for index, negative in enumerate(negative_keywords):
        groups[(words(negative.text), negative.match_type)].append(index)
    matches = []
    total = 0
    for index, keyword in enumerate(candidates):
        candidate = words(keyword.text)
        for (negative, match_type), indices in groups.items():
            if literal_negative_match(candidate, negative, match_type):
                total += 1
                if len(matches) < limit:
                    matches.append(
                        {
                            "candidate_index": index,
                            "candidate": keyword.model_dump(),
                            "negative": negative_keywords[indices[0]].model_dump(),
                            "negative_indices": indices,
                        }
                    )
    return {
        "method": "literal_search_term_comparison",
        "matches": matches,
        "match_count": total,
        "truncated": total > limit,
    }


@_planning.tool(annotations=READ)
def find_duplicate_keywords(
    candidates: CandidateList,
    existing_keywords: Annotated[list[Keyword], Field(max_length=1000)] | None = None,
    limit: InventoryLimit = 100,
) -> dict:
    """Find repeated keyword text and match type in a proposal or existing inventory. Report same text with distinct match types separately for review."""
    index = defaultdict(list)
    for source, entries in (
        ("candidate", candidates),
        ("existing", existing_keywords or []),
    ):
        for position, keyword in enumerate(entries):
            index[words(keyword.text)].append(
                {"source": source, "index": position, **keyword.model_dump()}
            )
    findings = []
    for normalized, entries in index.items():
        if len(entries) < 2 or all(item["source"] == "existing" for item in entries):
            continue
        by_type = defaultdict(list)
        for item in entries:
            by_type[item["match_type"]].append(item)
        for match_type, group in by_type.items():
            if len(group) > 1 and any(item["source"] == "candidate" for item in group):
                findings.append(
                    {
                        "type": "DUPLICATE_TEXT_AND_MATCH_TYPE",
                        "text": " ".join(normalized),
                        "match_type": match_type,
                        "entries": group,
                    }
                )
        if len(by_type) > 1:
            findings.append(
                {
                    "type": "SAME_TEXT_DIFFERENT_MATCH_TYPES",
                    "text": " ".join(normalized),
                    "entries": entries,
                }
            )
    return {
        "findings": findings[:limit],
        "finding_count": len(findings),
        "truncated": len(findings) > limit,
    }
