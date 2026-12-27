// node docs/design/ship-pack-1227/shoot.mjs — макет во всех состояниях и на пяти ширинах
import { execSync } from "node:child_process"; import { createRequire } from "node:module"; import path from "node:path";
const root = execSync("npm root -g").toString().trim(); const { chromium } = createRequire(path.join(root, "noop.js"))(path.join(root, "playwright"));
const browser = await chromium.launch();
for (const state of ["one", "boxes", "missing", "permit", "reissue"]) for (const [width, height] of [[2560, 1300], [1920, 1000], [1366, 768], [1024, 768], [390, 844]]) {
  const page = await browser.newPage({ viewport: { width, height } });
  await page.goto(new URL(`mock.html?s=${state}`, import.meta.url).href);
  const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth); if (over > 0) console.log("sideways", state, width, over);
  await page.screenshot({ path: decodeURIComponent(new URL(`mock-${state}-${width}.png`, import.meta.url).pathname.replace(/^\/(?=[A-Za-z]:)/, "")) }); await page.close();
}
await browser.close();
