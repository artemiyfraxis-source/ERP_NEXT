// node compare.mjs — макет | сделано рядом: состояние макета (элемент mock.html) слева, снимок демо справа, 1024.
import { readFileSync } from "node:fs"; import { createRequire } from "node:module"; import { execSync } from "node:child_process"; import path from "node:path"; import { fileURLToPath, pathToFileURL } from "node:url";
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const dir = path.dirname(fileURLToPath(import.meta.url));
const after = path.join(dir, "..", "after");
const pairs = [
  [0, "06-next-group-cut-1024.png", "1-rezka-ne-nachata"], [1, "07-cut-running-1024.png", "2-rezka-v-rabote"],
  [2, "10-next-group-tubes-1024.png", "3-trubki"], [3, "01-labels-ne-nachata-1024.png", "4-etiketki-ne-nachata"],
  [4, "02-downtime-before-start-window-1024.png", "5-prostoy-do-nachala"], [5, "04-submit-11-5-1024.png", "6-sdat-gruppu-11-5"],
  [6, "05-box-label-after-hand-in-1024.png", "7-podpishite-korobku"],
];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1024, height: 768 }, hasTouch: true });
await page.goto(pathToFileURL(path.join(dir, "mock.html")).href);
const blocks = page.locator("section.mo-now, .mock-window, .mock-box");
const crops = [];
for (const [index] of pairs) crops.push((await blocks.nth(index).screenshot()).toString("base64"));
const sheet = await browser.newPage({ viewport: { width: 2120, height: 800 } });
for (const [i, [, built, name]] of pairs.entries()) {
  const builtUrl = `data:image/png;base64,${readFileSync(path.join(after, built)).toString("base64")}`;
  await sheet.setContent(`<body style="margin:0;font:14px sans-serif;background:#eef1f2"><div style="display:grid;grid-template-columns:1024px 1024px;gap:24px;padding:16px;align-items:start">
    <div><b>Макет</b><br><img style="width:1024px;border:1px solid #ccc;background:#fff" src="data:image/png;base64,${crops[i]}"></div>
    <div><b>Сделано (демо 1024×768)</b><br><img style="width:1024px;border:1px solid #ccc" src="${builtUrl}"></div></div></body>`);
  await sheet.waitForTimeout(200);
  await sheet.screenshot({ path: path.join(dir, `..`, `compare-${name}.png`), fullPage: true });
}
await browser.close();
