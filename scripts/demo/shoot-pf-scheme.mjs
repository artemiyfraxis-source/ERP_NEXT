#!/usr/bin/env node
// Снимки схемы ПФ карточки ЭТК в размерах макетов TC-MOCK (2560×1300, 1366×768, 1024×768, 390×844).
//   node scripts/demo/shoot-pf-scheme.mjs --out <папка вне репозитория> <проект/КБ> [<проект/КБ> ...]
//   node scripts/demo/shoot-pf-scheme.mjs --out C:/shots/before "999К.2/КБ1" "708К.2/КБ1" "999К.3/КБ1"
// Карточка — «проект/индекс КБ» (как в списке «Техкарты проектов»). Файл: <папка>/<проект>-<КБ>-<ширина>.png
// («К» → K, «КБ» → KB: имя без кириллицы).
//   --out <папка>   обязательно: куда класть PNG; по умолчанию папки нет, чтобы снимки не попали в репозиторий
//                   (путь внутри репозитория отвергается)
//   --url <адрес>   стенд (или ERP_URL; по умолчанию демо http://127.0.0.1:8021)
//   --sizes 1366,390  только эти ширины (по умолчанию все: 2560, 1600, 1366, 1024, 390)
//   --wait <мс>     пауза после открытия окна (по умолчанию 800: схема подгоняет масштаб)
// Логин/пароль: ERP_LOGIN / ERP_PASSWORD (по умолчанию демо preview / Preview-2026!).
// Снимается видимая часть окна (viewport), как у макетов, не вся страница. Скрипт не пишет в базу.
import { execSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { standUrl } from "../../frontend/workerPorts.mjs";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  try { return require("playwright"); } catch { /* глобальная установка */ }
  const root = execSync("npm root -g").toString().trim();
  return require(path.join(root, "playwright"));
}
const { chromium } = loadPlaywright();

const SIZES = { 2560: [2560, 1300], 1600: [1600, 900], 1366: [1366, 768], 1024: [1024, 768], 390: [390, 844] };

const args = process.argv.slice(2);
const opts = { out: "", url: process.env.ERP_URL || "", sizes: Object.keys(SIZES), wait: 800 };
const cards = [];
for (let i = 0; i < args.length; i += 1) {
  const a = args[i];
  if (a === "--out") opts.out = args[++i] || "";
  else if (a === "--url") opts.url = args[++i] || opts.url;
  else if (a === "--sizes") opts.sizes = (args[++i] || "").split(",").map((s) => s.trim()).filter(Boolean);
  else if (a === "--wait") opts.wait = Number(args[++i]) || opts.wait;
  else cards.push(a);
}
const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "..", "..");
if (!opts.out || !cards.length || opts.sizes.some((s) => !SIZES[s])) {
  console.error('usage: node scripts/demo/shoot-pf-scheme.mjs --out <папка вне репозитория> [--url <стенд>] [--sizes 2560,1366,1024,390] "<проект>/<КБ>" ...');
  process.exit(2);
}
opts.url = standUrl(repoRoot, opts.url, "http://127.0.0.1:8021");
const out = path.resolve(opts.out);
const rel = path.relative(repoRoot, out);
if (!rel.startsWith("..") && !path.isAbsolute(rel)) {
  console.error(`--out ${out} лежит внутри репозитория: снимки кладём вне его (скриншоты в git не попадают)`);
  process.exit(2);
}
mkdirSync(out, { recursive: true });

const safe = (text) => text.replace(/[Кк]/g, "K").replace(/Б/g, "B").replace(/[^A-Za-z0-9._-]+/g, "_");

const browser = await chromium.launch();
let failed = 0;
for (const width of opts.sizes) {
  const [w, h] = SIZES[width];
  const context = await browser.newContext({ viewport: { width: w, height: h }, locale: "ru-RU", hasTouch: w <= 1024 });
  const login = await context.request.post(`${opts.url}/api/auth/login`, {
    data: { login: process.env.ERP_LOGIN || "preview", password: process.env.ERP_PASSWORD || "Preview-2026!" },
  });
  if (!login.ok()) throw new Error(`вход не удался: ${login.status()} ${await login.text()}`);
  const list = await (await context.request.get(`${opts.url}/api/techcards/projects`)).json();
  const rows = list.cards || list.items || list.projects || list;
  const page = await context.newPage();
  for (const spec of cards) {
    const [project, index = "КБ1"] = spec.split("/");
    const row = (Array.isArray(rows) ? rows : []).find((c) => c.project === project && c.item_index === index);
    if (!row) { console.error(`нет карточки ${project} ${index} на ${opts.url}`); failed += 1; continue; }
    await page.goto(`${opts.url}/?section=techcards&card=${row.id}`, { waitUntil: "domcontentloaded" });
    // Схема ПФ — вкладка окна ЭТК («Схема ПФ <число блоков>»); без неё лист открывается на операциях.
    const tab = page.getByRole("tab", { name: /Схема ПФ/ }).first();
    await tab.waitFor({ state: "visible", timeout: 20000 }).then(() => tab.click()).catch(() => undefined);
    // Схема — «Схема полуфабрикатов» (текущая) или будущий PfScheme; ждём любую и даём ей подогнать масштаб.
    const scheme = page.locator('section.etk-route, [aria-label="Схема полуфабрикатов"], .pf-scheme').first();
    try { await scheme.waitFor({ state: "visible", timeout: 20000 }); }
    catch { console.error(`схема не появилась: ${project} ${index} (${width})`); failed += 1; }
    await scheme.scrollIntoViewIfNeeded().catch(() => undefined);
    await page.waitForTimeout(opts.wait);
    const file = path.join(out, `${safe(project)}-${safe(index)}-${width}.png`);
    await page.screenshot({ path: file });
    console.log(file);
  }
  await context.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
