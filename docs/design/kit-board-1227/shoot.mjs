// Доска «Комплектация» на пяти ширинах, данные выдуманные (форма — как на проде). Экран — собранный фронтенд стенда:
//   ERP_URL=http://127.0.0.1:<порт> node docs/design/kit-board-1227/shoot.mjs before|after
//   node docs/design/kit-board-1227/shoot.mjs mock — макеты из mock.html
import { execSync } from "node:child_process"; import { createRequire } from "node:module"; import path from "node:path"; import { pathToFileURL } from "node:url";
const { chromium } = createRequire(path.join(execSync("npm root -g").toString().trim(), "noop.js"))("playwright");
const dir = import.meta.dirname; const what = process.argv[2] ?? "after"; const only = process.argv[3];
const SIZES = [[2560, 1440], [1920, 1080], [1366, 768], [1024, 768], [390, 844]];
const browser = await chromium.launch();

if (what === "mock") {
  for (const state of ["work", "waiting"]) for (const [width, height] of SIZES) {
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(`${pathToFileURL(path.join(dir, "mock.html")).href}?s=${state}`);
    await page.screenshot({ path: path.join(dir, `mock-${state}-${width}.png`) }); await page.close();
  }
  await browser.close(); process.exit(0);
}

const at = (days) => { const day = new Date(Date.now() + days * 86_400_000); return day.toISOString().slice(0, 10); };
let seq = 0;
const line = (name, extra = {}) => { seq += 1; return { id: `l${seq}`, requirement_id: `l${seq}`, article: `A-${name}`, name, unit: "шт", requirement: "40", reserved: "0", issued: "0", returned_good: "0", defective_returned: "0",
  defective_missing: "0", consumed: "0", lot: null, ...extra }; };
const lot = (id) => ({ id, warehouse: "ЦАР", grn: `PPM.26.0000${id}`, package: "", storage_location: "2B4" });
const got = (name, id = "11") => line(name, { reserved: "40", lot: lot(id) });
const none = (name, extra = {}) => line(name, { absent_at: `${at(-2)}T09:00:00+01:00`, absent_by: "Кладовщик", ...extra });
const kit = (project, kb, status, lines, extra = {}) => { seq += 1; return { id: `r${seq}`, number: `REQ.26.00000${seq + 10}`, version: 1, created_at: `${at(-6)}T09:00:00+01:00`, requester: "Технолог",
  purpose: kb ? `${project} · ${kb} · Жгут` : project, project: kb ? project : "", deadline: null, status, kind: "main", handout_location: null, return_location: null, fully_reserved: false, lines, ...extra }; };
const starts = (days) => ({ workshop_start: { planned_start: `${at(days)}T08:00:00+01:00`, task_id: "t", task_number: "ПЗ-1" } });
const many = (count, make = line) => Array.from({ length: count }, (_, index) => make(`Контакт обжимной 22–26 AWG № ${index + 1}`));

