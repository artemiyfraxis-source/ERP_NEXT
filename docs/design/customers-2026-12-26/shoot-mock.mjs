// node docs/design/customers-2026-12-26/shoot-mock.mjs [состояние…] — макет на пяти ширинах, PNG в render/.
import { execSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const ALL = ["register", "register-reader", "register-loading", "register-empty", "register-error", "card-unsorted", "card-reader", "card-sorted", "card-verified",
  "card-history", "card-empty", "card-archived", "card-stale", "card-notice", "form-customer", "form-address", "form-contact", "form-same", "confirm-archive"];
const states = process.argv.length > 2 ? process.argv.slice(2) : ALL;
const sizes = [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]];
mkdirSync(path.join(here, "render"), { recursive: true });
const browser = await pw.chromium.launch();
for (const [width, height] of sizes) {
  const page = await browser.newPage({ viewport: { width, height } });
  for (const state of states) {
    await page.goto(`${pathToFileURL(path.join(here, "mockup.html")).href}#${state}`);
    await page.reload(); await page.waitForTimeout(80);
    const over = await page.evaluate(() => [...document.querySelectorAll(".cust-body, .workspace, .table-wrap")].filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => `${n.className} ${n.scrollWidth}>${n.clientWidth}`));
    if (over.length) console.log(state, width, over.join("; "));
    await page.screenshot({ path: path.join(here, "render", `${state}-${width}.png`) });
  }
  await page.close();
}
await browser.close();
