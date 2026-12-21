// ERP_URL=http://127.0.0.1:8211 node docs/design/sh-card-1218/shoot-built.mjs <out dir>
// Снимки собранной карточки на демо-стенде: администратор (обзор, окно «Все задачи», тёмная тема), монтажник, новый
// сотрудник — в 1536×864 и на планшете 1400×900 (касание).
import { execSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const BASE = process.env.ERP_URL || "http://127.0.0.1:8211";
const out = process.argv[2] || "shots";
mkdirSync(out, { recursive: true });
const people = [
  ["admin", "preview", "Preview-2026!"],
  ["operator", "smirnova.op", "Demo-2026!"],
  ["newbie", process.env.NEWBIE_LOGIN || "newbie.demo", "Demo-2026!"],
];
const sizes = [["16", { width: 1536, height: 864 }, false], ["tablet", { width: 1400, height: 900 }, true]];
const browser = await pw.chromium.launch();
for (const [tag, viewport, touch] of sizes) {
  for (const [who, login, password] of people) {
    const context = await browser.newContext({ viewport, hasTouch: touch, locale: "ru-RU" });
    const res = await context.request.post(`${BASE}/api/auth/login`, { data: { login, password } });
    if (!res.ok()) { console.error(`login ${login}: ${res.status()}`); await context.close(); continue; }
    const page = await context.newPage();
    await page.goto(`${BASE}/?section=card`, { waitUntil: "load" });
    await page.getByRole("heading", { level: 1 }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(out, `${who}-${tag}.png`) });
    if (who === "admin") {
      await page.getByRole("button", { name: /^Все задачи \(/ }).click();
      await page.waitForTimeout(400);
      const boxes = page.getByRole("dialog").getByRole("checkbox");
      for (let i = 1; i <= 6; i += 1) await boxes.nth(i).check();
      await page.screenshot({ path: path.join(out, `window-${tag}.png`) });
      await page.keyboard.press("Escape");
      await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
      await page.waitForTimeout(200);
      await page.screenshot({ path: path.join(out, `admin-dark-${tag}.png`) });
    }
    await context.close();
  }
}
await browser.close();
