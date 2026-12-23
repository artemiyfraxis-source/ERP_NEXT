#!/usr/bin/env node
// Shots of «Своя сборка» pickers and the «СИ (переход)» list on the VNA bench (owner 02.12.2026). The bench state, plan
// and СИ list are MOCKED (no VNA on the local stand); the connectors and cables come from the running ERP
// (`/adhoc/choices`, `/adhoc/norm` over the demo base after `load_cables`).
//   ERP_URL=http://127.0.0.1:8094 SHOTS_DIR=<dir> SHOTS_PREFIX=after node scripts/demo/shoot-vna-picker.mjs
import { execSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { standUrl } from "../../frontend/workerPorts.mjs";

const require = createRequire(import.meta.url);
const BASE = standUrl(fileURLToPath(new URL("../..", import.meta.url)), process.env.ERP_URL, "http://127.0.0.1:8021");

function loadPlaywright() {
  try { return require("playwright"); } catch { /* global install */ }
  return require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
}
const { chromium } = loadPlaywright();
const OUT = process.env.SHOTS_DIR || "/tmp/erp-shots";
const PREFIX = process.env.SHOTS_PREFIX || "vna-picker";
const LEGACY = process.env.LEGACY === "1";   // the datalist screen before this change
mkdirSync(OUT, { recursive: true });

const at = (time) => `2026-12-02T${time}:00+01:00`;
const device = { pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
  model: "Planar S50180", serial: "11110001", s2vna_ready: true, warmup_min: 95, temperatures: null,
  acm: { model: "ACM2520", serial: "11110002" }, refusal: null, read_at: at("10:02") };
const due = [{ kind: "weekly", due_at: at("00:00"), last_at: null, status: "ok" }];
const state = { device, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null }, due,
  session: { id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: at("09:50"), operator: "Артемий",
    steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [],
    profile: { kind: "adapter", start_mhz: 1, stop_mhz: 18000, points: 2001, power_dbm: -5, ifbw_hz: 1000 }, ports: {} } };
const plan = { screen_name: "ОТК — кабельная сборка", band_mhz: [1, 6000], points: 667, ifbw_hz: 1000, power_dbm: -5, traces: [],
  norm_vswr: 1.45, norm_source: "по комплектующим", uncertainty: 0.03, refusal: null, adapters: [], connection_hint: "Сторона А — к порту 1, сторона Б — к порту 2" };
const si = (number, serial, name, interfaces, role, series, last = null) => ({ kind: "instrument", instrument_id: number, number, name,
  serial_number: serial, interfaces_text: interfaces, last_measured_at: last, role, series });
const targets = [
  si("СИ.006", "N0X001", "Переход ADP1A 3,5 мм вилка – 3,5 мм розетка", "3.5mm вилка – 3.5mm розетка", "adapter", "3.5mm"),
  si("СИ.007", "N0X002", "Переход ADP1A 3,5 мм вилка – 3,5 мм розетка", "3.5mm вилка – 3.5mm розетка", "adapter", "3.5mm", at("18:20")),
  si("СИ.008", "N0X003", "Переход ADP3 3,5 мм розетка – 3,5 мм розетка", "3.5mm розетка – 3.5mm розетка", "adapter", "3.5mm", at("17:56")),
  si("СИ.009", "N0X004", "Переход ADP3 3,5 мм розетка – 3,5 мм розетка", "3.5mm розетка – 3.5mm розетка", "adapter", "3.5mm", at("18:04")),
  si("СИ.014", "B-322.1", "Переход BNC розетка – BNC розетка", "BNC розетка – BNC розетка", "adapter", "BNC"),
  si("СИ.015", "B-322.2", "Переход BNC розетка – BNC розетка", "BNC розетка – BNC розетка", "adapter", "BNC"),
  si("СИ.034", "S-322.1", "Переход SMA розетка – SMA розетка", "SMA розетка – SMA розетка", "adapter", "SMA", "2026-12-01T16:06:00+01:00"),
  si("СИ.035", "S-322.2", "Переход SMA розетка – SMA розетка", "SMA розетка – SMA розетка", "adapter", "SMA", "2026-12-01T16:54:00+01:00"),
  si("СИ.004", "SMA-MF06.1", "Набор мер SMA-MF06", "SMA вилка – SMA розетка", "solt_kit", "SMA"),
  si("СИ.005", null, "Комплект калибровочных мер N-тип", "Комплект калибровочных мер N-тип", "solt_kit", "N"),
];

const browser = await chromium.launch();
for (const vp of [{ tag: "16", width: 1536, height: 864 }, { tag: "tablet", width: 1400, height: 900, touch: true }]) {
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: Boolean(vp.touch), locale: "ru-RU", timezoneId: "Europe/Berlin" });
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  const page = await context.newPage();
  const json = (route, body) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/production/vna-bench/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes("/adhoc/")) return route.continue();
    if (url.pathname.endsWith("/targets")) return json(route, { targets });
    if (url.pathname.endsWith("/plan")) return json(route, plan);
    return json(route, state);
  });
  const shot = (name) => page.screenshot({ path: path.join(OUT, `${PREFIX}-${name}-${vp.tag}.png`) });
  await page.goto(`${BASE}/?section=machines&tab=vna`, { waitUntil: "networkidle" });
  await page.locator(".vna-bench .vna-act").first().waitFor({ timeout: 15000 });
  await page.getByRole("button", { name: "Своя сборка" }).click();
  await page.waitForTimeout(800);
  if (LEGACY) {
    await page.getByLabel("Кабель").fill("RG-58 C/U");
    await page.getByLabel("Разъём А (порт 1)").fill("SMA-C58P");
    await page.getByLabel("Разъём Б (порт 2)").fill("SMA-C58P");
    await page.getByLabel("Длина, мм").fill("1000");
    await page.waitForTimeout(800);
    await shot("1-row");
  } else {
    await page.getByRole("button", { name: /^Тип кабеля/ }).click();
    await page.waitForTimeout(200);
    await shot("1-cable-types");
    await page.getByRole("option", { name: /^RG-58/ }).first().dispatchEvent("mousedown");
    await page.getByRole("button", { name: /^Изготовитель кабеля/ }).click();
    await page.waitForTimeout(200);
    await shot("2-cable-makers");
    await page.getByRole("option", { name: /BS1889/ }).first().dispatchEvent("mousedown");
    await page.getByRole("button", { name: /^Серия разъёма А/ }).click();
    await page.getByRole("option", { name: "SMA", exact: true }).dispatchEvent("mousedown");
    await page.getByRole("button", { name: /^Разъём А/ }).click();
    await page.waitForTimeout(200);
    await shot("3-connector-list");
    await page.keyboard.press("Escape");
    const chosen = await page.getByRole("button", { name: /^Разъём А/ }).textContent();
    if (!/SMA-C58P/.test(chosen ?? "")) {
      await page.getByRole("button", { name: /^Разъём А/ }).click();
      await page.getByRole("combobox", { name: "Разъём А: поиск" }).fill("SMA-C58P");
      await page.keyboard.press("Enter");
    }
    await page.getByRole("button", { name: "как А" }).click();
    await page.getByLabel("Длина, мм").fill("1000");
    await page.waitForTimeout(1200);
    await shot("4-row-norm");
  }
  await page.getByRole("button", { name: "СИ (переход)" }).click();
  await page.getByRole("region", { name: "СИ для замера" }).waitFor({ timeout: 10000 }).catch(() => undefined);
  await page.waitForTimeout(600);
  await shot("5-si-list");
  await context.close();
}
await browser.close();
console.log("shots in", OUT);
