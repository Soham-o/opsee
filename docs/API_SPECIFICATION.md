# OP.see: API Specification

Status: Phase 0, revised after owner review. Base path: `/api/v1`. Format: JSON, UTF-8, timestamps in UTC (RFC 3339).

This document defines the contract. In Phase 3 FastAPI generates the OpenAPI file from code, and a CI test checks that every endpoint listed here exists with the stated access rule.

## 1. Authentication

| Caller | Method | Notes |
|---|---|---|
| People | GitHub OAuth (authorisation code with PKCE and `state`) | Session cookie: `HttpOnly`, `Secure`, `SameSite=Lax`, 8-hour limit. Only users already added by an administrator can sign in |
| n8n | `Authorization: Bearer <token>` | Scoped, expires, stored as a hash |
| GitHub webhooks | `X-Hub-Signature-256` | HMAC over the raw body |

Changes made with a session cookie also need an `X-CSRF-Token` header. Machine tokens cannot call endpoints marked **User**, whatever their scopes.

The first administrator is created with a command on the server (`opsee admin bootstrap --github-id <id>`), so there is no default password.

## 2. Roles and scopes

There are two levels:

- **Team-level roles** (`viewer`, `developer`, `release_manager`, `security_approver`) are granted per team and apply only to services that team owns.
- **Platform administrator** is a single platform-level role. It manages teams, services, policies, tokens and trusted workflow versions, and can read everything. It grants **no** team role: an administrator cannot promote, approve, roll back or make recovery decisions unless a team has given them the matching role.

In the endpoint tables, "administrator" means platform administrator. Every other role means that role in the team that owns the service.

| Action | viewer (team) | developer (team) | release_manager (team) | security_approver (team) | administrator (platform) |
|---|:-:|:-:|:-:|:-:|:-:|
| Read releases, evidence, audit | ✓ | ✓ | ✓ | ✓ | ✓ |
| Retry evidence, promote to `dev` or `staging` | | ✓ | ✓ | | |
| Request `prod-sim`, cancel, resume, roll back | | | ✓ | | |
| Decide `production_promotion` | | | ✓ | | |
| Decide `high_vulnerability_risk` | | | | ✓ | |
| Record a recovery decision | | | ✓ | | |
| Manage services, teams, policies, tokens, trusted workflow versions | | | | | ✓ |

Token scopes: `releases:read`, `approvals:read`, `incidents:read`, `notifications:receipt`. There is deliberately no scope for deciding or deploying.

## 3. Endpoints

"Idem." marks endpoints that require an `Idempotency-Key` header.

### Releases

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `GET /releases` | List; filter by `service`, `status`, `environment` | viewer, `releases:read` | |
| `GET /releases/{id}` | Detail with evidence summary, latest verdict and deployments | viewer, `releases:read` | |
| `GET /releases/{id}/timeline` | Ordered audit events | viewer | |
| `GET /releases/{id}/export` | Full record as JSON, for auditors | viewer | |
| `POST /releases/{id}/evidence/refresh` | Collect evidence and evaluate again | developer | ✓ |
| `POST /releases/{id}/resume` | `halted` → `promoting`; reason required | release_manager | ✓ |
| `POST /releases/{id}/cancel` | Stop the release; reason required | release_manager | ✓ |

There is no "create release" endpoint. A release exists only because a trusted build exists.

### Deployments

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `POST /releases/{id}/deployments` | Promote to an environment | developer (`dev`, `staging`), release_manager (`prod-sim`) | ✓ |
| `GET /deployments/{id}` | Status, health checks, commit | viewer, `releases:read` | |
| `POST /deployments/{id}/cancel` | Cancel before the commit starts | release_manager | ✓ |
| `POST /deployments/{id}/rollback` | Roll back a deployment to an earlier success; reason required. Runs the rollback gate | release_manager | ✓ |
| `GET /deployments/{id}/rollback-candidates` | Earlier successes with the gate result and reason for each | viewer | |

### Approvals

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `GET /approvals` | List; filter by `status` | viewer, `approvals:read` | |
| `GET /approvals/{id}` | Everything the approver needs to decide | viewer, `approvals:read` | |
| `POST /approvals/{id}/decision` | Approve or reject | **User** with the required role | ✓ |

### Registry, policy and administration

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `GET /services`, `GET /services/{slug}` | List or view services | viewer | |
| `POST /services` | Register a service | administrator | ✓ |
| `PATCH /services/{slug}` | Update a service | administrator | |
| `PUT /services/{slug}/environments/{env}` | Set path, health URL and policy | administrator | |
| `GET /policies`, `GET /policies/{name}/versions/{n}` | View policies | viewer | |
| `POST /policies/{name}/versions` | Publish an immutable version | administrator | ✓ |
| `POST /policies/simulate` | Test a draft policy against a past release; changes nothing | developer | |
| `GET /teams`, `PUT /teams/{slug}/members/{user}` | Manage roles | administrator | |
| `GET /trusted-workflows`, `POST /trusted-workflows` | List or approve a reviewed workflow commit | administrator | |
| `POST /trusted-workflows/{sha}/revoke` | Stop trusting a commit; reason required | administrator | |
| `POST /tokens`, `DELETE /tokens/{id}` | Issue or revoke machine tokens | administrator | |

