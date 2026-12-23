#!/usr/bin/env node
// Shots of the VNA bench without steps (owner 02.12.2026): «Что меряем» on top after the session, one main button, the
// result below. The analyser card of the running ERP over a MOCKED /api/production/vna-bench/* and the КБ overview
// (`/api/production/vswr/tasks/t1`) in the server's shapes — a КБ with ETK is not on the local stand.
//   ERP_URL=http://127.0.0.1:8093 SHOTS_DIR=<dir> SHOTS_PREFIX=after node scripts/demo/shoot-vna-config.mjs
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
const PREFIX = process.env.SHOTS_PREFIX || "vna-config";
mkdirSync(OUT, { recursive: true });

const at = (time) => `2026-12-02T${time}:00+01:00`;
const device = { pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
  model: "Planar S50180", serial: "11110001", s2vna_ready: true, warmup_min: 95, temperatures: { vna_c: [31.2, 30.8], acm_c: 30.9 },
  acm: { model: "ACM2520", serial: "11110002" }, refusal: null, read_at: at("10:02") };
const due = [{ kind: "weekly", due_at: at("00:00"), last_at: null, status: "ok" }, { kind: "monthly", due_at: at("00:00"), last_at: null, status: "ok" }];
const cal = { valid: true, calibrated_at: at("10:00"), valid_until: at("14:00"), reason: null, temperatures: null };
const nocal = { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
const step = (status) => [{ key: "calibration", status, result_text: null, refusal: null, finished_at: status === "passed" ? at("10:00") : null }];
const profile = { kind: "adapter", start_mhz: 1, stop_mhz: 18000, points: 2001, power_dbm: -5, ifbw_hz: 1000 };
const session = (extra = {}) => ({ id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: at("09:50"),
  operator: "Артемий", steps: step("passed"), command: null, items: [], checks: [], profile, ...extra });
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0083", position: 3, serial: "FRX.831К.КБ2.3",
  name: "Кабельная сборка SMA-C58P – SMA-C58P, RG-58 C/U, 1 000 мм", item: "КБ2" };
const adapters = [{ end: "A", instrument_id: "si-008", number: "СИ.008", name: "Переход", text: "SMA розетка – SMA розетка", characterized: true },
  { end: "B", instrument_id: "si-009", number: "СИ.009", name: "Переход", text: "SMA розетка – SMA розетка", characterized: true }];
const choices = adapters.map(({ instrument_id, number, name, text }) => ({ instrument_id, number, name, text }));
const plan = { screen_name: "ОТК — кабельная сборка", band_mhz: [10, 6000], points: 667, ifbw_hz: 1000, power_dbm: -5, traces: [],
  norm_vswr: 1.45, norm_source: "ЭТК 831К.КБ2", uncertainty: 0.03, refusal: null, adapters, adapter_choices: { port1: choices, port2: choices },
  connection_hint: "Изделие FRX.831К.КБ2.3: сторона А — к СИ.008 на порту 1, сторона Б — к СИ.009 на порту 2" };
const adhocPlan = { ...plan, band_mhz: [1, 6000], connection_hint: "Сборка SMA-C58P – SMA-C58P, RG-58 C/U, Baltic Signal BS1889, 1 000 мм: сторона А — к порту 1, сторона Б — к порту 2" };
const trace = Array.from({ length: 400 }, (_, i) => {
  const mhz = 10 + (i * (6000 - 10)) / 399;
  const v = 1.03 + 0.11 * (mhz / 6000) + 0.06 * Math.abs(Math.sin(mhz / 98)) * (0.4 + mhz / 9000);
  return { mhz: Math.round(mhz * 10) / 10, vswr: Math.round(v * 10000) / 10000 };
});
const worst = trace.reduce((a, b) => (b.vswr > a.vswr ? b : a));
const item = { id: "i1", version: 3, target: kb, plan, connections_total: 1,
  connections: [{ no: 1, status: "passed", max_vswr: worst.vswr, max_mhz: worst.mhz, measured_at: at("10:12") }],
  trace, verdict: { code: "pass", worst_vswr: worst.vswr, worst_mhz: worst.mhz, norm_vswr: 1.45, uncertainty: 0.03, reason: "Соответствует норме ЭТК", final: true },
  refusal: null, recorded_at: at("10:12"), recorded_to: "FRX.831К.КБ2.3", label_instrument_id: null };
const serial = (p, measured) => ({ position: p, serial_id: `sr${p}`, serial_number: `ПЗ-0083-000${p}`, factory_number: `FRX.831К.КБ2.${p}`,
  status: "В работе", attempts: measured ? 1 : 0, in_sample: true,
  latest: measured ? { id: `m${p}`, verdict: "pass", max_vswr: [1.19, 1.21, worst.vswr][p - 1] } : null });
