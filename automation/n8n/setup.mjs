// Imports the workflows and their credentials into n8n. Runs inside the n8n container, which has Node but no Python:
//   docker compose --profile automation run --rm n8n-setup
// Values come from the environment. NAME_FILE may name a file instead, which is how Compose passes secrets.
// Running it again replaces the workflows and credentials with the ones from Git.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const SOURCE = join(import.meta.dirname, "workflows");

function stop(message) {
  throw new Error(message);
}

function value(name) {
  const path = process.env[`${name}_FILE`];
  const found = (path ? readFileSync(path, "utf8") : (process.env[name] ?? "")).trim();
  return found || stop(path ? `${path.split("/").pop()} is empty: see docs/runbooks/setup.md` : `set ${name} or ${name}_FILE`);
}

function n8n(...command) {
  const run = spawnSync(process.env.N8N_COMMAND ?? "n8n", command, { encoding: "utf8" });
  if (run.error) stop(`n8n did not start: ${run.error.message}`);
  if (run.status !== 0) stop(`n8n ${command[0]} failed:\n${run.stdout.slice(-1500)}${run.stderr.slice(-1500)}`);
}

function main(folder) {
  const replace = { __OPSEE_URL__: value("OPSEE_URL"), __PUBLIC_URL__: value("OPSEE_PUBLIC_URL"), __CHAT_ID__: value("CHAT_ID") };
  const channel = { accessToken: value("CHANNEL_KEY") };
  if (process.env.CHANNEL_URL) channel.baseUrl = process.env.CHANNEL_URL;
  const credentials = [
    { id: "opsee-event-key", name: "OP.see event-key", type: "crypto", data: { hmacSecret: value("EVENT_KEY") } },
    { id: "opsee-token", name: "OP.see token", type: "httpHeaderAuth", data: { name: "Authorization", value: `Bearer ${value("OPSEE_ACCESS")}` } },
    { id: "opsee-channel", name: "OP.see channel", type: "telegramApi", data: channel },
  ];
  const ready = join(folder, "workflows");
  mkdirSync(ready);
  const identifiers = [];
  for (const name of readdirSync(SOURCE).filter((n) => n.endsWith(".json")).sort()) {
    let text = readFileSync(join(SOURCE, name), "utf8");
    for (const [mark, by] of Object.entries(replace)) text = text.replaceAll(mark, JSON.stringify(by).slice(1, -1));
    writeFileSync(join(ready, name), text);
    identifiers.push(JSON.parse(text).id);
  }
  writeFileSync(join(folder, "credentials.json"), JSON.stringify(credentials), { mode: 0o600 });
  n8n("import:credentials", `--input=${join(folder, "credentials.json")}`);
  n8n("import:workflow", "--separate", `--input=${ready}`);
  // A workflow can only be switched on after the ones it calls.
  const order = { opseeSendMsg0001: 0, opseeReceive0001: 2 };
  identifiers.sort((a, b) => (order[a] ?? 1) - (order[b] ?? 1) || (a < b ? -1 : 1));
  for (const identifier of identifiers) n8n("publish:workflow", `--id=${identifier}`);
  console.log(`${identifiers.length} workflows are ready. Start or restart n8n to activate them.`);
}

const folder = mkdtempSync(join(tmpdir(), "opsee-")); // readable by this user only; removed at the end
try {
  main(folder);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
} finally {
  rmSync(folder, { recursive: true, force: true });
}
