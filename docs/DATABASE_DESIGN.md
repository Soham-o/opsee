# OP.see: Database Design

Status: Phase 0, for review. Engine: PostgreSQL 16 or later.
Related: [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md), [API_SPECIFICATION.md](API_SPECIFICATION.md), [TECHNOLOGY_DECISIONS.md](TECHNOLOGY_DECISIONS.md)

PostgreSQL is the only durable store in OP.see. It holds release state, evidence, approvals, the audit trail and the job queue. There is no second store to keep consistent (ADR-003).

The SQL in this document is the reference schema. It is split into blocks for reading, and the blocks run in order as one script. In Phase 3 it becomes the first Alembic migration.

## 1. Design rules

| Rule | How it is enforced |
|---|---|
| A release refers to one immutable image digest | `artifacts.digest` is unique and checked against `sha256:<64 hex>`; the row cannot be updated |
| Only legal state changes happen | Transition tables plus a trigger; application code cannot skip a state |
| One active deployment per service and environment | Partial unique index |
| Duplicate webhooks have no effect | `webhook_deliveries.delivery_id` is the primary key |
| Duplicate CI runs do not create duplicate releases | Unique `(service_id, artifact_id)` on `releases` |
| An approval covers exactly what was reviewed | `approval_requests` stores the deployment, policy evaluation and artifact it was raised for; the artifact must match the deployment |
| History cannot be edited by the application | Triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on audit, evidence and decision tables |
| Missing data never means "allowed" | `NOT NULL` and explicit `error` or `deny` outcomes |

## 2. Entity relationships

```mermaid
erDiagram
    teams ||--o{ services : owns
    teams ||--o{ team_memberships : has
    users ||--o{ team_memberships : joins
    users ||--o{ user_sessions : signs_in
    services ||--o{ service_dependencies : depends
    services ||--o{ service_environments : targets
    environments ||--o{ service_environments : hosts
    policy_versions ||--o{ service_environments : governs
    services ||--o{ pipeline_runs : builds
    pipeline_runs ||--o{ pipeline_jobs : contains
    pipeline_runs ||--o{ artifacts : produces
    services ||--o{ releases : ships
    artifacts ||--o{ releases : identifies
    artifacts ||--o{ evidence : proves
    releases ||--o{ policy_evaluations : judged_by
    policy_versions ||--o{ policy_evaluations : applied_in
    releases ||--o{ deployments : deployed_as
    environments ||--o{ deployments : receives
    deployments ||--o{ approval_requests : needs
    approval_requests ||--o{ approval_decisions : decided_by
    deployments ||--o{ health_checks : verified_by
    deployments ||--o{ incidents : raises
```

## 3. Release and deployment lifecycle

There are two state machines. A **release** describes one artifact's overall journey. A **deployment** describes one attempt to put that artifact into one environment. Combining them into one machine would need a state for every environment and stage pairing.

### 3.1 Release states

```mermaid
stateDiagram-v2
    [*] --> collecting_evidence
    collecting_evidence --> eligible
    collecting_evidence --> blocked
    collecting_evidence --> evidence_failed
    collecting_evidence --> cancelled
    evidence_failed --> collecting_evidence
    evidence_failed --> cancelled
    blocked --> collecting_evidence
    blocked --> cancelled
    eligible --> promoting
    eligible --> blocked
    eligible --> superseded
    eligible --> cancelled
    promoting --> released
    promoting --> halted
    promoting --> blocked
    promoting --> superseded
    promoting --> cancelled
    halted --> promoting
    halted --> superseded
    halted --> cancelled
    released --> rolled_back
    released --> superseded
    rolled_back --> [*]
    superseded --> released
    cancelled --> [*]
```

| State | Meaning |
|---|---|
| `collecting_evidence` | The digest is known; OP.see is fetching and verifying evidence |
| `evidence_failed` | Evidence could not be obtained after bounded retries (for example GitHub is down). This is an infrastructure problem, not a policy verdict |
| `blocked` | A policy evaluation returned `deny` |
| `eligible` | Policy allows the release to start promotion |
| `promoting` | At least one deployment has been created |
| `halted` | A deployment failed or verification failed. No further promotion until an operator resumes it with a reason |
| `released` | The production deployment passed verification |
| `rolled_back` | Production was returned to an earlier release |
| `superseded` | A newer release of the same service reached production. A rollback can make this release live again, which returns it to `released` |
| `cancelled` | A person stopped it |

