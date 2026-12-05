"""Data the checks produce and the report consumes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import boto3
from botocore.config import Config

Effort = Literal["S", "M", "L"]
Risk = Literal["none", "low", "test first"]

_CONFIG = Config(
    retries={"max_attempts": 10, "mode": "adaptive"}, user_agent_extra="aws-cost-audit"
)


@dataclass(frozen=True)
class Finding:
    """One thing to change, with what it is worth per month."""

    check: str
    resource: str
    region: str
    action: str
    monthly_saving: float | None  # USD; None when it can't be estimated from the API alone
    effort: Effort
    risk: Risk
    detail: str = ""
    upper_bound: bool = False  # the saving is an "up to", not a point estimate


@dataclass(frozen=True)
class Skipped:
    """A check that could not run, usually for lack of permission."""

    check: str
    region: str
    reason: str


@dataclass(frozen=True)
class SpendRow:
    service: str
    monthly: tuple[float, ...]  # oldest month first


@dataclass
class Spend:
    months: tuple[str, ...]  # "2026-09", oldest first
    rows: list[SpendRow]


@dataclass
class AuditResult:
    account_id: str
    regions: list[str]
    generated_at: datetime
    findings: list[Finding] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    spend: Spend | None = None


@dataclass
class Context:
    """What a check needs: a session, the region it runs in, the current time and the account."""

    session: boto3.session.Session
    region: str
    now: datetime
    account_id: str = ""

    def client(self, service: str) -> Any:
        return self.session.client(service, region_name=self.region, config=_CONFIG)
