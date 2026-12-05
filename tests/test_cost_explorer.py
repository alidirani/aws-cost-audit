"""Cost Explorer calls are stubbed with botocore's Stubber: moto doesn't model them, and the real
API charges per request."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import boto3
import pytest
from botocore.stub import ANY, Stubber

from cost_audit.checks import account
from cost_audit.models import Context
from cost_audit.spend import TOP_SERVICES, fetch_spend, last_full_months


class StubContext(Context):
    def __init__(self, client: Any, now: datetime) -> None:
        super().__init__(session=boto3.session.Session(), region="us-east-1", now=now)
        self._client = client

    def client(self, service: str) -> Any:
        assert service == "ce"
        return self._client


@pytest.fixture
def ce() -> Any:
    return boto3.client("ce", region_name="us-east-1")


def _recommendation(saving: str, commitment: str) -> dict[str, Any]:
    return {
        "SavingsPlansPurchaseRecommendation": {
            "SavingsPlansPurchaseRecommendationSummary": {
                "EstimatedMonthlySavingsAmount": saving,
                "HourlyCommitmentToPurchase": commitment,
            }
        }
    }


def test_savings_plan_recommendation_becomes_a_finding(ce: Any) -> None:
    with Stubber(ce) as stub:
        stub.add_response(
            "get_savings_plans_purchase_recommendation",
            _recommendation("412.50", "1.25"),
            {
                "SavingsPlansType": "COMPUTE_SP",
                "TermInYears": "ONE_YEAR",
                "PaymentOption": "NO_UPFRONT",
                "LookbackPeriodInDays": "THIRTY_DAYS",
            },
        )
        (finding,) = account.savings_plan(StubContext(ce, datetime.now(UTC)))

    assert finding.monthly_saving == pytest.approx(412.50)
    assert "$1.25/hour" in finding.action


def test_no_recommendation_no_finding(ce: Any) -> None:
    with Stubber(ce) as stub:
        stub.add_response(
            "get_savings_plans_purchase_recommendation", _recommendation("0", "0"), None
        )
        assert account.savings_plan(StubContext(ce, datetime.now(UTC))) == []


def test_last_full_months_crosses_the_year() -> None:
    assert last_full_months(date(2027, 2, 14), 3) == [
        (date(2026, 11, 1), date(2026, 12, 1)),
        (date(2026, 12, 1), date(2027, 1, 1)),
        (date(2027, 1, 1), date(2027, 2, 1)),
    ]


def _month(start: str, groups: dict[str, float]) -> dict[str, Any]:
    return {
        "TimePeriod": {"Start": start, "End": start},
        "Total": {},
        "Groups": [
            {
                "Keys": [service],
                "Metrics": {"UnblendedCost": {"Amount": str(amount), "Unit": "USD"}},
            }
            for service, amount in groups.items()
        ],
        "Estimated": False,
    }


def test_spend_is_grouped_by_service_across_pages(ce: Any) -> None:
    many = {f"Service {i:02d}": float(i) for i in range(TOP_SERVICES + 3)}
    with Stubber(ce) as stub:
        stub.add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    _month("2026-09-01", {"Amazon EC2": 900.0}),
                    _month("2026-10-01", {"Amazon EC2": 1000.0}),
                ],
                "NextPageToken": "page-2",
            },
            {
                "TimePeriod": {"Start": "2026-09-01", "End": "2026-12-01"},
                "Granularity": "MONTHLY",
                "Metrics": ["UnblendedCost"],
                "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
            },
        )
        stub.add_response(
            "get_cost_and_usage",
            {"ResultsByTime": [_month("2026-11-01", {"Amazon EC2": 1200.0, **many})]},
            {
                "TimePeriod": ANY,
                "Granularity": ANY,
                "Metrics": ANY,
                "GroupBy": ANY,
                "NextPageToken": "page-2",
            },
        )
        spend = fetch_spend(StubContext(ce, datetime(2026, 12, 5, tzinfo=UTC)))

    assert spend.months == ("2026-09", "2026-10", "2026-11")
    assert spend.rows[0].service == "Amazon EC2"
    assert spend.rows[0].monthly == (900.0, 1000.0, 1200.0)
    assert len(spend.rows) == TOP_SERVICES + 1
    assert spend.rows[-1].service == "Everything else (4 services)"
    assert spend.rows[-1].monthly[-1] == pytest.approx(0 + 1 + 2 + 3)
