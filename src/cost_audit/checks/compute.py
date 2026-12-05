"""EC2 and ECS compute: Graviton and Spot."""

from __future__ import annotations

from .. import pricing
from ..models import Context, Finding
from .common import ecs_services, fargate_capacity, is_arm, is_nonprod, tag_map


def graviton_ec2(ctx: Context) -> list[Finding]:
    ec2 = ctx.client("ec2")
    findings = []
    pages = ec2.get_paginator("describe_instances").paginate(
        Filters=[{"Name": "instance-state-name", "Values": ["running"]}]
    )
    for page in pages:
        for reservation in page["Reservations"]:
            for instance in reservation["Instances"]:
                current = instance["InstanceType"]
                target = pricing.graviton_equivalent(current)
                now_hourly = pricing.ec2_hourly(current)
                if target is None or now_hourly is None:
                    continue
                target_hourly = pricing.ec2_hourly(target)
                if target_hourly is None or target_hourly >= now_hourly:
                    continue
                findings.append(
                    Finding(
                        check="graviton-ec2",
                        resource=instance["InstanceId"],
                        region=ctx.region,
                        action=f"Move from {current} to {target} (Graviton). Needs arm64 builds of "
                        "whatever runs on it; most Linux software already has them.",
                        monthly_saving=pricing.monthly(now_hourly - target_hourly),
                        effort="M",
                        risk="test first",
                        detail="On-demand price; Reserved Instances or Savings Plans change the numbers.",
                    )
                )
    return findings


def graviton_fargate(ctx: Context) -> list[Finding]:
    findings = []
    for cluster, service, task_definition in ecs_services(ctx):
        capacity = fargate_capacity(service)
        if capacity is None or is_arm(task_definition):
            continue
        cpu = int(task_definition.get("cpu", 0))
        memory = int(task_definition.get("memory", 0))
        tasks = service.get("desiredCount", 0)
        if not (cpu and memory and tasks):
            continue
        saving = tasks * (
            pricing.fargate_monthly(cpu, memory, arm=False)
            - pricing.fargate_monthly(cpu, memory, arm=True)
        )
        if capacity == "FARGATE_SPOT":
            saving *= 1 - pricing.FARGATE_SPOT_DISCOUNT
        findings.append(
            Finding(
                check="graviton-fargate",
                resource=f"{cluster['clusterName']}/{service['serviceName']}",
                region=ctx.region,
                action="Build the image for arm64 and set the task definition's runtimePlatform "
                "cpuArchitecture to ARM64: about 20% off Fargate.",
                monthly_saving=saving,
                effort="M",
                risk="test first",
            )
        )
    return findings


def fargate_spot_nonprod(ctx: Context) -> list[Finding]:
    findings = []
    for cluster, service, task_definition in ecs_services(ctx):
        if fargate_capacity(service) != "FARGATE":
            continue
        cluster_tags = tag_map(cluster.get("tags"), key="key", value="value")
        if not is_nonprod(cluster["clusterName"], service["serviceName"], tags=cluster_tags):
            continue
        cpu = int(task_definition.get("cpu", 0))
        memory = int(task_definition.get("memory", 0))
        tasks = service.get("desiredCount", 0)
        if not (cpu and memory and tasks):
            continue
        cost = tasks * pricing.fargate_monthly(cpu, memory, arm=is_arm(task_definition))
        findings.append(
            Finding(
                check="fargate-spot-nonprod",
                resource=f"{cluster['clusterName']}/{service['serviceName']}",
                region=ctx.region,
                action="Run this non-prod service on FARGATE_SPOT (about 70% off). AWS can reclaim "
                "a task with two minutes' notice, which non-prod can live with.",
                monthly_saving=cost * pricing.FARGATE_SPOT_DISCOUNT,
                effort="S",
                risk="low",
            )
        )
    return findings
