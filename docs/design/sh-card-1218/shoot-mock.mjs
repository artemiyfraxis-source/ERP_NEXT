// node docs/design/sh-card-1218/shoot-mock.mjs <out dir> — снимает состояния макета в 1536×864 и 1400×900.
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const out = process.argv[2] || path.join(here, "mock");
const states = ["admin", "newbie", "operator", "window", "admin,dark"];
const sizes = [[1536, 864], [1400, 900]];
const browser = await pw.chromium.launch();
for (const [w, h] of sizes) {
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  for (const s of states) {
    await page.goto(pathToFileURL(path.join(here, "mock", "mock.html")).href + "#" + s);
    await page.reload(); await page.waitForTimeout(250);
    await page.screenshot({ path: path.join(out, `${s.replace(",", "-")}-${w}x${h}.png`) });
  }
}
await browser.close();
