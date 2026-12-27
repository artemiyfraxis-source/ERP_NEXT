// Снимки макета: node docs/design/project-history-1227/shoot.mjs
import { createRequire } from "node:module";
import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const dir = path.dirname(fileURLToPath(import.meta.url));
const page = await (await pw.chromium.launch()).newPage();
for (const [name, query] of [["history-18kb", "?s=big"], ["history-1kb", "?s=small"], ["head-send", "?s=small&b=sent&t=Новый&o=err"], ["head-done", "?s=small&t=Отгружено&o=ok"], ["delete", "?s=del"]]) {
  for (const [width, height] of [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(pathToFileURL(path.join(dir, "history.html")).href + query);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    if (wide > 0) console.log(`${name}-${width}: вбок ${wide} px`);
    await page.screenshot({ path: path.join(dir, `mock-${name}-${width}.png`) });
  }
}
await page.context().browser().close();
