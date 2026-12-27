// Снимки построенного окна на своём стенде: ERP_URL=http://127.0.0.1:<порт> node docs/design/issue-window-1227/after.mjs [состояние…]
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)(path.join(execSync("npm root -g").toString().trim(), "playwright"));
const here = path.dirname(fileURLToPath(import.meta.url));
const BASE = process.env.ERP_URL;
const only = process.argv.slice(2);
const browser = await chromium.launch();
const card = (page, name) => page.locator("article", { hasText: name }).first();
async function menu(page, name, item) {
  await card(page, name).getByRole("button", { name: /Ещё действия/ }).click();
  await page.getByRole("menuitem", { name: item }).click();
}
const OPEN = {
  // Одна КБ частью: 7 из 30.
  part: async (page) => { await card(page, "801К.7").getByRole("button", { name: /^Выдать (на N шт|ещё)…/ }).click(); await page.getByLabel("Выдать сейчас, шт: КБ1").fill("7"); },
  // Весь заказ: КБ1 по штукам, КБ2 целиком, КБ3 — набранное.
  order: async (page) => { await card(page, "800К.1 · КБ1").getByRole("button", { name: "Выдать ещё…" }).click(); await page.getByLabel("Выдать КБ2", { exact: true }).check(); },
  all: async (page) => { await OPEN.order(page); await page.getByLabel("Выдать КБ3", { exact: true }).check(); },
  // Пять КБ заказа из «Выдать на N шт…»: сразу не отмечена ни одна (none), отмечены все (many).
  none: async (page) => { await card(page, "803К.2").getByRole("button", { name: "Выдать на N шт…" }).click(); },
  many: async (page) => { await OPEN.none(page); for (const kb of [1, 2, 3, 4, 5]) await page.getByLabel(`Выдать КБ${kb}`, { exact: true }).check(); await page.getByLabel("Выдать сейчас, шт: КБ1").fill("5"); },
  hand: async (page) => { await menu(page, "Ремонт стенда", "Выдать набранное…"); },
  wrong: async (page) => { await OPEN.part(page); await page.getByLabel("Выдать сейчас, шт: КБ1").fill("38"); },
  // Настоящая выдача двух штук на стенде: итог в том же окне.
  done: async (page) => {
    await page.locator("article", { hasText: "801К.7" }).first().getByRole("button", { name: /^Выдать (на N шт|ещё)…/ }).click();
    await page.getByLabel("Выдать сейчас, шт: КБ1").fill("2");
    await page.getByLabel("Получил").selectOption({ label: "Смирнова Елена — Производство" });
    await page.getByRole("button", { name: "Выдать 2 шт" }).click();
    await page.getByRole("table", { name: "Списано со склада" }).waitFor();
  },
};
for (const [width, height] of [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]]) {
  const touch = width <= 1024;
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: width < 640, locale: "ru-RU" });
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  for (const [state, open] of Object.entries(OPEN)) {
    if (only.length && !only.includes(state)) continue;
    const page = await context.newPage();
    await page.goto(`${BASE}/?section=kitting`);
    await page.getByRole("heading", { name: "Комплектация и выдача" }).waitFor();
    await card(page, "800К.1").waitFor();
    await open(page);
    const dialog = page.getByRole("dialog").last();
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(here, `after-${state}-${width}.png`) });
    const wide = await dialog.evaluate((node) => [node, ...node.querySelectorAll("*")].filter((item) => item.scrollWidth > item.clientWidth + 1 && getComputedStyle(item).overflowX !== "visible").map((item) => item.className));
    if (wide.length) console.log(width, state, "прокрутка вбок:", wide);
    await page.close();
  }
  await context.close();
}
await browser.close();