`eligible` and `promoting` can return to `blocked` because policy is evaluated again before each environment. A digest that was clean on Monday can have a critical CVE on Thursday.

### 3.2 Deployment states

```mermaid
stateDiagram-v2
    [*] --> pending_policy
    pending_policy --> awaiting_approval
    pending_policy --> queued
    pending_policy --> rejected
    pending_policy --> cancelled
    awaiting_approval --> queued
    awaiting_approval --> rejected
    awaiting_approval --> expired
    awaiting_approval --> cancelled
    queued --> committing
    queued --> cancelled
    committing --> syncing
    committing --> failed
    syncing --> verifying
    syncing --> failed
    verifying --> succeeded
    verifying --> failed
    succeeded --> [*]
    failed --> [*]
    rejected --> [*]
    expired --> [*]
    cancelled --> [*]
```

A rollback is **a new deployment row** with `kind = 'rollback'`, not a state of the failed one. The failed attempt stays recorded as failed, and the rollback has its own verification result and duration.

## 4. Schema

### 4.1 Types and shared functions

```sql
CREATE TYPE release_status AS ENUM (
  'collecting_evidence','evidence_failed','blocked','eligible','promoting',
  'halted','released','rolled_back','superseded','cancelled');
CREATE TYPE deployment_status AS ENUM (
  'pending_policy','awaiting_approval','queued','committing','syncing',
  'verifying','succeeded','failed','rejected','expired','cancelled');
CREATE TYPE deployment_kind   AS ENUM ('promote','rollback');
CREATE TYPE evidence_kind     AS ENUM ('test_report','provenance','sbom',
  'vulnerability_scan','secret_scan','config_scan');
CREATE TYPE evidence_status   AS ENUM ('verified','invalid');
CREATE TYPE policy_outcome    AS ENUM ('allow','require_approval','deny');
CREATE TYPE approval_kind     AS ENUM ('production_promotion','high_vulnerability_risk');
CREATE TYPE approval_status   AS ENUM ('pending','approved','rejected','expired','invalidated');
CREATE TYPE member_role       AS ENUM ('viewer','developer','release_manager','security_approver');

CREATE FUNCTION reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $$;
```

### 4.2 Registry

```sql
CREATE TABLE teams (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug        text NOT NULL UNIQUE CHECK (slug ~ '^[a-z][a-z0-9-]{1,62}$'),
  name        text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  github_user_id bigint NOT NULL UNIQUE,   -- numeric ID: logins can be renamed and reused
  github_login   text NOT NULL,
  is_admin       boolean NOT NULL DEFAULT false,
  is_active      boolean NOT NULL DEFAULT true,
  created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE team_memberships (
  team_id uuid NOT NULL REFERENCES teams(id),
  user_id uuid NOT NULL REFERENCES users(id),
  role    member_role NOT NULL,
  PRIMARY KEY (team_id, user_id, role)
);

CREATE TABLE services (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug                text NOT NULL UNIQUE CHECK (slug ~ '^[a-z][a-z0-9-]{1,62}$'),
  team_id             uuid NOT NULL REFERENCES teams(id),
  github_repo_id      bigint NOT NULL UNIQUE,
  repo_full_name      text NOT NULL,
  image_repository    text NOT NULL,        -- ghcr.io/<owner>/<name>, never a tag
  runtime             text NOT NULL,
  release_branch      text NOT NULL DEFAULT 'main',
  trusted_workflow    text NOT NULL,        -- the only signer accepted for attestations
  is_active           boolean NOT NULL DEFAULT true,
  created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE service_dependencies (
  service_id    uuid NOT NULL REFERENCES services(id),
  depends_on_id uuid NOT NULL REFERENCES services(id),
  PRIMARY KEY (service_id, depends_on_id),
  CHECK (service_id <> depends_on_id)
);

CREATE TABLE environments (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL UNIQUE,       -- dev, staging, prod-sim
  rank          smallint NOT NULL UNIQUE,   -- promotion order
  is_production boolean NOT NULL DEFAULT false
);

CREATE TABLE policy_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL,
  version       integer NOT NULL CHECK (version > 0),
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  document      jsonb NOT NULL,
  created_by    uuid NOT NULL REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, version),
  UNIQUE (name, content_sha256)
);
CREATE TRIGGER policy_versions_immutable BEFORE UPDATE OR DELETE ON policy_versions
  FOR EACH ROW EXECUTE FUNCTION reject_change();

CREATE TABLE service_environments (
  service_id        uuid NOT NULL REFERENCES services(id),
  environment_id    uuid NOT NULL REFERENCES environments(id),
  policy_version_id uuid NOT NULL REFERENCES policy_versions(id),
  gitops_path       text NOT NULL,          -- file OP.see is allowed to write
  argocd_app        text NOT NULL UNIQUE,
  health_url        text NOT NULL,
  auto_promote      boolean NOT NULL DEFAULT false,
  PRIMARY KEY (service_id, environment_id),
  UNIQUE (gitops_path)
);
```

