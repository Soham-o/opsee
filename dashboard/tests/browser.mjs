// Opens every page in a real browser, checks accessibility, console errors and overflow, and takes pictures.
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const [, , address, cookie, folder, executablePath, ...paths] = process.argv;
const axe = readFileSync(new URL("../node_modules/axe-core/axe.min.js", import.meta.url), "utf8");
const browser = await chromium.launch({ executablePath, args: ["--no-sandbox"] });
const problems = [];
for (const [name, width] of [["wide", 1280], ["narrow", 360]]) {
  const context = await browser.newContext({ viewport: { width, height: 900 }, bypassCSP: false });
  await context.addCookies([{ name: "opsee", value: cookie, url: address }]);
  const page = await context.newPage();
  page.on("console", (m) => { if (m.type() === "error") problems.push(`${name}: console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`${name}: ${e.message}`));
  for (const path of paths) {
    await page.goto(address + path, { waitUntil: "networkidle" });
    const label = path.split("/").slice(0, 2).join("") + (path.split("/")[2] ? "-detail" : "") || "home";
    await page.screenshot({ path: `${folder}/${label}-${name}.png`, fullPage: true });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) problems.push(`${name}: ${label} is wider than the screen`);
    await page.evaluate(axe);  // runs in the page's own world through the debugger, so the page's CSP stays switched on
    const result = await page.evaluate(() => globalThis.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"] }));
    for (const v of result.violations) problems.push(`${name}: ${label}: ${v.id}: ${v.nodes.slice(0, 2).map((n) => n.html.slice(0, 120)).join(" | ")}`);
  }
  await context.close();
}
await browser.close();
console.log(JSON.stringify(problems, null, 1));
process.exit(problems.length ? 1 : 0);