const work = () => { seq = 0; return [
  kit("901К.1", "КБ1", "Новая", many(6), { deadline: at(-1), project_cancelled: true }),
  kit("905К.2", "КБ1", "Новая", many(9), { deadline: at(2) }),
  kit("Стенд 7", "", "Новая", many(2), { deadline: at(0) }),
  kit("912К.4", "КБ2", "Новая", many(8), { deadline: at(12), ...starts(2) }),
  ...Array.from({ length: 6 }, (_, index) => kit("920К.1", `КБ${index + 1}`, "Новая", many(14), { deadline: at(20), ...starts(9) })),
  kit("931К.1", "КБ1", "Новая", many(5), { deadline: at(16) }),
  kit("933К.3", "КБ1", "Новая", many(4)),
  kit("908К.1", "КБ1", "Недоукомплектован", [got("Корпус 4P"), got("Корпус 2P"), line("Контакт гнездовой"), line("Провод 0,35 красный")], { deadline: at(1) }),
  kit("908К.1", "КБ2", "Недоукомплектован", [got("Корпус 6P"), got("Трубка термоусадочная 3/1")], { deadline: at(1) }),
  kit("Стенд 5", "", "Недоукомплектован", [got("Корпус 4P"), got("Провод 0,5 чёрный")], { deadline: at(5) }),
  // Одна позиция из двух партий — одна позиция в счёте.
  kit("916К.1", "КБ1", "Укомплектован", [got("Корпус 4P", "21"), got("Корпус 4P", "22"), got("Контакт гнездовой", "23")], { handout_place: "Зона выдачи", deadline: at(2) }),
  kit("918К.2", "КБ1", "Выдана частично", [got("Корпус 6P"), line("Стяжка 100 мм")], { deadline: at(9), ...starts(1), kb_quantity: 60, pieces_issued: 20, pieces_covered: 40, pieces_left: 40, ready_pieces: 12,
    handouts: [{ seq: 1, kind: "portion", pieces: 20, issued_at: `${at(-1)}T09:00:00+01:00`, issued_by: "Кладовщик", receiver: { staff_id: null, name: "Сидорова Анна" } }] }),
  kit("890К.1", "КБ1", "Готово", [got("Корпус 4P")], { at_closed: `${at(-3)}T09:00:00+01:00`, handouts: [{ seq: 1, kind: "whole", pieces: null, issued_at: `${at(-3)}T09:00:00+01:00`, issued_by: "Кладовщик", receiver: { staff_id: null, name: "Петров Иван" } }] }),
  kit("892К.6", "КБ2", "Готово", [got("Корпус 4P")], { at_closed: `${at(-8)}T09:00:00+01:00`, handouts: [{ seq: 1, kind: "whole", pieces: null, issued_at: `${at(-8)}T09:00:00+01:00`, issued_by: "Кладовщик", receiver: { staff_id: null, name: "Сидорова Анна" } }] }),
]; };
const waiting = () => [...work(),
  kit("925К.1", "КБ1", "Недоукомплектован", [got("Корпус 4P"), none("Разъём коаксиальный угловой", { arrival: { date: at(6), kind: "expected", overdue: false, source: "заказ 5" } }), none("Кабель RG-178, 50 Ом")], { deadline: at(8) })];

const base = process.env.ERP_URL;
for (const [state, make] of [["work", work], ["waiting", waiting]]) for (const [width, height] of SIZES) {
  if (only && only !== String(width)) continue;
  const phone = width < 700; const touch = width <= 1024;
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: phone, locale: "ru-RU" });
  const login = await context.request.post(`${base}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  const requests = make(); const page = await context.newPage();
  page.on("pageerror", (error) => console.log(state, width, "pageerror", error.message));
  await page.route(/\/api\/issues(\?.*)?$/, (route) => route.fulfill({ json: { requests, next_cursor: null } }));
  await page.route(/\/api\/issues\/found\?/, (route) => {
    const projects = {};
    for (const request of requests) for (const item of request.lines) if (request.project && !item.lot && !item.absent_at) (projects[request.project] ??= { counts: {}, found: [] }).found.push({ line_id: item.id, request_id: request.id });
    return route.fulfill({ json: { projects } });
  });
  await page.goto(`${base}/?section=kitting`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".board-card"); await page.waitForTimeout(700);
  const shot = (name) => page.screenshot({ path: path.join(dir, `${what}-${name}-${width}.png`) });
  await shot(state);
  const { side, small } = await page.evaluate(() => ({ side: document.documentElement.scrollWidth - innerWidth + "/" + [...document.querySelectorAll(".board-columns")].map((node) => node.scrollWidth - node.clientWidth),
    small: [...document.querySelectorAll(".board button")].filter((node) => node.offsetParent && node.getBoundingClientRect().height < 40).map((node) => node.textContent).slice(0, 5) }));
  console.log(state, width, "вбок", side, touch ? `ниже 40 px: ${JSON.stringify(small)}` : "");
  if (phone && what === "after") {
    for (const [tab, name] of [["Ждёт поставки", "wait"], ["Набирается", "picking"], ["К выдаче", "issue"]]) { await page.getByRole("tab", { name: new RegExp(`^${tab}`) }).click(); await shot(`${state}-${name}`); }
    await page.getByRole("button", { name: /^Отбор/ }).click(); await shot(`${state}-filters`);
  }
  await context.close();
}
await browser.close();
