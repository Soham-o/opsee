# OP.see: Waiver Design

Status: **proposal, not built.** Nothing in CI or OP.see reads waivers today.

## Purpose

Some findings have no fix for weeks. Approving the same 50 findings for every release teaches people to approve without reading. A waiver records one decision once, for a limited time.

## What a waiver can and cannot do

| | |
|---|---|
| Can cover | One advisory of **high** or **unknown** severity, in one package, for one service, while no fix exists |
| Can never cover | Anything with a `block` rule: critical vulnerabilities and secrets. Also not a missing approval, a missing scan or a rollback gate |

A waiver removes the finding from the "needs approval" list. It does not remove it from reports, and production still needs its normal approval.

## Record

| Field | Rule |
|---|---|
| `advisory`, `package`, `service` | Exact. No wildcards |
| `severity_when_granted` | `high` or `unknown` |
| `reason` | Why the risk is acceptable here, at least one sentence |
| `granted_by`, `requested_by` | Different people. In demonstration mode a self-granted waiver is marked as such |
| `expires_at` | At most 30 days for high, 14 days for unknown |

## When a waiver stops working

It counts as no waiver as soon as one of these is true. No job has to notice first; the policy checks at decision time.

- it has expired or was revoked;
- the advisory now has a fix;
- the severity changed, above all to critical;
- its data cannot be read.

Renewing means a new record with a new reason. Granting, revoking and every use are written to the audit log, and each release page lists the waivers it relied on.

## Order of work

1. First reduce the findings with a smaller base image. With alpine, today's list would need no waiver at all.
2. Build waivers in Phase 3 with the policy engine, where approvals and the audit log are. A file in a repository would let whoever can merge code also grant waivers.

This needs the owner's agreement before it is built.
