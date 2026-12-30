#!/usr/bin/env python3
"""Load the schema from docs/DATABASE_DESIGN.md into a throwaway database and probe its guarantees.

Connection: standard PGHOST / PGPORT / PGUSER / PGPASSWORD variables, as a superuser.
The database `opsee_check` is dropped and recreated. Exit code 1 if any probe misbehaves.
"""

import pathlib, re, sys, uuid
import psycopg

ROOT = pathlib.Path(__file__).resolve().parents[2]
DB = "opsee_check"
u = lambda n: str(uuid.UUID(int=n))
NEG = POS = BAD = 0


def connect(db=DB):
    return psycopg.connect(dbname=db, autocommit=True)


def run(sql, role=None):
    with connect() as c:
        if role:
            c.execute(f"SET ROLE {role}")
        return c.execute(sql)


def refused(name, sql, role=None, why=""):
    """`why` must appear in the error, so a probe cannot pass for an unrelated reason."""
    global NEG, BAD
    try:
        run(sql, role)
    except psycopg.Error as e:
        if why not in str(e):
            BAD += 1
            print(f"  !! REFUSED FOR THE WRONG REASON   {name}: {str(e).splitlines()[0]}")
            return
        NEG += 1
        print(f"  refused   {name}  <- {str(e).splitlines()[0][:95]}")
    else:
        BAD += 1
        print(f"  !! WRONGLY ALLOWED   {name}")


def allowed(name, sql, role=None):
    global POS, BAD
    try:
        run(sql, role)
        POS += 1
        print(f"  accepted  {name}")
    except psycopg.Error as e:
        BAD += 1
        print(f"  !! WRONGLY REFUSED   {name}: {str(e).splitlines()[0]}")


def reset():
    with connect("postgres") as c:
        c.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {DB}")
    doc = (ROOT / "docs/DATABASE_DESIGN.md").read_text(encoding="utf-8")
    run("\n".join(re.findall(r"```sql\n(.*?)```", doc, re.S)))
    with connect() as c:
        n = c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
        print("PostgreSQL", c.info.server_version, "| schema loaded:", n, "tables")


TAMPER = 0


def section(title):
    print(f"\n{title}")


