"""Public IPs, NAT gateways and load balancers."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from .. import pricing
from ..models import Context, Finding
from .common import is_nonprod, tag_map

IDLE_DAYS = 14


def unassociated_elastic_ips(ctx: Context) -> list[Finding]:
    ec2 = ctx.client("ec2")
    return [
        Finding(
            check="eip-unassociated",
            resource=a.get("AllocationId", a["PublicIp"]),
            region=ctx.region,
            action=f"Release {a['PublicIp']}: it's attached to nothing and billed by the hour.",
            monthly_saving=pricing.monthly(pricing.PUBLIC_IPV4_HOUR),
            effort="S",
            risk="low",
        )
        for a in ec2.describe_addresses()["Addresses"]
        if "AssociationId" not in a
    ]


def nat_gateways(ctx: Context) -> list[Finding]:
    """One NAT gateway per AZ is right for prod and wasteful in non-prod.
    A VPC with NAT and no S3 gateway endpoint pays NAT data charges on S3 traffic."""
    ec2 = ctx.client("ec2")
    nats_by_vpc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in ec2.get_paginator("describe_nat_gateways").paginate(
        Filters=[{"Name": "state", "Values": ["available"]}]
    ):
        for nat in page["NatGateways"]:
            nats_by_vpc[nat["VpcId"]].append(nat)
    if not nats_by_vpc:
        return []

    vpcs = {v["VpcId"]: v for v in ec2.describe_vpcs(VpcIds=list(nats_by_vpc))["Vpcs"]}
    s3_endpoint_vpcs = {
        e["VpcId"]
        for e in ec2.describe_vpc_endpoints(
            Filters=[{"Name": "vpc-endpoint-type", "Values": ["Gateway"]}]
        )["VpcEndpoints"]
        if e["ServiceName"].endswith(".s3")
    }

    findings = []
    for vpc_id, nats in nats_by_vpc.items():
        tags = tag_map(vpcs.get(vpc_id, {}).get("Tags"))
        if len(nats) > 1 and is_nonprod(tags.get("Name"), tags=tags):
            findings.append(
                Finding(
                    check="nat-per-az-in-nonprod",
                    resource=vpc_id,
                    region=ctx.region,
                    action=f"This non-prod VPC runs {len(nats)} NAT gateways. Route every private "
                    "subnet through one; non-prod can live without per-AZ redundancy.",
                    monthly_saving=(len(nats) - 1) * pricing.monthly(pricing.NAT_GATEWAY_HOUR),
                    effort="M",
                    risk="low",
                )
            )
        if vpc_id not in s3_endpoint_vpcs:
            findings.append(
                Finding(
                    check="nat-without-s3-endpoint",
                    resource=vpc_id,
                    region=ctx.region,
                    action="Add an S3 gateway endpoint (free). S3 traffic, including ECR image "
                    "layers, then skips the NAT gateway's per-GB charge.",
                    monthly_saving=None,
                    effort="S",
                    risk="none",
                    detail="The saving depends on how much S3 traffic goes through NAT.",
                )
            )
    return findings


def idle_load_balancers(ctx: Context) -> list[Finding]:
    elb = ctx.client("elbv2")
    cloudwatch = ctx.client("cloudwatch")
    metric = {
        "application": ("AWS/ApplicationELB", "RequestCount"),
        "network": ("AWS/NetworkELB", "NewFlowCount"),
    }
    findings = []
    for page in elb.get_paginator("describe_load_balancers").paginate():
        for lb in page["LoadBalancers"]:
            lb_type = lb.get("Type", "application")
            if lb_type not in metric:
                continue
            namespace, metric_name = metric[lb_type]
            dimension = lb["LoadBalancerArn"].split(":loadbalancer/", 1)[1]
            datapoints = cloudwatch.get_metric_statistics(
                Namespace=namespace,
                MetricName=metric_name,
                Dimensions=[{"Name": "LoadBalancer", "Value": dimension}],
                StartTime=ctx.now - timedelta(days=IDLE_DAYS),
                EndTime=ctx.now,
                Period=86400,
                Statistics=["Sum"],
            )["Datapoints"]
            if sum(d["Sum"] for d in datapoints) > 0:
                continue
            findings.append(
                Finding(
                    check="load-balancer-idle",
                    resource=lb["LoadBalancerName"],
                    region=ctx.region,
                    action=f"No traffic in {IDLE_DAYS} days. Delete this {lb_type} load balancer "
                    "if nothing points at it.",
                    monthly_saving=pricing.monthly(pricing.LOAD_BALANCER_HOUR[lb_type]),
                    effort="S",
                    risk="low",
                    detail="Saving excludes capacity units and public IPv4 charges, so it is a floor.",
                )
            )
    return findings
