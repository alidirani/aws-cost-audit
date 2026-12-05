"""The checks, in the order the report lists them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..models import Context, Finding
from . import account, compute, network, retention, storage


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    run: Callable[[Context], list[Finding]]


REGIONAL_CHECKS: list[Check] = [
    Check("graviton-ec2", "EC2 instances that could run on Graviton", compute.graviton_ec2),
    Check(
        "graviton-fargate", "Fargate services that could run on Graviton", compute.graviton_fargate
    ),
    Check(
        "fargate-spot-nonprod",
        "Non-prod Fargate services not on Spot",
        compute.fargate_spot_nonprod,
    ),
    Check("nat", "NAT gateway layout", network.nat_gateways),
    Check("load-balancer-idle", "Load balancers with no traffic", network.idle_load_balancers),
    Check("eip-unassociated", "Elastic IPs attached to nothing", network.unassociated_elastic_ips),
    Check("ebs-unattached", "Unattached EBS volumes", storage.unattached_volumes),
    Check("ebs-gp2-to-gp3", "gp2 volumes that could be gp3", storage.gp2_to_gp3),
    Check("ebs-old-snapshot", "Snapshots older than 90 days", storage.old_snapshots),
    Check(
        "ec2-stopped-with-volumes",
        "Stopped instances still paying for disks",
        storage.stopped_instance_volumes,
    ),
    Check("logs-no-retention", "Log groups kept forever", retention.log_groups_without_retention),
    Check("ecr-lifecycle", "Image repositories that never clean up", retention.ecr_lifecycle),
]

ACCOUNT_CHECKS: list[Check] = [
    Check("savings-plan", "Savings Plan purchase", account.savings_plan),
]

TITLES = {c.id: c.title for c in REGIONAL_CHECKS + ACCOUNT_CHECKS}
# Sub-findings of the "nat" check.
TITLES["nat-per-az-in-nonprod"] = "NAT gateway per AZ in non-prod"
TITLES["nat-without-s3-endpoint"] = "VPCs with NAT but no S3 endpoint"
