import { useState } from "react";
import { useLoad, type Approval, type ApprovalDetail, type Event, type Incident, type Page, type Release, type ReleaseDetail } from "./api";
import { Act, Go, Line, Rules, SelfApproval, short, Status, Trouble, when, words } from "./parts";

const Loading = ({ on }: { on: boolean }) => (on ? <p className="text-quiet">Loading…</p> : null);

export function Releases() {
  const [service, setService] = useState("");
  const { data, problem } = useLoad<Page<Release>>(`/releases${service ? `?service=${encodeURIComponent(service)}` : ""}`);
  const services = useLoad<Page<{ slug: string }>>("/services", 60000);
  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4 mb-5">
        <h1>Releases</h1>
        <label>Service <select className="field w-auto ml-2" value={service} onChange={(e) => setService(e.target.value)}>
          <option value="">All</option>{services.data?.items.map((s) => <option key={s.slug}>{s.slug}</option>)}
        </select></label>
      </header>
      <Trouble problem={problem} /><Loading on={!data && !problem} />
      {data?.items.length === 0 && <p className="sheet">No releases yet. A release appears here when a trusted build on the release branch publishes an image.</p>}
      {!!data?.items.length && (
        <div className="sheet overflow-x-auto" tabIndex={0} role="region" aria-label="Releases">
          <table className="rows">
            <thead><tr><th>Release</th><th>Status</th><th>Image</th><th>Created</th></tr></thead>
            <tbody>{data.items.map((r) => (
              <tr key={r.id}>
                <td><Go to={`/releases/${r.id}`} className="font-bold">{r.service} {r.number}</Go></td>
                <td><Status value={r.status} />{r.status_reason && <span className="block text-quiet max-w-md">{r.status_reason}</span>}</td>
                <td className="font-mono">{short(r.digest)}</td><td className="whitespace-nowrap">{when(r.created_at)}</td>
              </tr>))}</tbody>
          </table>
        </div>)}
    </>
  );
}

