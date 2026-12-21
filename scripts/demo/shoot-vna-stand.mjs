#!/usr/bin/env node
// Shots of the VNA window as the bench itself (VNA-T1, concept A «Схема стенда», docs/design/vna-bench-2026-12-21):
// ten states — open · incomplete · ready · measuring · pass · fail · block · three · si · own — at 1536, 1366 and 1920 wide,
// over a MOCKED
// /api/production/vna-bench/* (never a real instrument). Everything else comes from a local ERP (own ports, e.g. api 8257 /
// web 5457, login preview / Preview-2026!). Inventory numbers, serials and ГРН below are invented.
//   ERP_URL=http://127.0.0.1:5457 SHOTS_DIR=<dir> node scripts/demo/shoot-vna-stand.mjs [state ...]
import { execSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  try { return require("playwright"); } catch { /* global install */ }
  return require(path.join(execSync("npm root -g").toString().trim(), "playwright"));
}
const { chromium } = loadPlaywright();
const BASE = process.env.ERP_URL || "http://127.0.0.1:5457";
const OUT = process.env.SHOTS_DIR || "/tmp/erp-shots";
mkdirSync(OUT, { recursive: true });

const at = (time) => `2026-12-21T${time}:00+03:00`;
const part = (number, name, text, article, serial, grn) => ({ number, name, text, article, serial_number: serial, grn });
const cable1 = part("СИ.100", "Кабель порта 1 C50SMNM.2", "SMA вилка – N вилка, 0,6 м", "C50SMNM.2", "K100-26", "FRX.26.000100");
const cable2 = part("СИ.101", "Кабель порта 2 C50SMNM.2", "SMA вилка – N вилка, 0,6 м", "C50SMNM.2", "K101-26", "FRX.26.000101");
const perm1 = part("СИ.006", "Переход ADP1A-35M-35F", "3,5 мм вилка – 3,5 мм розетка", "ADP1A-35M-35F", "TST-006", "FRX.26.000006");
const perm2 = part("СИ.007", "Переход ADP1A-35M-35F", "3,5 мм вилка – 3,5 мм розетка", "ADP1A-35M-35F", "TST-007", "FRX.26.000007");
const device = { pc_name: "ОТК-ВАЦ", agent_online: true, vna_online: true, agent_version: "2.14.0", instrument_number: "СИ.002", instrument_id: "si-002",
  model: "Planar S50180", serial: "99000001", s2vna_ready: true, warmup_min: 95, temperatures: { vna_c: [31.2, 30.8], acm_c: 30.9 },
  acm: { model: "ACM", serial: "99000002" }, refusal: null, read_at: at("14:20") };
const due = [{ kind: "weekly", due_at: at("00:00"), last_at: at("10:00"), status: "due" }, { kind: "monthly", due_at: "2027-01-16T00:00:00+03:00", last_at: at("10:00"), status: "ok" }];
const calibration = { valid: true, calibrated_at: at("13:50"), valid_until: at("23:50"), reason: null, temperatures: null };
const steps = [{ key: "calibration", status: "passed", result_text: "двухпортовая, 1601 точка", refusal: null, finished_at: at("13:55") }];
const stand = { source: "card", ports: [{ port: 1, cables: [cable1], permanent: [perm1] }, { port: 2, cables: [cable2], permanent: [perm2] }] };
const session = (extra = {}) => ({ id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: at("13:49"), operator: "Петров И. С.",
  steps, command: null, items: [], checks: [], ports: {}, cables: [{ port: 1, cable: cable1, adapter: perm1 }, { port: 2, cable: cable2, adapter: perm2 }], ...extra });

const trace = Array.from({ length: 121 }, (_, i) => { const mhz = 1 + (i * 5999) / 120; return { mhz: Math.round(mhz * 10) / 10,
  vswr: Math.round((1.04 + 0.08 * (mhz / 6000) + 0.03 * Math.sin(mhz / 500)) * 1000) / 1000 }; });
