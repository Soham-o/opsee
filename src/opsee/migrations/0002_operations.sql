-- Facts the running system needs in addition to the reference schema.
ALTER TABLE deployments ADD COLUMN sync_deadline  timestamptz;
ALTER TABLE deployments ADD COLUMN healthy_since  timestamptz;
ALTER TABLE deployments ADD COLUMN evidence_retry integer NOT NULL DEFAULT 0;
ALTER TABLE releases    ADD COLUMN evidence_retry integer NOT NULL DEFAULT 0;
ALTER TABLE notifications ADD COLUMN gave_up_at timestamptz;
ALTER TABLE notifications ADD COLUMN last_error text;

-- One open drift incident per service and environment, however often it is noticed.
CREATE UNIQUE INDEX one_open_drift_idx ON incidents (service_id, environment_id)
  WHERE kind = 'unmanaged_change' AND resolved_at IS NULL;

-- Sign-in attempts in progress. The verifier never leaves the server.
CREATE TABLE login_attempts (
  state_sha256  text PRIMARY KEY,
  code_verifier text NOT NULL,
  return_to     text NOT NULL DEFAULT '/',
  expires_at    timestamptz NOT NULL
);
GRANT SELECT, INSERT, DELETE ON login_attempts TO opsee_app;

CREATE FUNCTION environment_id(p_slug text) RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT id FROM environments WHERE slug = p_slug $$;

-- Memberships and dependencies are replaced as a whole; the audit trail keeps what they were.
GRANT DELETE ON team_memberships, service_dependencies TO opsee_app;
