// node docs/design/request-lists-1221/shoot-mock.mjs — every state of the mockup at 1536×864 and tablet 1400×900.
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const states = ["mine", "all", "window-new", "window-work"];
const sizes = [["1536", { width: 1536, height: 864 }, ""], ["tablet", { width: 1400, height: 900 }, ":touch"]];
const browser = await pw.chromium.launch();
for (const [tag, viewport, touch] of sizes) {
  const page = await browser.newPage({ viewport });
  for (const state of states) {
    await page.goto(pathToFileURL(path.join(here, "mockup.html")).href + "#" + state + touch);
    await page.reload(); await page.waitForTimeout(150);
    await page.screenshot({ path: path.join(here, `mock-${state}-${tag}.png`) });
  }
}
await browser.close();
