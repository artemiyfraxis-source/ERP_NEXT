// Снимки собранных рисунков и сравнение «рендер | сборка»:  node docs/design/tc-fig-build-1212/render.mjs [фильтр]
// Рисунки строятся настоящим кодом (frontend/src/etkFigures.ts) из синтетических операций (etkFigFixtures.ts) через vite ssrLoadModule.
import { execSync } from "node:child_process";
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
const renders = process.env.RENDER_DIR || path.join(here, "_renders");
const out = path.join(here, "_shots");
mkdirSync(out, { recursive: true });

const server = await createServer({ root: front, server: { middlewareMode: true }, appType: "custom", logLevel: "error" });
const fx = await server.ssrLoadModule("/src/etkFigFixtures.ts");
const figs = await server.ssrLoadModule("/src/etkDraw.ts");
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1100, height: 800 } });
const cases = fx.FIG_CASES;
for (const [name, op] of Object.entries(cases)) {
  if (filter && !name.includes(filter)) continue;
  const svg = figs.etkFigure(op(), fx.FIG_BATCH, fx.FIG_CTX[name]?.() ?? {});
  const png = path.join(renders, `${name}.png`);
  const html = `<!doctype html><meta charset="utf-8"><style>body{margin:0;background:#f7fafa;font-family:"Open Sans","Segoe UI",Arial,sans-serif}
  .row{display:flex;gap:18px;align-items:flex-start;padding:12px}.col{width:1010px}.h{font:600 14px sans-serif;margin:0 0 6px}
  .fig{width:990px;padding:8px 12px 6px;border:1px solid #e2e4ea;border-radius:12px;background:#fff;box-sizing:border-box}
  .fig svg{display:block;width:100%;height:auto}</style>
  <div class="col"><div class="h">${name} · сборка</div><div class="fig" id="b">${svg}</div></div>
  <div class="col" style="margin-top:12px"><div class="h">${name} · рендер</div>${existsSync(png) ? `<img src="file:///${png.replaceAll("\\", "/")}" style="width:990px;border:1px solid #e2e4ea">` : "(нет рендера)"}</div>`;
  const builtHtml = path.join(out, `${name}-built.html`);
  writeFileSync(builtHtml, html);
  await page.setViewportSize({ width: 1040, height: 800 });
  await page.goto(pathToFileURL(builtHtml).href);
  await page.waitForTimeout(100);
  await page.locator("#b").screenshot({ path: path.join(out, `${name}-built.png`) });
  // «рендер | сборка» рядом
  const side = `<!doctype html><meta charset="utf-8"><style>body{margin:0;background:#fff;font-family:"Open Sans","Segoe UI",Arial,sans-serif}
  .r{display:flex;gap:16px;padding:10px;align-items:flex-start}.c{flex:1}.h{font:600 13px sans-serif;margin:0 0 4px;color:#3d4a5c}img{width:100%;border:1px solid #e2e4ea;display:block}</style>
  <div class="r"><div class="c"><div class="h">рендер</div>${existsSync(png) ? `<img src="file:///${png.replaceAll("\\", "/")}">` : "нет рендера"}</div>
  <div class="c"><div class="h">сборка</div><img src="file:///${path.join(out, `${name}-built.png`).replaceAll("\\", "/")}"></div></div>`;
  await page.setViewportSize({ width: 2100, height: 800 });
  const sideHtml = path.join(out, `${name}-side.html`);
  writeFileSync(sideHtml, side);
  await page.goto(pathToFileURL(sideHtml).href);
  await page.waitForTimeout(150);
  mkdirSync(path.join(here, "side"), { recursive: true });
  await page.screenshot({ path: path.join(here, "side", `${name}.png`), fullPage: true });
  writeFileSync(path.join(out, `${name}.svg`), svg);
  console.log("ok", name, svg ? svg.length : "EMPTY");
}
await browser.close();
await server.close();
