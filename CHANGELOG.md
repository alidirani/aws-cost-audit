# Changelog

## v0.1.0 — 2026-12-05

First release.

- 13 checks across EC2, EBS, ECS/Fargate, VPC/NAT, load balancers, CloudWatch Logs, ECR and Savings Plans, each with a monthly saving, effort and risk.
- Spend by service for the last three months from Cost Explorer.
- Markdown and JSON reports; failed checks are listed, not fatal.
- `iam/read-only-policy.json`, with a test that it covers exactly the calls the tool makes.
- 45 tests against moto; `sample-report.md` generated deterministically and checked in CI.
