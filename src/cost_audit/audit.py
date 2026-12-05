"""Run every check in every region and collect the results."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from .checks import ACCOUNT_CHECKS, REGIONAL_CHECKS, Check
from .models import AuditResult, Context, Skipped
from .spend import fetch_spend

COST_EXPLORER_REGION = "us-east-1"


def _reason(error: Exception) -> str:
    if isinstance(error, ClientError):
        err = error.response.get("Error", {})
        return f"{err.get('Code', 'Error')}: {err.get('Message', '')}"[:200]
    return str(error)[:200]


def run_audit(
    session: boto3.session.Session,
    regions: Sequence[str],
    now: datetime,
    *,
    use_cost_explorer: bool = True,
    regional_checks: Sequence[Check] = REGIONAL_CHECKS,
    account_checks: Sequence[Check] = ACCOUNT_CHECKS,
    progress: Callable[[str], None] | None = None,
) -> AuditResult:
    """A check that fails (usually AccessDenied) is recorded as skipped; the audit goes on."""
    account_id = session.client("sts").get_caller_identity()["Account"]
    result = AuditResult(account_id=account_id, regions=list(regions), generated_at=now)

    for region in regions:
        ctx = Context(session=session, region=region, now=now, account_id=account_id)
        for check in regional_checks:
            if progress:
                progress(f"{region}: {check.title}")
            try:
                result.findings += check.run(ctx)
            except (ClientError, BotoCoreError) as error:
                result.skipped.append(Skipped(check.id, region, _reason(error)))

    if use_cost_explorer:
        ctx = Context(session=session, region=COST_EXPLORER_REGION, now=now, account_id=account_id)
        for check in account_checks:
            if progress:
                progress(check.title)
            try:
                result.findings += check.run(ctx)
            except (ClientError, BotoCoreError) as error:
                result.skipped.append(Skipped(check.id, "global", _reason(error)))
        if progress:
            progress("Spend by service")
        try:
            result.spend = fetch_spend(ctx)
        except (ClientError, BotoCoreError) as error:
            result.skipped.append(Skipped("spend", "global", _reason(error)))

    return result
