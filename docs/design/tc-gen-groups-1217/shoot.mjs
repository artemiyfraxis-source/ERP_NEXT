// Рендер макета tc-gen-groups-1217 (выдуманные данные): node docs/design/tc-gen-groups-1217/shoot.mjs
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
function loadPlaywright() {
  try { return require("playwright"); } catch { /* глобальная установка */ }
  return require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
}
const { chromium } = loadPlaywright();
const here = path.dirname(fileURLToPath(import.meta.url));
const browser = await chromium.launch();
for (const [file, v] of [["m1-zalivka", "pot"], ["m2-kopiya-razema", "copy"], ["m3-operacii-x-n", "ops"]]) {
  const page = await browser.newPage({ viewport: { width: 1536, height: 900 }, deviceScaleFactor: 1 });
  await page.goto(pathToFileURL(path.join(here, "mockup.html")).href + "?v=" + v);
  const box = await page.locator(`#${v}`).boundingBox();
  await page.screenshot({ path: path.join(here, `${file}.png`), clip: { x: 0, y: 0, width: 1536, height: Math.ceil(box.y + box.height + 16) } });
  await page.close();
}
await browser.close();