### Pipelines, incidents, audit and reports

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `GET /pipeline-runs`, `GET /pipeline-runs/{id}` | Runs, jobs and failure explanation | viewer | |
| `GET /incidents` | List incidents | viewer, `incidents:read` | |
| `POST /incidents/{id}/acknowledge` | Take ownership | developer | ✓ |
| `POST /incidents/{id}/recovery-decisions` | Record `fix_forward`, `older_safe_version` or `hold` | **User** with release_manager | ✓ |
| `POST /incidents/{id}/resolve` | Close with a resolution. A `rollback_blocked` incident needs a recovery decision other than `hold` first | release_manager | ✓ |
| `GET /audit-events` | Search by entity, actor, action or time | viewer | |
| `GET /audit-events/verify` | Check the hash chain | viewer | |
| `GET /reports/delivery` | Delivery metrics for a period | viewer | |

### Integration and system

| Method and path | Purpose | Access | Idem. |
|---|---|---|:-:|
| `POST /webhooks/github` | GitHub events | Signature | |
| `POST /notifications/{id}/receipt` | n8n reports the result of sending | `notifications:receipt` | |
| `GET /auth/login`, `GET /auth/callback`, `POST /auth/logout`, `GET /auth/me` | Sign-in | Public or session | |
| `GET /healthz`, `GET /readyz`, `GET /metrics` | Operations; served without the `/api/v1` prefix. Metrics have their own port, so that a proxy in front of the API cannot expose them | Internal network | |

## 4. Examples

### Promote

```http
POST /api/v1/releases/7c0e.../deployments
Idempotency-Key: 0b8f2c1e-5a7d-4c3e-9f55-1c1a4f7d2a10

{ "environment": "prod-sim" }
```

```json
{
  "id": "b51d6a52-0c1f-4a86-8f0e-6d1f3a0f7a11",
  "release_id": "7c0e2f6e-7a55-4a0e-a6a0-0d5c8a5a9b10",
  "environment": "prod-sim",
  "kind": "promote",
  "status": "pending_policy",
  "digest": "sha256:9f2c4b7d1e8a3f60c5d2b9e4a7f1083c6d5e2b1a0f9c8d7e6b5a4c3d2e1f0a9b",
  "links": { "self": "/api/v1/deployments/b51d6a52-0c1f-4a86-8f0e-6d1f3a0f7a11" }
}
```

The response is `202 Accepted`. Clients follow the `self` link for progress.

### Decide

```http
POST /api/v1/approvals/2f64.../decision

{
  "decision": "approve",
  "reason": "Staging healthy for 2 hours, change is limited to the invoice template",
  "digest": "sha256:9f2c4b7d...",
  "policy_evaluation_id": "a4c1..."
}
```

A decision about production needs a sign-in from the last 60 minutes; otherwise the answer is `403 recent_sign_in_required`.

The client sends back the digest and evaluation that were on screen. If either has changed, the API answers `409 approval_stale` and records nothing. This prevents approving something different from what was read.

If the caller wrote the change or requested the deployment, the decision is a self-approval. The server works this out; the client cannot set it. Under the standard policy the answer is `403 self_approval_not_allowed`. Under a demonstration policy the response, timeline and export contain:

```json
{
  "decision": "approve",
  "self_approval": true,
  "separation_of_duties": false,
  "policy": "demonstration@1"
}
```

### Decide on recovery

```http
POST /api/v1/incidents/91ab.../recovery-decisions

{
  "decision": "fix_forward",
  "reason": "The rollback target has a critical OpenSSL finding; the fix is in review"
}
```

`older_safe_version` also needs `target_deployment_id`. Recording a decision does not deploy anything. The release manager then requests the rollback or releases the fix, and the normal gates apply. There is no request that overrides a blocked rollback.

## 5. GitHub webhook contract

Subscribed events: `workflow_run`, `workflow_job` and `pull_request` from the `opsee-reader` App; `push` from the `opsee-deployer` App, which is installed only on the GitOps repository; and `ping` from both. Each App has its own webhook secret.

Processing order:

1. Reject bodies over 1 MB with `413`.
2. Compute the HMAC over the **raw bytes** and compare in constant time. Failure returns `401`, and nothing is stored except a counter.
3. In one transaction, insert the delivery using `X-GitHub-Delivery` as the key and queue a job.
4. If the key already exists, return `202` and do nothing.
5. Return `202`.

