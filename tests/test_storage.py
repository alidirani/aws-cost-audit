from __future__ import annotations

import pytest

from cost_audit.checks import storage
from cost_audit.models import Context

from .conftest import REGION, later, run_instance


def test_unattached_volume_is_priced_by_its_type(ctx: Context) -> None:
    ctx.client("ec2").create_volume(AvailabilityZone=f"{REGION}a", Size=100, VolumeType="gp3")

    (finding,) = storage.unattached_volumes(ctx)

    assert finding.check == "ebs-unattached"
    assert finding.monthly_saving == pytest.approx(100 * 0.08)


def test_in_use_gp2_moves_to_gp3_and_big_volumes_need_iops(ctx: Context) -> None:
    ec2 = ctx.client("ec2")
    instance = run_instance(ctx)
    small = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=500, VolumeType="gp2")["VolumeId"]
    big = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=2000, VolumeType="gp2")["VolumeId"]
    ec2.attach_volume(VolumeId=small, InstanceId=instance, Device="/dev/sdf")
    ec2.attach_volume(VolumeId=big, InstanceId=instance, Device="/dev/sdg")

    findings = {f.resource: f for f in storage.gp2_to_gp3(ctx)}

    assert findings[small].monthly_saving == pytest.approx(500 * 0.02)
    assert findings[small].risk == "none"
    assert findings[big].monthly_saving == pytest.approx(2000 * 0.02)
    assert findings[big].risk == "test first"
    assert "6000" in findings[big].action


def test_unattached_gp2_is_counted_once_not_twice(ctx: Context) -> None:
    ctx.client("ec2").create_volume(AvailabilityZone=f"{REGION}a", Size=100, VolumeType="gp2")

    assert storage.gp2_to_gp3(ctx) == []
    assert len(storage.unattached_volumes(ctx)) == 1


def test_old_snapshots_are_reported_unless_an_ami_uses_them(ctx: Context) -> None:
    ec2 = ctx.client("ec2")
    volume = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=50, VolumeType="gp3")["VolumeId"]
    orphan = ec2.create_snapshot(VolumeId=volume)["SnapshotId"]
    # moto gives a registered image its own snapshot; that one is "used".
    image = ec2.register_image(Name="app", RootDeviceName="/dev/xvda")["ImageId"]
    used = ec2.describe_images(ImageIds=[image])["Images"][0]["BlockDeviceMappings"][0]["Ebs"][
        "SnapshotId"
    ]
    snapshots = {s["SnapshotId"] for s in ec2.describe_snapshots(OwnerIds=["self"])["Snapshots"]}
    assert {orphan, used} <= snapshots

    assert storage.old_snapshots(ctx) == [], "fresh snapshots are not reported"

    (finding,) = storage.old_snapshots(later(ctx, 120))
    assert finding.resource == orphan
    assert finding.monthly_saving == pytest.approx(50 * 0.05)
    assert finding.upper_bound


def test_stopped_instance_still_pays_for_its_volumes(ctx: Context) -> None:
    ec2 = ctx.client("ec2")
    instance = run_instance(ctx)
    ec2.stop_instances(InstanceIds=[instance])

    assert storage.stopped_instance_volumes(ctx) == [], "recently stopped instances are left alone"

    (finding,) = storage.stopped_instance_volumes(later(ctx, 30))
    assert finding.resource == instance
    assert finding.monthly_saving is not None and finding.monthly_saving > 0
