"""Build typed Google Ads mutations and submit them atomically."""

from dataclasses import dataclass
import json

from fastmcp.exceptions import ToolError
from google.api_core import exceptions

from ads_mcp import utils
from ads_mcp.propose_and_confirm import ChangeItem, propose_and_confirm
from ads_mcp.tools._campaign_models import ScheduleWindow, SearchCampaign


@dataclass(frozen=True)
class Change:
    resource: str
    verb: str
    details: dict
    update_mask: tuple[str, ...] = ()

    def operation(self, client):
        op = client.get_type("MutateOperation")
        part = getattr(op, self.resource + "_operation")
        if self.verb == "remove":
            part.remove = self.details["resource_name"]
        else:
            setattr(part, self.verb, self.details)
            if self.verb == "update":
                part.update_mask.paths.extend(self.update_mask)
        return op

    def preview(self):
        key = next(
            (
                self.details[field]
                for field in ("resource_name", "ad_group", "campaign", "name")
                if field in self.details
            ),
            "",
        )
        description = dict(self.details)
        if self.update_mask:
            description["update_mask"] = self.update_mask
        return ChangeItem(
            operation=self.verb.upper(),
            entity_readable=self.resource,
            primary_key_readable=key,
            value_readable=json.dumps(description, ensure_ascii=False),
        )


def create(resource, **details):
    return Change(resource, "create", details)


def remove(resource, resource_name):
    return Change(resource, "remove", {"resource_name": resource_name})


def update(resource, resource_name, fields, mask=None):
    return Change(
        resource,
        "update",
        {"resource_name": resource_name, **fields},
        tuple(mask or fields),
    )


def submit(customer_id, changes, validate_only=True, checksum=None):
    if not changes:
        return json.dumps({"status": "NO_CHANGES", "customer_id": customer_id})
    if len(changes) > 1000:
        raise ToolError(
            "This campaign request exceeds 1,000 operations. Split the plan into smaller requests."
        )
    client = utils.get_googleads_client()
    operations = [change.operation(client) for change in changes]
    request = client.get_type("MutateGoogleAdsRequest")
    request.customer_id = customer_id
    request.mutate_operations.extend(operations)
    request.partial_failure = False
    request.response_content_type = "RESOURCE_NAME_ONLY"

    def call(check):
        request.validate_only = check
        service = utils.get_googleads_service_from_client(client, "GoogleAdsService")
        try:
            return service.mutate(request=request, retry=None, timeout=60)
        except (
            exceptions.DeadlineExceeded,
            exceptions.ServiceUnavailable,
            exceptions.InternalServerError,
        ) as exc:
            if check:
                raise ToolError(
                    "Google Ads validation was interrupted. You can run the validation again."
                ) from exc
            raise ToolError(
                "Google Ads commit outcome is uncertain. Read the advertiser account or change history before retrying."
            ) from exc

    def commit():
        response = call(False)
        results = []
        for change, result in zip(
            changes, response.mutate_operation_responses, strict=False
        ):
            entity = getattr(result, change.resource + "_result")
            results.append(
                {
                    "resource": change.resource,
                    "operation": change.verb.upper(),
                    "resource_name": entity.resource_name,
                }
            )
        receipt = {
            "status": "COMMITTED",
            "customer_id": customer_id,
            "results": results,
        }
        if len(results) != len(changes) or not all(
            item["resource_name"] for item in results
        ):
            receipt["warning"] = (
                "Google Ads accepted the request but did not return every resource name. Verify the result in the account before retrying."
            )
        return json.dumps(receipt)

    return propose_and_confirm(
        customer_id=customer_id,
        validate_only=validate_only,
        checksum=checksum,
        operation_payload=operations,
        change_items=[change.preview() for change in changes],
        validate_fn=lambda: call(True),
        commit_fn=commit,
    )


def budget_change(name, daily_amount, explicitly_shared=False, resource_name=None):
    fields = {
        "name": name,
        "amount_micros": daily_amount,
        "delivery_method": "STANDARD",
        "explicitly_shared": explicitly_shared,
    }
    if resource_name:
        fields["resource_name"] = resource_name
    return create("campaign_budget", **fields)


def schedule_change(campaign, window: ScheduleWindow):
    return create(
        "campaign_criterion", campaign=campaign, ad_schedule=window.to_google()
    )


def campaign_criteria(campaign, spec: SearchCampaign):
    changes = []
    for is_negative, ids in ((False, spec.geo_ids), (True, spec.excluded_geo_ids)):
        changes.extend(
            create(
                "campaign_criterion",
                campaign=campaign,
                negative=is_negative,
                location={"geo_target_constant": f"geoTargetConstants/{geo_id}"},
            )
            for geo_id in dict.fromkeys(ids)
        )
    changes.extend(
        create(
            "campaign_criterion",
            campaign=campaign,
            language={"language_constant": f"languageConstants/{language_id}"},
        )
        for language_id in dict.fromkeys(spec.language_ids)
    )
    changes.extend(schedule_change(campaign, window) for window in spec.schedule)
    changes.extend(
        create(
            "campaign_criterion",
            campaign=campaign,
            negative=True,
            keyword=keyword.model_dump(),
        )
        for keyword in spec.negative_keywords
    )
    return changes


def keyword_changes(group, keywords, negative=False):
    return [
        create(
            "ad_group_criterion",
            ad_group=group,
            negative=negative,
            keyword=keyword.model_dump(),
        )
        for keyword in keywords
    ]


def bundle_changes(cid, bundle):
    budget = f"customers/{cid}/campaignBudgets/{bundle.existing_budget_id or '-1'}"
    campaign = f"customers/{cid}/campaigns/-2"
    changes = []
    if bundle.existing_budget_id is None:
        default_name = f"{bundle.campaign.name[:242]} Daily Budget"
        changes.append(
            budget_change(
                bundle.budget_name or default_name,
                bundle.daily_budget_micros,
                resource_name=budget,
            )
        )
    changes.append(
        create(
            "campaign", resource_name=campaign, **bundle.campaign.to_google(cid, budget)
        )
    )
    changes.extend(campaign_criteria(campaign, bundle.campaign))
    groups = []
    for index, group in enumerate(bundle.ad_groups, 3):
        group_name = f"customers/{cid}/adGroups/-{index}"
        groups.append((group_name, group))
        changes.append(
            create("ad_group", resource_name=group_name, **group.to_google(campaign))
        )
    for name, group in groups:
        changes.extend(keyword_changes(name, group.keywords))
        changes.extend(keyword_changes(name, group.negative_keywords, negative=True))
    for name, group in groups:
        changes.extend(create("ad_group_ad", **ad.to_google(name)) for ad in group.ads)
    return changes
