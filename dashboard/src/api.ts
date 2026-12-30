import { useCallback, useEffect, useState } from "react";

export class Problem extends Error {
  constructor(readonly status: number, readonly code: string, title: string, readonly detail: string) { super(title); }
}

let csrf = "";
export const setCsrf = (value: string) => { csrf = value; };

export async function call<T>(method: string, path: string, body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") { headers["X-CSRF-Token"] = csrf; headers["Idempotency-Key"] = key ?? crypto.randomUUID(); }
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, { method, headers, ...(body !== undefined && { body: JSON.stringify(body) }) });
  } catch {
    throw new Problem(0, "offline", "OP.see is not reachable", "Check the connection. The page tries again by itself.");
  }
  if (response.status === 204) return undefined as T;
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Problem(response.status, answer.code ?? "unknown", answer.title ?? "Something went wrong", answer.detail ?? "");
  return answer as T;
}

/** Loads once and then every few seconds. A failed refresh keeps the last good data and says so. */
export function useLoad<T>(path: string | null, every = 5000) {
  const [data, setData] = useState<T>();
  const [problem, setProblem] = useState<Problem>();
  const load = useCallback(async () => {
    if (!path) return;
    try { setData(await call<T>("GET", path)); setProblem(undefined); } catch (e) { setProblem(e as Problem); }
  }, [path]);
  useEffect(() => {
    setData(undefined);
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, every);
    return () => clearInterval(timer);
  }, [load, every]);
  return { data, problem, load };
}

export type Rule = { rule: string; result: "pass" | "warn" | "require_approval" | "deny"; reason: string };
export type Evidence = { id: string; kind: string; status: string; verified_by: string; tool_version: string; summary: Record<string, unknown>; collected_at: string };
export type Evaluation = { id: string; gate: string; environment: string | null; outcome: string; rules: Rule[]; evaluated_at: string; policy: string; demonstration: boolean };
export type Deployment = { id: string; release_id: string; release_number: number; service: string; environment: string; is_production: boolean; kind: string; status: string;
  digest: string; gitops_commit: string | null; failure_reason: string | null; requested_by: string | null; created_at: string; finished_at: string | null };
export type Approval = { id: string; kind: string; status: string; required_role: string; requested_at: string; expires_at: string; service: string; release_number: number;
  release_id: string; environment: string; digest: string; policy_evaluation_id: string; decision: string | null; reason: string | null; decided_by: string | null;
  self_approval: boolean | null; separation_of_duties: boolean | null; policy: string };
export type ApprovalDetail = Approval & { evaluation: Evaluation; evidence: Evidence[]; source_sha: string; changes_url: string | null; can_decide: boolean;
  currently_running: { number: number; digest: string; status: string } | null; rollback_target: { release_number: number; digest: string } | null };
export type Incident = { id: string; kind: string; reason_code: string | null; severity: string; summary: string; service: string; environment: string | null; opened_at: string;
  acknowledged_at: string | null; resolved_at: string | null; resolution: string | null; recovery_seconds: number | null; deployment_id: string | null;
  recovery_decisions?: { decision: string; reason: string; decided_by: string; decided_at: string }[] };
export type Release = { id: string; number: number; service: string; status: string; status_reason: string | null; digest: string; source_sha: string; repository: string;
  github_run_id: number; created_at: string; correlation_id: string };
export type ReleaseDetail = Release & { evidence: Evidence[]; evaluations: Evaluation[]; deployments: Deployment[]; approvals: Approval[]; incidents: Incident[];
  environments: { slug: string; rank: number; is_production: boolean }[]; dependencies: { service: string; production_release: number | null }[]; my_roles: string[] };
export type Event = { seq: number; occurred_at: string; actor: string; actor_type: string; action: string; data: Record<string, unknown>; hash: string };
export type Me = { github_login: string; is_platform_admin: boolean; teams: { team: string; roles: string[] }[]; csrf_token: string; demo_mode: boolean };
export type Page<T> = { items: T[]; next_cursor?: string | null };
