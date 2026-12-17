// Макеты PJ-CARD-B на токенах ERP: node make.mjs → state-*.html и PNG на трёх экранах (Playwright).
import { writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }
const css = ["styles.css", "projectCard.css", "projectWindow.css", "PageWindow.css"].map((f) => `<link rel="stylesheet" href="../../../../frontend/src/${f}">`).join("");
const names = ["Жгут питания платы", "Кабель интерфейсный", "Жгут датчиков", "Жгут силовой", "Кабель FAKRA камеры", "Жгут коммутации"];
const files = { 2: ["чертёж.pdf", "схема.dxf"], 5: ["сборочный.pdf", "э4.pdf", "спецификация.pdf", "фото образца.jpg"], 9: ["чертёж.pdf", "э4.pdf", "СБ.dxf"] };
for (const k of [12, 17, 21, 26, 31, 38]) files[k] = ["чертёж.pdf", "э4.pdf"];
const rows = Array.from({ length: 40 }, (_, i) => i + 1).map((n) => {
  const f = files[n]; const kd = f ? `<button class="link-button kd-count">${f.length} ${f.length > 4 ? "файлов" : "файла"} ▾</button>` : `<button class="link-button kd-count">Добавить</button>`;
  const tc = n % 3 ? `<button class="link-button">готова · ${3 + (n % 4)} эт.</button>` : `<span class="muted">нет</span>`;
  return `<tr><td><strong>КБ${n}</strong></td><td class="wrap">${names[n % 6]} ${n}</td><td class="num"><button class="link-button">${10 + n} ✎</button></td><td class="num">${6 + (n % 9)}</td><td>${kd}</td><td>${tc}</td><td><select><option>авто: Новый</option></select></td><td>${n % 3 ? '<select class="tone-neutral"><option>не проверена</option></select>' : '<span class="muted">—</span>'}</td><td class="kb-act"><button class="link-button kb-act-button">Количества</button> <button class="link-button kb-act-button">Снять с заказа…</button></td></tr>`;
}).join("");
const head = (tab) => `<header class="page-head kit-head"><button class="secondary small">← Проекты</button><h1>708К.</h1><span class="tone-ok">Новый ▾</span><span class="kit-head-end"><button class="secondary small">Ещё ▾</button><button class="primary">Отправить на комплектацию</button></span></header>
<div class="seg-tabs" role="tablist">${["Где сейчас", "Состав", "Спецификация", "Снабжение", "Генератор", "ТК", "Чертёж", "Маршрут", "История · 4"].map((t) => `<button role="tab" class="${t === tab ? "on" : ""}">${t}</button>`).join("")}</div>`;
const sostav = `<div class="kit-pane"><div class="table-wrap kit-sostav"><table class="grid"><thead><tr><th>КБ</th><th>Наименование</th><th class="num">Кол-во</th><th class="num">Позиций</th><th>КД</th><th>Техкарта</th><th>Этап</th><th>Проверка ТК</th><th class="kb-act">Действия</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
const picker = `<div class="kit-pane"><div class="kb-picker"><label>КБ <select><option>КБ5 · Кабель FAKRA камеры 5 · готова, 5 эт.</option></select></label><span class="muted">39 из 40 КБ с техкартой · ← → переключают</span></div><div class="panel" style="min-height:420px"><h2 style="margin:0 0 8px">ЭТК КБ5 — как сейчас (содержимое вкладки не меняется)</h2><p class="muted">Маршрут, операции, статус выпуска.</p></div></div>`;
const win = (body, title) => `<div class="pw-overlay" style="position:fixed;inset:0;background:rgba(0,26,24,.35);display:grid;place-items:center"><div class="pw-box" style="width:640px;background:var(--card);border-radius:12px"><div class="pw-form"><header class="pw-head"><h2>${title}</h2><button class="pw-close">×</button></header><div class="pw-body">${body}</div></div></div></div>`;
const kdBody = `<div class="kd-bar"><button class="secondary small">＋ файл</button><button class="secondary small">Создать в редакторе</button></div><table class="grid kd-list"><thead><tr><th>Файл</th><th>Добавлен</th><th class="kb-act">Действие</th></tr></thead><tbody>${["сборочный.pdf", "э4.pdf", "спецификация.pdf", "фото образца.jpg"].map((x, i) => `<tr><td><a class="kd-link" href="#">${x}</a></td><td class="num">${10 + i}.12.2026</td><td class="kb-act"><button class="link-button">Отвязать…</button></td></tr>`).join("")}</tbody></table>`;
const extra = `<style>.kd-count{padding:0;font-variant-numeric:tabular-nums}.kb-picker{display:flex;gap:16px;align-items:center;margin-bottom:8px}.kb-picker select{min-width:420px}.kd-link{color:var(--primary)}.kd-bar{display:flex;gap:8px}</style>`;
const pages = { "state-1-sostav": head("Состав") + sostav, "state-2-tk-picker": head("ТК") + picker, "state-3-kd-window": head("Состав") + sostav + win(kdBody, "КД КБ5 — 4 файла") };
for (const [name, body] of Object.entries(pages)) writeFileSync(path.join(here, name + ".html"), `<!doctype html><meta charset="utf-8">${css}${extra}<body><section class="page projects-page kit-card">${body}</section>`);
const browser = await pw.chromium.launch();
for (const [tag, w, h] of [["1536", 1536, 864], ["1400", 1400, 900], ["2560", 2560, 1440]]) {
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  for (const name of Object.keys(pages)) { await page.goto(pathToFileURL(path.join(here, name + ".html")).href); await page.waitForTimeout(300); await page.screenshot({ path: path.join(here, `${name}-${tag}.png`) }); }
}
await browser.close();
