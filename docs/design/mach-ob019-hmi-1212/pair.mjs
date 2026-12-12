// Склеивает «макет | собрано» для каждого состояния и размера: node docs/design/mach-ob019-hmi-1212/pair.mjs
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { writeFileSync, rmSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const browser = await pw.chromium.launch();
for (const size of ["1536x864", "1280x800"]) {
  const [w, h] = size.split("x").map(Number);
  for (const s of ["offline", "idle", "running", "edited", "failed", "speeds"]) {
    const page = await browser.newPage({ viewport: { width: w * 2 + 12, height: h + 28 } });
    const s_ = f => f; const url = f => pathToFileURL(path.join(here, f)).href;
    const tmp = path.join(here, "_pair.html");
    writeFileSync(tmp, `<body style="margin:0;font:14px sans-serif;background:#fff"><div style="display:flex;gap:12px"><div><b>Макет</b><br><img width="${w}" src="${s_(`mock/${s}-${size}.png`)}"></div><div><b>Собрано</b><br><img width="${w}" src="${s_(`built-${s}-${size}.png`)}"></div></div></body>`);
    await page.goto(pathToFileURL(tmp).href);
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(here, `pair-${s}-${size}.png`) });
    await page.close(); rmSync(tmp);
  }
}
await browser.close();
