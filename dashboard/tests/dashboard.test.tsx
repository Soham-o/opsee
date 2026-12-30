import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ApprovalPage, ReleasePage } from "../src/pages";
import { App } from "../src/main";

const approval = {
  id: "a1", kind: "production_promotion", status: "pending", required_role: "release_manager", requested_at: "2026-12-30T10:00:00Z", expires_at: "2026-12-31T10:00:00Z",
  service: "orders", release_number: 4, release_id: "r1", environment: "prod-sim", digest: "sha256:" + "a".repeat(64), policy_evaluation_id: "e1", decision: null, reason: null,
  decided_by: null, self_approval: null, separation_of_duties: null, policy: "standard@1", source_sha: "c".repeat(40), changes_url: null, can_decide: true, currently_running: null,
  rollback_target: null, evidence: [], evaluation: { id: "e1", gate: "deploy", environment: "prod-sim", outcome: "require_approval", evaluated_at: "2026-12-30T10:00:00Z",
    policy: "standard@1", demonstration: false, rules: [{ rule: "a", result: "pass", reason: "no secrets found" }, { rule: "b", result: "deny", reason: "1 critical" }] },
};
const release = {
  id: "r1", number: 4, service: "orders", status: "eligible", status_reason: null, digest: approval.digest, source_sha: approval.source_sha, repository: "a/b", github_run_id: 1,
  created_at: "2026-12-30T10:00:00Z", correlation_id: "x", evidence: [], evaluations: [], deployments: [], approvals: [], incidents: [], dependencies: [], my_roles: ["developer"],
  environments: [{ slug: "dev", rank: 1, is_production: false }, { slug: "prod-sim", rank: 3, is_production: true }],
};
let answers: Record<string, unknown>;
const sent: { path: string; init: RequestInit }[] = [];

beforeEach(() => {
  sent.length = 0;
  answers = { "/approvals/a1": approval, "/releases/r1": release, "/releases/r1/timeline": { items: [] } };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = url.replace("/api/v1", "");
    if (init.method !== "GET") sent.push({ path, init });
    const found = answers[path];
    return new Response(JSON.stringify(found ?? { code: "not_authenticated", title: "Sign in first" }), { status: found ? 200 : 401 });
  });
});
afterEach(cleanup);

test("a decision sends back exactly what was on the screen, with a reason", async () => {
  answers["/approvals/a1/decision"] = {};
  render(<ApprovalPage id="a1" />);
  expect(await screen.findByText("There is no version to return to")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  const confirm = screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("What did you check?"), { target: { value: "Staging was healthy" } });
  fireEvent.click(confirm);
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(JSON.parse(sent[0]!.init.body as string)).toEqual({ decision: "approve", reason: "Staging was healthy", digest: approval.digest, policy_evaluation_id: "e1" });
  expect((sent[0]!.init.headers as Record<string, string>)["Idempotency-Key"]).toHaveLength(36);
});

test("somebody without the role sees why there is no button", async () => {
  answers["/approvals/a1"] = { ...approval, can_decide: false };
  render(<ApprovalPage id="a1" />);
  expect(await screen.findByText(/needs somebody with the role release manager/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

test("a self-approval is named on the approval page", async () => {
  answers["/approvals/a1"] = { ...approval, status: "approved", decision: "approve", decided_by: "soham", self_approval: true, reason: "x" };
  render(<ApprovalPage id="a1" />);
  expect(await screen.findByText("Self-approval.")).toBeTruthy();
});

test("only allowed steps are offered", async () => {
  render(<ReleasePage id="r1" />);
  expect(await screen.findByRole("button", { name: "Deploy to dev" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Cancel release/ })).toBeNull();
});

test("a refusal of the server is shown", async () => {
  render(<ReleasePage id="r1" />);
  fireEvent.click(await screen.findByRole("button", { name: "Deploy to dev" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Sign in first");
});

test("without a session there is only the sign-in", async () => {
  render(<App />);
  expect((await screen.findByRole("link", { name: "Sign in with GitHub" })).getAttribute("href")).toContain("/api/v1/auth/login");
});