const TASK = "6f1c2a52-3b7e-4d0a-9a1e-0c2b7d5e8f11";
const kb = { kind: "assembly", task_id: TASK, task_number: "ПЗ-0412", position: 3, serial: "FRX.990К.КБ2.3", name: "Сборка SMA вилка – SMA вилка, RG316, 300 мм", item: "990К.КБ2", operation_id: "op1" };
const adapterA1 = { end: "A", instrument_id: "a1", number: "СИ.008", name: "Переход ADP1A", text: "3,5 мм розетка – 3,5 мм розетка", article: "ADP1A-35F-35F", serial_number: "TST-008", grn: "FRX.26.000008", characterized: true };
const adapterA2 = { end: "A", instrument_id: "a2", number: "СИ.041", name: "Переход SMA", text: "SMA вилка – SMA розетка", article: "SMA-MF-A", serial_number: "S041", grn: "FRX.26.000041", characterized: true };
const adapterB1 = { end: "B", instrument_id: "b1", number: "СИ.009", name: "Переход ADP1A", text: "3,5 мм розетка – 3,5 мм розетка", article: "ADP1A-35F-35F", serial_number: "TST-009", grn: "FRX.26.000009", characterized: true };
const adapterB2 = { end: "B", instrument_id: "b2", number: "СИ.042", name: "Переход SMA", text: "SMA вилка – SMA розетка", article: "SMA-MF-A", serial_number: "S042", grn: "FRX.26.000042", characterized: true };
const choice = (id, number, text) => ({ instrument_id: id, number, name: "Переход", text, article: "SMA-MF-A", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
const planKb = { screen_name: "ОТК — кабельная сборка", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: -5, traces: [{ label: "КСВН S11", scale: "1,0–1,5" }],
  norm_vswr: 1.35, norm_source: "по разъёмам", uncertainty: 0.02, connection_hint: "Сторона А — к порту 1, сторона Б — к порту 2, затяжка SMA ключом 0,9 Н·м", refusal: null,
  adapters: [adapterA1, adapterA2, adapterB2, adapterB1], adapter_choices: { port1: [choice("a1", "СИ.008", "3,5 мм розетка – 3,5 мм розетка"), choice("a2", "СИ.041", "SMA вилка – SMA розетка"), choice("a3", "СИ.043", "3,5 мм розетка – 3,5 мм розетка")],
    port2: [choice("b1", "СИ.009", "3,5 мм розетка – 3,5 мм розетка"), choice("b2", "СИ.042", "SMA вилка – SMA розетка"), choice("b3", "СИ.046", "3,5 мм розетка – 3,5 мм розетка")] } };
const item = (extra = {}) => ({ id: "i1", version: 4, target: kb, plan: planKb, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null,
  recorded_at: null, recorded_to: null, label_instrument_id: null, ...extra });
const si035 = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход ADP1A 3,5 мм", serial_number: "TST-035" };
const fixtureChoices = [{ ...choice("f27", "СИ.027", "SMA вилка – SMA розетка"), reversed: false, measured: true },
  { ...choice("f41", "СИ.041", "SMA вилка – SMA розетка"), reversed: false, measured: true }, { ...choice("f43", "СИ.043", "SMA вилка – SMA розетка"), reversed: false, measured: true }];
// The hint names СИ.027 — the plan suggests it on side 1, so the drawing shows it between port 1 and the СИ (review #1547).
const planSi = { ...planKb, screen_name: "ОТК — переход", band_mhz: [10, 12000], norm_vswr: 1.1, norm_source: "ADP1A, изготовитель", adapters: undefined, adapter_choices: undefined,
  connection_hint: "Сторона 1 — к порту 1 через СИ.027, сторона 2 — к порту 2",
  fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: fixtureChoices, right: [] } } };
