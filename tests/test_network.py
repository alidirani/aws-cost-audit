from __future__ import annotations

from datetime import timedelta

import pytest

from cost_audit.checks import network
from cost_audit.models import Context

from .conftest import REGION, make_vpc, run_instance

NAT_MONTH = 0.045 * 730


def test_only_unassociated_elastic_ips_are_reported(ctx: Context) -> None:
    ec2 = ctx.client("ec2")
    free = ec2.allocate_address(Domain="vpc")["AllocationId"]
    used = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.associate_address(AllocationId=used, InstanceId=run_instance(ctx))

    (finding,) = network.unassociated_elastic_ips(ctx)

    assert finding.resource == free
    assert finding.monthly_saving == pytest.approx(0.005 * 730)


def _add_nats(ctx: Context, net: dict[str, object], count: int) -> None:
    ec2 = ctx.client("ec2")
    subnets = net["subnets"]
    assert isinstance(subnets, list)
    for i in range(count):
        allocation = ec2.allocate_address(Domain="vpc")["AllocationId"]
        ec2.create_nat_gateway(SubnetId=subnets[i], AllocationId=allocation)


def test_nonprod_vpc_with_a_nat_per_az(ctx: Context) -> None:
    net = make_vpc(ctx, "acme-dev", azs=3)
    _add_nats(ctx, net, 3)

    findings = {f.check: f for f in network.nat_gateways(ctx)}

    assert findings["nat-per-az-in-nonprod"].monthly_saving == pytest.approx(2 * NAT_MONTH)
    assert findings["nat-without-s3-endpoint"].monthly_saving is None


def test_prod_keeps_its_nat_per_az_and_an_s3_endpoint_clears_the_other_finding(
    ctx: Context,
) -> None:
    net = make_vpc(ctx, "acme-prod", azs=2)
    _add_nats(ctx, net, 2)
    ctx.client("ec2").create_vpc_endpoint(
        VpcId=net["vpc"],
        ServiceName=f"com.amazonaws.{REGION}.s3",
        VpcEndpointType="Gateway",
        RouteTableIds=[net["route_table"]],
    )

    assert network.nat_gateways(ctx) == []


def _load_balancer(ctx: Context, name: str) -> str:
    net = make_vpc(ctx, f"{name}-vpc")
    elb = ctx.client("elbv2")
    arn = elb.create_load_balancer(Name=name, Subnets=net["subnets"], Type="application")[
        "LoadBalancers"
    ][0]["LoadBalancerArn"]
    return str(arn)


def test_load_balancer_without_traffic_is_idle(ctx: Context) -> None:
    _load_balancer(ctx, "old-landing")

    (finding,) = network.idle_load_balancers(ctx)

    assert finding.resource == "old-landing"
    assert finding.monthly_saving == pytest.approx(0.0225 * 730)


def test_load_balancer_with_traffic_is_not_idle(ctx: Context) -> None:
    arn = _load_balancer(ctx, "busy-api")
    ctx.client("cloudwatch").put_metric_data(
        Namespace="AWS/ApplicationELB",
        MetricData=[
            {
                "MetricName": "RequestCount",
                "Dimensions": [
                    {"Name": "LoadBalancer", "Value": arn.split(":loadbalancer/", 1)[1]}
                ],
                "Timestamp": ctx.now - timedelta(hours=2),
                "Value": 1200,
            }
        ],
    )

    assert network.idle_load_balancers(ctx) == []