### 4.3 Intake: webhooks and pipelines

```sql
CREATE TABLE webhook_deliveries (
  delivery_id   uuid PRIMARY KEY,           -- X-GitHub-Delivery
  event         text NOT NULL,
  action        text,
  github_repo_id bigint,
  payload_sha256 text NOT NULL,
  payload       jsonb,                      -- nulled after the retention period
  received_at   timestamptz NOT NULL DEFAULT now(),
  processed_at  timestamptz,
  outcome       text CHECK (outcome IN ('processed','ignored','failed'))
);
CREATE INDEX webhook_unprocessed_idx ON webhook_deliveries (received_at)
  WHERE processed_at IS NULL;

CREATE TABLE sync_cursors (                 -- progress marker for the reconciler
  name       text PRIMARY KEY,
  cursor     text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pipeline_runs (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id     uuid NOT NULL REFERENCES services(id),
  github_run_id  bigint NOT NULL,
  run_attempt    integer NOT NULL,
  workflow_path  text NOT NULL,
  event          text NOT NULL,
  head_branch    text,
  head_sha       text NOT NULL CHECK (head_sha ~ '^[0-9a-f]{40}$'),
  pull_request   integer,
  actor_github_id bigint,
  status         text NOT NULL,
  conclusion     text,
  failure_summary text,                     -- deterministic explanation, see FR-2.4
  started_at     timestamptz,
  completed_at   timestamptz,
  UNIQUE (github_run_id, run_attempt)
);
CREATE INDEX pipeline_runs_service_idx ON pipeline_runs (service_id, started_at DESC);

CREATE TABLE pipeline_jobs (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  pipeline_run_id uuid NOT NULL REFERENCES pipeline_runs(id) ON DELETE CASCADE,
  github_job_id   bigint NOT NULL UNIQUE,
  name            text NOT NULL,
  conclusion      text,
  failed_step     text,
  started_at      timestamptz,
  completed_at    timestamptz
);
CREATE INDEX pipeline_jobs_run_idx ON pipeline_jobs (pipeline_run_id);
```

### 4.4 Artifacts, releases and evidence