export function ReleasePage({ id }: { id: string }) {
  const { data: r, problem, load } = useLoad<ReleaseDetail>(`/releases/${id}`, 3000);
  const timeline = useLoad<Page<Event>>(`/releases/${id}/timeline`);
  if (!r) return <><Trouble problem={problem} /><Loading on={!problem} /></>;
  const manager = r.my_roles.includes("release_manager");
  const developer = manager || r.my_roles.includes("developer");
  const busy = r.deployments.find((d) => !d.finished_at);
  const passed = new Set(r.deployments.filter((d) => d.status === "succeeded").map((d) => d.environment));
  const next = r.environments.find((e) => !passed.has(e.slug));
  const waiting = r.approvals.filter((a) => a.status === "pending");
  const verdict = r.evaluations[0];
  const newest = r.deployments.find((d) => d.is_production && d.status === "succeeded");
  return (
    <>
      <Trouble problem={problem} />
      <header className="mb-5 flex flex-wrap items-baseline gap-x-5"><h1>{r.service} {r.number}</h1><Status value={r.status} /></header>
      {r.status_reason && <p className="mb-4">{r.status_reason}</p>}
      {r.approvals.some((a) => a.self_approval) && <div className="mb-4"><SelfApproval /></div>}
      <section className="sheet mb-6">
        <Line release={r} />
        <div className="flex flex-wrap gap-3 mt-7">
          {waiting.map((a) => <Go key={a.id} to={`/approvals/${a.id}`} className="do no-underline text-sheet">Review {words(a.kind)}</Go>)}
          {next && !busy && ["eligible", "promoting"].includes(r.status) && (next.is_production ? manager : developer) &&
            <Act kind="do" field={null} label={`Deploy to ${next.slug}`} path={`/releases/${id}/deployments`} body={{ environment: next.slug }} done={load} />}
          {r.status === "halted" && manager && <Act kind="do" label="Resume" path={`/releases/${id}/resume`} done={load} ask="What has changed since it failed?" />}
          {["blocked", "evidence_failed"].includes(r.status) && developer && <Act field={null} label="Collect evidence again" path={`/releases/${id}/evidence/refresh`} done={load} />}
          {newest && r.status === "released" && manager && <Act kind="stop" label="Roll back" path={`/deployments/${newest.id}/rollback`} done={load} ask="Why does production have to go back?" />}
          {["eligible", "promoting", "halted", "blocked"].includes(r.status) && manager && <Act label="Cancel release" path={`/releases/${id}/cancel`} done={load} />}
        </div>
      </section>
      <div className="grid gap-6 lg:grid-cols-2">
        {verdict && <section className="sheet"><h2 className="mb-1">What the policy says</h2>
          <p className="text-quiet mb-3">{verdict.policy}, {verdict.environment ? `for ${verdict.environment}` : "before any environment"}, {when(verdict.evaluated_at)}</p>
          <Rules rules={verdict.rules} /></section>}
        <section className="sheet"><h2 className="mb-3">The image</h2>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
            <dt className="text-quiet">Digest</dt><dd className="font-mono break-all">{r.digest}</dd>
            <dt className="text-quiet">Commit</dt><dd className="font-mono"><a href={`https://github.com/${r.repository}/commit/${r.source_sha}`}>{r.source_sha.slice(0, 12)}</a></dd>
            <dt className="text-quiet">Build</dt><dd><a href={`https://github.com/${r.repository}/actions/runs/${r.github_run_id}`}>GitHub run {r.github_run_id}</a></dd>
            {r.dependencies.map((d) => <div key={d.service} className="contents"><dt className="text-quiet">Needs</dt><dd>{d.service} {d.production_release ? `(release ${d.production_release} in production)` : "(not in production)"}</dd></div>)}
          </dl>
          <h3 className="font-bold mt-5 mb-2">Evidence</h3>
          <ul className="space-y-1.5">{r.evidence.map((e) => <li key={e.id} className="flex flex-wrap justify-between gap-x-4"><span>{words(e.kind)}</span><Status value={e.status} /></li>)}</ul>
        </section>
      </div>
      {r.incidents.length > 0 && <section className="sheet mt-6"><h2 className="mb-3">Incidents</h2>{r.incidents.map((i) => <p key={i.id} className="mb-2"><Status value={i.severity} /> {i.summary}</p>)}<Go to="/incidents">Go to incidents</Go></section>}
      <section className="sheet mt-6">
        <div className="flex flex-wrap justify-between gap-3 mb-3"><h2>What happened</h2><a href={`/api/v1/releases/${id}/export`}>Download the full record</a></div>
        <ol className="space-y-1.5">{timeline.data?.items.map((e) => (
          <li key={e.seq} className="grid sm:grid-cols-[8.5rem_1fr] gap-x-4"><time className="text-quiet" dateTime={e.occurred_at}>{when(e.occurred_at)}</time>
            <span><strong>{words(e.action.replace(".", " "))}</strong> by {e.actor}{typeof e.data.environment === "string" && ` in ${e.data.environment}`}
              {typeof e.data.kind === "string" && !e.action.startsWith("deployment") && ` (${words(e.data.kind)})`}
              {typeof e.data.reason === "string" && <span className="text-quiet">: {e.data.reason}</span>}</span></li>))}</ol>
      </section>
    </>
  );
}

export function Approvals() {
  const [all, setAll] = useState(false);
  const { data, problem } = useLoad<Page<Approval>>(`/approvals${all ? "" : "?status=pending"}`);
  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4 mb-5"><h1>Approvals</h1>
        <label className="flex items-center gap-2"><input type="checkbox" className="size-5" checked={all} onChange={(e) => setAll(e.target.checked)} />Show closed ones too</label></header>
      <Trouble problem={problem} /><Loading on={!data && !problem} />
      {data?.items.length === 0 && <p className="sheet">Nobody is waiting for a decision.</p>}
      {!!data?.items.length && <div className="sheet overflow-x-auto" tabIndex={0} role="region" aria-label="Approvals"><table className="rows">
        <thead><tr><th>Release</th><th>Decision about</th><th>Status</th><th>Open until</th></tr></thead>
        <tbody>{data.items.map((a) => <tr key={a.id}><td><Go to={`/approvals/${a.id}`} className="font-bold">{a.service} {a.release_number} to {a.environment}</Go></td>
          <td>{words(a.kind)}</td><td><Status value={a.status} />{a.self_approval && <span className="block text-caution font-bold">self-approval</span>}</td><td className="whitespace-nowrap">{when(a.expires_at)}</td></tr>)}</tbody>
      </table></div>}
    </>
  );
}

