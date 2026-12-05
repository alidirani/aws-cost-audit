"""The published read-only policy must cover every AWS call the tool makes, and nothing that writes."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

from cost_audit.audit import run_audit

from .conftest import REGION, make_vpc, run_instance

POLICY = Path(__file__).resolve().parent.parent / "iam" / "read-only-policy.json"
IAM_PREFIX = {"elbv2": "elasticloadbalancing"}
# STS GetCallerIdentity needs no permission. Cost Explorer is stubbed elsewhere and listed here.
NO_PERMISSION_NEEDED = {"sts:GetCallerIdentity"}
COST_EXPLORER_CALLS = {"ce:GetCostAndUsage", "ce:GetSavingsPlansPurchaseRecommendation"}


def _policy_actions() -> set[str]:
    statements = json.loads(POLICY.read_text())["Statement"]
    return {action for s in statements for action in s["Action"]}


def _seed_everything(session: boto3.session.Session, ctx_like: Any) -> None:
    """Create one of each resource, so every check runs every API call it can make."""
    ec2 = session.client("ec2", region_name=REGION)
    instance = run_instance(ctx_like)
    volume = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=10, VolumeType="gp2")["VolumeId"]
    ec2.create_snapshot(VolumeId=volume)
    ec2.stop_instances(InstanceIds=[instance])
    ec2.allocate_address(Domain="vpc")
    net = make_vpc(ctx_like, "acme-dev")
    allocation = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.create_nat_gateway(SubnetId=net["subnets"][0], AllocationId=allocation)
    session.client("elbv2", region_name=REGION).create_load_balancer(
        Name="lb", Subnets=net["subnets"]
    )
    session.client("logs", region_name=REGION).create_log_group(logGroupName="/app")
    session.client("ecr", region_name=REGION).create_repository(repositoryName="app")
    ecs = session.client("ecs", region_name=REGION)
    ecs.create_cluster(clusterName="acme-dev")
    ecs.register_task_definition(
        family="app",
        requiresCompatibilities=["FARGATE"],
        networkMode="awsvpc",
        cpu="256",
        memory="512",
        containerDefinitions=[{"name": "app", "image": "app:1"}],
    )
    ecs.create_service(
        cluster="acme-dev",
        serviceName="app",
        taskDefinition="app",
        desiredCount=1,
        launchType="FARGATE",
    )


def test_policy_covers_every_call_and_only_reads(session: boto3.session.Session, ctx: Any) -> None:
    _seed_everything(session, ctx)

    calls: set[str] = set()

    def record(model: Any, **_: Any) -> None:
        service = model.service_model.service_name
        calls.add(f"{IAM_PREFIX.get(service, service)}:{model.name}")

    session.events.register("before-call", record)
    run_audit(session, [REGION], datetime.now(UTC), use_cost_explorer=False)

    used = (calls - NO_PERMISSION_NEEDED) | COST_EXPLORER_CALLS
    allowed = _policy_actions()

    assert used - allowed == set(), "calls missing from iam/read-only-policy.json"
    assert allowed - used == set(), "policy grants actions the tool never uses"
    readonly = re.compile(r":(Describe|Get|List)[A-Z]")
    assert all(readonly.search(a) for a in allowed), "the policy must only read"
