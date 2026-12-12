// Рендер макетов TC-MOCK-FIG в PNG: node docs/design/TC-MOCK-FIG/shoot.mjs [фильтр]
// Playwright — из глобальной установки, как в scripts/demo/shoot.mjs. Масштаб 1.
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
const url = (qs) => pathToFileURL(path.join(here, "figures.html")).href + "?" + qs;

// [файл, fig, v]
const blocks = [
  ["01-rezka-normal", 1, "normal"], ["01-rezka-gap", 1, "gap"],
  ["02-obzhim-normal", 2, "normal"], ["02-obzhim-calc", 2, "calc"], ["02-obzhim-gap", 2, "gap"],
  ["03-izol-nakonechnik-normal", 3, "normal"], ["03-izol-nakonechnik-gap", 3, "gap"],
  ["04-kolodka-normal", 4, "normal"], ["04-kolodka-gap", 4, "gap"],
  ["04-kolodka-20-normal", 4, "large"], ["04-kolodka-20-gap", 4, "large-gap"],
  ["04b-cepi-vse", 10, "nets"], ["04b-cepi-chast", 10, "part"], ["04b-cepi-net-odnocvet", 10, "same"], ["04b-cepi-net-raznocvet", 10, "none"],
  ["05-pajka-normal", 5, "normal"], ["05-pajka-gap", 5, "gap"],
  ["06-srostok-normal", 6, "normal"], ["06-srostok-gap", 6, "gap"],
  ["06-srostok-doc-odin", 6, "doc-one"], ["06-srostok-doc-neskolko", 6, "doc-multi"], ["06-srostok-doc-gap", 6, "doc-gap"],
  ["06-srostok-sets-odin", 6, "sets-one"], ["06-srostok-sets-neskolko", 6, "sets-multi"],
  ["07-trubka-metka-normal", 7, "normal"], ["07-trubka-metka-gap", 7, "gap"],
  ["07-trubka-doc-provoda", 7, "doc-wire"], ["07-trubka-doc-usadka-razem", 7, "doc-heat"], ["07-trubka-doc-srostok", 7, "doc-splice"], ["07-trubka-doc-metki", 7, "doc-marks"], ["07-trubka-doc-gap", 7, "doc-gap"],
  ["08-zashchita-normal", 8, "normal"], ["08-zashchita-opletka", 8, "braid"], ["08-zashchita-gap", 8, "gap"],
  ["08-zashchita-doc-trubka", 8, "doc-tube"], ["08-zashchita-doc-opletka", 8, "doc-braid"], ["08-zashchita-doc-gap", 8, "doc-gap"],
  ["09-rezka-trubok-normal", 9, "normal"], ["09-rezka-trubok-gap", 9, "gap"],
];
const fulls = [["full-02-1366", 2, "calc"], ["full-06-1366", 6, "normal"]];
const filter = process.argv[2] || "";
const browser = await chromium.launch();
for (const [file, fig, v] of blocks) {
  if (!file.includes(filter)) continue;
  const page = await browser.newPage({ viewport: { width: 1100, height: 700 }, deviceScaleFactor: 1 });
  await page.goto(url(`fig=${fig}&v=${v}`));
  await page.waitForTimeout(150);
  await page.locator("#fig").screenshot({ path: path.join(here, file + ".png") });
  await page.close();
  console.log(file);
}
for (const [file, fig, v] of fulls) {
  if (!file.includes(filter)) continue;
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 1 });
  await page.goto(url(`fig=${fig}&v=${v}&full=1`));
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(here, file + ".png") });
  await page.close();
  console.log(file);
}
await browser.close();