export function ApprovalPage({ id }: { id: string }) {
  const { data: a, problem, load } = useLoad<ApprovalDetail>(`/approvals/${id}`);
  if (!a) return <><Trouble problem={problem} /><Loading on={!problem} /></>;
  const body = { digest: a.digest, policy_evaluation_id: a.policy_evaluation_id };
  return (
    <>
      <header className="mb-5 flex flex-wrap items-baseline gap-x-5"><h1>{a.service} {a.release_number} to {a.environment}</h1><Status value={a.status} /></header>
      <Trouble problem={problem} />
      {a.evaluation.demonstration && <p className="border-l-8 border-caution bg-sheet px-4 py-3 mb-4"><strong>Demonstration policy.</strong> It permits self-approval, which is recorded and shown as such.</p>}
      {a.self_approval && <div className="mb-4"><SelfApproval /></div>}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="sheet"><h2 className="mb-3">What would change</h2>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
            <dt className="text-quiet">New</dt><dd>Release {a.release_number}<span className="block font-mono break-all">{a.digest}</span></dd>
            <dt className="text-quiet">Now running</dt><dd>{a.currently_running ? <>Release {a.currently_running.number}{a.currently_running.status === "failed" && <strong className="text-stop"> (its deployment failed)</strong>}<span className="block font-mono">{short(a.currently_running.digest)}</span></> : "Nothing"}</dd>
            <dt className="text-quiet">If it fails</dt><dd>{a.rollback_target ? <>Back to release {a.rollback_target.release_number}<span className="block font-mono">{short(a.rollback_target.digest)}</span></> : <strong className="text-stop">There is no version to return to</strong>}</dd>
          </dl>
          <p className="mt-4">{a.changes_url ? <a href={a.changes_url}>See the code changes on GitHub</a> : "This is the first version here, so there is nothing to compare."}</p>
        </section>
        <section className="sheet"><h2 className="mb-1">What the policy says</h2><p className="text-quiet mb-3">{a.policy}, {when(a.evaluation.evaluated_at)}</p><Rules rules={a.evaluation.rules} /></section>
      </div>
      <section className="sheet mt-6">
        <h2 className="mb-2">{a.status === "pending" ? `Your decision: ${words(a.kind)}` : `Decision: ${words(a.kind)}`}</h2>
        {a.status !== "pending" && <p>{a.decided_by ? <>{a.decision === "approve" ? "Approved" : "Rejected"} by <strong>{a.decided_by}</strong>: {a.reason}</> : "It closed without a decision."}</p>}
        {a.status === "pending" && !a.can_decide && <p>This needs somebody with the role {words(a.required_role)}. You can read everything here but not decide.</p>}
        {a.status === "pending" && a.can_decide && <><p className="mb-4">Open until {when(a.expires_at)}. OP.see checks the image again after your approval. If anything has changed, it asks again.</p>
          <div className="flex flex-wrap gap-3">
            <Act kind="do" label="Approve" path={`/approvals/${id}/decision`} body={{ ...body, decision: "approve" }} done={load} ask="What did you check?" />
            <Act kind="stop" label="Reject" path={`/approvals/${id}/decision`} body={{ ...body, decision: "reject" }} done={load} ask="What has to change?" />
          </div></>}
      </section>
    </>
  );
}

