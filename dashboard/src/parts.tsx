import { useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { call, Problem, type Deployment, type ReleaseDetail } from "./api";

export const words = (text: string) => text.replaceAll("_", " ");
export const short = (digest: string) => digest.replace("sha256:", "").slice(0, 12);
export const when = (time: string) => new Date(time).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

type Tone = "clear" | "caution" | "stop" | "route" | "quiet";
const TONES: Record<string, Tone> = {
  released: "clear", succeeded: "clear", eligible: "clear", approved: "clear", verified: "clear", pass: "clear", allow: "clear",
  blocked: "stop", failed: "stop", halted: "stop", rejected: "stop", evidence_failed: "stop", invalid: "stop", deny: "stop", critical: "stop", high: "stop", rolled_back: "stop",
  awaiting_approval: "caution", pending: "caution", require_approval: "caution", warn: "caution", expired: "caution", medium: "caution",
  promoting: "route", collecting_evidence: "route", pending_policy: "route", queued: "route", committing: "route", syncing: "route", verifying: "route",
};
export const tone = (status: string): Tone => TONES[status] ?? "quiet";
const TEXT: Record<Tone, string> = { clear: "text-clear", caution: "text-caution", stop: "text-stop", route: "text-route", quiet: "text-quiet" };
const FILL: Record<Tone, string> = { clear: "fill-clear", caution: "fill-caution", stop: "fill-stop", route: "fill-route", quiet: "fill-sheet" };

/** A signal head. The shape differs as well as the colour, so it can be read without seeing colour. */
export function Signal({ tone: t, size = 18 }: { tone: Tone; size?: number }) {
  const inner = { clear: "M5 9.5l3 3 5.5-6.5", stop: "M5 9h8", caution: "M9 4.5v5.5M9 12.6v1", route: "M6.5 5l5 4-5 4", quiet: "" }[t];
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" aria-hidden="true" className="shrink-0">
      <circle cx="9" cy="9" r="8" className={`${FILL[t]} ${t === "quiet" ? "stroke-quiet" : ""}`} strokeWidth="1.5" />
      <path d={inner} className="stroke-sheet" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Status({ value }: { value: string }) {
  const t = tone(value);
  return <span className={`inline-flex items-center gap-1.5 font-bold whitespace-nowrap ${TEXT[t]}`}><Signal tone={t} />{words(value)}</span>;
}

export function Go({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  const open = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    history.pushState(null, "", to);
    dispatchEvent(new PopStateEvent("popstate"));
    scrollTo(0, 0);
  };
  return <a href={to} onClick={open} className={className}>{children}</a>;
}

export function Trouble({ problem }: { problem: Problem | undefined }) {
  if (!problem) return null;
  return <p role="alert" className="border-l-8 border-stop bg-sheet px-4 py-3"><strong>{problem.message}.</strong> {problem.detail}</p>;
}

/** The line: how far one exact image has travelled, and which signal holds it. */
export function Line({ release }: { release: ReleaseDetail }) {
  const best = (slug: string): Deployment | undefined => {
    const all = release.deployments.filter((d) => d.environment === slug && d.kind === "promote");
    return all.find((d) => tone(d.status) !== "quiet" && d.status !== "succeeded" && !d.finished_at) ?? all[0];
  };
  const evidence = release.status === "collecting_evidence" || release.status === "evidence_failed" || release.status === "blocked" ? release.status : "verified";
  const stops = [
    { name: "Evidence", status: release.deployments.length ? "verified" : evidence, note: `${release.evidence.filter((e) => e.status === "verified").length} of 6 verified` },
    ...release.environments.map((e) => { const d = best(e.slug); return { name: e.slug, status: d?.status ?? "", note: d ? words(d.status) : "not started" }; }),
  ];
  return (
    <ol className="flex flex-col sm:flex-row" aria-label="Progress of this release">
      {stops.map((s, i) => {
        const t = s.status ? tone(s.status) : "quiet";
        const reached = t === "clear";
        return (
          <li key={s.name} className="relative flex-1 pl-10 pb-6 sm:pl-0 sm:pb-0 sm:pt-10">
            {i < stops.length - 1 && <span aria-hidden="true" className={`absolute left-[13px] top-4 bottom-0 w-1.5 sm:left-4 sm:right-0 sm:top-[11px] sm:bottom-auto sm:h-1.5 sm:w-auto ${reached ? "bg-ink" : "bg-rule"}`} />}
            <span className="absolute left-0 top-0 bg-sheet"><Signal tone={t} size={30} /></span>
            <span className="block font-bold">{s.name}</span>
            <span className={`block ${TEXT[t]}`}>{s.note}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** A change that needs a reason. The key is kept, so pressing twice after an error does not act twice. */
export function Act({ label, path, kind = "may", body, field = "reason", ask, done, disabled }: {
  label: string; path: string; kind?: "do" | "may" | "stop"; body?: Record<string, unknown>; field?: string | null; ask?: string; done: () => void; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem>();
  const key = useRef(crypto.randomUUID());
  const id = useId();
  const send = async () => {
    setBusy(true);
    try {
      await call("POST", path, field || body ? { ...body, ...(field && { [field]: text }) } : undefined, key.current);
      setOpen(false); setText(""); setProblem(undefined); key.current = crypto.randomUUID(); done();
    } catch (e) {
      setProblem(e as Problem);
      if ((e as Problem).status) key.current = crypto.randomUUID(); // no answer at all: it may have worked, so keep the key
    } finally { setBusy(false); }
  };
  if (!open) return <span className="inline-flex flex-col gap-2"><button className={kind} disabled={disabled || busy} onClick={() => (field ? setOpen(true) : void send())}>{label}</button><Trouble problem={problem} /></span>;
  return (
    <form className="w-full border-l-4 border-ink pl-4 my-2" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <label htmlFor={id} className="block font-bold">{ask ?? "Why? This is stored in the audit trail."}</label>
      <textarea id={id} className="field my-2" rows={2} minLength={10} maxLength={2000} required autoFocus value={text} onChange={(e) => setText(e.target.value)} />
      <Trouble problem={problem} />
      <div className="flex gap-3 mt-2"><button className={kind === "may" ? "do" : kind} disabled={busy || text.trim().length < 10}>{label}</button><button type="button" className="may" onClick={() => setOpen(false)}>Keep as it is</button></div>
    </form>
  );
}

export function Rules({ rules }: { rules: { rule: string; result: string; reason: string }[] }) {
  const order = ["deny", "require_approval", "warn", "pass"];
  return (
    <ul className="space-y-1.5">
      {[...rules].sort((a, b) => order.indexOf(a.result) - order.indexOf(b.result)).map((r) => (
        <li key={r.rule} className="flex gap-2.5"><span className="pt-1"><Signal tone={tone(r.result)} /></span><span>{r.reason[0]?.toUpperCase()}{r.reason.slice(1)}<span className="sr-only"> ({words(r.result)})</span></span></li>
      ))}
    </ul>
  );
}

export function SelfApproval() {
  return <p className="border-l-8 border-caution bg-sheet px-4 py-3"><strong>Self-approval.</strong> The person who approved this also wrote or requested it. Nobody independent has checked it.</p>;
}
