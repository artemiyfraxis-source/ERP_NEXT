// Доска «Приёмка с производства» на пяти ширинах, данные придуманные (data.mjs). Экран — собранный фронтенд стенда:
//   ERP_URL=http://127.0.0.1:<порт> node docs/design/ship-board-1227/shoot.mjs before|after [ширина]
//   node docs/design/ship-board-1227/shoot.mjs mock — макеты из mock.html
import { execSync } from "node:child_process"; import { createRequire } from "node:module"; import path from "node:path"; import { pathToFileURL } from "node:url";
import { board } from "./data.mjs";
const { chromium } = createRequire(path.join(execSync("npm root -g").toString().trim(), "noop.js"))("playwright");
const dir = import.meta.dirname; const what = process.argv[2] ?? "after"; const only = process.argv[3];
const SIZES = [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]].filter(([width]) => !only || only === String(width));
const browser = await chromium.launch();
const file = (name, width) => ({ path: path.join(dir, `${what}-${name}-${width}.png`) });

if (what === "mock") {
  for (const [width, height] of SIZES) for (const state of ["work", "five", ...(width === 390 ? ["accept"] : [])]) {
    const page = await browser.newPage({ viewport: { width, height } });
    await page.addInitScript((data) => { window.DATA = data; }, board(state === "accept" ? "work" : state));
    await page.goto(`${pathToFileURL(path.join(dir, "mock.html")).href}?s=${state}`);
    await page.screenshot(file(state, width)); await page.close();
  }
  await browser.close(); process.exit(0);
}

const base = process.env.ERP_URL;
async function open(width, height, data) {
  const phone = width < 700; const touch = width <= 1024;
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: phone, locale: "ru-RU" });
  const login = await context.request.post(`${base}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  const page = await context.newPage();
  page.on("pageerror", (error) => console.log(width, "pageerror", error.message));
  await page.route(/\/api\/shipping\/intake$/, (route) => route.fulfill({ json: { rows: data.rows } }));
  await page.route(/\/api\/shipping\/shipments(\?.*)?$/, (route) => route.fulfill({ json: { shipments: data.shipments } }));
  await page.route(/\/api\/shipping\/item-addressees\?/, (route) => route.fulfill({ json: { items: [] } }));
  await page.goto(`${base}/?section=intake`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".board-card"); await page.waitForTimeout(700);
  return { page, context };
}
for (const [width, height] of SIZES) for (const state of ["work", "five"]) {
  const { page, context } = await open(width, height, board(state));
  const phone = width < 700; const shot = (name) => page.screenshot(file(name, width));
  await shot(state);
  console.log(state, width, "вбок", await page.evaluate(() => `${document.documentElement.scrollWidth - innerWidth}/${[...document.querySelectorAll(".board-columns")].map((node) => node.scrollWidth - node.clientWidth)}`),
    width <= 1024 ? await page.evaluate(() => JSON.stringify([...document.querySelectorAll(".board button")].filter((node) => node.offsetParent && node.getBoundingClientRect().height < 40).map((node) => node.textContent).slice(0, 6))) : "");
  if (state === "work" && what === "after") {
    if (phone) {
      for (const [tab, name] of [["Упаковано", "packed"], ["На отгрузку", "toship"], ["Отгружено", "shipped"]]) { await page.getByRole("tab", { name: new RegExp(`${tab}`) }).click(); await shot(name); }
      await page.getByRole("button", { name: /^Отбор/ }).click(); await shot("filters");
    } else { await page.getByRole("button", { name: /Ждут файл УПД/ }).click(); await shot("files"); }
  }
  if (state === "work") {
    // «Принять досрочно…» у проекта на шесть КБ в работе.
    if (phone && what === "after") await page.getByRole("tab", { name: /Производство/ }).click();
    await page.getByRole("button", { name: /^Ещё действия: 963К\.1/ }).first().click();
    await page.getByRole("menuitem", { name: "Принять досрочно…" }).click(); await page.waitForTimeout(300); await shot("accept");
  }
  await context.close();
}
await browser.close();
