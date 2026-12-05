"""Command line: aws-cost-audit --profile prod --region eu-west-1 --out report.md"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound

from . import __version__
from .audit import run_audit
from .report import render_json, render_markdown, split_findings, total_saving


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aws-cost-audit",
        description="Read-only AWS cost audit: where the money goes, what is wasted, what to change first.",
    )
    parser.add_argument(
        "--profile", help="AWS profile to use (default: the usual credential chain)"
    )
    parser.add_argument(
        "--region",
        action="append",
        dest="regions",
        metavar="REGION",
        help="Region to scan; repeat for several (default: the profile's region)",
    )
    parser.add_argument("--out", type=Path, help="Write the report here (default: stdout)")
    parser.add_argument(
        "--format", choices=["md", "json"], default="md", help="Report format (default: md)"
    )
    parser.add_argument(
        "--min-saving",
        type=float,
        default=1.0,
        metavar="USD",
        help="Leave out findings worth less than this per month (default: 1)",
    )
    parser.add_argument(
        "--skip-cost-explorer",
        action="store_true",
        help="Skip the spend table and Savings Plan advice. Cost Explorer charges $0.01 per API call; "
        "a run makes about 2.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        session = boto3.session.Session(profile_name=args.profile)
        regions = args.regions or [session.region_name or "us-east-1"]
        result = run_audit(
            session,
            regions,
            datetime.now(UTC),
            use_cost_explorer=not args.skip_cost_explorer,
            progress=lambda step: print(f"  {step}", file=sys.stderr),
        )
    except (NoCredentialsError, ProfileNotFound) as error:
        print(f"aws-cost-audit: {error}", file=sys.stderr)
        return 2
    except (ClientError, BotoCoreError) as error:
        print(f"aws-cost-audit: could not start: {error}", file=sys.stderr)
        return 2

    render = render_json if args.format == "json" else render_markdown
    report = render(result, args.min_saving)
    if args.out:
        args.out.write_text(report)
    else:
        sys.stdout.write(report)

    priced, _ = split_findings(result, args.min_saving)
    print(
        f"\n{len(priced)} findings, about ${total_saving(priced):,.0f}/month."
        + (
            f" {len(result.skipped)} check(s) could not run; see the report."
            if result.skipped
            else ""
        )
        + (f" Report: {args.out}" if args.out else ""),
        file=sys.stderr,
    )
    return 0