```sql
CREATE TABLE artifacts (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id      uuid NOT NULL REFERENCES services(id),
  pipeline_run_id uuid NOT NULL REFERENCES pipeline_runs(id),
  image_repository text NOT NULL,
  digest          text NOT NULL UNIQUE CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
  source_sha      text NOT NULL CHECK (source_sha ~ '^[0-9a-f]{40}$'),
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, service_id)
);
CREATE TRIGGER artifacts_immutable BEFORE UPDATE OR DELETE ON artifacts
  FOR EACH ROW EXECUTE FUNCTION reject_change();

CREATE TABLE releases (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id     uuid NOT NULL REFERENCES services(id),
  artifact_id    uuid NOT NULL,
  number         integer NOT NULL,          -- per-service, human-friendly
  status         release_status NOT NULL DEFAULT 'collecting_evidence',
  status_reason  text,
  author_github_id bigint NOT NULL,         -- used for separation of duties
  correlation_id uuid NOT NULL DEFAULT gen_random_uuid(),
  version        integer NOT NULL DEFAULT 1, -- optimistic lock
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (service_id, artifact_id),
  UNIQUE (service_id, number),
  UNIQUE (id, artifact_id),
  FOREIGN KEY (artifact_id, service_id) REFERENCES artifacts(id, service_id)
);
CREATE INDEX releases_status_idx ON releases (status, updated_at DESC);

CREATE TABLE evidence (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  artifact_id   uuid NOT NULL REFERENCES artifacts(id),
  kind          evidence_kind NOT NULL,
  status        evidence_status NOT NULL,
  verified_by   text NOT NULL,              -- e.g. 'gh-attestation', 'opsee-trivy'
  tool_version  text NOT NULL,
  data_version  text,                       -- vulnerability DB timestamp for scans
  summary       jsonb NOT NULL,             -- normalised facts the policy engine reads
  report_sha256 text NOT NULL CHECK (report_sha256 ~ '^[0-9a-f]{64}$'),
  report_gzip   bytea CHECK (octet_length(report_gzip) <= 5242880),
  collected_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX evidence_latest_idx ON evidence (artifact_id, kind, collected_at DESC);
CREATE TRIGGER evidence_immutable BEFORE UPDATE OR DELETE ON evidence
  FOR EACH ROW EXECUTE FUNCTION reject_change();
```

Evidence belongs to the **artifact**, not the release, because it describes the digest. A rescan inserts a new row, and the policy engine reads the newest row of each kind. Unavailable evidence has no row, which the engine treats as a failure.

### 4.5 Policy evaluations and deployments

```sql
CREATE TABLE policy_evaluations (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id        uuid NOT NULL REFERENCES releases(id),
  environment_id    uuid REFERENCES environments(id),  -- NULL = initial eligibility gate
  policy_version_id uuid NOT NULL REFERENCES policy_versions(id),
  engine_version    text NOT NULL,
  outcome           policy_outcome NOT NULL,
  rule_results      jsonb NOT NULL,         -- one entry per rule: id, result, reason, evidence_id
  input_snapshot    jsonb NOT NULL,         -- exact facts used, so a verdict can be replayed
  evaluated_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, release_id)
);
CREATE INDEX policy_eval_release_idx ON policy_evaluations (release_id, evaluated_at DESC);
CREATE TRIGGER policy_evaluations_immutable BEFORE UPDATE OR DELETE ON policy_evaluations
  FOR EACH ROW EXECUTE FUNCTION reject_change();

CREATE TABLE deployments (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id           uuid NOT NULL,
  artifact_id          uuid NOT NULL,
  service_id           uuid NOT NULL,
  environment_id       uuid NOT NULL,
  kind                 deployment_kind NOT NULL DEFAULT 'promote',
  status               deployment_status NOT NULL DEFAULT 'pending_policy',
  policy_evaluation_id uuid,
  rollback_of_id       uuid REFERENCES deployments(id),
  rollback_target_id   uuid REFERENCES deployments(id), -- known-good, fixed before approval
  requested_by         uuid REFERENCES users(id),       -- NULL = requested by OP.see itself
  gitops_commit        text CHECK (gitops_commit ~ '^[0-9a-f]{40}$'),
  failure_reason       text,
  version              integer NOT NULL DEFAULT 1,
  created_at           timestamptz NOT NULL DEFAULT now(),
  started_at           timestamptz,
  finished_at          timestamptz,
  UNIQUE (id, artifact_id),
  FOREIGN KEY (release_id, artifact_id)            REFERENCES releases(id, artifact_id),
  FOREIGN KEY (artifact_id, service_id)            REFERENCES artifacts(id, service_id),
  FOREIGN KEY (service_id, environment_id)         REFERENCES service_environments(service_id, environment_id),
  FOREIGN KEY (policy_evaluation_id, release_id)   REFERENCES policy_evaluations(id, release_id),
  CHECK ((kind = 'rollback') = (rollback_of_id IS NOT NULL)),
  CHECK (status NOT IN ('awaiting_approval','queued','committing','syncing','verifying','succeeded')
         OR policy_evaluation_id IS NOT NULL),
  CHECK (status NOT IN ('syncing','verifying','succeeded') OR gitops_commit IS NOT NULL)
);
CREATE UNIQUE INDEX one_active_deployment_idx ON deployments (service_id, environment_id)
  WHERE status IN ('pending_policy','awaiting_approval','queued','committing','syncing','verifying');
CREATE INDEX deployments_known_good_idx ON deployments (service_id, environment_id, finished_at DESC)
  WHERE status = 'succeeded';
CREATE INDEX deployments_release_idx ON deployments (release_id);
```