export function Incidents() {
  const { data, problem, load } = useLoad<Page<Incident>>("/incidents");
  return (
    <>
      <h1 className="mb-5">Incidents</h1><Trouble problem={problem} /><Loading on={!data && !problem} />
      {data?.items.length === 0 && <p className="sheet">No incidents. Failed deployments, blocked rollbacks and changes made outside OP.see appear here.</p>}
      <div className="space-y-4">{data?.items.map((i) => (
        <article key={i.id} className={`sheet ${i.resolved_at ? "" : "border-l-8 border-l-stop"}`}>
          <div className="flex flex-wrap items-baseline gap-x-5"><h2>{words(i.kind)[0]?.toUpperCase()}{words(i.kind).slice(1)}: {i.service} in {i.environment}</h2>
            <Status value={i.resolved_at ? "succeeded" : i.severity} /></div>
          <p className="my-2">{i.summary}</p>
          <p className="text-quiet">Opened {when(i.opened_at)}{i.resolved_at && `, closed after ${Math.max(1, Math.round((i.recovery_seconds ?? 0) / 60))} min: ${i.resolution}`}</p>
          {i.recovery_decisions?.map((d) => <p key={d.decided_at} className="mt-2"><strong>{d.decided_by} decided: {words(d.decision)}.</strong> {d.reason}</p>)}
          {!i.resolved_at && <div className="flex flex-wrap gap-3 mt-4">
            {!i.acknowledged_at && <Act field={null} label="I am looking into it" path={`/incidents/${i.id}/acknowledge`} done={load} />}
            {i.kind === "rollback_blocked" && <>
              <Act kind="do" label="Fix forward" path={`/incidents/${i.id}/recovery-decisions`} body={{ decision: "fix_forward" }} done={load} ask="How will it be fixed?" />
              <Act label="Leave as it is for now" path={`/incidents/${i.id}/recovery-decisions`} body={{ decision: "hold" }} done={load} ask="Why is waiting acceptable?" /></>}
            <Act label="Close incident" field="resolution" path={`/incidents/${i.id}/resolve`} done={load} ask="How was it solved?" />
          </div>}
        </article>))}</div>
    </>
  );
}

type Delivery = { production_deployments: number; failed_changes: number; median_lead_time_seconds: number | null; median_recovery_seconds: number | null; recoveries: number;
  self_approvals: number; deployments_per_week: number; change_failure_rate: number | null };

const span = (s: number | null) => (s === null ? "no data" : s < 90 ? `${Math.round(s)} seconds` : s < 5400 ? `${Math.round(s / 60)} minutes` : s < 172800 ? `${(s / 3600).toFixed(1)} hours` : `${(s / 86400).toFixed(1)} days`);

export function Report() {
  const [days, setDays] = useState(30);
  const { data: d, problem } = useLoad<Delivery>(`/reports/delivery?days=${days}`, 60000);
  const audit = useLoad<{ intact: boolean; broken_seq: number | null; head: { seq: number; hash: string } | null }>("/audit-events/verify", 60000);
  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4 mb-5"><h1>Delivery to production</h1>
        <label>Period <select className="field w-auto ml-2" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90].map((n) => <option key={n} value={n}>{n} days</option>)}</select></label></header>
      <Trouble problem={problem} /><Loading on={!d && !problem} />
      {d && <div className="sheet"><table className="rows"><thead><tr><th>Measure</th><th>Result</th><th>Based on</th></tr></thead><tbody>
        <tr><td>Deployments per week</td><td className="font-bold">{d.deployments_per_week}</td><td>{d.production_deployments} deployments</td></tr>
        <tr><td>Build to production, median</td><td className="font-bold">{span(d.median_lead_time_seconds)}</td><td>{d.production_deployments - d.failed_changes} successful changes</td></tr>
        <tr><td>Changes that failed</td><td className="font-bold">{d.change_failure_rate === null ? "no data" : `${Math.round(d.change_failure_rate * 100)}%`}</td><td>{d.failed_changes} of {d.production_deployments}</td></tr>
        <tr><td>Time to recover, median</td><td className="font-bold">{span(d.median_recovery_seconds)}</td><td>{d.recoveries} incidents</td></tr>
        <tr><td>Self-approvals</td><td className="font-bold">{d.self_approvals}</td><td>decisions without an independent person</td></tr>
      </tbody></table></div>}
      {audit.data && <section className="sheet mt-6"><h2 className="mb-2">Audit trail</h2>
        <p>{audit.data.intact ? <><Status value="verified" /> All {audit.data.head?.seq ?? 0} entries form one unbroken chain.</> : <><Status value="invalid" /> Entry {audit.data.broken_seq} was changed after it was written.</>}</p></section>}
    </>
  );
}