The payload is a hint. The worker fetches the run from the GitHub API and uses only that. A captured and replayed webhook therefore cannot introduce false data.

| Situation | Response |
|---|---|
| Accepted or duplicate | `202` |
| Event type not used | `202`, recorded as `ignored` |
| Bad or missing signature | `401` |
| Body too large | `413` |
| Database unavailable | `503`; the reconciler recovers it |

## 6. Events sent to n8n

```json
{
  "id": "5d0c6a0e-2a0b-4d53-9a3e-0f4b1c9f8e77",
  "type": "approval.requested",
  "version": 1,
  "occurred_at": "2026-12-30T10:15:00Z",
  "correlation_id": "e2b1a7c4-93f0-4c55-8f7b-6a1d2c3b4e5f",
  "data": {
    "service": "orders",
    "release_number": 42,
    "environment": "prod-sim",
    "approval_kind": "production_promotion",
    "expires_at": "2026-12-31T10:15:00Z",
    "review_url": "http://localhost:8080/approvals/2f64"
  }
}
```

Headers: `X-Opsee-Event-Id`, `X-Opsee-Timestamp`, and `X-Opsee-Signature` (HMAC-SHA256 over `timestamp.body`). n8n rejects timestamps older than five minutes and ignores event IDs it has already handled.

| Type | Sent when | n8n workflow |
|---|---|---|
| `approval.requested` | An approval is needed | Production approval |
| `approval.decided`, `approval.expired` | An approval ends | Release notifications |
| `pipeline.failed` | A release-branch run fails | Failed pipeline |
| `release.blocked` | Policy denies a release | Release notifications |
| `deployment.succeeded`, `deployment.failed` | A deployment ends | Deployment report |
| `incident.opened`, `incident.resolved` | An incident changes. A blocked rollback includes `reason_code` and `action_required: recovery_decision` | Incident escalation |

Reminders are the one flow n8n starts itself: a schedule calls `GET /approvals?status=pending` and sends messages.

Messages contain no evidence reports, vulnerability details or secrets, because chat channels are often widely readable.

## 7. Errors

Errors use the problem-details format (RFC 9457, `application/problem+json`):

```json
{
  "type": "https://opsee.dev/problems/approval-stale",
  "title": "The approval no longer matches the current policy evaluation",
  "status": 409,
  "code": "approval_stale",
  "detail": "A new scan finished after this page was loaded. Review the updated result.",
  "correlation_id": "e2b1a7c4-93f0-4c55-8f7b-6a1d2c3b4e5f"
}
```

The `type` value is an identifier, not a page that exists. The final domain is chosen later.

| Status | Codes |
|---|---|
| `400` | `idempotency_key_missing` |
| `401` | `not_authenticated`, `invalid_signature` |
| `403` | `role_required`, `user_session_required`, `self_approval_not_allowed`, `recent_sign_in_required`, `csrf_failed` |
| `404` | `not_found` (also used when the caller may not know that the item exists) |
| `409` | `illegal_transition`, `deployment_in_progress`, `approval_stale`, `approval_closed`, `version_conflict`, `rollback_blocked`, `recovery_decision_required` |
| `413` | `body_too_large` |
| `422` | `validation_failed`, `policy_invalid`, `idempotency_key_reused`, `promotion_order` |
| `428` | `if_match_missing` |
| `429` | `rate_limited`, with `Retry-After` |
| `503` | `dependency_unavailable`, with `Retry-After` |

Internal error text and stack traces are never returned.

## 8. Idempotency

| Layer | Key | Repeat behaviour |
|---|---|---|
| Client requests | `Idempotency-Key` per caller, kept 24 hours | Same body: the original response. Different body: `422` |
| Webhooks | `X-GitHub-Delivery` | `202`, no work |
| Pipeline runs | GitHub run ID and attempt | Row is updated |
| Releases | Service and artifact digest | The existing release is used |
| Deployments | One active per service and environment | `409 deployment_in_progress` |
| GitOps commits | `Opsee-Deployment-Id` commit trailer | The existing commit is used |
| Notifications | `dedupe_key`, then event ID in n8n | Not sent again by OP.see |

**Limit.** n8n can send a chat message and crash before recording it. The message may then arrive twice. That is acceptable for notifications and is why no decision depends on them.

## 9. Conventions

- **Pagination:** `?limit=50&cursor=...`; responses include `next_cursor`. Maximum limit is 200.
- **Concurrency:** resources return an `ETag` with the row version. `PATCH` and `PUT` need `If-Match`.
- **Rate limits:** 60 changes per minute per user; 10 failed sign-ins per minute per address.
- **Versioning:** additions stay in `v1`. Breaking changes need `/api/v2`.
- **CORS:** off. The dashboard is served from the same origin.