### 4.6 State enforcement

```sql
CREATE TABLE release_transitions (
  from_status release_status, to_status release_status, PRIMARY KEY (from_status, to_status));
INSERT INTO release_transitions VALUES
  ('collecting_evidence','eligible'),('collecting_evidence','blocked'),
  ('collecting_evidence','evidence_failed'),('collecting_evidence','cancelled'),
  ('evidence_failed','collecting_evidence'),('evidence_failed','cancelled'),
  ('blocked','collecting_evidence'),('blocked','cancelled'),
  ('eligible','promoting'),('eligible','blocked'),('eligible','superseded'),('eligible','cancelled'),
  ('promoting','released'),('promoting','halted'),('promoting','blocked'),
  ('promoting','superseded'),('promoting','cancelled'),
  ('halted','promoting'),('halted','superseded'),('halted','cancelled'),
  ('released','rolled_back'),('released','superseded'),
  ('superseded','released');                 -- restored by a rollback

CREATE TABLE deployment_transitions (
  from_status deployment_status, to_status deployment_status, PRIMARY KEY (from_status, to_status));
INSERT INTO deployment_transitions VALUES
  ('pending_policy','awaiting_approval'),('pending_policy','queued'),
  ('pending_policy','rejected'),('pending_policy','cancelled'),
  ('awaiting_approval','queued'),('awaiting_approval','rejected'),
  ('awaiting_approval','expired'),('awaiting_approval','cancelled'),
  ('queued','committing'),('queued','cancelled'),
  ('committing','syncing'),('committing','failed'),
  ('syncing','verifying'),('syncing','failed'),
  ('verifying','succeeded'),('verifying','failed');

CREATE FUNCTION enforce_release_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.artifact_id <> OLD.artifact_id OR NEW.service_id <> OLD.service_id THEN
    RAISE EXCEPTION 'release identity is immutable' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status <> OLD.status AND NOT EXISTS (
      SELECT 1 FROM release_transitions
      WHERE from_status = OLD.status AND to_status = NEW.status) THEN
    RAISE EXCEPTION 'illegal release transition % -> %', OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  NEW.version := OLD.version + 1;
  NEW.updated_at := now();
  RETURN NEW;
END $$;
CREATE TRIGGER releases_transition BEFORE UPDATE ON releases
  FOR EACH ROW EXECUTE FUNCTION enforce_release_transition();

CREATE FUNCTION enforce_deployment_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.release_id, NEW.artifact_id, NEW.environment_id, NEW.kind)
     IS DISTINCT FROM (OLD.release_id, OLD.artifact_id, OLD.environment_id, OLD.kind) THEN
    RAISE EXCEPTION 'deployment identity is immutable' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status <> OLD.status THEN
    IF NOT EXISTS (SELECT 1 FROM deployment_transitions
                   WHERE from_status = OLD.status AND to_status = NEW.status) THEN
      RAISE EXCEPTION 'illegal deployment transition % -> %', OLD.status, NEW.status
        USING ERRCODE = 'check_violation';
    END IF;
    -- Nothing may be queued while an approval it needs is missing.
    IF NEW.status = 'queued' THEN
      IF EXISTS (SELECT 1 FROM policy_evaluations
                 WHERE id = NEW.policy_evaluation_id AND outcome = 'deny') THEN
        RAISE EXCEPTION 'policy outcome is deny' USING ERRCODE = 'check_violation';
      END IF;
      IF EXISTS (SELECT 1 FROM policy_evaluations
                 WHERE id = NEW.policy_evaluation_id AND outcome = 'require_approval')
         AND (NOT EXISTS (SELECT 1 FROM approval_requests
                          WHERE deployment_id = NEW.id
                            AND policy_evaluation_id = NEW.policy_evaluation_id)
              OR EXISTS (SELECT 1 FROM approval_requests
                         WHERE deployment_id = NEW.id
                           AND policy_evaluation_id = NEW.policy_evaluation_id
                           AND (status <> 'approved' OR expires_at <= now()
                                OR NOT EXISTS (SELECT 1 FROM approval_decisions d
                                               WHERE d.approval_request_id = approval_requests.id
                                                 AND d.decision = 'approve')))) THEN
        RAISE EXCEPTION 'required approvals are not in place' USING ERRCODE = 'check_violation';
      END IF;
    END IF;
  END IF;
  NEW.version := OLD.version + 1;
  RETURN NEW;
END $$;
CREATE TRIGGER deployments_transition BEFORE UPDATE ON deployments
  FOR EACH ROW EXECUTE FUNCTION enforce_deployment_transition();

-- Rows must start at the beginning, or an INSERT could skip every check above.
CREATE FUNCTION enforce_initial_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status::text <> TG_ARGV[0] THEN
    RAISE EXCEPTION '% must start as %', TG_TABLE_NAME, TG_ARGV[0] USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER releases_initial BEFORE INSERT ON releases
  FOR EACH ROW EXECUTE FUNCTION enforce_initial_status('collecting_evidence');
CREATE TRIGGER deployments_initial BEFORE INSERT ON deployments
  FOR EACH ROW EXECUTE FUNCTION enforce_initial_status('pending_policy');
```

