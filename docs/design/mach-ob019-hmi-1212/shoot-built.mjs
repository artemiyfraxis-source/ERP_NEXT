// Снимает собранную панель в тех же состояниях и размерах, что макет. Станка нет: ответ «живой карточки» подставляется
// в браузере (route), запись правки/версии тоже перехватывается — к настоящему станку и серверу ничего не уходит.
//   ERP_URL=http://127.0.0.1:5360 node docs/design/mach-ob019-hmi-1212/shoot-built.mjs
import { execSync } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const here = path.dirname(fileURLToPath(import.meta.url));
const URL_ = process.env.ERP_URL ?? "http://127.0.0.1:5360";
const live = (text, diameter = 0.9) => ({ link: { code: "ok", text: "На связи", tone: "ok" }, reported_at: "2026-12-12T10:02:15+03:00", age_seconds: 2,
  live: { state: { text, tone: "ok" }, wire: { length_mm: 325.5, strip_front_mm: 5, pull_front_mm: 5, strip_back_mm: 5, pull_back_mm: 5, diameter_mm: diameter, knife_back_mm: 0.1,
    speed_feed: 40, speed_cutter: 35, speed_pipe: 30, speed_clamp_front: 25, speed_clamp_back: 25, speed_cut_slow: 10, speed_strip: 20, speed_out: 50, speed_film: 15 } } });
const states = {
  offline: { wire: "МГТФ 0,35" },
  idle: { wire: "ПВАМ 0,35", card: live("Готов") },
  running: { wire: "ПВАМ 0,35", card: live("Работает") },
  edited: { wire: "ПВАМ 0,35", card: live("Готов"), edit: true },
  failed: { wire: "ПВАМ 0,35", card: live("Готов"), edit: true, failCorrection: true, failSave: true },
  speeds: { wire: "ПВАМ 0,35", card: live("Готов"), speeds: true },
};
const browser = await pw.chromium.launch();
for (const [w, h] of [[1536, 864], [1280, 800]]) {
  for (const [name, st] of Object.entries(states)) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h } });
    const page = await ctx.newPage();
    await page.goto(URL_ + "/");
    await page.getByLabel("Логин", { exact: true }).fill("preview"); await page.getByLabel("Пароль", { exact: true }).fill("Preview-2026!");
    await page.getByRole("button", { name: /Войти/ }).click();
    await page.waitForTimeout(1500);
    await page.route("**/api/production/machines/*", route => route.request().method() === "GET" && !route.request().url().includes("equipment-setup")
      ? (st.card ? route.fulfill({ json: st.card }) : route.fulfill({ status: 502, json: { detail: "нет связи" } })) : route.continue());
    // На демо-базе у ПВАМ 0,35 нет рецепта: настоящий ответ предложения берём и подставляем в него рецепт версии 1 (только в браузере).
    if (st.card) await page.route("**/proposal?*", async route => {
      const real = await route.fetch(); const body = await real.json();
      const set = { strip_front_mm: "5.00", pull_front_mm: "5.00", strip_back_mm: "5.00", pull_back_mm: "5.00", diameter_mm: "0.80", knife_back_mm: "0.10" };
      body.values = body.values.map(v => v.key in set ? { ...v, value: set[v.key], source: "Рецепт, версия 1" } : v);
      body.recipe = { recipe_id: "00000000-0000-4000-8000-000000000019", version: 1, title: "ПВАМ 0,35 · ОБ.019", created_at: "2026-11-18T12:00:00+03:00", source: "Владелец" };
      body.publish = { recipe_id: body.recipe.recipe_id, expected_version: 1 };
      await route.fulfill({ response: real, json: body });
    });
    if (st.failCorrection) await page.route("**/corrections", route => route.fulfill({ status: 503, json: { detail: "Сервер не ответил" } }));
    if (st.failSave) await page.route("**/versions", route => route.fulfill({ status: 409, json: { detail: "рецепт уже изменён другим наладчиком" } }));
    await page.goto(URL_ + "/?section=equipmentsetup");
    await page.getByRole("button", { name: /Наладка ОБ\.019/ }).click();
    await page.getByRole("radio", { name: "Вне проекта" }).click();
    const options = await page.locator('select[name="wire"]').locator("option").allTextContents();
    await page.locator('select[name="wire"]').selectOption({ label: options.find(o => o.startsWith(st.wire)) });
    await page.getByLabel("Длина провода, мм").fill("325,5"); await page.getByLabel("Количество, шт").fill("10");
    await page.getByRole("button", { name: "Показать предложение" }).click();
    await page.waitForTimeout(st.card ? 4000 : 1500);
    if (st.edit) { const i = page.getByLabel("Диаметр реза, фактически"); await i.fill("0,78"); if (st.failCorrection) { await i.blur(); await page.waitForTimeout(600); } }
    if (st.failSave) { await page.getByRole("button", { name: /Сохранить версию/ }).click().catch(() => {}); await page.waitForTimeout(600); }
    if (st.speeds) await page.getByRole("button", { name: /Скорости станка/ }).click();
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(here, `built-${name}-${w}x${h}.png`) });
    await ctx.close();
  }
}
await browser.close();
