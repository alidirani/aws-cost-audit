"""Where the money went: the last few full months by service, from Cost Explorer."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .models import Context, Spend, SpendRow

TOP_SERVICES = 10


def last_full_months(today: date, count: int) -> list[tuple[date, date]]:
    """(first day, first day of next month) for the last `count` complete months, oldest first."""
    periods = []
    end = today.replace(day=1)
    for _ in range(count):
        start = (end - timedelta(days=1)).replace(day=1)
        periods.append((start, end))
        end = start
    return list(reversed(periods))


def fetch_spend(ctx: Context, months: int = 3) -> Spend:
    ce = ctx.client("ce")
    periods = last_full_months(ctx.now.date(), months)
    keys = tuple(start.strftime("%Y-%m") for start, _ in periods)

    results: list[dict[str, Any]] = []
    request: dict[str, Any] = {
        "TimePeriod": {"Start": periods[0][0].isoformat(), "End": periods[-1][1].isoformat()},
        "Granularity": "MONTHLY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
    }
    while True:
        response = ce.get_cost_and_usage(**request)
        results += response["ResultsByTime"]
        token = response.get("NextPageToken")
        if not token:
            break
        request["NextPageToken"] = token

    totals: dict[str, list[float]] = {}
    for result in results:
        month = result["TimePeriod"]["Start"][:7]
        if month not in keys:
            continue
        for group in result.get("Groups", []):
            service = group["Keys"][0]
            amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
            totals.setdefault(service, [0.0] * len(keys))[keys.index(month)] += amount

    ranked = sorted(totals.items(), key=lambda item: item[1][-1], reverse=True)
    rows = [SpendRow(service, tuple(values)) for service, values in ranked[:TOP_SERVICES]]
    rest = ranked[TOP_SERVICES:]
    if rest:
        rows.append(
            SpendRow(
                f"Everything else ({len(rest)} services)",
                tuple(sum(values[i] for _, values in rest) for i in range(len(keys))),
            )
        )
    return Spend(months=keys, rows=rows)