The trigger is a safety net. The service layer performs the same checks first so it can return a useful error. If a future bug or a manual script tries to queue an unapproved deployment, the database refuses.

### 4.7 Approvals

```sql
CREATE TABLE approval_requests (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  deployment_id        uuid NOT NULL,
  artifact_id          uuid NOT NULL,       -- must match the deployment
  policy_evaluation_id uuid NOT NULL REFERENCES policy_evaluations(id),
  kind                 approval_kind NOT NULL,
  required_role        member_role NOT NULL,
  status               approval_status NOT NULL DEFAULT 'pending',
  requested_at         timestamptz NOT NULL DEFAULT now(),
  expires_at           timestamptz NOT NULL,
  resolved_at          timestamptz,
  UNIQUE (deployment_id, kind, policy_evaluation_id),
  FOREIGN KEY (deployment_id, artifact_id) REFERENCES deployments(id, artifact_id),
  CHECK (expires_at > requested_at),
  CHECK ((status = 'pending') = (resolved_at IS NULL))
);
CREATE INDEX approvals_pending_idx ON approval_requests (expires_at) WHERE status = 'pending';

CREATE TABLE approval_decisions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  approval_request_id uuid NOT NULL UNIQUE REFERENCES approval_requests(id),
  decided_by          uuid NOT NULL REFERENCES users(id),
  decision            text NOT NULL CHECK (decision IN ('approve','reject')),
  reason              text NOT NULL CHECK (length(btrim(reason)) >= 10),
  self_approval       boolean NOT NULL DEFAULT false,
  decided_at          timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER approval_decisions_immutable BEFORE UPDATE OR DELETE ON approval_decisions
  FOR EACH ROW EXECUTE FUNCTION reject_change();
```

### 4.8 Verification, incidents and notifications

