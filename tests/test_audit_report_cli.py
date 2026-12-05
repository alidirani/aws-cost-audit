from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError

from cost_audit.audit import run_audit
from cost_audit.checks import Check
from cost_audit.cli import main
from cost_audit.models import AuditResult, Context, Finding, Skipped, Spend, SpendRow
from cost_audit.report import render_json, render_markdown

from .conftest import REGION

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _finding(saving: float | None, **extra: object) -> Finding:
    values: dict[str, object] = {
        "check": "ebs-unattached",
        "resource": "vol-1",
        "region": REGION,
        "action": "Delete it.",
        "monthly_saving": saving,
        "effort": "S",
        "risk": "low",
    }
    values.update(extra)
    return Finding(**values)  # type: ignore[arg-type]


def _denied(ctx: Context) -> list[Finding]:
    raise ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "not allowed"}}, "DescribeThings"
    )


def test_a_check_that_fails_is_listed_and_the_audit_goes_on(session: boto3.session.Session) -> None:
    checks = [
        Check("denied", "Denied", _denied),
        Check("works", "Works", lambda ctx: [_finding(5.0, region=ctx.region)]),
    ]

    result = run_audit(
        session, [REGION, "us-east-1"], NOW, use_cost_explorer=False, regional_checks=checks
    )

    assert result.account_id == "123456789012"
    assert [f.region for f in result.findings] == [REGION, "us-east-1"]
    assert [(s.check, s.region) for s in result.skipped] == [
        ("denied", REGION),
        ("denied", "us-east-1"),
    ]
    assert result.skipped[0].reason.startswith("AccessDenied")
    assert result.spend is None


def _result() -> AuditResult:
    return AuditResult(
        account_id="123456789012",
        regions=[REGION],
        generated_at=NOW,
        findings=[
            _finding(12.5, resource="vol-small"),
            _finding(400.0, check="savings-plan", resource="account", region="global"),
            _finding(0.4, resource="vol-tiny"),
            _finding(3.0, check="ebs-old-snapshot", resource="snap-1", upper_bound=True),
            _finding(
                None,
                check="nat-without-s3-endpoint",
                resource="vpc-1",
                detail="Depends on traffic.",
            ),
            _finding(7.0, resource="vol|pipe", action="Use a | carefully."),
        ],
        skipped=[Skipped("logs-no-retention", REGION, "AccessDenied: no logs:DescribeLogGroups")],
        spend=Spend(
            months=("2026-09", "2026-10", "2026-11"),
            rows=[
                SpendRow("Amazon EC2", (1000.0, 1100.0, 1250.0)),
                SpendRow("AWS Lambda", (0.0, 0.0, 30.0)),
            ],
        ),
    )


def test_markdown_report_ranks_filters_and_explains() -> None:
    report = render_markdown(_result(), min_saving=1.0)

    assert "**Estimated savings: $422 a month (about $5,070 a year)** across 4 findings" in report
    rows = [
        line
        for line in report.splitlines()
        if line.startswith("| ") and "$" in line and "`" in line
    ]
    assert [r.split("|")[2].strip() for r in rows] == ["$400.00", "$12.50", "$7.00", "≤ $3.00"]
    assert "vol-tiny" not in report, "findings under --min-saving are left out"
    assert "`vpc-1`" in report and "Depends on traffic." in report
    assert "vol\\|pipe" in report and "Use a \\| carefully." in report
    assert "| Amazon EC2 | $1,000 | $1,100 | $1,250 | +25% |" in report
    assert "| AWS Lambda | $0 | $0 | $30 | new |" in report
    assert "| **Total** | **$1,000** | **$1,100** | **$1,280** | |" in report
    assert "## Checks that could not run" in report


def test_empty_account_report() -> None:
    result = AuditResult(account_id="123456789012", regions=[REGION], generated_at=NOW)
    report = render_markdown(result)
    assert "A tidy account." in report
    assert "## Checks that could not run" not in report


def test_json_report() -> None:
    payload = json.loads(render_json(_result(), min_saving=1.0))
    assert payload["estimated_monthly_saving"] == pytest.approx(422.5)
    assert [f["resource"] for f in payload["findings"]] == [
        "account",
        "vol-small",
        "vol|pipe",
        "snap-1",
    ]
    assert payload["unpriced_findings"][0]["title"] == "VPCs with NAT but no S3 endpoint"
    assert payload["spend"]["months"] == ["2026-09", "2026-10", "2026-11"]


def test_cli_writes_a_report(session: boto3.session.Session, tmp_path: Path) -> None:
    session.client("ec2").create_volume(AvailabilityZone=f"{REGION}a", Size=200, VolumeType="gp3")
    out = tmp_path / "report.md"

    code = main(["--region", REGION, "--skip-cost-explorer", "--out", str(out)])

    assert code == 0
    report = out.read_text()
    assert "# AWS cost audit — account 123456789012" in report
    assert "$16.00" in report  # 200 GiB gp3 unattached


def test_cli_json_to_stdout(
    session: boto3.session.Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--region", REGION, "--skip-cost-explorer", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["account_id"] == "123456789012"


def test_cli_unknown_profile_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--profile", "does-not-exist-anywhere"]) == 2
    assert "does-not-exist-anywhere" in capsys.readouterr().err
