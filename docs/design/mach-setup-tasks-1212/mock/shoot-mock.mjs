// node shoot-mock.mjs — снимает макет mock.html в 1536×864 и 1400×900.
import { createRequire } from "node:module"; import { execSync } from "node:child_process"; import path from "node:path"; import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const dir = path.dirname(fileURLToPath(import.meta.url));
const states = ["list", "empty", "new", "trials", "done", "noaccess", "assign"];
const sizes = [["16", 1536, 864], ["tablet", 1400, 900]];
const browser = await chromium.launch();
for (const [tag, width, height] of sizes) {
  const page = await browser.newPage({ viewport: { width, height } });
  for (const state of states) {
    await page.goto(pathToFileURL(path.join(dir, "mock.html")).href + "#" + state); await page.reload();
    await page.screenshot({ path: path.join(dir, `mock-${state}-${tag}.png`) });
  }
}
await browser.close();
