// node docs/design/mach-ob019-hmi-1212/shoot-mock.mjs  — снимает все состояния макета в двух размерах.
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const states = ["offline", "idle", "running", "edited", "failed", "speeds"];
const sizes = [[1536, 864], [1280, 800]];
const browser = await pw.chromium.launch();
for (const [w, h] of sizes) {
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  for (const s of states) {
    await page.goto(pathToFileURL(path.join(here, "mock", "mock.html")).href + "#" + s);
    await page.reload(); await page.waitForTimeout(200);
    await page.screenshot({ path: path.join(here, "mock", `${s}-${w}x${h}.png`) });
  }
}
await browser.close();
