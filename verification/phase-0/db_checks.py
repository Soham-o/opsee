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


def refused(name, sql, role=None):
    global NEG, BAD
    try:
        run(sql, role)
    except psycopg.Error as e:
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


def probes():
    global TAMPER, BAD
    team, user, svc, env, pol, run_, art, rel, ev, dep, apr = (u(i) for i in range(1, 12))
    run(f"""
    INSERT INTO teams(id,slug,name) VALUES ('{team}','core','Core');
    INSERT INTO users(id,github_user_id,github_login) VALUES ('{user}',1,'synthetic-user');
    INSERT INTO services(id,slug,team_id,github_repo_id,repo_full_name,image_repository,runtime,trusted_workflow)
      VALUES ('{svc}','orders','{team}',9,'o/r','ghcr.io/o/r','python','w');
    INSERT INTO environments(id,slug,rank,is_production) VALUES ('{env}','prod-sim',3,true);
    INSERT INTO policy_versions(id,name,version,content_sha256,document,created_by)
      VALUES ('{pol}','std',1,repeat('a',64),'{{}}','{user}');
    INSERT INTO service_environments VALUES ('{svc}','{env}','{pol}','p','app','http://x',false);
    INSERT INTO pipeline_runs(id,service_id,github_run_id,run_attempt,workflow_path,event,head_sha,status)
      VALUES ('{run_}','{svc}',1,1,'w','push',repeat('b',40),'completed');
    INSERT INTO artifacts(id,service_id,pipeline_run_id,image_repository,digest,source_sha)
      VALUES ('{art}','{svc}','{run_}','x','sha256:'||repeat('c',64),repeat('b',40));
    INSERT INTO releases(id,service_id,artifact_id,number,author_github_id) VALUES ('{rel}','{svc}','{art}',1,1);
    INSERT INTO policy_evaluations(id,release_id,environment_id,policy_version_id,engine_version,outcome,rule_results,input_snapshot)
      VALUES ('{ev}','{rel}','{env}','{pol}','1','require_approval','[]','{{}}');
    INSERT INTO deployments(id,release_id,artifact_id,service_id,environment_id,policy_evaluation_id)
      VALUES ('{dep}','{rel}','{art}','{svc}','{env}','{ev}');
    INSERT INTO audit_events(actor_type,actor_id,action,entity_type,entity_id,correlation_id)
      SELECT 'system','x','t','release',gen_random_uuid(),gen_random_uuid() FROM generate_series(1,5);
    """)
    to = lambda s: f"UPDATE deployments SET status='{s}' WHERE id='{dep}'"
    refused("release jumps to released", f"UPDATE releases SET status='released' WHERE id='{rel}'")
    refused("queue with no approval request", to("queued"))
    allowed("move to awaiting_approval", to("awaiting_approval"))
    refused("queue from awaiting_approval, none requested", to("queued"))
    allowed("raise approval request", f"""INSERT INTO approval_requests(id,deployment_id,artifact_id,policy_evaluation_id,kind,required_role,expires_at)
      VALUES ('{apr}','{dep}','{art}','{ev}','production_promotion','release_manager',now()+interval '1 day')""")
    refused("queue while approval is pending", to("queued"))
    allowed("mark approved without a decision row", f"UPDATE approval_requests SET status='approved',resolved_at=now() WHERE id='{apr}'")
    refused("queue when no decision is recorded", to("queued"))
    dec = "INSERT INTO approval_decisions(approval_request_id,decided_by,decision,reason) VALUES ('%s','%s','approve','%s')"
    refused("decision with a meaningless reason", dec % (apr, user, "ok"))
    allowed("record decision", dec % (apr, user, "checked staging results"))
    refused("insert deployment already queued", f"""INSERT INTO deployments(release_id,artifact_id,service_id,environment_id,policy_evaluation_id,status)
      SELECT release_id,artifact_id,service_id,environment_id,policy_evaluation_id,'queued' FROM deployments""")
    refused("insert release already released", "INSERT INTO releases(service_id,artifact_id,number,author_github_id,status) SELECT service_id,artifact_id,2,1,'released' FROM releases")
    refused("second active deployment", "INSERT INTO deployments(release_id,artifact_id,service_id,environment_id) SELECT release_id,artifact_id,service_id,environment_id FROM deployments")
    allowed("queue after approval", to("queued"))
    allowed("start committing", to("committing"))
    refused("syncing without a commit SHA", to("syncing"))
    refused("duplicate digest", "INSERT INTO artifacts(service_id,pipeline_run_id,image_repository,digest,source_sha) SELECT service_id,pipeline_run_id,image_repository,digest,source_sha FROM artifacts")
    refused("edit an audit event", "UPDATE audit_events SET action='z' WHERE seq=2")
    refused("truncate the audit trail", "TRUNCATE audit_events")
    refused("application role edits audit", "UPDATE audit_events SET action='z'", "opsee_app")
    refused("application role adds a transition", "INSERT INTO release_transitions VALUES ('blocked','released')", "opsee_app")
    refused("application role edits evidence", "UPDATE evidence SET status='verified'", "opsee_app")
    allowed("application role appends to audit", "INSERT INTO audit_events(actor_type,actor_id,action,entity_type,entity_id,correlation_id) VALUES ('system','x','t','release',gen_random_uuid(),gen_random_uuid())", "opsee_app")
    tamper()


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
