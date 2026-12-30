"""Cross-check the Phase 0 documents: states, tables, requirements, references, examples, diagrams."""

import re, glob, json, yaml, os, subprocess, sys, tempfile, pathlib, shutil

os.chdir(pathlib.Path(__file__).resolve().parents[2] / "docs")
TMP = tempfile.mkdtemp()
MM = shutil.which("mmdc")
PP = os.path.join(TMP, "pp.json")
open(PP, "w").write('{"args":["--no-sandbox"]}')
D = {f: open(f, encoding="utf-8").read() for f in sorted(glob.glob("*.md"))}
bad = []
out = []


def ck(n, c, d=""):
    out.append((n, bool(c), d))
    if not c:
        bad.append((n, d))


sql = "\n".join(re.findall(r"```sql\n(.*?)```", D["DATABASE_DESIGN.md"], re.S))
tables = set(re.findall(r"CREATE TABLE (\w+)", sql))
enums = {n: re.findall(r"'(\w+)'", b) for n, b in re.findall(r"CREATE TYPE (\w+)\s+AS ENUM \((.*?)\);", sql, re.S)}


def pairs(t):
    b = re.search(r"INSERT INTO " + t + r" VALUES(.*?);", sql, re.S).group(1)
    return set(re.findall(r"\('(\w+)','(\w+)'\)", b))


dia = re.findall(r"stateDiagram-v2\n(.*?)```", D["DATABASE_DESIGN.md"], re.S)
for d, t in zip(dia, ("release_transitions", "deployment_transitions")):
    p = set(re.findall(r"^\s*(\w+) --> (\w+)", d, re.M))
    ck(t + " diagram = SQL", p == pairs(t), p ^ pairs(t))
er = re.search(r"erDiagram\n(.*?)```", D["DATABASE_DESIGN.md"], re.S).group(1)
et = set(re.findall(r"(\w+) \|\|--o\{ (\w+)", er))
names = {x for a in et for x in a}
ck("ER tables exist", names <= tables, names - tables)
fr = set(re.findall(r"^\| (FR-\d+\.\d+) .*\| (\d) \|$", D["PRD.md"], re.M))
prd = dict(fr)


def exp(s):
    r = set()
    for a, b, c in re.findall(r"FR-(\d+)\.(\d+)(?:[–](?:\d+\.)?(\d+))?", s):
        r |= {f"FR-{a}.{i}" for i in range(int(b), int(c or b) + 1)}
    return r


cov = {}
for l in re.search(r"## 10\. Coverage(.*?)## 11", D["PHASED_IMPLEMENTATION_PLAN.md"], re.S).group(1).splitlines():
    m = re.match(r"\| (FR.*) \| (\d) \|", l)
    if m:
        for f in exp(m[1]):
            cov[f] = m[2]
ck(
    f"{len(prd)} requirements: phase in PRD = plan",
    cov == prd,
    {k: (prd.get(k), cov.get(k)) for k in set(prd) | set(cov) if prd.get(k) != cov.get(k)},
)
alltxt = "\n".join(D.values())
for pre, src, rx in (
    ("ADR", "TECHNOLOGY_DECISIONS.md", r"### (ADR-\d+)"),
    ("AC", "PRD.md", r"\| (AC-\d+) \|"),
    ("NFR", "PRD.md", r"\| (NFR-\d+) \|"),
    ("T", "SECURITY_AND_THREAT_MODEL.md", r"\| (T-\d+) \|"),
):
    df = set(re.findall(rx, D[src]))
    us = set(re.findall(r"(?<![\w-])(" + pre + r"-\d+)\b", alltxt))
    ck(f"{pre} references resolve ({len(df)})", us <= df, us - df)
    if pre == "AC":
        ph = set(re.findall(r"AC-\d+", re.sub(r"AC-1 to AC-14", "", D["PHASED_IMPLEMENTATION_PLAN.md"])))
        ck("every AC assigned to a phase", df <= ph, df - ph)
ck("FR references resolve", set(re.findall(r"FR-\d+\.\d+", re.sub("NFR", "", alltxt))) <= set(prd))
for f, t in D.items():
    for l in re.findall(r"\]\(([^)#]+?\.md)\)", t):
        if not l.startswith("http"):
            ck(f"link {f}->{l}", os.path.exists(l))
    for b in re.findall(r"```json\n(.*?)```", t, re.S):
        try:
            json.loads(b)
        except Exception as e:
            ck("json " + f, False, str(e))
    for b in re.findall(r"```yaml\n(.*?)```", t, re.S):
        yaml.safe_load(b)
