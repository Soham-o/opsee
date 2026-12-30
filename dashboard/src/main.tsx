import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { call, Problem, setCsrf, useLoad, type Me, type Page } from "./api";
import { ApprovalPage, Approvals, Incidents, ReleasePage, Releases, Report } from "./pages";
import { Go, Trouble } from "./parts";
import "./style.css";

const PAGES = [["/", "Releases"], ["/approvals", "Approvals"], ["/incidents", "Incidents"], ["/report", "Report"]] as const;

function Content({ path }: { path: string }) {
  const [, page, id] = path.split("/");
  if (page === "releases" && id) return <ReleasePage key={id} id={id} />;
  if (page === "approvals") return id ? <ApprovalPage key={id} id={id} /> : <Approvals />;
  if (page === "incidents") return <Incidents />;
  if (page === "report") return <Report />;
  if (!page || page === "releases") return <Releases />;
  return <p className="sheet">There is no page here. <Go to="/">Go to releases</Go></p>;
}

export function App() {
  const [path, setPath] = useState(location.pathname);
  const [me, setMe] = useState<Me>();
  const [problem, setProblem] = useState<Problem>();
  const pending = useLoad<Page<unknown>>(me ? "/approvals?status=pending" : null, 15000);
  useEffect(() => {
    const move = () => setPath(location.pathname);
    addEventListener("popstate", move);
    call<Me>("GET", "/auth/me").then((m) => { setCsrf(m.csrf_token); setMe(m); }, setProblem);
    return () => removeEventListener("popstate", move);
  }, []);
  if (problem?.status === 401)
    return (
      <main className="min-h-dvh grid place-content-center p-6"><div className="sheet max-w-md">
        <h1 className="mb-3">OP.see</h1><p className="mb-5">See what was built, what proves it, and who let it into production.</p>
        <a className="do inline-block no-underline text-sheet" href={`/api/v1/auth/login?return_to=${encodeURIComponent(path)}`}>Sign in with GitHub</a>
        <p className="text-quiet mt-4">An administrator has to add you first.</p></div></main>
    );
  if (!me) return <main className="p-6"><Trouble problem={problem} /></main>;
  const waiting = pending.data?.items.length ?? 0;
  return (
    <>
      <a href="#content" className="sr-only focus:not-sr-only">Skip to content</a>
      <header className="bg-ink text-sheet"><div className="max-w-6xl mx-auto px-5 py-3 flex flex-wrap items-center gap-x-7 gap-y-2">
        <Go to="/" className="text-sheet no-underline font-bold text-xl">OP.see</Go>
        <nav className="flex flex-wrap gap-x-6 gap-y-1" aria-label="Main">{PAGES.map(([to, name]) => {
          const here = to === "/" ? path === "/" || path.startsWith("/releases") : path.startsWith(to);
          return <Go key={to} to={to} className={`text-sheet py-1 ${here ? "no-underline border-b-4 border-sheet" : "no-underline border-b-4 border-ink"}`}>{name}{to === "/approvals" && waiting > 0 && ` (${waiting})`}</Go>;
        })}</nav>
        <button className="ml-auto underline underline-offset-2" onClick={() => void call("POST", "/auth/logout").then(() => location.assign("/"))}>Sign out {me.github_login}</button>
      </div></header>
      {me.demo_mode && <p className="bg-caution text-sheet px-5 py-1.5 text-center">Demonstration mode: one person may hold every role. Self-approvals are marked.</p>}
      <main id="content" className="max-w-6xl mx-auto px-5 py-8"><Content path={path} /></main>
    </>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