// A refused plan carries no norm and no hint (backend `refused()`): the screen must not invent them.
const refusedPlan = (code, message, extra = {}) => ({ ...planSi, screen_name: "", traces: [], norm_vswr: null, norm_source: null, uncertainty: null,
  connection_hint: null, refusal: { code, message }, ...extra });
const fixtures = [["a1", "СИ.008"], ["a2", "СИ.041"], ["b1", "СИ.009"], ["b2", "СИ.042"], ["si-035", "СИ.035"], ["f27", "СИ.027"], ["f41", "СИ.041"], ["f43", "СИ.043"]]
  .map(([id, inventory_number]) => ({ id, inventory_number, name: `Переход ${inventory_number}`, status: "Действует", files: [] }));
const history = { truncated: false, rows: [
  ["r1", "14:12", "FRX.990К.КБ2.2", 1.19, 4820, "pass"], ["r2", "13:58", "FRX.990К.КБ2.1", 1.23, 5110, "pass"], ["r3", "13:55", "СИ.041", 1.07, 11400, "pass"],
  ["r4", "13:31", "FRX.991К.КБ1.5", 1.52, 2700, "fail"]].map(([id, time, factory, vswr, mhz, verdict]) => ({ id, measured_at: at(time), factory_number: factory, serial_number: factory,
  product: "Сборка", item: "КБ2", project: "990К", task_number: "ПЗ-0412", position: 1, attempt: 1, verdict, max_vswr: vswr, max_vswr_mhz: mhz, norm_vswr_max: 1.35, operator: "Петров И. С." })) };

const passV = { code: "pass", worst_vswr: 1.21, worst_mhz: 4870, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true };
const adhoc = { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P", cable: "RG316", length_mm: 500, name: "Сборка SMA вилка – SMA вилка, RG316, 500 мм", factory_number: "С-17" };
const planAdhoc = { ...planKb, screen_name: "ОТК — кабельная сборка", band_mhz: [10, 6000], norm_vswr: 1.3, norm_source: "по комплектующим", adapters: [adapterA2, adapterB2],
  adapter_choices: undefined, connection_hint: "Сторона А — к порту 1, сторона Б — к порту 2" };
const connector = { article: "SMA-C316P", name: "Вилка SMA на RG316", series: "SMA", wires: [], vswr_text: "1,15", vswr: 1.15, max_ghz: 6, gender: "вилка", cable_types: ["RG316"] };
const adhocChoices = { connectors: [connector], cables: ["RG316"], cable_types: [{ type: "RG316", generic: "RG316", cards: [] }] };
const adhocNorm = { status: "ok", reason: "", vswrMax: 1.3, bandMhz: [10, 6000], s21Db: 0.9, lengthM: 0.5, cable: { name: "RG316", lossDbM: 1.6 },
  ends: [{ side: "A", article: "SMA-C316P", vswrText: "1,15", vswr: 1.15, maxGhz: 6 }, { side: "B", article: "SMA-C316P", vswrText: "1,15", vswr: 1.15, maxGhz: 6 }] };
const failV = { code: "fail", worst_vswr: 1.62, worst_mhz: 3480, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true };
const done = { no: 1, status: "passed", max_vswr: 1.21, max_mhz: 4870, measured_at: at("14:34") };
const scenes = {
  open: { state: { session: session() }, scan: null },
  incomplete: { state: { session: session() }, scan: kb, plan: { ...planKb, adapters: [adapterA1, adapterA2], refusal: { code: "no_adapter", message: "На порту 2 нет перехода к стороне Б" } } },
  ready: { state: { session: session() }, scan: kb, plan: planKb },
  measuring: { state: { session: session({ command: { label: "замер изделия", since: at("14:33"), state: "running" },
    items: [item({ connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] })] }) }, scan: null },
  pass: { state: { session: session({ items: [item({ connections: [done], trace, verdict: passV, recorded_at: at("14:34"), recorded_to: "изделие FRX.990К.КБ2.3" })] }) }, scan: null },
  fail: { state: { session: session({ items: [item({ connections: [{ ...done, max_vswr: 1.62, max_mhz: 3480 }], trace: trace.map((p) => ({ ...p, vswr: p.vswr + 0.2 * Math.exp(-(((p.mhz - 3480) / 300) ** 2)) })), verdict: failV,
    recorded_at: at("14:34"), recorded_to: "изделие FRX.990К.КБ2.3" })] }) }, scan: null },
  block: { state: { session: session() }, scan: { ...si035, left: [{ instrument_id: "f27", reversed: false }], right: [{ instrument_id: "b1", reversed: false }] },
    plan: refusedPlan("adapter_band", "Переход СИ.027 годен только до 4 ГГц, а норма изделия — до 6 ГГц",
      { fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: fixtureChoices, right: [] } } }) },
  three: { state: { session: session() }, scan: kb, plan: { ...planKb, adapters: [adapterA1, adapterA2, { ...adapterA2, instrument_id: "a4", number: "СИ.044", serial_number: "S044", grn: "FRX.26.000044" },
    { ...adapterB2, instrument_id: "b4", number: "СИ.045", serial_number: "S045", grn: "FRX.26.000045" }, adapterB2, adapterB1] } },
  si: { state: { session: session() }, scan: si035, plan: planSi },
  own: { state: { session: session({ items: [{ ...item({ target: adhoc, plan: planAdhoc, connections: [done], trace, verdict: { ...passV, norm_vswr: 1.3 },
    recorded_at: at("14:34"), recorded_to: "своя сборка № С-17" }), id: "i2" }] }) }, scan: null, plan: planAdhoc },
};

