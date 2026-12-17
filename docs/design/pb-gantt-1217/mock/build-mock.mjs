// Mockup generator: static HTML on the real ERP tokens/classes, shot with Playwright. Usage: node build-mock.mjs
import { writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
let pw; try { pw = require("playwright"); } catch { pw = require(path.join(execSync("npm root -g").toString().trim(), "playwright")); }

const DAYS = ["14.12", "15.12", "16.12", "17.12", "18.12"], WD = ["пн", "вт", "ср", "чт", "пт"];
const H0 = 8, H1 = 17; // shift 08:00-17:00
const frac = (d, h) => (d + (h - H0) / (H1 - H0)) / DAYS.length;
const NOW = [3, 11.33];
const CSS = "../../../../frontend/src/";
const colors = { "999К.3": 1, "708К.2": 2, "830К.1": 3, "604К.4": 4 };
// bar = [project, item, pf, day, startH, durH, state]
const people = {
  "ЦАР": [
    ["Смирнова Анна", [
      ...[8.0, 8.5, 9.1, 9.7, 10.4, 11.0].map((h) => ["999К.3", "КБ1", "Опрессовка", 0, h, 0.45, "done"]),
      ...[8.2, 8.8, 9.4, 10.0, 10.6, 11.2, 11.8].map((h) => ["999К.3", "КБ1", "Пайка", 1, h, 0.4, "done"]),
      ...[8.0, 8.6, 9.2, 9.8, 10.4].map((h) => ["999К.3", "КБ2", "Резка", 2, h, 0.45, "done"]),
      ["708К.2", "КБ1", "ПФ 4 · Ветвь X1", 2, 13, 1.5, "missed"],
      ["999К.3", "КБ2", "Опрессовка", 3, 9, 0.4, "run"],
      ...[11.5, 12.0, 13.0, 13.5, 14.0, 14.5].map((h) => ["999К.3", "КБ2", "Опрессовка", 3, h, 0.4, "plan"]),
      ...[8.2, 8.7, 9.2, 9.7].map((h) => ["999К.3", "КБ3", "Пайка", 4, h, 0.4, "plan"]),
    ]],
    ["Волков Игорь", [
      ["708К.2", "КБ1", "ПФ 4 · Ветвь X1", 0, 9, 3, "missed"],
      ["830К.1", "КБ1", "Сборка корпуса", 1, 8.5, 6, "done"],
      ["830К.1", "КБ1", "Затяжка", 2, 8.5, 3.5, "late"],
      ["604К.4", "КБ2", "Лужение", 3, 12.5, 3, "plan"],
      ["604К.4", "КБ2", "Пайка", 4, 8.5, 5, "plan"],
    ]],
    ["Иванов Пётр", [
      ["604К.4", "КБ1", "Маркировка", 0, 8.5, 2, "done"],
      ["999К.3", "КБ1", "Контроль", 1, 13, 2, "done"],
      ["708К.2", "КБ2", "Сборка", 3, 8.5, 2.5, "run"],
    ]],
  ],
  "ЖУК": [
    ["Кузнецов Олег", [
      ...[8.0, 8.5, 9.0, 9.6].map((h) => ["999К.3", "КБ4", "Резка", 1, h, 0.35, "done"]),
      ...[9.0, 9.6, 10.2, 10.8, 11.4].map((h) => ["999К.3", "КБ4", "Опрессовка", 3, h, 0.4, "plan"]),
      ["830К.1", "КБ2", "Сборка", 4, 9, 5, "plan"],
    ]],
    ["Сидоров Лев", [["708К.2", "КБ3", "Резка", 2, 9, 4, "late"]]],
  ],
};
const works = (n) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? "работа" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "работы" : "работ"}`;
const SHORT = 64, GAP = 48;
function render(site, laneW) {
  const rows = people[site].map(([name, bars]) => {
    const px = (b) => ({ s: frac(b[3], b[4]) * laneW, w: Math.max(((b[5]) / (H1 - H0) / DAYS.length) * laneW, 12) });
    // group: same task (project+item+state class), short, adjacent
    const sorted = [...bars].sort((a, b) => px(a).s - px(b).s);
    const units = [];
    for (const b of sorted) {
      const last = units[units.length - 1];
      const short = px(b).w < SHORT && b[6] !== "late";
      if (last && short && last.short && last.bars[0][0] === b[0] && last.bars[0][1] === b[1] && last.bars[0][3] === b[3]
        && px(b).s - last.end <= GAP) { last.bars.push(b); last.end = Math.max(last.end, px(b).s + px(b).w); }
      else units.push({ bars: [b], short, start: px(b).s, end: px(b).s + px(b).w });
    }
    // lanes: greedy
    const laneEnds = [];
    const placed = units.map((u) => {
      const w = Math.max(u.end - u.start, u.bars.length > 1 ? 104 : 12);
      let l = laneEnds.findIndex((e) => e <= u.start); if (l < 0) l = laneEnds.length; laneEnds[l] = u.start + w;
      return { u, l, w };
    });
    const n = Math.max(1, laneEnds.length), step = 26, one = 34, top = 6;
    const barH = n === 1 ? one : step - 2, height = top + (n === 1 ? one : n * step - 2) + 6;
    const html = placed.map(({ u, l, w }) => {
      const b = u.bars[0], cls = ["rb-bar", `p${colors[b[0]]}`];
      const st = u.bars.some((x) => x[6] === "late") ? "late" : u.bars.some((x) => x[6] === "missed") ? "missed" : u.bars.every((x) => x[6] === "done") ? "done" : u.bars.some((x) => x[6] === "run") ? "run" : "plan";
      cls.push(st); if (u.bars.length > 1) cls.push("group"); if (n > 1) cls.push("thin");
      const label = `${b[0]} ${b[1]}`;
      const inner = u.bars.length > 1 ? `<b>${label}</b><span class="rb-bar-s">${works(u.bars.length)}</span>` : w >= 90 ? `<b>${label}</b><span class="rb-bar-s">${b[2]}</span>` : w >= 45 ? `<b>${label}</b>` : "";
      return `<button class="${cls.join(" ")}" style="left:${u.start}px;width:${w}px;top:${top + l * step}px;height:${barH}px" title="${label} · ${b[2]}">${inner}</button>`;
    }).join("");
    const free = name.startsWith("Смирнова") ? "2,6" : name.startsWith("Волков") ? "9,4" : "13,9";
    return `<div class="rb-row"><div class="rb-name"><b>${name}</b><small>свободно ${free} ч</small></div>
      <div class="rb-lane" style="height:${height}px"><div class="rb-cols" style="grid-template-columns:repeat(5,1fr)">${DAYS.map(() => "<i></i>").join("")}</div>
      <div class="rb-past" style="width:${frac(...NOW) * 100}%"></div><div class="rb-now" style="left:${frac(...NOW) * 100}%"></div>${html}</div></div>`;
  }).join("");
  return `<section class="panel" style="padding:0;margin-bottom:12px"><div class="rb-toolbar"><h2>Гант по людям · ${site}</h2><span class="rb-period">14.12–18.12.2026</span></div>
  <div class="rb-gantt"><div class="rb-g"><div class="rb-row rb-head"><div class="rb-name">Монтажник</div><div class="rb-lane rb-days" style="grid-template-columns:repeat(5,1fr)">${DAYS.map((d, i) => `<div class="rb-day${i === 3 ? " today" : ""}"><b>${d}</b>${WD[i]}${i === 3 ? " · сегодня" : ""}</div>`).join("")}</div></div>${rows}</div></div>
  <div class="rb-legend">${["999К.3", "708К.2", "830К.1", "604К.4"].map((p) => `<span><i class="p${colors[p]}"></i>${p}</span>`).join("")}<span><i class="late"></i>затянулось</span></div>
  <div class="rb-gantt-states"><span><i class="missed"></i>не начато, срок прошёл</span><span><i class="group"></i>«КБ · N работ» — короткие работы одной КБ подряд, щелчок открывает список</span></div></section>`;
}
const page = (inner, theme = "") => `<!doctype html><html lang="ru" ${theme ? `data-theme="${theme}"` : ""}><head><meta charset="utf-8"><link rel="stylesheet" href="${CSS}styles.css"><link rel="stylesheet" href="${CSS}resourceBoard.css"><link rel="stylesheet" href="${CSS}resourceGantt.css"><style>body{padding:16px;min-width:0}</style></head><body>${inner}</body></html>`;
const popover = `<div class="rb-pop" style="position:absolute;left:560px;top:280px"><h3>999К.3 КБ2 · 6 работ</h3><div class="rb-pop-l">Смирнова Анна · 17.12 11:30 – 14:50 · сдано 1 из 6</div>
<ul class="rb-pop-list"><li><button class="link-button">Опрессовка</button><span class="rb-pop-l">11:30–11:54 · в работе</span></li><li><button class="link-button">Опрессовка</button><span class="rb-pop-l">12:00–12:24 · план</span></li><li><button class="link-button">Опрессовка</button><span class="rb-pop-l">13:00–13:24 · план</span></li></ul></div>
<div class="rb-pop" style="position:absolute;left:260px;top:430px"><h3>708К.2 КБ1 · ПФ 4 · Ветвь X1</h3><div class="rb-pop-l">Волков Игорь · ПЗ-0007 × 40 шт</div><div class="rb-pop-l">План <b>14.12 09:00 – 12:00</b></div><div class="rb-pop-l">Факт: сдано <b>0 из 40</b></div><div class="rb-pop-warn">Не начато, срок прошёл — работу не брали</div></div>`;
const jobs = [
  ["week-1536", 1536, page(render("ЦАР", 1536 - 32 - 172) + render("ЖУК", 1536 - 32 - 172)), 864],
  ["week-1400", 1400, page(render("ЦАР", 1400 - 32 - 172)), 560],
  ["week-1536-dark", 1536, page(render("ЦАР", 1536 - 32 - 172), "dark"), 560],
  ["popovers-1536", 1536, page(render("ЦАР", 1536 - 32 - 172) + popover), 860],
];
const browser = await pw.chromium.launch();
for (const [name, w, html, h] of jobs) {
  const file = new URL(`./${name}.html`, import.meta.url);
  writeFileSync(file, html);
  const pg = await browser.newPage({ viewport: { width: w, height: h } });
  await pg.goto(file.href); await pg.screenshot({ path: fileURLToPath(new URL(`./${name}.png`, import.meta.url)) });
}
await browser.close();