```sql
CREATE TABLE health_checks (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  deployment_id uuid NOT NULL REFERENCES deployments(id),
  check_type    text NOT NULL CHECK (check_type IN ('argocd_health','running_digest','http','metric')),
  passed        boolean NOT NULL,
  observed      jsonb NOT NULL,
  checked_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX health_checks_deployment_idx ON health_checks (deployment_id, checked_at);

CREATE TABLE incidents (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id     uuid NOT NULL REFERENCES services(id),
  environment_id uuid REFERENCES environments(id),
  deployment_id  uuid REFERENCES deployments(id),
  kind           text NOT NULL CHECK (kind IN
                   ('deployment_failed','verification_failed','rollback_failed','unmanaged_change')),
  severity       text NOT NULL CHECK (severity IN ('low','medium','high','critical')),
  summary        text NOT NULL,
  opened_at      timestamptz NOT NULL DEFAULT now(),
  acknowledged_at timestamptz,
  resolved_at    timestamptz,
  resolution     text
);
CREATE INDEX incidents_open_idx ON incidents (opened_at DESC) WHERE resolved_at IS NULL;

CREATE TABLE notifications (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  event_type   text NOT NULL,
  dedupe_key   text NOT NULL UNIQUE,
  payload      jsonb NOT NULL,
  attempts     integer NOT NULL DEFAULT 0,
  created_at   timestamptz NOT NULL DEFAULT now(),
  delivered_at timestamptz,                 -- n8n accepted the request
  receipt      jsonb                        -- n8n reported the message as sent
);
```

### 4.9 Sessions, access tokens and idempotency

```sql
CREATE TABLE user_sessions (
  id_sha256       text PRIMARY KEY,         -- hash of the random cookie value
  user_id         uuid NOT NULL REFERENCES users(id),
  csrf_token      text NOT NULL,
  authenticated_at timestamptz NOT NULL DEFAULT now(), -- production decisions need a recent sign-in
  expires_at      timestamptz NOT NULL,
  revoked_at      timestamptz
);
CREATE INDEX user_sessions_user_idx ON user_sessions (user_id) WHERE revoked_at IS NULL;

CREATE TABLE api_tokens (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name         text NOT NULL UNIQUE,
  token_sha256 text NOT NULL UNIQUE,        -- 256-bit random token; the raw value is shown once
  scopes       text[] NOT NULL,
  created_by   uuid NOT NULL REFERENCES users(id),
  expires_at   timestamptz NOT NULL,
  revoked_at   timestamptz
);

CREATE TABLE idempotency_keys (
  principal     text NOT NULL,
  key           text NOT NULL,
  request_sha256 text NOT NULL,             -- same key with a different body is an error
  response_status integer,
  response_body jsonb,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (principal, key)
);
```

### 4.10 Audit trail

```sql
CREATE TABLE audit_events (
  seq            bigint PRIMARY KEY,
  occurred_at    timestamptz NOT NULL,
  actor_type     text NOT NULL CHECK (actor_type IN ('user','system','token','github')),
  actor_id       text NOT NULL,
  action         text NOT NULL,             -- e.g. release.created, approval.decided
  entity_type    text NOT NULL,
  entity_id      uuid NOT NULL,
  correlation_id uuid NOT NULL,
  data           jsonb NOT NULL DEFAULT '{}',
  prev_hash      text NOT NULL,
  hash           text NOT NULL UNIQUE
);
CREATE INDEX audit_entity_idx      ON audit_events (entity_type, entity_id, seq);
CREATE INDEX audit_correlation_idx ON audit_events (correlation_id, seq);

CREATE FUNCTION audit_row_hash(e audit_events) RETURNS text LANGUAGE sql STABLE AS $$
  SELECT encode(sha256(convert_to(jsonb_build_array(
    e.seq, extract(epoch FROM e.occurred_at), e.actor_type, e.actor_id, e.action,
    e.entity_type, e.entity_id, e.correlation_id, e.data, e.prev_hash)::text, 'UTF8')), 'hex')
$$;

CREATE FUNCTION audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_row audit_events;
BEGIN
  PERFORM pg_advisory_xact_lock(727001);    -- one writer at a time keeps the chain linear
  SELECT * INTO last_row FROM audit_events ORDER BY seq DESC LIMIT 1;
  NEW.seq         := coalesce(last_row.seq, 0) + 1;
  NEW.prev_hash   := coalesce(last_row.hash, repeat('0', 64));
  NEW.occurred_at := clock_timestamp();
  NEW.hash        := audit_row_hash(NEW);
  RETURN NEW;
END $$;
CREATE TRIGGER audit_chain_insert BEFORE INSERT ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_chain();
CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION reject_change();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_events
  FOR EACH STATEMENT EXECUTE FUNCTION reject_change();

-- Returns the first broken sequence number, or no rows if the chain is intact.
CREATE FUNCTION audit_verify() RETURNS TABLE (broken_seq bigint) LANGUAGE sql STABLE AS $$
  SELECT seq FROM (
    SELECT a.seq, a.hash, a.prev_hash, audit_row_hash(a) AS expected,
           lag(a.hash) OVER (ORDER BY a.seq) AS before,
           lag(a.seq)  OVER (ORDER BY a.seq) AS before_seq
    FROM audit_events a) t
  WHERE hash <> expected
     OR prev_hash <> coalesce(before, repeat('0', 64))
     OR seq <> coalesce(before_seq, 0) + 1
  ORDER BY seq LIMIT 1
$$;
```