const serial = (position, latest) => ({ position, serial_id: `5a0d1c00-0000-4000-8000-00000000000${position}`, serial_number: `ПЗ-0412-000${position}`,
  factory_number: `FRX.990К.КБ2.${position}`, status: "В работе", attempts: latest ? 1 : 0, in_sample: true, latest });
const overview = { task: { id: TASK, number: "ПЗ-0412", name: "Сборка SMA вилка – SMA вилка, RG316, 300 мм", quantity: 6, project: "990К", item: "КБ2" },
  etk: { item_index: "990К.КБ2", revision: 1, current_revision: 1 },
  norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], length_m: 0.3, cable: "RG316", ends: [{ side: "A", article: "SMA-C316P" }, { side: "B", article: "SMA-C316P" }], loss: { status: "ok", loss_max_db: 1 } },
  control: { mode: "all", every: null }, required: { total: 6, measured: 2 },
  serials: [serial(1, { id: "m1", verdict: "pass", max_vswr: 1.23, max_vswr_mhz: 5110, repeat_of: null, measured_at: at("13:58") }),
    serial(2, { id: "m2", verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820, repeat_of: null, measured_at: at("14:12") }), serial(3, null), serial(4, null), serial(5, null), serial(6, null)] };
// After a result the task answers with the measured item: the selector and «N из M измерено» refresh.
const overviewAfter = (verdict, vswr) => ({ ...overview, required: { total: 6, measured: 3 }, serials: overview.serials.map((row) => row.position === 3
  ? serial(3, { id: "m3", verdict, max_vswr: vswr, max_vswr_mhz: 4870, repeat_of: null, measured_at: at("14:34") }) : row) });
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(scenes);
const sizes = [{ tag: "1536", width: 1536, height: 864 }, { tag: "1366", width: 1366, height: 768 }, { tag: "1920", width: 1920, height: 1080 }];
const json = (route, body, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
const browser = await chromium.launch();
let bad = 0;
for (const size of sizes) {
  const context = await browser.newContext({ viewport: { width: size.width, height: size.height } });
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  for (const name of names.filter((entry) => !size.only || size.only.includes(entry))) {
    const scene = scenes[name];
    const page = await context.newPage();
    await page.route("**/api/production/vna-bench/**", (route) => {
      const url = new URL(route.request().url());
      const full = { device, calibration, due, restore_fence: null, stand, ...scene.state };
      if (url.pathname.endsWith("/state") || route.request().method() === "POST" && !/\/(resolve|plan|adhoc\/norm)$/.test(url.pathname)) return json(route, full);
      if (url.pathname.endsWith("/history")) return json(route, history);
      if (url.pathname.endsWith("/resolve")) return json(route, { candidates: scene.scan ? [scene.scan] : [] });
      if (url.pathname.endsWith("/plan")) return json(route, scene.plan ?? planKb);
      if (url.pathname.endsWith("/screens")) return json(route, { screens: [] });
      if (url.pathname.endsWith("/adhoc/choices")) return json(route, adhocChoices);
      if (url.pathname.endsWith("/adhoc/norm")) return json(route, adhocNorm);
      return json(route, { targets: [], screens: [] });
    });
    await page.route("**/api/production/vswr/tasks/**", (route) => json(route, name === "pass" ? overviewAfter("pass", 1.21) : name === "fail" ? overviewAfter("fail", 1.62) : overview));
    await page.route("**/api/production/instruments", (route) => route.request().method() === "GET" ? json(route, { instruments: fixtures }) : route.fallback());
    page.on("pageerror", (error) => console.log("pageerror:", error.message));
    page.on("response", (response) => { if (response.status() >= 400) console.log("http", response.status(), response.url().replace(BASE, "")); });
    await page.goto(`${BASE}/?section=quality&tab=vna`, { waitUntil: "networkidle" });
    await page.locator(".vna-bench").first().waitFor({ timeout: 15000 }).catch(async (error) => {
      await page.screenshot({ path: path.join(OUT, `stand-${name}-${size.tag}-fail.png`) }); throw error; });
    if (scene.scan) {
      await page.getByLabel("Скан этикетки или номер").fill(scene.scan.number ?? scene.scan.serial);
      await page.getByRole("button", { name: "Найти" }).click();
      await page.waitForTimeout(600);
    }
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(OUT, `stand-${name}-${size.tag}.png`) });
    const overflow = await page.evaluate(() => { const el = document.querySelector(".vna-bench"); return el ? el.scrollWidth - el.clientWidth : -1; });
    const english = await page.evaluate(() => (document.querySelector(".vna-bench")?.innerText.match(/\b(undefined|null|NaN)\b/g) ?? []).length);
    // VNA-T1b: the chain, the action row (or the verdict) and both ports are on screen without scrolling.
    const fold = await page.evaluate(() => {
      const bottom = (selector) => { const node = document.querySelector(selector); return node ? Math.round(node.getBoundingClientRect().bottom) : null; };
      const visible = (selector) => { const node = document.querySelector(selector); if (!node) return null;
        const frame = document.querySelector(".page-window")?.getBoundingClientRect();
        const box = node.getBoundingClientRect(); return box.bottom <= (frame?.bottom ?? window.innerHeight) && box.right <= (frame?.right ?? window.innerWidth) && box.top >= 0; };
      return { act: bottom(".vna-bench-body > .vna-act"), verdict: bottom(".vna-result[data-up] .vna-outcome-card .vna-verdict-word"),
        chart: bottom(".vna-result[data-up] .vna-outcome-chart"), port2: visible(".vna-stand-port[data-port=\"2\"]"),
        // The window scrolls inside itself: what is below its bottom edge is below the fold.
        height: Math.round(Math.min(window.innerHeight, document.querySelector(".page-window")?.getBoundingClientRect().bottom ?? window.innerHeight)) };
    });
    const below = (value) => value !== null && value > fold.height;
    console.log(name, size.tag, "sideways overflow px:", overflow, "undefined/null/NaN:", english, "fold:", JSON.stringify(fold));
    if (overflow > 1 || english || below(fold.act) || below(fold.verdict) || fold.port2 === false) bad += 1;
    await page.close();
  }
  await context.close();
}
await browser.close();
process.exit(bad ? 1 : 0);
