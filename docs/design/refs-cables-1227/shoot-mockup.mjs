// node docs/design/refs-cables-1227/shoot-mockup.mjs — PNG макета на пяти ширинах
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const here = path.dirname(fileURLToPath(import.meta.url));
const browser = await chromium.launch();
for (const [width, height] of [[2560, 1300], [1920, 1000], [1366, 768], [1024, 768], [390, 844]]) {
  const page = await browser.newPage({ viewport: { width, height } });
  for (const state of ["coax", "wire", "refusal", "card", "move"]) {
    await page.goto(`${pathToFileURL(path.join(here, "mockup.html"))}?s=${state}`);
    await page.screenshot({ path: path.join(here, "mockups", `${state}-${width}.png`) });
  }
}
await browser.close();
