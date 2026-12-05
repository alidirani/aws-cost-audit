"""Write sample-report.md: the real report, run against a made-up account in moto.

Time is frozen and moto's IDs are seeded, so the output is the same on every run;
CI regenerates it and fails if the committed copy is out of date.

    uv run python scripts/make_sample_report.py
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
from botocore.stub import Stubber
from freezegun import freeze_time
from moto import mock_aws
from moto.moto_api._internal import mock_random

from cost_audit.audit import run_audit
from cost_audit.checks import account
from cost_audit.models import Context, Spend, SpendRow
from cost_audit.report import render_markdown

REGION = "eu-west-1"
OUT = Path(__file__).resolve().parent.parent / "sample-report.md"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def vpc(ec2: Any, name: str, cidr: str, *, s3_endpoint: bool) -> dict[str, Any]:
    vpc_id = ec2.create_vpc(CidrBlock=f"{cidr}.0.0/16")["Vpc"]["VpcId"]
    ec2.create_tags(Resources=[vpc_id], Tags=[{"Key": "Name", "Value": name}])
    subnets = [
        ec2.create_subnet(
            VpcId=vpc_id, CidrBlock=f"{cidr}.{i}.0/24", AvailabilityZone=f"{REGION}{az}"
        )["Subnet"]["SubnetId"]
        for i, az in enumerate("abc")
    ]
    for subnet in subnets:
        allocation = ec2.allocate_address(Domain="vpc")["AllocationId"]
        ec2.create_nat_gateway(SubnetId=subnet, AllocationId=allocation)
    if s3_endpoint:
        route_table = ec2.create_route_table(VpcId=vpc_id)["RouteTable"]["RouteTableId"]
        ec2.create_vpc_endpoint(
            VpcId=vpc_id,
            ServiceName=f"com.amazonaws.{REGION}.s3",
            VpcEndpointType="Gateway",
            RouteTableIds=[route_table],
        )
    return {"vpc": vpc_id, "subnets": subnets}


def instance(ec2: Any, image: str, instance_type: str, name: str) -> str:
    response = ec2.run_instances(
        ImageId=image,
        InstanceType=instance_type,
        MinCount=1,
        MaxCount=1,
        TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": name}]}],
    )
    return str(response["Instances"][0]["InstanceId"])


def ecs_service(
    ecs: Any, cluster: str, name: str, cpu: int, memory: int, tasks: int, arm: bool
) -> None:
    family = f"{cluster}-{name}"
    ecs.register_task_definition(
        family=family,
        requiresCompatibilities=["FARGATE"],
        networkMode="awsvpc",
        cpu=str(cpu),
        memory=str(memory),
        runtimePlatform={
            "cpuArchitecture": "ARM64" if arm else "X86_64",
            "operatingSystemFamily": "LINUX",
        },
        containerDefinitions=[{"name": "app", "image": f"{family}:1", "essential": True}],
    )
    ecs.create_service(
        cluster=cluster,
        serviceName=name,
        taskDefinition=family,
        desiredCount=tasks,
        launchType="FARGATE",
    )


def build_account(clock: Any) -> None:
    ec2 = boto3.client("ec2", region_name=REGION)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]

    # Six months ago: snapshots nobody cleaned up, and an instance that was stopped and forgotten.
    clock.move_to("2026-05-04 10:00:00")
    source = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=200, VolumeType="gp3")[
        "VolumeId"
    ]
    for _ in range(6):
        ec2.create_snapshot(VolumeId=source, Description="nightly backup")
    ec2.delete_volume(VolumeId=source)

    clock.move_to("2026-06-02 16:30:00")
    forgotten = instance(ec2, image, "m5.large", "acme-load-test")
    data = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=250, VolumeType="gp3")["VolumeId"]
    ec2.attach_volume(VolumeId=data, InstanceId=forgotten, Device="/dev/sdf")
    ec2.stop_instances(InstanceIds=[forgotten])

    # Today's account.
    clock.move_to(NOW.replace(tzinfo=None) - timedelta(days=1))
    vpc(ec2, "acme-staging", "10.10", s3_endpoint=False)
    prod = vpc(ec2, "acme-prod", "10.20", s3_endpoint=True)

    for name in ("acme-prod-api-1", "acme-prod-api-2"):
        instance(ec2, image, "m5.xlarge", name)
    reporting = instance(ec2, image, "r5.2xlarge", "acme-reporting")
    instance(ec2, image, "t3.large", "acme-bastion")
    big = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=1500, VolumeType="gp2")["VolumeId"]
    ec2.attach_volume(VolumeId=big, InstanceId=reporting, Device="/dev/sdf")

    for size, volume_type in ((500, "gp2"), (200, "gp3"), (1000, "st1")):
        ec2.create_volume(AvailabilityZone=f"{REGION}b", Size=size, VolumeType=volume_type)
    for _ in range(2):
        ec2.allocate_address(Domain="vpc")

    ecs = boto3.client("ecs", region_name=REGION)
    for cluster in ("acme-staging", "acme-prod"):
        ecs.create_cluster(clusterName=cluster)
    ecs_service(ecs, "acme-staging", "api", 1024, 2048, 2, arm=False)
    ecs_service(ecs, "acme-staging", "worker", 2048, 4096, 1, arm=False)
    ecs_service(ecs, "acme-prod", "api", 1024, 2048, 4, arm=False)
    ecs_service(ecs, "acme-prod", "web", 512, 1024, 2, arm=True)

    elb = boto3.client("elbv2", region_name=REGION)
    elb.create_load_balancer(Name="acme-old-landing", Subnets=prod["subnets"], Type="application")
    busy = elb.create_load_balancer(Name="acme-prod", Subnets=prod["subnets"], Type="application")
    boto3.client("cloudwatch", region_name=REGION).put_metric_data(
        Namespace="AWS/ApplicationELB",
        MetricData=[
            {
                "MetricName": "RequestCount",
                "Dimensions": [
                    {
                        "Name": "LoadBalancer",
                        "Value": busy["LoadBalancers"][0]["LoadBalancerArn"].split(
                            ":loadbalancer/"
                        )[1],
                    }
                ],
                "Timestamp": NOW - timedelta(hours=3),
                "Value": 48_000,
            }
        ],
    )
    clock.move_to(NOW.replace(tzinfo=None))


def made_up_spend() -> Spend:
    return Spend(
        months=("2026-09", "2026-10", "2026-11"),
        rows=[
            SpendRow("Amazon Elastic Compute Cloud - Compute", (1180.0, 1215.0, 1240.0)),
            SpendRow("Amazon Elastic Container Service", (610.0, 640.0, 702.0)),
            SpendRow("Amazon Relational Database Service", (520.0, 520.0, 538.0)),
            SpendRow("EC2 - Other", (455.0, 470.0, 498.0)),
            SpendRow("Amazon Virtual Private Cloud", (92.0, 96.0, 101.0)),
            SpendRow("AmazonCloudWatch", (61.0, 66.0, 83.0)),
            SpendRow("Amazon Elastic Load Balancing", (74.0, 76.0, 79.0)),
            SpendRow("Amazon Simple Storage Service", (38.0, 41.0, 44.0)),
            SpendRow("Amazon EC2 Container Registry (ECR)", (12.0, 15.0, 19.0)),
            SpendRow("AWS WAF", (11.0, 11.0, 11.0)),
            SpendRow("Everything else (6 services)", (23.0, 24.0, 26.0)),
        ],
    )


class _StubbedCostExplorer(Context):
    def __init__(self, client: Any) -> None:
        super().__init__(session=boto3.session.Session(), region="us-east-1", now=NOW)
        self._client = client

    def client(self, service: str) -> Any:
        return self._client


def savings_plan_finding() -> list[Any]:
    ce = boto3.client("ce", region_name="us-east-1")
    with Stubber(ce) as stub:
        stub.add_response(
            "get_savings_plans_purchase_recommendation",
            {
                "SavingsPlansPurchaseRecommendation": {
                    "SavingsPlansPurchaseRecommendationSummary": {
                        "EstimatedMonthlySavingsAmount": "286.40",
                        "HourlyCommitmentToPurchase": "1.10",
                    }
                }
            },
            None,
        )
        return account.savings_plan(_StubbedCostExplorer(ce))


def main() -> None:
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        os.environ[key] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = REGION
    os.environ.pop("AWS_PROFILE", None)

    with freeze_time(NOW.replace(tzinfo=None)) as clock, mock_aws():
        mock_random.seed(20261201)
        build_account(clock)
        result = run_audit(boto3.session.Session(), [REGION], NOW, use_cost_explorer=False)

    result.findings += savings_plan_finding()
    result.spend = made_up_spend()

    header = (
        "<!-- Generated by scripts/make_sample_report.py from a made-up account. Do not edit. -->\n\n"
        "> **Sample output.** The account, resources and spend below are invented, to show the format.\n\n"
    )
    OUT.write_text(header + render_markdown(result))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
