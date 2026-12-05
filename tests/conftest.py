from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from moto import mock_aws

from cost_audit.models import Context

REGION = "eu-west-1"


@pytest.fixture(autouse=True)
def fake_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """moto needs credentials to exist; these never leave the process."""
    for key, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "AWS_DEFAULT_REGION": REGION,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AWS_PROFILE", raising=False)


@pytest.fixture
def session() -> Iterator[boto3.session.Session]:
    with mock_aws():
        yield boto3.session.Session(region_name=REGION)


@pytest.fixture
def ctx(session: boto3.session.Session) -> Context:
    account_id = session.client("sts").get_caller_identity()["Account"]
    return Context(session=session, region=REGION, now=datetime.now(UTC), account_id=account_id)


def later(ctx: Context, days: int) -> Context:
    return Context(
        session=ctx.session,
        region=ctx.region,
        now=ctx.now + timedelta(days=days),
        account_id=ctx.account_id,
    )


def run_instance(ctx: Context, instance_type: str = "t3.micro") -> str:
    ec2 = ctx.client("ec2")
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    instance = ec2.run_instances(ImageId=image, InstanceType=instance_type, MinCount=1, MaxCount=1)
    return str(instance["Instances"][0]["InstanceId"])


def make_vpc(ctx: Context, name: str, azs: int = 2) -> dict[str, Any]:
    ec2 = ctx.client("ec2")
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    ec2.create_tags(Resources=[vpc], Tags=[{"Key": "Name", "Value": name}])
    subnets = [
        ec2.create_subnet(
            VpcId=vpc, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=f"{REGION}{'abc'[i]}"
        )["Subnet"]["SubnetId"]
        for i in range(azs)
    ]
    route_table = ec2.create_route_table(VpcId=vpc)["RouteTable"]["RouteTableId"]
    return {"vpc": vpc, "subnets": subnets, "route_table": route_table}
