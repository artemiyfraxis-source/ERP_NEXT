// Рендер макетов TC-MOCK в PNG: node docs/design/TC-MOCK/src/shoot.mjs [фильтр]
// Playwright — из глобальной установки, как в scripts/demo/shoot.mjs.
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
const out = path.resolve(here, "..");
const url = (f, qs = "") => pathToFileURL(path.join(here, f)).href + (qs ? "?" + qs : "");

const SIZES = { 2560: [2560, 1300], 1366: [1366, 768], 1024: [1024, 768], 390: [390, 844] };
// [файл-результат, html, query, ширина]; для 2560 дополнительно пишется копия 1600 px (-1600.png)
const jobs = [
  ["sheet/01-list-tk-u-stanka", "sheet.html", "view=bench", 2560],
  ["sheet/01-list-tk-u-stanka", "sheet.html", "view=bench", 1366],
  ["sheet/02-list-tk-polnyj-sto", "sheet.html", "view=full", 2560],
  ["sheet/02-list-tk-polnyj-sto", "sheet.html", "view=full", 1366],
  ["sheet/03-prostoe-izdelie-u-stanka", "sheet.html", "view=bench&p=simple", 1366],
  ["sheet/04-montazhnik-planshet", "sheet.html", "view=bench", 1024],
  ["sheet/05-montazhnik-telefon", "sheet.html", "view=bench", 390],
  ["route/01-shema-3-bloka", "route.html", "case=3", 2560],
  ["route/01-shema-3-bloka", "route.html", "case=3", 1366],
  ["route/02-shema-6-blokov", "route.html", "case=6", 2560],
  ["route/02-shema-6-blokov", "route.html", "case=6", 1366],
  ["route/03-shema-6-pravka", "route.html", "case=6&mode=edit", 1366],
  ["route/03-shema-6-pravka", "route.html", "case=6&mode=edit", 2560],
  ["route/04-shema-6-proizvodstvo", "route.html", "case=6&mode=prod", 1366],
  ["route/04-shema-6-proizvodstvo", "route.html", "case=6&mode=prod", 2560],
  ["route/05-shema-17-blokov", "route.html", "case=17", 2560],
  ["route/05-shema-17-blokov", "route.html", "case=17", 1366],
  ["route/06-montazhnik", "route.html", "case=6&mode=worker", 1024],
  ["route/06-montazhnik", "route.html", "case=6&mode=worker", 390],
];
const prints = [
  ["sheet/06-pechat-list-operacii", "print.html", "kind=op"],
  ["sheet/07-pechat-komplekt-list", "print.html", "kind=full"],
  ["route/07-pechat-list-1-shema", "print.html", "kind=route"],
];
const befores = ["sheet", "op", "bench", "print", "r3", "r6", "r17", "edit", "prod", "worker"];

const filter = process.argv[2] || "";
const browser = await chromium.launch();
async function shot(file, html, qs, w, scale = 1, suffix = "") {
  const [vw, vh] = SIZES[w];
  const page = await browser.newPage({ viewport: { width: vw, height: vh }, deviceScaleFactor: scale });
  await page.goto(url(html, qs));
  await page.waitForTimeout(150);
  const target = path.join(out, `${file}-${w}${suffix}.png`);
  await page.screenshot({ path: target });
  await page.close();
  console.log(target);
}
for (const [file, html, qs, w] of jobs) {
  if (filter && !file.includes(filter)) continue;
  await shot(file, html, qs, w);
  if (w === 2560) await shot(file, html, qs, w, 1600 / 2560, "-1600");
}
for (const [file, html, qs] of prints) {
  if (filter && !file.includes(filter)) continue;
  const land = qs.includes("route");
  const page = await browser.newPage({ viewport: land ? { width: 1123, height: 794 } : { width: 794, height: 1123 }, deviceScaleFactor: 1.5 });
  await page.goto(url(html, qs));
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(out, `${file}.png`), fullPage: true });
  await page.close();
  console.log(file);
}
if (!filter || filter === "before") {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, deviceScaleFactor: 1 });
  await page.goto(url("before.html"));
  await page.waitForTimeout(150);
  for (const b of befores) {
    const el = await page.$(`#b-${b}`);
    if (!el) continue;
    const dir = ["sheet", "op", "bench", "print"].includes(b) ? "sheet" : "route";
    await el.screenshot({ path: path.join(out, dir, `do-${b}.png`) });
    console.log("before", b);
  }
  await page.close();
}
await browser.close();
