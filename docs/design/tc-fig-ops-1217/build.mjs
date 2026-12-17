// Снимки сборки (шаг 2) и сравнение «рендер | сборка» (шаг 3):  node docs/design/tc-fig-ops-1217/build.mjs [фильтр]
// Лист «У станка» собирается настоящим EtkOperationStation со стилями ERP (vite dev на 5369, без API и базы) из синтетических
// операций etkFigOpsFixtures.ts; печатный лист — etkStationDocumentHtml. Окно листа: слева маршрут 260 px, справа операция.
import { execSync } from "node:child_process";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync, existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const front = path.resolve(here, "../../../frontend");
const require = createRequire(path.join(front, "package.json"));
const { createServer } = require("vite");
function loadPlaywright() {
  try { return require("playwright"); } catch { /* глобальная установка */ }
  return require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
}
const { chromium } = loadPlaywright();
const filter = process.argv[2] || "";
const PORT = 5369;
const RENDER = { "lace-normal": "lace", "lace-gap": "lace-gap", "pot-normal": "pot", "pot-gap": "pot", "sdr2rm-known": "sdr-known", "sdr2rm-unknown": "sdr-unknown",
  "housing2rm-normal": "housing", "housing2rm-gap": "housing", "sealtube-normal": "seal", "sealtube-gap": "seal", "group-78": "group", "group-gap": "group" };

const page = (caseName) => `<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${caseName}</title></head>
<body style="margin:0;background:#8f9a9a"><div id="root"></div>
<script type="module">
import "/src/styles.css"; import "/src/responsive.css";
import React from "react"; import { createRoot } from "react-dom/client";
import { EtkOperationStation } from "/src/EtkOperationStation.tsx";
import { OPS_CASES } from "/src/etkFigOpsFixtures.ts";
const operation = OPS_CASES[${JSON.stringify(caseName)}]();
const document = { operations: [operation], build_config: {} };
const h = React.createElement;
const win = h("div", { style: { margin: "24px auto", width: "min(2400px, calc(100vw - 56px))", background: "var(--card)", borderRadius: "12px", padding: "16px 20px", boxSizing: "border-box", display: "grid", gridTemplateColumns: "260px minmax(0,1fr)", gap: "16px" } },
  h("div", { style: { border: "1px solid var(--border)", borderRadius: "12px", padding: "12px", fontSize: "14px", color: "var(--muted-foreground)" } }, "Маршрут ЭТК (рамка снимка)"),
  h("div", { id: "op" }, h(EtkOperationStation, { operation, allOps: [operation], document, number: 1, total: 1 })));
createRoot(window.document.getElementById("root")).render(win);
</script></body></html>`;

const printPage = `<!doctype html><html lang="ru"><head><meta charset="utf-8"></head><body><div id="out"></div><script type="module">
import { etkStationDocumentHtml } from "/src/etkPrintStation.ts"; import { OPS_CASES } from "/src/etkFigOpsFixtures.ts";
const name = new URLSearchParams(location.search).get("case");
const operation = OPS_CASES[name]();
const html = etkStationDocumentHtml("Лист операции", { project: "999К.1", item_index: "КБ1", status: "Черновик", revision: 1, updated_at: "2026-12-17T10:00:00", document: { kit: { project: "999К.1", index: "КБ1", name: "Жгут демо", part_quantity: "40" }, operations: [operation], build_config: {} } });
document.open(); document.write(html); document.close();
</script></body></html>`;

const server = await createServer({ root: front, server: { port: PORT, strictPort: true, fs: { allow: [path.resolve(front, "..")] } }, logLevel: "error",
  plugins: [{ name: "ops-harness", configureServer(s) {
    s.middlewares.use(async (req, res, next) => {
      const url = new URL(req.url, "http://x");
      if (url.pathname === "/__ops") { res.setHeader("content-type", "text/html"); res.end(await s.transformIndexHtml(req.url, page(url.searchParams.get("case")))); return; }
      if (url.pathname === "/__print") { res.setHeader("content-type", "text/html"); res.end(await s.transformIndexHtml(req.url, printPage)); return; }
      next();
    });
  } }] });
await server.listen();
const browser = await chromium.launch();
const out = path.join(here, "built"), side = path.join(here, "side");
mkdirSync(out, { recursive: true }); mkdirSync(side, { recursive: true });
try {
  for (const name of Object.keys(RENDER)) {
    if (filter && !name.includes(filter)) continue;
    for (const [w, hgt] of [[1366, 768], [2560, 1440]]) {
      const p = await browser.newPage({ viewport: { width: w, height: hgt } });
      await p.goto(`http://127.0.0.1:${PORT}/__ops?case=${name}`);
      await p.waitForSelector(".etk-st", { timeout: 60000 });
      await p.waitForTimeout(300);
      await p.screenshot({ path: path.join(out, `${name}-${w}.png`) });
      const fig = p.locator(".etk-st-figure, .etk-st-group").first();
      if (w === 1366 && await fig.count()) await fig.screenshot({ path: path.join(out, `${name}-fig-1366.png`) });
      // Обрезанный текст: элементы листа, у которых содержимое шире своей коробки.
      const cut = await p.evaluate(() => [...document.querySelectorAll(".etk-st *")].filter((el) => el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== "visible").map((el) => el.className).slice(0, 5));
      const wide = await p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      console.log("ok", name, w, cut.length ? `ОБРЕЗАНО: ${cut.join(",")}` : "", wide ? "ПРОКРУТКА ВБОК" : "");
      await p.close();
    }
    const pp = await browser.newPage({ viewport: { width: 794, height: 1123 } });
    await pp.goto(`http://127.0.0.1:${PORT}/__print?case=${name}`);
    await pp.waitForSelector(".op", { timeout: 60000 });
    await pp.emulateMedia({ media: "print" });
    await pp.screenshot({ path: path.join(out, `${name}-print.png`), fullPage: true });
    await pp.close();
    const render = path.join(here, "render", `${RENDER[name]}-1366.png`), built = path.join(out, `${name}-fig-1366.png`);
    const html = `<!doctype html><meta charset="utf-8"><style>body{margin:0;background:#fff;font-family:"Segoe UI",Arial,sans-serif}.r{display:flex;gap:16px;padding:10px;align-items:flex-start}.c{flex:1}.h{font:600 13px sans-serif;margin:0 0 4px;color:#3d4a5c}img{width:100%;border:1px solid #e2e4ea;display:block}</style>
<div class="r"><div class="c"><div class="h">рендер</div>${existsSync(render) ? `<img src="${pathToFileURL(render).href}">` : "нет рендера"}</div><div class="c"><div class="h">сборка</div><img src="${pathToFileURL(built).href}"></div></div>`;
    const sideHtml = path.join(tmpdir(), `tc-fig-ops-${name}-side.html`); // локальные пути — не в репозиторий
    writeFileSync(sideHtml, html);
    const sp = await browser.newPage({ viewport: { width: 2100, height: 600 } });
    await sp.goto(pathToFileURL(sideHtml).href);
    await sp.waitForTimeout(200);
    await sp.screenshot({ path: path.join(side, `${name}.png`), fullPage: true });
    await sp.close();
  }
} finally {
  await browser.close();
  await server.close();
}
