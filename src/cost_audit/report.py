"""Markdown and JSON reports."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict
from typing import Any

from .checks import TITLES
from .models import AuditResult, Finding


def split_findings(result: AuditResult, min_saving: float) -> tuple[list[Finding], list[Finding]]:
    """(priced findings worth at least min_saving, largest first; findings with no price)."""
    priced = sorted(
        (
            f
            for f in result.findings
            if f.monthly_saving is not None and f.monthly_saving >= min_saving
        ),
        key=lambda f: f.monthly_saving or 0,
        reverse=True,
    )
    unpriced = [f for f in result.findings if f.monthly_saving is None]
    return priced, unpriced


def total_saving(findings: list[Finding]) -> float:
    return sum(f.monthly_saving or 0 for f in findings)


def _money(value: float, cents: bool = True) -> str:
    return f"${value:,.2f}" if cents else f"${value:,.0f}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _saving(finding: Finding) -> str:
    amount = _money(finding.monthly_saving or 0)
    return f"≤ {amount}" if finding.upper_bound else amount


def render_markdown(result: AuditResult, min_saving: float = 1.0) -> str:
    priced, unpriced = split_findings(result, min_saving)
    total = total_saving(priced)
    lines = [
        f"# AWS cost audit — account {result.account_id}",
        "",
        f"Generated {result.generated_at:%Y-%m-%d %H:%M} UTC · regions: {', '.join(result.regions)} "
        "· read-only scan",
        "",
        f"**Estimated savings: {_money(total, cents=False)} a month (about "
        f"{_money(total * 12, cents=False)} a year)** across {len(priced)} findings"
        + (f", plus {len(unpriced)} worth checking that the API can't price." if unpriced else "."),
        "",
    ]

    if result.spend and result.spend.rows:
        months = result.spend.months
        lines += [
            "## Where the money goes",
            "",
            f"Last {len(months)} full months, unblended cost from Cost Explorer.",
            "",
            "| Service | " + " | ".join(months) + " | Change |",
            "| --- | " + " | ".join("---:" for _ in months) + " | ---: |",
        ]
        for row in result.spend.rows:
            first, last = row.monthly[0], row.monthly[-1]
            change = f"{(last - first) / first:+.0%}" if first else "new"
            lines.append(
                f"| {_cell(row.service)} | "
                + " | ".join(_money(v, cents=False) for v in row.monthly)
                + f" | {change} |"
            )
        sums = [sum(r.monthly[i] for r in result.spend.rows) for i in range(len(months))]
        lines += [
            "| **Total** | " + " | ".join(f"**{_money(v, cents=False)}**" for v in sums) + " | |",
            "",
        ]

    lines += [
        "## What to change first",
        "",
        "Largest saving first. Effort: S = under an hour, M = up to a day, L = a project. "
        "Risk: what could go wrong if you make the change without testing.",
        "",
    ]
    if priced:
        lines += [
            "| # | Saving / month | What to do | Resource | Region | Effort | Risk |",
            "| ---: | ---: | --- | --- | --- | --- | --- |",
        ]
        for i, f in enumerate(priced, 1):
            lines.append(
                f"| {i} | {_saving(f)} | {_cell(f.action)} | `{_cell(f.resource)}` | {f.region} "
                f"| {f.effort} | {f.risk} |"
            )
    else:
        lines.append(f"Nothing worth more than {_money(min_saving)} a month. A tidy account.")
    lines.append("")

    if priced:
        by_check: dict[str, list[Finding]] = defaultdict(list)
        for f in priced:
            by_check[f.check].append(f)
        lines += [
            "## By check",
            "",
            "| Check | Findings | Saving / month |",
            "| --- | ---: | ---: |",
        ]
        for check, items in sorted(
            by_check.items(), key=lambda kv: total_saving(kv[1]), reverse=True
        ):
            lines.append(
                f"| {TITLES.get(check, check)} | {len(items)} | {_money(total_saving(items))} |"
            )
        lines.append("")

    if unpriced:
        lines += ["## Worth checking", "", "The API alone can't put a number on these.", ""]
        for f in unpriced:
            detail = f" {f.detail}" if f.detail else ""
            lines.append(
                f"- **{TITLES.get(f.check, f.check)}**: `{f.resource}` ({f.region}). {f.action}{detail}"
            )
        lines.append("")

    notes = sorted({f"{TITLES.get(f.check, f.check)}: {f.detail}" for f in priced if f.detail})
    lines += [
        "## How to read the numbers",
        "",
        "- Savings use approximate us-east-1 on-demand list prices. Other regions differ by 10-20%; "
        "discounts you already have (Savings Plans, Reserved Instances, credits) lower them.",
        "- ≤ marks a ceiling, not an estimate.",
        "- Two checks can point at the same resource (Graviton and Spot on one service), so the "
        "total is an upper bound.",
    ]
    lines += [f"- {note}" for note in notes]
    lines.append("")

    if result.skipped:
        lines += [
            "## Checks that could not run",
            "",
            "| Check | Region | Reason |",
            "| --- | --- | --- |",
        ]
        lines += [
            f"| {TITLES.get(s.check, s.check)} | {s.region} | {_cell(s.reason)} |"
            for s in result.skipped
        ]
        lines.append("")

    return "\n".join(lines)


def render_json(result: AuditResult, min_saving: float = 1.0) -> str:
    priced, unpriced = split_findings(result, min_saving)

    def finding(f: Finding) -> dict[str, Any]:
        return {**asdict(f), "title": TITLES.get(f.check, f.check)}

    payload = {
        "account_id": result.account_id,
        "regions": result.regions,
        "generated_at": result.generated_at.isoformat(),
        "estimated_monthly_saving": round(total_saving(priced), 2),
        "findings": [finding(f) for f in priced],
        "unpriced_findings": [finding(f) for f in unpriced],
        "spend": asdict(result.spend) if result.spend else None,
        "skipped": [asdict(s) for s in result.skipped],
    }
    return json.dumps(payload, indent=2, default=str) + "\n"