def probes():
    """Seed synthetic data, then walk one release through failure, blocked rollback and recovery."""
    names = """team author manager outsider admin svc svc2 staging prod polstd poldemo run
               a1 a2 a3 b1 r1 r2 r3 s1 d1 d2 d3 x1 st1 e1 e2 e3 rq2 rq1 rq3""".split()
    n = {k: u(i) for i, k in enumerate(names, 1)}
    f = lambda q, **k: q.format(**n, **k)
    std = '{{"release_policy": {{"allow_self_approval": false}}}}'
    demo = '{{"demonstration": true, "release_policy": {{"allow_self_approval": true}}}}'
    run(
        f(
            """
    INSERT INTO teams(id,slug,name) VALUES ('{team}','core','Core');
    INSERT INTO users(id,github_user_id,github_login,is_platform_admin) VALUES
      ('{author}',1,'synthetic-author',false),('{manager}',2,'synthetic-manager',false),
      ('{outsider}',3,'synthetic-outsider',false),('{admin}',4,'synthetic-admin',true);
    INSERT INTO team_memberships VALUES ('{team}','{author}','developer'),('{team}','{author}','release_manager'),
      ('{team}','{manager}','release_manager');
    INSERT INTO services(id,slug,team_id,github_repo_id,repo_full_name,image_repository,runtime,trusted_workflow) VALUES
      ('{svc}','orders','{team}',9,'o/orders','ghcr.io/o/orders','python','w'),
      ('{svc2}','payments','{team}',10,'o/payments','ghcr.io/o/payments','python','w');
    INSERT INTO environments VALUES ('{staging}','staging',2,false),('{prod}','prod-sim',3,true);
    INSERT INTO policy_versions(id,name,version,content_sha256,document,created_by) VALUES
      ('{polstd}','standard',1,repeat('a',64),'"""
            + std
            + """','{admin}'),
      ('{poldemo}','demo',1,repeat('b',64),'"""
            + demo
            + """','{admin}');
    INSERT INTO service_environments VALUES
      ('{svc}','{staging}','{polstd}','p1','app1','http://x',false),('{svc}','{prod}','{polstd}','p2','app2','http://x',false),
      ('{svc2}','{prod}','{polstd}','p3','app3','http://x',false);
    INSERT INTO pipeline_runs(id,service_id,github_run_id,run_attempt,workflow_path,event,head_sha,status)
      VALUES ('{run}','{svc}',1,1,'w','push',repeat('b',40),'completed');
    INSERT INTO artifacts(id,service_id,pipeline_run_id,image_repository,digest,source_sha) VALUES
      ('{a1}','{svc}','{run}','x','sha256:'||repeat('1',64),repeat('b',40)),
      ('{a2}','{svc}','{run}','x','sha256:'||repeat('2',64),repeat('b',40)),
      ('{a3}','{svc}','{run}','x','sha256:'||repeat('3',64),repeat('b',40)),
      ('{b1}','{svc2}','{run}','x','sha256:'||repeat('4',64),repeat('b',40));
    INSERT INTO releases(id,service_id,artifact_id,number,author_github_id) VALUES
      ('{r1}','{svc}','{a1}',1,1),('{r2}','{svc}','{a2}',2,1),('{r3}','{svc}','{a3}',3,1),('{s1}','{svc2}','{b1}',1,1);
    INSERT INTO audit_events(actor_type,actor_id,action,entity_type,entity_id,correlation_id)
      SELECT 'system','x','t','release',gen_random_uuid(),gen_random_uuid() FROM generate_series(1,5);
    """
        )
    )

    def verdict(rel, env, gate="deploy", outcome="allow", pol="polstd"):
        eid = str(uuid.uuid4())
        run(f"""INSERT INTO policy_evaluations(id,release_id,environment_id,gate,policy_version_id,engine_version,outcome,rule_results,input_snapshot)
          VALUES ('{eid}','{n[rel]}',{"NULL" if env is None else "'" + n[env] + "'"},'{gate}','{n[pol]}','1','{outcome}','[]','{{}}')""")
        return eid

    def deploy_sql(did, rel, art, env, ev=None, svc="svc", kind="promote", of=None, target=None, by=None, status="pending_policy"):
        q = lambda v: "NULL" if v is None else f"'{v}'"
        return f"""INSERT INTO deployments(id,release_id,artifact_id,service_id,environment_id,policy_evaluation_id,kind,rollback_of_id,rollback_target_id,requested_by,status)
          VALUES ('{did}','{n[rel]}','{n[art]}','{n[svc]}','{n[env]}',{q(ev)},'{kind}',{q(of)},{q(target)},{q(by)},'{status}')"""

    st = lambda did, s, extra="": f"UPDATE deployments SET status='{s}'{extra} WHERE id='{did}'"

    def request(rid, did, art, ev, kind="production_promotion", role="release_manager"):
        return f"""INSERT INTO approval_requests(id,deployment_id,artifact_id,policy_evaluation_id,kind,required_role,expires_at)
          VALUES ('{rid}','{did}','{n[art]}','{ev}','{kind}','{role}',now()+interval '1 day')"""

    def decide(rid, who, decision="approve", reason="checked staging results", claim="false"):
        return f"INSERT INTO approval_decisions(approval_request_id,decided_by,decision,reason,self_approval) VALUES ('{rid}','{n[who]}','{decision}','{reason}',{claim})"

    close = lambda rid, s="approved": f"UPDATE approval_requests SET status='{s}',resolved_at=now() WHERE id='{rid}'"

    def finish(did, final):
        for s in ("committing", "syncing", "verifying", final):
            run(st(did, s, ",gitops_commit=repeat('c',40)" if s == "syncing" else ""))

    def scan(art, critical, status="verified"):
        run(f"""INSERT INTO evidence(artifact_id,kind,status,verified_by,tool_version,summary,report_sha256,collected_at)
          VALUES ('{n[art]}','vulnerability_scan','{status}','opsee-trivy','x','{{"critical": {critical}}}',repeat('d',64),clock_timestamp())""")

    section("States and approvals")
    d1 = n["d1"]
    refused("release jumps to released", f("UPDATE releases SET status='released' WHERE id='{r1}'"))
    refused(
        "insert release already released",
        f("INSERT INTO releases(service_id,artifact_id,number,author_github_id,status) VALUES ('{svc}','{a1}',9,1,'released')"),
    )
    e1 = verdict("r1", "prod", outcome="require_approval")
    refused("insert deployment already queued", deploy_sql(d1, "r1", "a1", "prod", e1, status="queued"))
    allowed("create production deployment", deploy_sql(d1, "r1", "a1", "prod", e1, by=n["author"]))
    refused("second active deployment", deploy_sql(n["x1"], "r2", "a2", "prod"), why="one_active_deployment_idx")
    refused("queue with no approval request", st(d1, "queued"))
    allowed("move to awaiting_approval", st(d1, "awaiting_approval"))
    refused(
        "approval that starts approved",
        request(n["rq1"], d1, "a1", e1)
        .replace("expires_at)", "expires_at,status,resolved_at)")
        .replace("interval '1 day')", "interval '1 day','approved',now())"),
    )
    refused("production approval asked of the wrong role", request(n["rq1"], d1, "a1", e1, role="viewer"))
    refused("approval for a different artifact", request(n["rq1"], d1, "a2", e1), why="foreign key")
    allowed("raise approval request", request(n["rq1"], d1, "a1", e1))
    refused("queue while approval is pending", st(d1, "queued"))
    refused("mark approved with no decision", close(n["rq1"]))
    refused("decision with a meaningless reason", decide(n["rq1"], "manager", reason="ok"))
    refused("decision by a user outside the team", decide(n["rq1"], "outsider"))
    refused("decision by a platform administrator without a team role", decide(n["rq1"], "admin"), why="lacks team role")
    refused("self-approval by the author under the standard policy", decide(n["rq1"], "author"), why="self-approval")
    allowed("decision by an independent release manager", decide(n["rq1"], "manager"))
    refused("second decision on the same request", decide(n["rq1"], "manager", "reject"))
    refused("extend an approval's expiry", f"UPDATE approval_requests SET expires_at=now()+interval '9 days' WHERE id='{n['rq1']}'")
    allowed("mark approved", close(n["rq1"]))
    allowed("queue after approval", st(d1, "queued"))
    allowed("start committing", st(d1, "committing"))
    refused("syncing without a commit SHA", st(d1, "syncing"))
    run(st(d1, "syncing", ",gitops_commit=repeat('c',40)"))
    run(st(d1, "verifying"))
    run(st(d1, "succeeded"))

    section("Verdicts belong to one gate and environment")
    x = str(uuid.uuid4())
    run(deploy_sql(x, "r2", "a2", "prod", verdict("r2", None, "eligibility")))
    refused("queue production using the eligibility verdict", st(x, "queued"), why="different gate")
    run(f"UPDATE deployments SET policy_evaluation_id='{verdict('r2', 'staging')}' WHERE id='{x}'")
    refused("queue production using the staging verdict", st(x, "queued"), why="different gate")
    run(f"UPDATE deployments SET policy_evaluation_id='{verdict('r2', 'prod')}' WHERE id='{x}'")
    refused("queue production without approval when policy says allow", st(x, "queued"), why="production approval")
    run(f"UPDATE deployments SET policy_evaluation_id='{verdict('r2', 'prod', outcome='deny')}' WHERE id='{x}'")
    refused("queue a denied deployment", st(x, "queued"), why="deny")
    run(st(x, "cancelled"))

    section("Rollback targets")
    sid, bid = str(uuid.uuid4()), str(uuid.uuid4())  # staging success; other service in production
    run(deploy_sql(sid, "r1", "a1", "staging", verdict("r1", "staging")))
    run(st(sid, "queued"))
    finish(sid, "succeeded")
    d2 = n["d2"]
    refused("target from another environment", deploy_sql(d2, "r2", "a2", "prod", target=sid), why="rollback_target_id")
    eb, rq = verdict("s1", "prod", outcome="require_approval"), str(uuid.uuid4())
    run(deploy_sql(bid, "s1", "b1", "prod", eb, svc="svc2"))
    run(request(rq, bid, "b1", eb))
    run(decide(rq, "manager"))
    run(close(rq))
    run(st(bid, "queued"))
    finish(bid, "succeeded")
    refused("target from another service", deploy_sql(d2, "r2", "a2", "prod", target=bid), why="rollback_target_id")
    refused("target that was cancelled, never succeeded", deploy_sql(d2, "r3", "a3", "prod", target=x), why="never succeeded")
    refused("target with the same artifact", deploy_sql(d2, "r1", "a1", "prod", target=d1), why="same artifact")
    e2 = verdict("r2", "prod", outcome="require_approval", pol="poldemo")
    allowed("promotion with a valid known-good target", deploy_sql(d2, "r2", "a2", "prod", e2, target=d1, by=n["author"]))
    run(st(d2, "awaiting_approval"))
    run(request(n["rq2"], d2, "a2", e2))
    refused(
        "change the target after policy has run",
        f"UPDATE deployments SET rollback_target_id=NULL WHERE id='{d2}'",
        why="fixed once",
    )
    allowed("self-approval under a demonstration policy", decide(n["rq2"], "author", claim="false"))
    with connect() as c:
        flag = c.execute(f"SELECT self_approval FROM approval_decisions WHERE approval_request_id='{n['rq2']}'").fetchone()[0]
    expect("self-approval is flagged although the caller sent false", flag is True)
    run(close(n["rq2"]))
    run(st(d2, "queued"))
    finish(d2, "failed")

    section("Rollback and critical vulnerabilities")
    rb = str(uuid.uuid4())
    refused("rollback without a target", deploy_sql(rb, "r1", "a1", "prod", kind="rollback", of=d2))
    refused(
        "rollback that deploys something other than its target",
        deploy_sql(rb, "r3", "a3", "prod", kind="rollback", of=d2, target=d1),
    )
    er = verdict("r1", "prod", "rollback")
    allowed("automatic rollback to the approved target", deploy_sql(rb, "r1", "a1", "prod", er, kind="rollback", of=d2, target=d1))
    refused("queue rollback when the target was never scanned", st(rb, "queued"), why="vulnerability scan")
    scan("a1", 1)
    refused("queue rollback when the target has a critical vulnerability", st(rb, "queued"), why="vulnerability scan")
    allowed("reject the unsafe rollback", st(rb, "rejected"))
    inc = str(uuid.uuid4())
    base = f"INSERT INTO incidents(id,service_id,environment_id,deployment_id,kind,severity,summary,reason_code) VALUES ('{inc}','{n['svc']}','{n['prod']}','{rb}','rollback_blocked',"
    refused("blocked rollback recorded as a minor incident", base + "'low','x','critical_vulnerability')")
    refused("blocked rollback without a reason", base + "'critical','x',NULL)")
    allowed("open critical incident with a reason", base + "'critical','x','critical_vulnerability')")
    resolve = f"UPDATE incidents SET resolved_at=now(),resolution='done' WHERE id='{inc}'"
    refused("close it with no recovery decision", resolve, why="recovery decision")
    refused(
        "downgrade it to avoid the decision",
        f"UPDATE incidents SET kind='deployment_failed',reason_code=NULL,severity='low' WHERE id='{inc}'",
    )
    rec = lambda who, dec, tgt="NULL": (
        f"INSERT INTO recovery_decisions(incident_id,decision,target_deployment_id,decided_by,reason) VALUES ('{inc}','{dec}',{tgt},'{n[who]}','reviewed with the team')"
    )
    refused("recovery decision by a platform administrator without a team role", rec("admin", "fix_forward"))
    refused(
        "recovery target from another environment",
        rec("manager", "older_safe_version", f"'{sid}'"),
        why="never succeeded for this service",
    )
    allowed("decide to hold while investigating", rec("manager", "hold"))
    refused("close it while on hold", resolve, why="recovery decision")
    allowed("decide to fix forward", rec("manager", "fix_forward"))
    allowed("close it after a real decision", resolve)
    scan("a1", 0)
    rb2 = str(uuid.uuid4())
    run(deploy_sql(rb2, "r1", "a1", "prod", verdict("r1", "prod", "rollback"), kind="rollback", of=d2, target=d1))
    allowed("queue rollback once a newer scan is clean", st(rb2, "queued"))
    finish(rb2, "succeeded")
    refused(
        "automatic rollback to a target nobody approved",
        deploy_sql(str(uuid.uuid4()), "r1", "a1", "prod", kind="rollback", of=d2, target=rb2),
        why="shown at approval",
    )

    section("Records and permissions")
    refused(
        "trust a workflow by tag instead of commit",
        f("INSERT INTO trusted_workflow_versions(workflow_path,commit_sha,approved_by) VALUES ('w','v1','{admin}')"),
        why="commit_sha",
    )
    refused(
        "duplicate digest",
        "INSERT INTO artifacts(service_id,pipeline_run_id,image_repository,digest,source_sha) SELECT service_id,pipeline_run_id,image_repository,digest,source_sha FROM artifacts",
    )
    refused("edit an audit event", "UPDATE audit_events SET action='z' WHERE seq=2")
    refused("truncate the audit trail", "TRUNCATE audit_events")
    refused("application role edits audit", "UPDATE audit_events SET action='z'", "opsee_app")
    refused("application role adds a transition", "INSERT INTO release_transitions VALUES ('blocked','released')", "opsee_app")
    refused("application role edits evidence", "UPDATE evidence SET status='verified'", "opsee_app")
    allowed(
        "application role appends to audit",
        "INSERT INTO audit_events(actor_type,actor_id,action,entity_type,entity_id,correlation_id) VALUES ('system','x','t','release',gen_random_uuid(),gen_random_uuid())",
        "opsee_app",
    )
    tamper()


def expect(name, ok):
    global POS, BAD
    print(f"  {'accepted ' if ok else '!! WRONG '} {name}")
    if ok:
        POS += 1
    else:
        BAD += 1


def tamper():
    global TAMPER, BAD
    with connect() as c:
        ok = c.execute("SELECT * FROM audit_verify()").fetchall() == []
        c.execute("ALTER TABLE audit_events DISABLE TRIGGER audit_immutable")
        c.execute("UPDATE audit_events SET action='tampered' WHERE seq=3")
        found = c.execute("SELECT * FROM audit_verify()").fetchall()
    print(f"  tamper    intact chain verifies: {ok}; altered row 3 reported as: {found}")
    TAMPER = int(ok) + int(found == [(3,)])
    BAD += 2 - TAMPER


def main():
    reset()
    probes()
    print(f"\nRESULT negative={NEG} positive={POS} tamper={TAMPER} wrong={BAD}")
    sys.exit(1 if BAD else 0)


if __name__ == "__main__":
    main()
