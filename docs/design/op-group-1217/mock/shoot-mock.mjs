// node shoot-mock.mjs — снимает макет mock.html на планшете 1024×768 (касание) и телефоне 390×844, вся страница.
import { createRequire } from "node:module"; import { execSync } from "node:child_process"; import path from "node:path"; import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const dir = path.dirname(fileURLToPath(import.meta.url));
const browser = await chromium.launch();
for (const [tag, width, height] of [["1024", 1024, 768], ["390", 390, 844]]) {
  const page = await browser.newPage({ viewport: { width, height }, hasTouch: true });
  await page.goto(pathToFileURL(path.join(dir, "mock.html")).href);
  await page.screenshot({ path: path.join(dir, `mock-${tag}.png`), fullPage: true });
}
await browser.close();