ev = set(enums["release_status"]) | set(enums["deployment_status"])
api = D["API_SPECIFICATION.md"]
ck("approval kinds & roles in API", all(x in api for x in enums["approval_kind"] + enums["team_role"]))
ck(
    "policy example has every key in brief",
    all(
        k in D["SYSTEM_ARCHITECTURE.md"]
        for k in "tests_required sbom_required critical_vulnerabilities high_vulnerabilities staging_health_check production_approval".split()
    ),
)
scopes = set(re.search(r"Token scopes: (.*?)\.", api).group(1).replace("`", "").split(", "))
used = set(re.findall(r"`(\w+:\w+)`", api))
ck("token scopes defined", used <= scopes, used - scopes)
ck(
    "codes: errors used are listed",
    all(c in re.search(r"## 7(.*?)## 8", api, re.S).group(1) for c in ("approval_stale", "deployment_in_progress")),
)
# Owner decisions, 2026-12-30
pol = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", D["SYSTEM_ARCHITECTURE.md"], re.S)]
std = next(p for p in pol if p["name"] == "standard")
demo = next(p for p in pol if p["name"] == "demonstration")
ck(
    "critical vulnerabilities block deploy and rollback in every policy example",
    all(p["release_policy"][k] == "block" for p in pol for k in ("critical_vulnerabilities", "rollback_critical_vulnerabilities")),
)
ck(
    "standard policy refuses self-approval and is not a demonstration",
    std["release_policy"]["allow_self_approval"] is False and not std.get("demonstration"),
)
ck(
    "demonstration policy differs only in who may approve",
    demo["demonstration"] is True
    and {k for k in std["release_policy"] if std["release_policy"][k] != demo["release_policy"].get(k)} == {"allow_self_approval"}
    and set(std["release_policy"]) == set(demo["release_policy"]),
)
ck(
    "blocked rollback appears in every affected document",
    all(
        "rollback_blocked" in D[f] or "locked-rollback" in D[f] or "ollback gate" in D[f]
        for f in (
            "PRD.md",
            "SYSTEM_ARCHITECTURE.md",
            "DATABASE_DESIGN.md",
            "API_SPECIFICATION.md",
            "SECURITY_AND_THREAT_MODEL.md",
            "TECHNOLOGY_DECISIONS.md",
            "PHASED_IMPLEMENTATION_PLAN.md",
        )
    ),
)
rc = set(re.findall(r"'(\w+)'", re.search(r"reason_code IN \((.*?)\)", sql).group(1)))
ck(
    "rollback reasons in schema = architecture",
    rc == set(re.findall(r"^\| `(critical_vulnerability|scan_unavailable|no_known_good)` \|", D["SYSTEM_ARCHITECTURE.md"], re.M)),
)
rd = re.findall(r"'(\w+)'", re.search(r"decision IN \((\'fix_forward.*?)\)", sql).group(1))
ck("recovery decisions in schema = API", all(x in api for x in rd) and len(rd) == 3)
ck(
    "administrator is platform-level, others team-level",
    all(
        "platform" in D[f].lower() and "team-level" in D[f].lower()
        for f in ("PRD.md", "API_SPECIFICATION.md", "SECURITY_AND_THREAT_MODEL.md")
    )
    and "is_platform_admin" in sql,
)
ck(
    "attestation command pins signer, signer commit, source, branch and digest",
    all(
        x in D["SECURITY_AND_THREAT_MODEL.md"]
        for x in (
            "--signer-workflow Soham-o",
            "--signer-digest WORK",
            "--source-digest SOURCE",
            "--source-ref refs",
            "--repo Soham-o",
            "@sha256:DIGEST",
            "--deny-self-hosted-runners \\",
        )
    ),
)
ck("laptop commands include Compose", "docker compose version" in D["INFRASTRUCTURE_AND_HOSTING.md"])
secrets = re.findall(r"gh[ps]_\w{20,}|AKIA\w{16}|-----BEGIN", alltxt)
ck("no secrets", not secrets)
ck("no local user folders in the documents", not re.search(r"C:.Users|/Users/|/home/", alltxt))
n = 0
if not MM:
    print("mmdc not found: diagram checks SKIPPED, total will be lower than the recorded result")
for f, t in D.items():
    for i, b in enumerate(re.findall(r"```mermaid\n(.*?)```", t, re.S)):
        n += 1
        if not MM:
            continue
        p = os.path.join(TMP, f"{f[:-3]}_{i}")
        open(p + ".mmd", "w").write(b)
        r = subprocess.run(
            [MM, "-i", p + ".mmd", "-o", p + ".png", "-b", "white", "-s", "2"] + ["-p", PP], capture_output=True, text=True
        )
        ck(f"mermaid {f}#{i}", r.returncode == 0 and os.path.exists(p + ".png"), (r.stderr or r.stdout)[:300])
for name, good, _ in out:
    print("  pass" if good else "  FAIL", name)
print(f"RESULT {len(out)} checks, {len(bad)} failed; tables={len(tables)}, diagrams={n}")
for b in bad:
    print("FAIL", b)
sys.exit(1 if bad else 0)
