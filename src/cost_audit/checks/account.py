"""Account-wide checks that use Cost Explorer (served from us-east-1)."""

from __future__ import annotations

from ..models import Context, Finding


def savings_plan(ctx: Context) -> list[Finding]:
    ce = ctx.client("ce")
    response = ce.get_savings_plans_purchase_recommendation(
        SavingsPlansType="COMPUTE_SP",
        TermInYears="ONE_YEAR",
        PaymentOption="NO_UPFRONT",
        LookbackPeriodInDays="THIRTY_DAYS",
    )
    summary = response.get("SavingsPlansPurchaseRecommendation", {}).get(
        "SavingsPlansPurchaseRecommendationSummary", {}
    )
    saving = float(summary.get("EstimatedMonthlySavingsAmount", 0) or 0)
    commitment = float(summary.get("HourlyCommitmentToPurchase", 0) or 0)
    if saving <= 0 or commitment <= 0:
        return []
    return [
        Finding(
            check="savings-plan",
            resource="account",
            region="global",
            action=f"Buy a 1-year, no-upfront Compute Savings Plan of ${commitment:,.2f}/hour. It covers "
            "EC2, Fargate and Lambda, in any region and family.",
            monthly_saving=saving,
            effort="S",
            risk="low",
            detail="A commitment: AWS sizes it from the last 30 days. Commit to less if usage is about "
            "to drop, and buy it after the other fixes, which lower the baseline.",
        )
    ]