const overview = (measured) => ({ task: { id: "t1", number: "ПЗ-0083", name: kb.name, quantity: 4, project: "831К.", item: "КБ2" },
  etk: { item_index: "831К.КБ2", revision: 2, current_revision: 2 },
  norm: { status: "ok", reason: "", vswr_max: 1.45, band_mhz: [10, 6000], length_m: 1, cable: "RG-58 C/U",
    ends: [{ side: "A", article: "SMA-C58P" }, { side: "B", article: "SMA-C58P" }], loss: { status: "ok", loss_max_db: 2.3 } },
  control: { mode: "all", every: null }, required: { total: 4, measured },
  serials: [1, 2, 3, 4].map((p) => serial(p, p <= measured)) });
const adhocChoices = { connectors: [{ article: "SMA-C58P", name: "Вилка SMA под RG-58", series: "SMA-male", wires: ["RG-58 C/U"], vswr_text: "1,15", vswr: 1.15, max_ghz: 6 }],
  cables: ["RG-174", "RG-316", "RG-58 C/U", "RG-58 C/U, Baltic Signal BS1889"], maker_cables: ["RG-58 C/U, Baltic Signal BS1889"] };
const adhocNorm = { status: "ok", reason: "", vswrMax: 1.45, bandMhz: [1, 6000], s21Db: 1.9, lengthM: 1, cable: { name: "RG-58 C/U, Baltic Signal BS1889", lossDbM: 0.66 },
  ends: [{ side: "A", article: "SMA-C58P", vswrText: "1,15", vswr: 1.15, maxGhz: 6 }, { side: "B", article: "SMA-C58P", vswrText: "1,15", vswr: 1.15, maxGhz: 6 }] };
const gridRefusal = { ...plan, traces: [], norm_vswr: null, adapters: [], adapter_choices: undefined, grid_step_mhz: 9.8,
  refusal: { code: "other_calibration", message: "Шаг калибровки сеанса 11,2494 МГц крупнее шага по прил. А.2 для этой КБ 9,8 МГц — нужна калибровка на более частой сетке" } };

const scenarios = {
  "1-no-session": { state: { device, calibration: nocal, due, session: null } },
  "2-own-assembly": { state: { device, calibration: nocal, due, session: session({ steps: step("pending") }) }, plan: adhocPlan, own: true },
  "3-from-otk": { state: { device, calibration: cal, due, session: session() }, plan, link: "FRX.831К.КБ2.3", overview: overview(2) },
  "4-measured": { state: { device, calibration: cal, due, session: session({ items: [item] }) }, plan, overview: overview(3) },
  "5-grid": { state: { device, calibration: cal, due, session: session() }, plan: gridRefusal, link: "FRX.831К.КБ2.3", overview: overview(2) },
};

const browser = await chromium.launch();
for (const vp of [{ tag: "16", width: 1536, height: 864 }, { tag: "tablet", width: 1400, height: 900, touch: true }, { tag: "27", width: 2560, height: 1440 }]) {
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: Boolean(vp.touch), locale: "ru-RU", timezoneId: "Europe/Berlin" });
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  const page = await context.newPage();
  let current = scenarios["1-no-session"];
  const json = (route, body) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/production/vna-bench/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/targets")) return json(route, { targets: [] });
    if (url.pathname.endsWith("/resolve")) return json(route, { candidates: [kb] });
    if (url.pathname.endsWith("/plan")) return json(route, current.plan ?? plan);
    if (url.pathname.endsWith("/adhoc/choices")) return json(route, adhocChoices);
    if (url.pathname.endsWith("/adhoc/norm")) return json(route, adhocNorm);
    return json(route, current.state);
  });
  await page.route("**/api/production/vswr/tasks/t1", (route) => json(route, current.overview ?? overview(2)));
  for (const [name, scenario] of Object.entries(scenarios)) {
    current = scenario;
    const link = scenario.link ? `&otk_serial=${encodeURIComponent(scenario.link)}` : "";
    await page.goto(`${BASE}/?section=machines&tab=vna${link}`, { waitUntil: "networkidle" });
    await page.locator(".vna-bench .vna-act").first().waitFor({ timeout: 15000 });
    if (scenario.own) {
      await page.getByRole("button", { name: "Своя сборка" }).click();
      await page.getByLabel("Кабель").fill("RG-58 C/U, Baltic Signal BS1889");
      await page.getByLabel("Разъём А (порт 1)").fill("SMA-C58P");
      await page.getByLabel("Разъём Б (порт 2)").fill("SMA-C58P");
      await page.getByLabel("Длина, мм").fill("1000");
      await page.getByText("КСВН ≤ 1,45 · 1 МГц–6 ГГц").waitFor();
      await page.getByLabel("Разъёмы осмотрены и почищены").check();
    }
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(OUT, `${PREFIX}-${name}-${vp.tag}.png`) });
  }
  await context.close();
}
await browser.close();
console.log("shots in", OUT);
