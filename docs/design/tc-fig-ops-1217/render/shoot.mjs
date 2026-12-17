// Рендер рисунков новых операций до кода (шаг 1): node docs/design/tc-fig-ops-1217/render/shoot.mjs
// Каждый случай из figures.html — PNG при ширине окна 1366 и 2560. Playwright — из глобальной установки.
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
const cases = ["lace", "lace-gap", "pot", "sdr-known", "sdr-unknown", "housing", "seal", "group"];
const browser = await chromium.launch();
for (const width of [1366, 2560]) {
  const page = await browser.newPage({ viewport: { width, height: 900 }, deviceScaleFactor: 1 });
  for (const name of cases) {
    await page.goto(`${pathToFileURL(path.join(here, "figures.html")).href}?case=${name}`);
    await page.locator(`#${name}`).screenshot({ path: path.join(here, `${name}-${width}.png`) });
    console.log("ok", name, width);
  }
  await page.close();
}
await browser.close();