**What the hash chain proves, and what it does not.** It detects edits, deletions from the middle and reordering. Someone with full database ownership could rebuild the whole chain or cut rows off the end. To make that visible, OP.see writes the latest audit hash into every GitOps commit message (`Opsee-Audit-Head`), so Git holds an outside copy.

The advisory lock is held until the transaction ends, so audited transactions run one at a time. That is acceptable at our volume (tens of releases a day) and means transactions must never include network calls.

### 4.11 Roles

```sql
-- opsee_owner runs migrations. opsee_app is what the API and worker use.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'opsee_app') THEN
    CREATE ROLE opsee_app NOLOGIN;
  END IF;
END $$;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO opsee_app;
GRANT DELETE ON idempotency_keys, user_sessions TO opsee_app;
REVOKE UPDATE ON audit_events, evidence, approval_decisions, policy_evaluations,
                 policy_versions, artifacts FROM opsee_app;
REVOKE INSERT, UPDATE ON release_transitions, deployment_transitions FROM opsee_app;
```

## 5. Transaction patterns

**State change.** In one transaction: lock the release row (`SELECT ... FOR UPDATE`), check the version, update the status, insert the audit event and enqueue the follow-up job. All of it commits or none of it does.

**External calls.** A worker never holds a transaction open while calling GitHub, Argo CD or n8n. It reads, commits, calls, then opens a new transaction to record the result. Each external call is therefore safe to repeat; see the failure table in [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md).

**Known-good lookup.** The rollback target is the newest `succeeded` deployment for that service and environment with a different artifact. It is chosen before approval and stored in `rollback_target_id`, so the approver sees it.

## 6. Job queue tables

Procrastinate creates and migrates its own tables (`procrastinate_jobs` and related) in the same database. OP.see does not write to them directly.

## 7. Retention

| Data | Kept for | Reason |
|---|---|---|
| `audit_events`, `approval_decisions`, `policy_evaluations` | Indefinitely | They are the record |
| `evidence.summary` | Indefinitely | Needed to replay a verdict |
| `evidence.report_gzip` | Indefinitely in v1 | The table is immutable; revisit if the database passes 500 MB |
| `webhook_deliveries.payload` | 30 days, then set to null | Contains commit author details; the row stays for deduplication |
| `idempotency_keys` | 24 hours | Only needed for client retries |
| `user_sessions` | 7 days after expiry | Short period for investigation; sign-ins are also audited |

**Size estimate.** Assuming about 200 KB of compressed reports per release and 1,000 releases, evidence uses about 200 MB. That fits the 1 GB per project on Neon's free plan if we ever use the fallback host. Phase 2 must measure the real report size.

## 8. Backup

`pg_dump` runs daily in local use, with the last seven kept. A restore test is part of the Phase 8 definition of done, because an untested backup is not a backup.
