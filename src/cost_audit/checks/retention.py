"""Things that grow forever: log groups without retention and image repositories without cleanup."""

from __future__ import annotations

import json
from typing import Any

from botocore.exceptions import ClientError

from .. import pricing
from ..models import Context, Finding

KEEP_IMAGES = 30


def log_groups_without_retention(ctx: Context) -> list[Finding]:
    logs = ctx.client("logs")
    findings = []
    for page in logs.get_paginator("describe_log_groups").paginate():
        for group in page["logGroups"]:
            if "retentionInDays" in group:
                continue
            stored_gb = group.get("storedBytes", 0) / pricing.GIB
            findings.append(
                Finding(
                    check="logs-no-retention",
                    resource=group["logGroupName"],
                    region=ctx.region,
                    action=f"Set a retention period (30-90 days is typical). It keeps "
                    f"{stored_gb:,.1f} GB forever today.",
                    monthly_saving=stored_gb * pricing.LOGS_GB_MONTH,
                    effort="S",
                    risk="low",
                    detail="Check whether compliance needs logs kept longer before shortening.",
                    upper_bound=True,
                )
            )
    return findings


def _anded_prefix_rules(policy: dict[str, Any]) -> list[int]:
    """Rule priorities whose tagPrefixList has several prefixes. ECR ANDs them: an image must
    match every prefix, so such a rule usually matches nothing and expires nothing."""
    return [
        rule["rulePriority"]
        for rule in policy.get("rules", [])
        if len(rule.get("selection", {}).get("tagPrefixList", [])) > 1
    ]


def _storage_beyond_newest(ecr: Any, repository: str, keep: int) -> float:
    images = [
        image
        for page in ecr.get_paginator("describe_images").paginate(repositoryName=repository)
        for image in page["imageDetails"]
    ]
    images.sort(key=lambda i: i["imagePushedAt"], reverse=True)
    return sum(int(i.get("imageSizeInBytes", 0)) for i in images[keep:]) / pricing.GIB


def ecr_lifecycle(ctx: Context) -> list[Finding]:
    ecr = ctx.client("ecr")
    findings = []
    for page in ecr.get_paginator("describe_repositories").paginate():
        for repo in page["repositories"]:
            name = repo["repositoryName"]
            try:
                policy = json.loads(
                    ecr.get_lifecycle_policy(repositoryName=name)["lifecyclePolicyText"]
                )
            except ClientError as error:
                if error.response["Error"]["Code"] != "LifecyclePolicyNotFoundException":
                    raise
                policy = None

            if policy is None:
                problem = "has no lifecycle policy, so every image ever pushed is kept"
            elif rules := _anded_prefix_rules(policy):
                problem = (
                    f"has a lifecycle rule (priority {', '.join(map(str, rules))}) with several tag "
                    "prefixes. ECR requires an image to match all of them, so the rule expires nothing"
                )
            else:
                continue

            beyond = _storage_beyond_newest(ecr, name, KEEP_IMAGES)
            findings.append(
                Finding(
                    check="ecr-lifecycle",
                    resource=name,
                    region=ctx.region,
                    action=f"This repository {problem}. Use one keep-the-last-{KEEP_IMAGES} rule "
                    "per tag prefix, plus one that expires untagged images.",
                    monthly_saving=beyond * pricing.ECR_GB_MONTH,
                    effort="S",
                    risk="low",
                    detail=f"Saving = storage of images beyond the newest {KEEP_IMAGES}.",
                )
            )
    return findings
