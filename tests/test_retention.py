from __future__ import annotations

import json

from cost_audit.checks import retention
from cost_audit.models import Context


def test_only_log_groups_without_retention_are_reported(ctx: Context) -> None:
    logs = ctx.client("logs")
    logs.create_log_group(logGroupName="/ecs/forever")
    logs.create_log_group(logGroupName="/ecs/tidy")
    logs.put_retention_policy(logGroupName="/ecs/tidy", retentionInDays=30)

    (finding,) = retention.log_groups_without_retention(ctx)

    assert finding.resource == "/ecs/forever"
    assert finding.upper_bound


def _policy(*prefix_lists: list[str]) -> str:
    rules = [
        {
            "rulePriority": i + 1,
            "selection": {
                "tagStatus": "tagged",
                "tagPrefixList": prefixes,
                "countType": "imageCountMoreThan",
                "countNumber": 30,
            },
            "action": {"type": "expire"},
        }
        for i, prefixes in enumerate(prefix_lists)
    ]
    return json.dumps({"rules": rules})


def test_ecr_repositories_without_a_working_lifecycle_policy(ctx: Context) -> None:
    ecr = ctx.client("ecr")
    for name in ("no-policy", "anded", "good"):
        ecr.create_repository(repositoryName=name)
    ecr.put_lifecycle_policy(
        repositoryName="anded", lifecyclePolicyText=_policy(["v"], ["sha-", "v"])
    )
    ecr.put_lifecycle_policy(repositoryName="good", lifecyclePolicyText=_policy(["sha-"], ["v"]))

    findings = {f.resource: f for f in retention.ecr_lifecycle(ctx)}

    assert set(findings) == {"no-policy", "anded"}
    assert "no lifecycle policy" in findings["no-policy"].action
    assert "priority 2" in findings["anded"].action


def test_anded_prefix_rules_are_found_by_priority() -> None:
    policy = json.loads(_policy(["sha-"], ["sha-", "v"], ["release-", "hotfix-"]))
    assert retention._anded_prefix_rules(policy) == [2, 3]
    assert retention._anded_prefix_rules({}) == []
