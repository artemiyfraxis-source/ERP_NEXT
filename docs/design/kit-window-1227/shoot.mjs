// node docs/design/kit-window-1227/shoot.mjs — макеты окна «Набор» на пяти ширинах
import { execSync } from "node:child_process"; import { createRequire } from "node:module"; import path from "node:path"; import { pathToFileURL } from "node:url";
const { chromium } = createRequire(path.join(execSync("npm root -g").toString().trim(), "noop.js"))("playwright");
const browser = await chromium.launch(); const dir = import.meta.dirname;
for (const [state, sizes] of [["big", [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]]], ["scan", [[1366, 768], [390, 844]]], ["mixed", [[1366, 768], [1920, 1080]]], ["closed", [[1366, 768]]]])
  for (const [width, height] of sizes) {
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(`${pathToFileURL(path.join(dir, "mock.html")).href}?s=${state}`);
    await page.screenshot({ path: path.join(dir, `mock-${state}-${width}.png`) }); await page.close();
  }
await browser.close();
