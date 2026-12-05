"""EBS volumes and snapshots."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .. import pricing
from ..models import Context, Finding

SNAPSHOT_AGE_DAYS = 90
STOPPED_DAYS = 14
# gp2 gives 3 IOPS per GiB; above 1,000 GiB that beats gp3's free 3,000 IOPS baseline.
GP3_BASELINE_IOPS_GIB = 1000


def _price(volume_type: str) -> float:
    return pricing.EBS_GB_MONTH.get(volume_type, pricing.EBS_GB_MONTH["gp2"])


def unattached_volumes(ctx: Context) -> list[Finding]:
    ec2 = ctx.client("ec2")
    findings = []
    pages = ec2.get_paginator("describe_volumes").paginate(
        Filters=[{"Name": "status", "Values": ["available"]}]
    )
    for page in pages:
        for v in page["Volumes"]:
            findings.append(
                Finding(
                    check="ebs-unattached",
                    resource=v["VolumeId"],
                    region=ctx.region,
                    action=f"Snapshot it if the data matters, then delete this unattached "
                    f"{v['Size']} GiB {v['VolumeType']} volume.",
                    monthly_saving=v["Size"] * _price(v["VolumeType"]),
                    effort="S",
                    risk="low",
                )
            )
    return findings


def gp2_to_gp3(ctx: Context) -> list[Finding]:
    ec2 = ctx.client("ec2")
    findings = []
    pages = ec2.get_paginator("describe_volumes").paginate(
        Filters=[
            {"Name": "volume-type", "Values": ["gp2"]},
            {"Name": "status", "Values": ["in-use"]},
        ]
    )
    for page in pages:
        for v in page["Volumes"]:
            big = v["Size"] > GP3_BASELINE_IOPS_GIB
            findings.append(
                Finding(
                    check="ebs-gp2-to-gp3",
                    resource=v["VolumeId"],
                    region=ctx.region,
                    action="Change the volume type to gp3. It's an online change, no downtime."
                    + (
                        f" Set provisioned IOPS to at least {v['Size'] * 3} to match gp2."
                        if big
                        else " gp3 includes 3,000 IOPS and 125 MB/s at no extra cost."
                    ),
                    monthly_saving=v["Size"]
                    * (pricing.EBS_GB_MONTH["gp2"] - pricing.EBS_GB_MONTH["gp3"]),
                    effort="S",
                    risk="test first" if big else "none",
                )
            )
    return findings


def old_snapshots(ctx: Context) -> list[Finding]:
    ec2 = ctx.client("ec2")
    used_by_images = {
        bdm["Ebs"]["SnapshotId"]
        for page in ec2.get_paginator("describe_images").paginate(Owners=["self"])
        for image in page["Images"]
        for bdm in image.get("BlockDeviceMappings", [])
        if "Ebs" in bdm and "SnapshotId" in bdm["Ebs"]
    }
    cutoff = ctx.now - timedelta(days=SNAPSHOT_AGE_DAYS)
    findings = []
    for page in ec2.get_paginator("describe_snapshots").paginate(OwnerIds=["self"]):
        for s in page["Snapshots"]:
            if ctx.account_id and s.get("OwnerId", ctx.account_id) != ctx.account_id:
                continue  # belt and braces: only snapshots this account pays for
            if s["StartTime"] > cutoff or s["SnapshotId"] in used_by_images:
                continue
            age = (ctx.now - s["StartTime"]).days
            findings.append(
                Finding(
                    check="ebs-old-snapshot",
                    resource=s["SnapshotId"],
                    region=ctx.region,
                    action=f"Delete this {age}-day-old snapshot if nothing needs it, "
                    "or move it to the archive tier. No AMI uses it.",
                    monthly_saving=s.get("VolumeSize", 0) * pricing.SNAPSHOT_GB_MONTH,
                    effort="S",
                    risk="low",
                    detail="Snapshots are incremental: the saving is at most the full volume size.",
                    upper_bound=True,
                )
            )
    return findings


_STOP_DATE = re.compile(r"\((\d{4}-\d{2}-\d{2})")


def stopped_instance_volumes(ctx: Context) -> list[Finding]:
    """Stopped instances cost nothing for compute, but their disks are still billed."""
    ec2 = ctx.client("ec2")
    stopped = [
        i
        for page in ec2.get_paginator("describe_instances").paginate(
            Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}]
        )
        for r in page["Reservations"]
        for i in r["Instances"]
    ]
    findings = []
    for instance in stopped:
        match = _STOP_DATE.search(instance.get("StateTransitionReason", ""))
        if match:
            stopped_at = datetime.fromisoformat(match.group(1)).replace(tzinfo=ctx.now.tzinfo)
            if ctx.now - stopped_at < timedelta(days=STOPPED_DAYS):
                continue
        volume_ids = [
            b["Ebs"]["VolumeId"] for b in instance.get("BlockDeviceMappings", []) if "Ebs" in b
        ]
        if not volume_ids:
            continue
        volumes = ec2.describe_volumes(VolumeIds=volume_ids)["Volumes"]
        cost = sum(v["Size"] * _price(v["VolumeType"]) for v in volumes)
        findings.append(
            Finding(
                check="ec2-stopped-with-volumes",
                resource=instance["InstanceId"],
                region=ctx.region,
                action=f"This instance has been stopped for {STOPPED_DAYS}+ days but its "
                f"{len(volumes)} volume(s) are still billed. Snapshot and terminate it if it's not coming back.",
                monthly_saving=cost,
                effort="S",
                risk="low",
            )
        )
    return findings
