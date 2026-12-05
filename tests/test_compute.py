from __future__ import annotations

from typing import Any

import pytest

from cost_audit import pricing
from cost_audit.checks import common, compute
from cost_audit.models import Context

from .conftest import run_instance


def test_x86_instances_get_their_graviton_saving(ctx: Context) -> None:
    m5 = run_instance(ctx, "m5.large")
    t3 = run_instance(ctx, "t3.medium")
    run_instance(ctx, "m7g.large")  # already Graviton
    run_instance(ctx, "x2idn.16xlarge")  # not in the price table: skipped, not guessed

    findings = {f.resource: f for f in compute.graviton_ec2(ctx)}

    assert set(findings) == {m5, t3}
    assert findings[m5].monthly_saving == pytest.approx((0.096 - 0.0816) * 730)
    assert findings[t3].monthly_saving == pytest.approx((0.0416 - 0.0336) * 730)
    assert "m7g.large" in findings[m5].action


def _create_service(
    ctx: Context, cluster: str, name: str, *, arm: bool = False, tasks: int = 2
) -> None:
    """A real (moto) Fargate service. moto drops capacityProviderStrategy, so Spot cases use _fake()."""
    ecs = ctx.client("ecs")
    ecs.create_cluster(clusterName=cluster)
    family = f"{cluster}-{name}"
    ecs.register_task_definition(
        family=family,
        requiresCompatibilities=["FARGATE"],
        networkMode="awsvpc",
        cpu="512",
        memory="1024",
        runtimePlatform={
            "cpuArchitecture": "ARM64" if arm else "X86_64",
            "operatingSystemFamily": "LINUX",
        },
        containerDefinitions=[{"name": "app", "image": "app:1", "essential": True}],
    )
    ecs.create_service(
        cluster=cluster,
        serviceName=name,
        taskDefinition=family,
        desiredCount=tasks,
        launchType="FARGATE",
    )


def _fake(
    cluster: str, name: str, *, arm: bool = False, spot: bool = False, tasks: int = 2
) -> tuple[Any, Any, Any]:
    capacity: dict[str, Any] = (
        {"capacityProviderStrategy": [{"capacityProvider": "FARGATE_SPOT", "weight": 1}]}
        if spot
        else {"launchType": "FARGATE"}
    )
    return (
        {"clusterName": cluster, "tags": []},
        {"serviceName": name, "desiredCount": tasks, **capacity},
        {
            "cpu": "512",
            "memory": "1024",
            "runtimePlatform": {"cpuArchitecture": "ARM64" if arm else "X86_64"},
        },
    )


def _task_month(arm: bool) -> float:
    return pricing.fargate_monthly(512, 1024, arm=arm)


def test_ecs_services_lists_every_active_service_with_its_task_definition(ctx: Context) -> None:
    _create_service(ctx, "acme-prod", "api")
    _create_service(ctx, "acme-staging", "api", arm=True, tasks=1)

    found = {(c["clusterName"], s["serviceName"]): td for c, s, td in common.ecs_services(ctx)}

    assert set(found) == {("acme-prod", "api"), ("acme-staging", "api")}
    assert common.is_arm(found[("acme-staging", "api")])
    assert not common.is_arm(found[("acme-prod", "api")])


def test_x86_fargate_services_get_a_graviton_finding(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = [
        _fake("acme-prod", "api"),
        _fake("acme-prod", "web", arm=True),
        _fake("acme-prod", "worker", spot=True, tasks=1),
        _fake("acme-prod", "paused", tasks=0),
    ]
    monkeypatch.setattr(compute, "ecs_services", lambda _ctx: iter(services))

    findings = {f.resource: f for f in compute.graviton_fargate(ctx)}

    assert set(findings) == {"acme-prod/api", "acme-prod/worker"}
    assert findings["acme-prod/api"].monthly_saving == pytest.approx(
        2 * (_task_month(False) - _task_month(True))
    )
    assert findings["acme-prod/worker"].monthly_saving == pytest.approx(
        (_task_month(False) - _task_month(True)) * 0.3
    )


def test_only_nonprod_on_demand_fargate_is_sent_to_spot(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = [
        _fake("acme-staging", "api", arm=True),
        _fake("acme-staging", "jobs", spot=True),
        _fake("acme-prod", "api"),
    ]
    monkeypatch.setattr(compute, "ecs_services", lambda _ctx: iter(services))

    (finding,) = compute.fargate_spot_nonprod(ctx)

    assert finding.resource == "acme-staging/api"
    assert finding.monthly_saving == pytest.approx(2 * _task_month(True) * 0.70)


def test_spot_check_end_to_end_on_moto(ctx: Context) -> None:
    _create_service(ctx, "acme-dev", "api")
    _create_service(ctx, "acme-prod", "api")

    (finding,) = compute.fargate_spot_nonprod(ctx)

    assert finding.resource == "acme-dev/api"


@pytest.mark.parametrize(
    ("names", "tags", "expected"),
    [
        (("acme-dev",), None, True),
        (("acme-dev3",), None, True),
        (("staging-api",), None, True),
        (("acme",), {"Environment": "qa"}, True),
        (("acme-prod",), None, False),
        (("devops-tools",), None, False),
        (("latest",), None, False),
    ],
)
def test_nonprod_detection(
    names: tuple[str, ...], tags: dict[str, str] | None, expected: bool
) -> None:
    assert common.is_nonprod(*names, tags=tags) is expected


@pytest.mark.parametrize(
    ("service", "expected"),
    [
        ({"launchType": "FARGATE"}, "FARGATE"),
        ({"launchType": "EC2"}, None),
        ({"capacityProviderStrategy": [{"capacityProvider": "FARGATE"}]}, "FARGATE"),
        ({"capacityProviderStrategy": [{"capacityProvider": "FARGATE_SPOT"}]}, "FARGATE_SPOT"),
        (
            {
                "capacityProviderStrategy": [
                    {"capacityProvider": "FARGATE"},
                    {"capacityProvider": "FARGATE_SPOT"},
                ]
            },
            "FARGATE_SPOT",
        ),
        ({"capacityProviderStrategy": [{"capacityProvider": "my-ec2-pool"}]}, None),
        ({}, None),
    ],
)
def test_fargate_capacity(service: dict[str, object], expected: str | None) -> None:
    assert common.fargate_capacity(service) == expected


def test_price_table_scales_by_size() -> None:
    assert pricing.ec2_hourly("m5.2xlarge") == pytest.approx(0.096 * 4)
    assert pricing.ec2_hourly("t3.micro") == pytest.approx(0.0104)
    assert pricing.ec2_hourly("p5.48xlarge") is None
    assert pricing.graviton_equivalent("c6i.4xlarge") == "c7g.4xlarge"
    assert pricing.graviton_equivalent("m7g.large") is None
