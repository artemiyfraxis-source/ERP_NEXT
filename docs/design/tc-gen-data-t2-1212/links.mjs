// Снимок таблицы «Присоединения» листа операции с колонкой «Откуда → куда»: node docs/design/tc-gen-data-t2-1212/links.mjs
// Документ синтетический; печатный лист строится настоящим кодом (etkPrintStation.ts) через vite ssrLoadModule.
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const front = path.resolve(here, "../../../frontend");
const require = createRequire(path.join(front, "package.json"));
const { createServer } = require("vite");
function loadPlaywright() {
  try { return require("playwright"); } catch { /* глобальная установка */ }
  return require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
}
const { chromium } = loadPlaywright();
const server = await createServer({ root: front, server: { middlewareMode: true }, appType: "custom", logLevel: "error" });
const { etkStationDocumentHtml } = await server.ssrLoadModule("/src/etkPrintStation.ts");

const wire = (name, pins) => ({ name, art: name, pins });
const operation = {
  position: 1, type: "insTerm", code: "", side: "A", connector: "X1", connector_article: "DS-05",
  card: { name: "Монтаж контактов в колодку", steps: [], tooling: [] },
  housing: { n: 5, cols: 5, rows: 1, grid: [[1, 2, 3, 4, 5]], color: "#fff" },
  fields: { wires: [wire("ПВАМ 0,35 красный", [1]), wire("ПВАМ 0,35 чёрный", [2]), wire("ПВАМ 0,5 синий", [3]), wire("ПВАМ 0,5 жёлтый", [4])] },
};
const near = (pin) => ({ conn: "DS-05", pin: String(pin), label: "X1", end: "A" });
const connections = [
  { wire: "ПВАМ 0,35 красный", from: near(1), to: { conn: "DS-04", pin: "1", label: "X2", end: "B" } },
  { wire: "ПВАМ 0,35 чёрный", from: near(2), to: { end: "С1", kind: "splice", label: "Сросток 1", conn: "" } },
  { wire: "ПВАМ 0,5 синий", from: near(3), to: { end: "хвост", kind: "free", label: "", conn: "" } },
  { wire: "ПВАМ 0,5 жёлтый", from: near(4), to: { conn: "DS-04", pin: "3", label: "X2", end: "B" } },
  { wire: "ПВАМ 0,5 жёлтый", from: near(4), to: { end: "С2", kind: "splice", label: "", conn: "" } },
];
const card = (document) => ({ id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут (демо)", revision: 1, status: "Выдана", updated_at: "2026-12-10T10:00:00Z",
  document: { kit: { part_quantity: "40" }, operations: [operation], ...document } });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
for (const [name, doc] of [["links-after", { connections }], ["links-before", {}]]) {
  await page.setContent(etkStationDocumentHtml("Л", card(doc)));
  const box = page.locator("section.box", { hasText: "Присоединения" });
  await box.screenshot({ path: path.join(here, `${name}.png`) });
  console.log("ok", name);
}
await browser.close();
await server.close();
