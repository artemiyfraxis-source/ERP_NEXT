// Рендеры окна «Выдать в цех» на пяти ширинах: node docs/design/issue-window-1227/shoot.mjs
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const { chromium } = createRequire(import.meta.url)(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const here = path.dirname(fileURLToPath(import.meta.url));
const browser = await chromium.launch();
for (const [width, height] of [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]]) {
  for (const state of ["order", "part", "hand", "done"]) {
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(`${pathToFileURL(path.join(here, "issue.html")).href}#${state}`);
    await page.screenshot({ path: path.join(here, `mock-${state}-${width}.png`) });
    await page.close();
  }
}
await browser.close();
