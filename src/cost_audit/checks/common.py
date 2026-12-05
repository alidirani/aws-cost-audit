"""Helpers shared by the checks."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from ..models import Context

_NONPROD = re.compile(
    r"(^|[-_./ ])(dev\d*|develop|stg|stage|staging|test|qa|sandbox|preview|demo)([-_./ ]|$)"
)


def is_nonprod(*names: str | None, tags: Mapping[str, str] | None = None) -> bool:
    """Whether a resource looks non-production, by its names or its Environment tag."""
    candidates = [n for n in names if n]
    if tags:
        candidates += [v for k, v in tags.items() if k.lower() in {"env", "environment", "stage"}]
    return any(_NONPROD.search(c.lower()) for c in candidates)


def tag_map(
    tags: Iterable[Mapping[str, str]] | None, key: str = "Key", value: str = "Value"
) -> dict[str, str]:
    return {t[key]: t[value] for t in tags or []}


def ecs_services(ctx: Context) -> Iterator[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """Yield (cluster, service, task definition) for every ECS service in the region."""
    ecs = ctx.client("ecs")
    task_definitions: dict[str, dict[str, Any]] = {}

    cluster_arns = [
        a for page in ecs.get_paginator("list_clusters").paginate() for a in page["clusterArns"]
    ]
    for start in range(0, len(cluster_arns), 100):
        clusters = ecs.describe_clusters(
            clusters=cluster_arns[start : start + 100], include=["TAGS"]
        )["clusters"]
        for cluster in clusters:
            service_arns = [
                a
                for page in ecs.get_paginator("list_services").paginate(
                    cluster=cluster["clusterArn"]
                )
                for a in page["serviceArns"]
            ]
            for i in range(0, len(service_arns), 10):
                services = ecs.describe_services(
                    cluster=cluster["clusterArn"], services=service_arns[i : i + 10]
                )
                for service in services["services"]:
                    if service.get("status") != "ACTIVE":
                        continue
                    arn = service["taskDefinition"]
                    if arn not in task_definitions:
                        task_definitions[arn] = ecs.describe_task_definition(taskDefinition=arn)[
                            "taskDefinition"
                        ]
                    yield cluster, service, task_definitions[arn]


def fargate_capacity(service: Mapping[str, Any]) -> str | None:
    """'FARGATE', 'FARGATE_SPOT', or None when the service doesn't run on Fargate (or we can't tell)."""
    if service.get("launchType") == "FARGATE":
        return "FARGATE"
    providers = {s["capacityProvider"] for s in service.get("capacityProviderStrategy", [])}
    if providers == {"FARGATE_SPOT"}:
        return "FARGATE_SPOT"
    if providers == {"FARGATE"}:
        return "FARGATE"
    if "FARGATE_SPOT" in providers:
        return "FARGATE_SPOT"  # mixed: already partly on Spot, leave it to the owner
    return None


def is_arm(task_definition: Mapping[str, Any]) -> bool:
    return bool(task_definition.get("runtimePlatform", {}).get("cpuArchitecture") == "ARM64")
