# aws-cost-audit

[![ci](https://github.com/alidirani/aws-cost-audit/actions/workflows/ci.yml/badge.svg)](https://github.com/alidirani/aws-cost-audit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A read-only scan of an AWS account that writes one report: where the money goes, what is wasted, and what to change first, each finding with a monthly saving, the effort and the risk.

The checks come from what actually cut real bills: moving to Graviton, putting non-prod on Spot, NAT gateway layout, ECR lifecycle rules that silently match nothing, plus the usual waste (unattached volumes, idle load balancers, forgotten snapshots). On one production platform those changes saved about $10k a year.

**See the output:** [`sample-report.md`](sample-report.md), generated from a made-up account. An excerpt:

> **Estimated savings: $865 a month (about $10,381 a year)** across 25 findings.
>
> | # | Saving / month | What to do | Resource | Effort | Risk |
> | ---: | ---: | --- | --- | --- | --- |
> | 1 | $286.40 | Buy a 1-year, no-upfront Compute Savings Plan of $1.10/hour. | `account` | S | low |
> | 2 | $65.70 | This non-prod VPC runs 3 NAT gateways. Route every private subnet through one. | `vpc-…` | M | low |
> | 3 | $55.19 | Move from r5.2xlarge to r7g.2xlarge (Graviton). | `i-…` | M | test first |
> | 4 | $50.46 | Run this non-prod service on FARGATE_SPOT (about 70% off). | `acme-staging/api` | S | low |

## Run it

```bash
# with uv (no install)
uvx --from git+https://github.com/alidirani/aws-cost-audit aws-cost-audit \
  --profile prod --region eu-west-1 --region us-east-1 --out report.md

# or install it
pipx install git+https://github.com/alidirani/aws-cost-audit
aws-cost-audit --profile prod --region eu-west-1 --out report.md
```

| Option | Default | |
| --- | --- | --- |
| `--profile` | credential chain | AWS profile to use |
| `--region` | the profile's region | repeat for several regions |
| `--out` | stdout | where to write the report |
| `--format` | `md` | `md` or `json` |
| `--min-saving` | `1` | leave out findings worth less than this many USD a month |
| `--skip-cost-explorer` | off | skip the spend table and Savings Plan advice |

## Permissions

The tool only reads. [`iam/read-only-policy.json`](iam/read-only-policy.json) is the exact policy it needs: 21 `Describe`, `Get` and `List` actions, nothing else. A test runs every check against a mocked account, records each API call, and fails if the policy is missing one, grants one the tool doesn't use, or allows anything that writes.

A check without permission is listed under "Checks that could not run" and the audit carries on.

Cost Explorer charges $0.01 per API request; a run makes about 2. `--skip-cost-explorer` avoids them.

## Checks

| Check | Finds | Saving is |
| --- | --- | --- |
| Graviton for EC2 | x86 instances (m5, m6i, m7i, c5–c7i, r5–r7i, t3) | the price gap to the same size of m7g, c7g, r7g or t4g |
| Graviton for Fargate | x86 Fargate services | about 20% of their Fargate cost |
| Spot for non-prod Fargate | non-prod services on on-demand Fargate | about 70% of their cost |
| NAT layout | non-prod VPCs with a NAT gateway per AZ; VPCs with NAT and no S3 endpoint | each extra NAT gateway; the endpoint is listed without a price |
| Idle load balancers | no requests in 14 days | the hourly charge (a floor) |
| Elastic IPs | addresses attached to nothing | the public IPv4 charge |
| Unattached EBS volumes | `available` volumes | their storage |
| gp2 to gp3 | in-use gp2 volumes | 20% of their storage; flags volumes over 1,000 GiB that need provisioned IOPS |
| Old snapshots | older than 90 days and used by no AMI | at most the full volume size (snapshots are incremental) |
| Stopped instances | stopped 14+ days, still paying for disks | their volumes' storage |
| Log retention | log groups kept forever | at most their current storage |
| ECR lifecycle | repositories with no policy, or with a rule whose several tag prefixes are ANDed and so match nothing | storage beyond the newest 30 images |
| Savings Plans | AWS's own 1-year Compute Savings Plan recommendation | AWS's estimate |

Non-prod is recognised by names and `Environment` tags containing dev, staging, test, qa, sandbox, preview or demo.

Prices are approximate us-east-1 on-demand list prices ([`pricing.py`](src/cost_audit/pricing.py)). They rank the findings; check the AWS pricing calculator before quoting a number. Two checks can point at the same resource (Graviton and Spot on one service), so the total is an upper bound.

## How it's built

- `src/cost_audit/checks/`: one function per check. Each takes a context (session, region, time) and returns findings. Adding a check is one function and one line in `checks/__init__.py`.
- `audit.py` runs every check in every region and records the ones that fail. `report.py` renders Markdown or JSON. `spend.py` reads the last three months from Cost Explorer.
- Typed throughout; `mypy --strict` passes.

## Tests

45 tests run against [moto](https://github.com/getmoto/moto), a mocked AWS, so no account or credentials are needed. Cost Explorer, which moto doesn't model, is stubbed with botocore's Stubber. Coverage is 95%, and CI fails under 85%.

CI runs ruff, `mypy --strict`, the tests on Python 3.11, 3.12 and 3.13, and regenerates `sample-report.md` (time frozen, IDs seeded) to fail if the committed copy is out of date.

```bash
uv sync
uv run pytest
uv run python scripts/make_sample_report.py
```

## License

MIT. Built by [Ali Dirani](https://github.com/alidirani), DevOps / Platform Engineer. This tool is the first step of the AWS cost reviews I run for clients: the scan finds the money, then I make the changes safely.
