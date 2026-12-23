#!/usr/bin/env node
// Shots of the VNA workplace — the analyser card in «Оборудовании» (since 20.11.2026; the old «ОТК → ВАЦ — рабочее место»
// link `?section=quality&tab=vna` lands there) over a MOCKED /api/production/vna-bench/* in the server's shapes (PR #973,
// workflows/vna_bench_api.py) — for screens the local stand cannot reach (a КБ needs a task with ETK).
// Everything else comes from the running ERP (preview or demo). Without the mock ОТК has no workplace tab — shot «off».
//   ERP_URL=http://127.0.0.1:8091 SHOTS_DIR=<dir> node scripts/demo/shoot-vna-bench.mjs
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
mkdirSync(OUT, { recursive: true });

const at = (time) => `2026-11-19T${time}:00+01:00`;
const step = (key, status, result_text = null, refusal = null) => ({ key, status, result_text, refusal, finished_at: status === "pending" ? null : at("14:20") });
const trace = Array.from({ length: 241 }, (_, index) => {
  const mhz = 10 + (index * (18000 - 10)) / 240;
  const vswr = 1.012 + 0.012 * (mhz / 18000) + 0.006 * Math.abs(Math.sin(mhz / 700)) + (Math.abs(mhz - 17200) < 200 ? 0.035 * (1 - Math.abs(mhz - 17200) / 200) : 0);
  return { mhz: Math.round(mhz * 10) / 10, vswr: Math.round(vswr * 10000) / 10000 };
});
trace.push({ mhz: 17200, vswr: 1.065 });
trace.sort((a, b) => a.mhz - b.mhz);
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0001", position: 3, serial: null, name: "Кабель коаксиальный КБ1", item: "591К.3.КБ1", operation_id: "op1" };
const target = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход ADP1A 3,5 мм (розетка) — 3,5 мм (вилка)", serial_number: "N8B141" };
const plan = {
  screen_name: "ОТК — переход", band_mhz: [10, 18000], points: 1601, ifbw_hz: 1000, power_dbm: 0,
  traces: [{ label: "КСВН S11", scale: "1,00–1,10" }, { label: "КСВН S22", scale: "1,00–1,10" }, { label: "Модуль S21", scale: "0…−0,5 дБ" }, { label: "Модуль S12", scale: "0…−0,5 дБ" }],
  norm_vswr: 1.06, norm_source: "ADP1A, данные изготовителя, до 20 ГГц", uncertainty: 0.012,
  connection_hint: "Сторона 1 перехода — к кабелю порта 1, сторона 2 — к кабелю порта 2. Затяните тарированным ключом.", refusal: null,
};
const device = {
  pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002", model: "Planar S50180",
  serial: "11110001", s2vna_ready: true, warmup_min: 95, temperatures: { vna_c: [31.2, 30.8], acm_c: 30.9 }, acm: { model: "АКМ", serial: "11110002" },
  refusal: null, read_at: at("15:02"),
};
const due = [
  { kind: "weekly", due_at: at("00:00").replace("11-19", "11-23"), last_at: at("10:00").replace("11-19", "11-16"), status: "ok" },
  { kind: "monthly", due_at: at("00:00").replace("11-19", "12-16"), last_at: at("10:00").replace("11-19", "11-16"), status: "ok" },
];
const validCal = { valid: true, calibrated_at: at("14:40"), valid_until: at("18:40"), reason: null, temperatures: { vna_c: [31.0, 30.7], acm_c: 30.8 } };
const allPassed = [
  step("calibration", "passed", "двухпортовая, АКМ зав. № 11110002, 1601 точка, 10 МГц – 18 ГГц"),
  step("confidence", "passed", "передача 0,031 дБ ≤ 0,1; отражение 0,12 дБ ≤ 0,4 (до 10 ГГц), 0,21 дБ ≤ 0,5 (выше)"),
  step("load_port1", "passed", "КСВН 1,032 ≤ 1,06 на 17 940 МГц"),
  step("load_port2", "passed", "КСВН 1,028 ≤ 1,06 на 16 120 МГц"),
];
const session = (extra) => ({ id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: at("14:30"), operator: "Артемий", steps: allPassed, command: null, items: [], checks: [], ...extra });

// «Экраны» (S5b): шесть заводских экранов, как их сеет 0207_vna_screens, и один свой.
const screens = [{"id": "sc-adapter", "name": "ОТК — переход", "purpose": "adapter", "split": 8, "traces": [{"param": "S11", "format": "SWR", "scale": "norm", "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S12", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "SWR", "scale": "norm", "limit": "norm", "fixed": null, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "замер переходника", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-assembly", "name": "ОТК — кабельная сборка", "purpose": "assembly", "split": 5, "traces": [{"param": "S11", "format": "SWR", "scale": {"pdiv": 0.05, "rlev": 1.0, "rpos": 0}, "limit": "etk", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 0.3, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "SWR", "scale": {"pdiv": 0.05, "rlev": 1.0, "rpos": 0}, "limit": "etk", "fixed": null, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "сборка с двух сторон, полоса и норма по ЭТК", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-one_port", "name": "ОТК — один порт", "purpose": "one_port", "split": 3, "traces": [{"param": "S11", "format": "SWR", "scale": {"pdiv": 0.05, "rlev": 1.0, "rpos": 0}, "limit": "etk", "fixed": null, "hidden": false, "memory": false}, {"param": "S11", "format": "MLOG", "scale": {"pdiv": 5.0, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "сборка с одной стороны, на другом конце нагрузка", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-load", "name": "Проверка калибровки (нагрузка)", "purpose": "load", "split": 3, "traces": [{"param": "S11", "format": "SWR", "scale": {"pdiv": 0.01, "rlev": 1.0, "rpos": 0}, "limit": "fixed", "fixed": {"kind": "upper", "value": 1.06}, "hidden": false, "memory": false}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": true, "memory": false}, {"param": "S12", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": true, "memory": false}, {"param": "S22", "format": "SWR", "scale": {"pdiv": 0.01, "rlev": 1.0, "rpos": 0}, "limit": "fixed", "fixed": {"kind": "upper", "value": 1.06}, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "нагрузка 6650F27 на каждом порту", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-flex", "name": "Проверка кабелей (шевеление)", "purpose": "flex", "split": 8, "traces": [{"param": "S11", "format": "SWR", "scale": {"pdiv": 0.01, "rlev": 1.0, "rpos": 0}, "limit": "none", "fixed": null, "hidden": false, "memory": true}, {"param": "S22", "format": "SWR", "scale": {"pdiv": 0.01, "rlev": 1.0, "rpos": 0}, "limit": "none", "fixed": null, "hidden": false, "memory": true}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 0.03, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": true}, {"param": "S21", "format": "PHAS", "scale": {"pdiv": 36.0, "rlev": 0.0, "rpos": 5}, "limit": "none", "fixed": null, "hidden": false, "memory": true}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "запомнить графики, изогнуть кабель, сравнить", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-engineer", "name": "Подробно (инженер)", "purpose": "engineer", "split": 15, "traces": [{"param": "S11", "format": "SWR", "scale": "norm", "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S12", "format": "MLOG", "scale": {"pdiv": 0.05, "rlev": 0.0, "rpos": 10}, "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "SWR", "scale": "norm", "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S11", "format": "SMIT", "scale": {"pdiv": 1.0, "rlev": null, "rpos": null}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "PHAS", "scale": {"pdiv": 36.0, "rlev": 0.0, "rpos": 5}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "GDEL", "scale": "auto", "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "SMIT", "scale": {"pdiv": 1.0, "rlev": null, "rpos": null}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S11", "format": "MLOG", "scale": {"pdiv": 5.0, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S21", "format": "MLOG", "scale": {"pdiv": 5.0, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S12", "format": "MLOG", "scale": {"pdiv": 5.0, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "MLOG", "scale": {"pdiv": 5.0, "rlev": 0.0, "rpos": 10}, "limit": "none", "fixed": null, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "все графики: КСВН, потери, Вольперт-Смит, фаза, ГВЗ, возвратные потери", "is_default": true, "active": true, "version": 1, "updated_by": null, "updated_at": "2026-11-20T00:00:00+00:00"}, {"id": "sc-wide", "name": "КСВН крупно (просмотр)", "purpose": "engineer", "split": 3, "traces": [{"param": "S11", "format": "SWR", "scale": "norm", "limit": "norm", "fixed": null, "hidden": false, "memory": false}, {"param": "S22", "format": "SWR", "scale": {"pdiv": 0.01, "rlev": 1.0, "rpos": 0}, "limit": "fixed", "fixed": {"kind": "upper", "value": 1.1}, "hidden": false, "memory": false}], "markers_hz": [1000000000.0, 3000000000.0, 6000000000.0, 12000000000.0, 18000000000.0], "note": "", "is_default": false, "active": true, "version": 2, "updated_by": "Артемий", "updated_at": "2026-11-20T09:12:00+01:00"}];
const fixtureItem = (chain) => ({
  id: "i1", version: 4, target: { ...target, ...chain }, plan, connections_total: 3, connections: [], trace,
  verdict: { code: "pass", worst_vswr: 1.041, worst_mhz: 17200, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true },
  refusal: null, recorded_at: null, recorded_to: null, label_instrument_id: null,
});
const fixtureList = [["si-008", "СИ.008", "Переход 3,5 мм розетка – розетка"], ["si-009", "СИ.009", "Переход 3,5 мм розетка – розетка"], ["si-041", "СИ.041", "Переход SMA вилка – вилка"],
  ["si-042", "СИ.042", "Переход SMA вилка – розетка"], ["si-043", "СИ.043", "Переход SMA розетка – розетка"], ["si-035", "СИ.035", "Переход ADP1A 3,5 мм (розетка) — 3,5 мм (вилка)"]]
  .map(([id, inventory_number, name]) => ({ id, inventory_number, name, files: [{ id: `${id}-f`, kind: "Прочее", file_name: `${inventory_number}.s2p`, size: 1, uploaded_at: "2026-11-16T10:00:00+01:00", uploaded_by_name: "ОТК" }] }));
// Парный переход (деление пары): СИ.050 (SMA→BNC) + СИ.051 (BNC→SMA), свинчены по BNC; две половины с вердиктами.
const pairPlan = { ...plan, band_mhz: [10, 4000], points: 801, norm_vswr: 1.15, norm_source: "по ДИ разъёмов BNC, до 4 ГГц", uncertainty: 0.02,
  connection_hint: "Пара СИ.050 (SMA→BNC) + СИ.051 (BNC→SMA), свинчена по BNC; SMA СИ.050 — к порту 1 через СИ.008, SMA СИ.051 — к порту 2.",
  pair_series: "BNC", pair_choices: [{ instrument_id: "si-051", number: "СИ.051", name: "Переход SMA вилка — BNC вилка", text: "BNC" }] };
const pairTarget = { ...target, instrument_id: "si-050", number: "СИ.050", name: "Переход SMA розетка — BNC розетка", serial_number: null, pair_with: "si-051" };
const pairItem = { id: "i1", version: 4, target: pairTarget, plan: pairPlan, connections_total: 1,
  connections: [{ no: 1, status: "passed", max_vswr: 1.121, max_mhz: 3100, measured_at: at("15:00") }], trace,
  verdict: { code: "pass", worst_vswr: 1.121, worst_mhz: 3100, norm_vswr: 1.15, uncertainty: 0.02, reason: null, final: true },
  refusal: null, recorded_at: at("15:04"), recorded_to: "карточки СИ.050 и СИ.051", label_instrument_id: "si-050",
  label_instrument_ids: ["si-050", "si-051"] };
pairItem.verdict.pair_series = "BNC";
pairItem.verdict.halves = [{ instrument_id: "si-050", number: "СИ.050", verdict: "pass", worst_vswr: 1.084, worst_mhz: 2800, split_u: { gamma_res: 0.01, loss_res_db: 0.02, vswr_extra: 0.02, loss_extra_db: 0.02, vswr: 0.04, loss_db: 0.06 } },
  { instrument_id: "si-051", number: "СИ.051", verdict: "pass", worst_vswr: 1.121, worst_mhz: 3100, split_u: null }];
// КБ через переход без подтверждённых данных (СТО ФРАК-002, #1151): «held-before» — ответ сервера до правки (без полей
// подтверждения), «held» — «Требует подтверждения контролёра», «held-confirmed» — подтверждено с причиной.
const kbPlan = { ...plan, screen_name: "ОТК — кабельная сборка", band_mhz: [1, 6000], points: 573, norm_vswr: 2.0, norm_source: "ЭТК 591К.3.КБ1",
  uncertainty: 0.78, connection_hint: "Изделие ПЗ-0001/3: сторона А — к порту 1 через СИ.050 и СИ.054, сторона Б — к порту 2 через СИ.051 и СИ.055." };
const heldWhy = "замер через переход СИ.054, СИ.055 без подтверждённых данных производителя — план «Требуется согласование метода»";
const kbItem = (verdict) => ({ id: "i1", version: 6, target: kb, plan: kbPlan, connections_total: 1,
  connections: [{ no: 1, status: "passed", max_vswr: 1.08, max_mhz: 5400, measured_at: at("15:00") }],
  trace: trace.filter((p) => p.mhz <= 6000).map((p) => ({ ...p, vswr: p.vswr + 0.03 })),
  verdict: { code: "pass", worst_vswr: 1.08, worst_mhz: 5400, norm_vswr: 2.0, uncertainty: 0.78,
    reason: "поправка на переход СИ.054 не внесена: данные производителя не подтверждены — неопределённость расширена", final: true, ...verdict },
  refusal: null, recorded_at: null, recorded_to: null, label_instrument_id: null });
// Экраны по рендерам 04.12.2026 (docs/design/vna-bench-2026-12-04): СИ.015 BNC розетка – BNC розетка, переходы
// SMA–BNC подобраны по разъёмам (fixture_suggestion), кабели портов из сеанса; ready / pick / run / pass / fail / menu.
const si015 = { kind: "instrument", instrument_id: "si-015", number: "СИ.015", name: "Переход коаксиальный BNC розетка – BNC розетка B-322", serial_number: "B-322.2" };
const bncChoice = (id, number, measured) => ({ instrument_id: id, number, name: "Переход SMA розетка – BNC вилка", text: "SMA розетка – BNC вилка", reversed: false, measured });
const bncChoices = [bncChoice("si-094", "СИ.094", true), bncChoice("si-095", "СИ.095", true), bncChoice("si-050", "СИ.050", false), bncChoice("si-051", "СИ.051", false)];
const plan015 = { screen_name: "ОТК — переход", band_mhz: [1, 4000], points: 445, ifbw_hz: 1000, power_dbm: -5,
  traces: [{ label: "КСВН S11", scale: "1,00–1,50" }, { label: "КСВН S22", scale: "1,00–1,50" }, { label: "Модуль S21", scale: "0…−0,5 дБ" }, { label: "Модуль S12", scale: "0…−0,5 дБ" }],
  norm_vswr: 1.298, norm_source: "IEC 61169-8, табл. 9", uncertainty: 0.025,
  connection_hint: "Сторона 1 → порт 1 через СИ.094; сторона 2 → порт 2 через СИ.095", refusal: null };
const suggestion015 = { left: [{ instrument_id: "si-094", reversed: false }], right: [{ instrument_id: "si-095", reversed: false }],
  choices: { left: bncChoices, right: bncChoices } };
const cables = [{ port: 1, cable: { number: "СИ.100", name: "Кабель порта", text: "SMA вилка – N вилка, 0,6 м" }, adapter: null },
  { port: 2, cable: { number: "СИ.101", name: "Кабель порта", text: "SMA вилка – N вилка, 0,6 м" }, adapter: null }];
const bncTrace = (peak) => Array.from({ length: 221 }, (_, index) => {
  const mhz = 1 + (index * 3999) / 220;
  const base = 1.03 + 0.06 * (mhz / 4000) + 0.004 * Math.sin(mhz / 260);
  const bump = peak ? 0.16 * Math.exp(-(((mhz - 3480) / 110) ** 2)) : 0.012 * Math.exp(-(((mhz - 3120) / 120) ** 2));
  return { mhz: Math.round(mhz * 10) / 10, vswr: Math.round((base + bump) * 10000) / 10000 };
});
const chain015 = { left: [{ instrument_id: "si-094", reversed: false }], right: [{ instrument_id: "si-095", reversed: false }] };
const cal015 = { valid: true, calibrated_at: at("10:08"), valid_until: at("14:08"), reason: null, temperatures: { vna_c: [31.0, 30.7], acm_c: 30.8 } };
const due015 = [{ ...due[0], status: "due", due_at: at("00:00") }, due[1]];
const session015 = (extra) => session({ operator: "Васильев А.", started_at: at("09:52"), cables, ...extra });
const item015 = (extra) => ({ id: "i15", version: 3, target: { ...si015, ...chain015 }, plan: plan015, connections_total: 1,
  connections: [{ no: 1, status: "passed", max_vswr: 1.142, max_mhz: 3120, measured_at: at("14:21") }], trace: bncTrace(false),
  verdict: { code: "pass", worst_vswr: 1.142, worst_mhz: 3120, norm_vswr: 1.298, uncertainty: 0.025, reason: null, final: true },
  refusal: null, recorded_at: at("14:21"), recorded_to: "карточка СИ.015", label_instrument_id: "si-015",
  label_status: "queued", label_message: "Этикетка напечатана", ...extra });
// 08.12.2026 (ревью #1260): старый «на границе» (до 04.12.2026) по состоянию серии — плитки КБ, выбор изделия, журнал, паспорта.
const legacyLatest = (id, repeat, vswr) => ({ id, verdict: "border", max_vswr: vswr, max_vswr_mhz: 4890, repeat_of: repeat ? "m0" : null,
  measured_at: "2026-12-01T10:00:00+01:00", awaits_confirmation: false });
const legacySerial = (position, latest) => ({ position, serial_id: `sr${position}`, serial_number: `ПЗ-0001-000${position}`,
  factory_number: `FRX.591К.3.КБ1.${position}`, status: "В работе", attempts: latest ? 1 : 0, in_sample: true, latest });
const legacyOverview = {
  task: { id: "t1", number: "ПЗ-0001", name: "Кабель коаксиальный КБ1", quantity: 4, project: "591К.3", item: "КБ1" },
  etk: { item_index: "591К.3.КБ1", revision: 2, current_revision: 2 },
  norm: { status: "ok", reason: "", vswr_max: 2.0, band_mhz: [1, 6000], length_m: 1, cable: "RG-58 C/U",
    ends: [{ side: "A", article: "SMA-C58P" }, { side: "B", article: "SMA-C58P" }], loss: { status: "ok", loss_max_db: 2.3 } },
  control: { mode: "all", every: null }, required: { total: 4, measured: 3 },
  serials: [legacySerial(1, { id: "m1", verdict: "pass", max_vswr: 1.31, max_vswr_mhz: 3200, repeat_of: null, measured_at: at("10:00") }),
    legacySerial(2, legacyLatest("m2", true, 2.02)), legacySerial(3, legacyLatest("m3", false, 2.01)), legacySerial(4, null)],
};
const historyRow = (id, serial, factory, attempt, verdict, vswr, time) => ({ id, measured_at: `2026-12-0${time}T09:00:00Z`, factory_number: factory,
  serial_number: serial, product: "Кабель коаксиальный", item: "КБ1", project: "591К.3", task_number: "ПЗ-0001", position: 1, attempt, verdict,
  max_vswr: vswr, max_vswr_mhz: 4890, norm_vswr_max: 2.0, operator: "Артемий" });
const legacyHistory = { truncated: false, rows: [
  historyRow("a2", "A", "FRX.591К.3.КБ1.1", 2, "pass", 1.31, 5), historyRow("c2", "C", "FRX.591К.3.КБ1.2", 2, "border", 2.02, 3),
  historyRow("a1", "A", "FRX.591К.3.КБ1.1", 1, "border", 2.03, 2), historyRow("b1", "B", "FRX.591К.3.КБ1.3", 1, "border", 2.01, 2),
  historyRow("c1", "C", "FRX.591К.3.КБ1.2", 1, "border", 2.03, 1)] };
const passportItem = (n, status, reason, pdf) => ({ factory_number: `FRX.591К.3.КБ1.${n}`, status, reason, issued_at: pdf ? "2026-12-01T10:00:00+01:00" : null,
  version: pdf ? 1 : null, measured_on: "2026-12-01", public_url: "", pdf_url: pdf ? `/api/production/vswr/tasks/t1/serials/${n}/passport.pdf` : "" });
const legacyPassports = { project: "591К.3", customer: "ООО «Ромашка»", items: 4, passports: 1, kbs: [{ item: "КБ1", name: "Кабель коаксиальный",
  items: [passportItem(1, "issued", "", true), passportItem(2, "border", "на границе — требуется перемер"),
    passportItem(3, "border", "на границе — требуется перемер"), passportItem(4, "unmeasured", "не измерено")] }] };

const scenarios = {
  ready: { device, calibration: cal015, due: due015, session: session015({}) },
  pick: { device, calibration: cal015, due: due015, session: session015({}) },
  menu: { device, calibration: cal015, due: due015, session: session015({}) },
  run: { device, calibration: cal015, due: due015, session: session015({ items: [item015({ connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }],
    trace: [], verdict: null, recorded_at: null, recorded_to: null })] }) },
  pass: { device, calibration: cal015, due: due015, session: session015({ items: [item015({})] }) },
  fail: { device, calibration: cal015, due: due015, session: session015({ items: [item015({ trace: bncTrace(true),
    connections: [{ no: 1, status: "failed", max_vswr: 1.411, max_mhz: 3480, measured_at: at("14:26") }],
    verdict: { code: "fail", worst_vswr: 1.411, worst_mhz: 3480, norm_vswr: 1.298, uncertainty: 0.025, reason: null, final: true },
    recorded_at: at("14:26"), label_status: "offline", label_message: "Принтер склада не на связи — этикетка не напечатана" })] }) },
  "held-before": { device, calibration: validCal, due, session: session({ items: [kbItem({})] }) },
  held: { device, calibration: validCal, due, session: session({ items: [kbItem({ confirmation_needed: true, confirmation_text: heldWhy })] }) },
  "held-confirmed": { device, calibration: validCal, due, session: session({ items: [kbItem({ confirmation_needed: false, confirmation_text: null,
    confirmed_by: { name: "Артемий", reason: `Подтверждение контролёра: переходы проверены по паспорту поставщика (${heldWhy})` } })] }) },
  pair: { device, calibration: validCal, due, session: session({ items: [pairItem] }) },
  idle: { device: { ...device, s2vna_ready: false, warmup_min: 28 }, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "нет — сеанс не открыт", temperatures: null }, due, session: null },
  steps: { device, calibration: { ...validCal, valid: false, reason: "калибровка выполнена, проверка не закончена" }, due, session: session({
    steps: [allPassed[0], allPassed[1], step("load_port1", "failed", "КСВН 1,094 > 1,06 на 17 980 МГц"), step("load_port2", "pending")],
  }) },
  border: { device, calibration: validCal, due, session: session({ items: [{
    id: "i1", version: 2, target, plan, connections_total: 3,
    connections: [{ no: 1, status: "passed", max_vswr: 1.065, max_mhz: 17200, measured_at: at("15:00") },
      { no: 2, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }, { no: 3, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }],
    trace, verdict: { code: "border", worst_vswr: 1.065, worst_mhz: 17200, norm_vswr: 1.06, uncertainty: 0.012, reason: "Норма < результат ≤ норма + U — повтор по СТО 12.4", final: false },
    refusal: null, recorded_at: null, recorded_to: null, label_instrument_id: null,
  }] }) },
  // СИ, три подключения подряд: КСВН отличается только в 4–5 знаке — три «1,061» рядом, рядом показан разброс.
  series: { device, calibration: validCal, due, session: session({ items: [{
    id: "i1", version: 4, target, plan: { ...plan, norm_vswr: 1.08 }, connections_total: 3,
    connections: [{ no: 1, status: "passed", max_vswr: 1.061472, max_mhz: 17200, measured_at: at("15:00") },
      { no: 2, status: "passed", max_vswr: 1.061318, max_mhz: 17200, measured_at: at("15:03") }, { no: 3, status: "passed", max_vswr: 1.061313, max_mhz: 17200, measured_at: at("15:06") }],
    trace, verdict: { code: "pass", worst_vswr: 1.061472, worst_mhz: 17200, norm_vswr: 1.08, uncertainty: 0.012, reason: null, final: true },
    refusal: null, recorded_at: null, recorded_to: null, label_instrument_id: null,
  }] }) },
  // Оснастка на СИ: «fixture-single» — по одному переходу с каждой стороны (старый ответ: один объект), «fixture-chain» — цепочки 2 + 2.
  "fixture-single": { device, calibration: validCal, due, session: session({ items: [fixtureItem({ left: { instrument_id: "si-008", reversed: false }, right: { instrument_id: "si-009", reversed: true } })] }) },
  "fixture-chain": { device, calibration: validCal, due, session: session({ items: [fixtureItem({
    left: [{ instrument_id: "si-008", reversed: false }, { instrument_id: "si-041", reversed: true }],
    right: [{ instrument_id: "si-042", reversed: false }, { instrument_id: "si-009", reversed: true }] })] }) },
  kb: { device, calibration: validCal, due, session: null },
  legacy: { device, calibration: validCal, due, session: session({}) },
  journal: { device, calibration: validCal, due, session: null },
  // «Закрыть без ВАЦ» (04.12.2026): a stopped session waits for a switched-off VNA; the admin may close it without the VNA.
  stopped: { device: { ...device, vna_online: false, serial: null, s2vna_ready: null, warmup_min: null, temperatures: null, acm: null,
      refusal: { code: "vna_not_connected", message: "ВАЦ не подключён. Последний раз виден 19.11 15:02 на ОТК-121. Включите ВАЦ, подключите USB и запустите S2VNA." } },
    calibration: { ...validCal, valid: false, reason: "сеанс остановлен" }, due, session: session({ state: "aborting", owned: false, can_recover: true,
      command: { label: "остановка", state: "queued", since: at("15:12") }, can_close_without_vna: true, close_without_vna_reason: null,
      vna_wait: "Прерывание ждёт ВАЦ 11110001: прибор не подключён" }) },
  // 08.12.2026: «Закрыть сеанс» при выключенном ВАЦ — закрытие ждёт прибор (агент 2.15.2 закроет сам, когда ВАЦ вернётся).
  releasing: { device: { ...device, vna_online: false, serial: null, s2vna_ready: null, warmup_min: null, temperatures: null, acm: null,
      refusal: { code: "vna_not_connected", message: "ВАЦ не подключён. Последний раз виден 19.11 15:02 на ОТК-121. Включите ВАЦ, подключите USB и запустите S2VNA." } },
    calibration: { ...validCal, valid: false, reason: "сеанс закрывается" }, due, session: session({ state: "releasing",
      command: { label: "закрытие сеанса", state: "queued", since: at("15:12") },
      vna_wait: "Закрытие сеанса ждёт ВАЦ 11110001: прибор не подключён" }) },
  "stopped-early": { device: { ...device, vna_online: false, serial: null, s2vna_ready: null, warmup_min: null, temperatures: null, acm: null,
      refusal: { code: "vna_not_connected", message: "ВАЦ не подключён. Последний раз виден 19.11 15:10 на ОТК-121. Включите ВАЦ, подключите USB и запустите S2VNA." } },
    calibration: { ...validCal, valid: false, reason: "сеанс остановлен" }, due, session: session({ state: "aborting", owned: false, can_recover: true,
      command: { label: "остановка", state: "queued", since: at("15:12") }, can_close_without_vna: false,
      close_without_vna_reason: "ВАЦ пропал меньше 10 минут назад — закрыть без ВАЦ можно после 19.11 15:20" }) },
  fenced: { device: { ...device, vna_online: false, serial: null, s2vna_ready: null, warmup_min: null, temperatures: null, acm: null,
      refusal: { code: "vna_not_connected", message: "ВАЦ не подключён. Последний раз виден 19.11 15:02 на ОТК-121. Включите ВАЦ, подключите USB и запустите S2VNA." } },
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "нет — сеанс не открыт", temperatures: null }, due, session: null,
    restore_fence: { session_id: "s1", version: 7, closed_at: at("15:31"), closed_by: "Артемий", pc: "ОТК-121",
      note: "ждёт восстановления настроек прошлого сеанса", can_waive_restore: true } },
  screens: { device, calibration: validCal, due, session: session({ view_screen_id: "sc-wide" }) },
  "screen-edit": { device, calibration: validCal, due, session: session({ view_screen_id: "sc-wide" }) },
  checks: { device, calibration: validCal, due: [due[0], { ...due[1], status: "overdue", due_at: at("00:00").replace("11-19", "11-18") }], session: session({ checks: [
    { id: "c0", version: 3, kind: "flex", status: "passed", result_text: "S21 0,021 дБ ≤ 0,05; КСВН 1,041", refusal: null, started_at: at("14:50"), finished_at: at("14:55"), phases: [] },
    { id: "c1", version: 2, kind: "monthly", status: "running", result_text: null, refusal: null, started_at: at("15:00"), finished_at: null, phases: [
      { key: "open_p1", label: "OPEN, порт 1", status: "passed", connection_no: 1, connections_total: 3, result_text: "0,31 допуска" },
      { key: "open_p1", label: "OPEN, порт 1", status: "passed", connection_no: 2, connections_total: 3, result_text: "0,28 допуска" },
      { key: "open_p1", label: "OPEN, порт 1", status: "passed", connection_no: 3, connections_total: 3, result_text: "0,35 допуска" },
      { key: "load_p1", label: "LOAD, порт 1", status: "passed", connection_no: 1, connections_total: 3, result_text: "0,42 допуска" },
      { key: "load_p1", label: "LOAD, порт 1", status: "pending", connection_no: 2, connections_total: 3, result_text: null },
      { key: "load_p1", label: "LOAD, порт 1", status: "pending", connection_no: 3, connections_total: 3, result_text: null },
    ] },
  ] }) },
};

// 08.12.2026 (0258, СТО ФРАК-002 п. 12.4.1): «Перемерить» после брака — сначала причина повторного измерения.
scenarios.remeasure = scenarios.fail;
scenarios["remeasure-empty"] = scenarios.fail;
// Ревью #1273: сервер отказывает «только с причиной» (объект уже измерен в сеансе) — форма открывается по отказу.
scenarios["remeasure-refused"] = scenarios.ready;
scenarios["journal-reason"] = scenarios.journal;
// Ревью #1273: журнал с длинной причиной повторного измерения; окно изделия ОТК с открытой формой причины в панели ВАЦ.
const reasonHistory = { truncated: false, rows: [
  { ...historyRow("r2", "R", "FRX.591К.3.КБ1.4", 2, "pass", 1.29, 8), remeasure_reason: "Загрязнение соединителей: на центральном "
    + "контакте вилки стороны Б следы флюса после пайки, разъём почищен изопропиловым спиртом и подключён заново с моментом 0,9 Н·м" },
  historyRow("r1", "R", "FRX.591К.3.КБ1.4", 1, "fail", 1.62, 7), historyRow("a2", "A", "FRX.591К.3.КБ1.1", 1, "pass", 1.31, 5)] };
const qcTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0412", position: 3, serial: "FRX.831К.КБ1.3", name: "Кабельная сборка",
  item: "831К..КБ1" };
const qcPlan = { ...kbPlan, band_mhz: [1, 12400], norm_vswr: 1.99 };
const qcDone = { id: "q1", version: 4, target: qcTarget, plan: qcPlan, connections_total: 1,
  connections: [{ no: 1, status: "failed", max_vswr: 2.31, max_mhz: 9400, measured_at: at("15:40") }],
  trace: [{ mhz: 1, vswr: 1.1 }, { mhz: 9400, vswr: 2.31 }, { mhz: 12400, vswr: 1.6 }],
  verdict: { code: "fail", worst_vswr: 2.31, worst_mhz: 9400, norm_vswr: 1.99, uncertainty: 0.06, reason: null, final: true },
  refusal: null, recorded_at: at("15:41"), recorded_to: "изделие № 3" };
const qcCheck = (position, kind, title, extra = {}) => ({ position, kind, title, criterion: `критерий ${title}`, source: "ЭТК оп. 1",
  tools: "визуально", required: true, result: null, value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "",
  checked_at: null, ...extra });
const qcVswr = { id: "m1", attempt: 1, max_vswr: 2.31, max_vswr_mhz: 9400, norm_vswr_max: 1.99, verdict: "fail", verdict_name: "Не годно",
  measured_at: at("15:41"), inspector: "Контролёр", instrument: "СИ.002 Planar S50180", stand_note: "", remeasure_reason: null };
const qcCard = {
  item: { serial_id: "s3", position: 3, serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", short: ".КБ1.3", state: "open",
    state_name: "На проверке", attempt: 1, version: 2, review_version: 2, reason: "", defect_number: null, defect_character: "",
    defect_description: "", decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null,
    task: { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 },
    etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 }, handed_at: at("14:10"), status: "В работе",
    can_check: true, blocked: "", state_label: "На проверке" },
  checks: [qcCheck(1, "visual", "Внешний осмотр"), qcCheck(4, "vswr", "КСВН", { criterion: "≤ 1,99 в полосе 1–12 400 МГц", source: "по комплектующим" })],
  vswr: qcVswr, measurements: [qcVswr], attempts: [], instruments: [],
  defects: [{ code: "5.8.1", section: "5.8", designation: "СТО ФРАК-003-2026", defect: "КСВН вне нормы", criterion: "КСВН больше нормы", class: "Значительный" }],
  sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" },
  machine: { vna: true, analyser_id: "vna", link: "?section=machines&tab=vna&otk_serial=FRX.831К.КБ1.3" },
};
const qcBench = { device, calibration: validCal, due, session: { ...session({ items: [qcDone] }), id: "bench-1", version: 2 } };
scenarios["qc-remeasure"] = qcBench;
// Окно задания ОТК (панель ВАЦ — `QcVnaPanel`): изделие 3 померено и не годно — «Измерить заново» открывает форму причины.
const qcTask = { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 };
const qcTile = (position, state, extra = {}) => ({ serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`,
  factory_number: `FRX.831К.КБ1.${position}`, short: `.КБ1.${position}`, state,
  state_name: { waiting: "Ждёт ОТК", open: "Проверяется", accepted: "Годен", idle: "Не сдано в ОТК" }[state], attempt: 1, version: 0,
  review_version: 2, reason: "", defect_number: null, defect_character: "", defect_description: "", decided_at: null, inspector: "",
  disposition: null, act_reference: "", disposed_by: "", disposed_at: null, in_qc: state !== "idle", in_sample: true, vswr: null, ...extra });
const qcTaskCard = { task: qcTask, etk: { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 }, control: "КСВН каждое · паспорт",
  handed_at: at("14:10"), items_mode: true,
  norm: { vswr_max: 1.99, band_mhz: [1, 12400], status: "ok", reason: "", basis: "по комплектующим: SMA-C58P ≤ 1,398 ×2", source: "components" },
  vswr: { mode: "all", every: null, total: 4, measured: 2, failed: 1, norm_vswr_max: 1.99 },
  items: [qcTile(1, "accepted", { vswr: { ...qcVswr, id: "m0", max_vswr: 1.27, verdict: "pass", verdict_name: "Годно" } }),
    qcTile(2, "accepted", { vswr: { ...qcVswr, id: "m2", max_vswr: 1.31, verdict: "pass", verdict_name: "Годно" } }),
    qcTile(3, "open", { vswr: qcVswr }), qcTile(4, "idle")],
  without_numbers: 0, measurements: [{ ...qcVswr, serial_id: "s3", number: "FRX.831К.КБ1.3" }] };
const REMEASURE_REFUSAL = { detail: { code: "remeasure_reason", message: "Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1): "
  + "укажите, что было не так с подключением — момент затяжки, загрязнение соединителей, не тот переход" } };

const browser = await chromium.launch();
for (const vp of [{ tag: "16", width: 1536, height: 864 }, { tag: "27", width: 2560, height: 1440 }, { tag: "tablet", width: 1400, height: 900, touch: true }]) {
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: Boolean(vp.touch), locale: "ru-RU", timezoneId: "Europe/Berlin" });
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  const page = await context.newPage();

  // «off»: без сервера рабочего места вкладки нет.
  if (!process.env.VNA_SCENARIOS) {
    await page.goto(`${BASE}/?section=quality`, { waitUntil: "networkidle" });
    await page.getByRole("tab", { name: "Средства измерения" }).waitFor();
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(OUT, `vna-bench-off-${vp.tag}.png`) });
  }

  let scenario = "idle";
  await page.route("**/api/production/vna-bench/**", (route) => {
    const url = new URL(route.request().url());
    const kbScenario = scenario === "kb" || scenario === "legacy" || scenario.startsWith("held");
    const render = ["ready", "pick", "run", "pass", "fail", "menu", "remeasure", "remeasure-empty", "remeasure-refused"].includes(scenario);
    const sent = route.request().postDataJSON?.() ?? null;
    if (scenario === "remeasure-refused" && url.pathname.endsWith("/items") && route.request().method() === "POST") {
      return route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify(REMEASURE_REFUSAL) });
    }
    if (scenario === "qc-remeasure") {
      const qcBody = url.pathname.endsWith("/resolve") ? { candidates: [qcTarget] } : url.pathname.endsWith("/plan") ? qcPlan
        : url.pathname.endsWith("/screens") ? { screens } : qcBench;
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(qcBody) });
    }
    const body = url.pathname.endsWith("/resolve") ? { candidates: [render ? si015 : kbScenario ? kb : target] } : url.pathname.endsWith("/plan")
      ? (render ? (sent?.target?.left === undefined && sent?.target?.right === undefined ? { ...plan015, fixture_suggestion: suggestion015 } : plan015)
        : scenario === "pair" ? pairPlan : scenario.startsWith("held") || scenario === "legacy" ? kbPlan : plan)
      : url.pathname.endsWith("/screens") ? { screens } : url.pathname.endsWith("/history") ? (scenario === "journal-reason" ? reasonHistory : legacyHistory) : scenarios[scenario];
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  const fulfil = (route, body) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/production/qc/items/s3", (route) => scenario === "qc-remeasure" ? fulfil(route, qcCard) : route.continue());
  await page.route(/\/api\/production\/qc\/tasks\/t1(\?.*)?$/, (route) => scenario === "qc-remeasure" ? fulfil(route, qcTaskCard) : route.continue());
  await page.route("**/api/production/qc/tasks/t1/vna-session", (route) => scenario === "qc-remeasure"
    ? fulfil(route, { sessions: [{ id: "bench-1", mine: true, task_id: "t1", for_task: true, characterization: false }] }) : route.continue());
  await page.route("**/api/production/vswr/tasks/**", (route) => scenario === "legacy" ? fulfil(route, legacyOverview) : route.continue());
  await page.route("**/api/production/passports**", (route) => scenario !== "passports" ? route.continue()
    : new URL(route.request().url()).pathname.endsWith("/project") ? fulfil(route, legacyPassports)
      : fulfil(route, { projects: [{ project: "591К.3", customer: "ООО «Ромашка»", items: 4, passports: 1, issued: 1, last_date: "2026-12-01" }] }));
  const renderFixtures = [["si-094", "СИ.094", "Переход SMA розетка – BNC вилка"], ["si-095", "СИ.095", "Переход SMA розетка – BNC вилка"]]
    .map(([id, inventory_number, name]) => ({ id, inventory_number, name, files: [{ id: `${id}-f`, kind: "Прочее", file_name: `${inventory_number}.s2p`, size: 1, uploaded_at: "2026-11-16T10:00:00+01:00", uploaded_by_name: "ОТК" }] }));
  await page.route("**/api/production/instruments", (route) => route.request().method() === "GET" && (scenario.startsWith("fixture-") || ["ready", "pick", "run", "pass", "fail", "menu", "remeasure", "remeasure-empty", "remeasure-refused"].includes(scenario))
    ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ instruments: [...fixtureList, ...renderFixtures] }) }) : route.fallback());
  const names = (process.env.VNA_SCENARIOS || "idle,steps,border,checks,kb,screens,screen-edit").split(",");
  for (const name of names) {
    scenario = name;
    if (name === "qc-remeasure") {
      await page.goto(`${BASE}/?section=quality&task=t1&item=s3`, { waitUntil: "networkidle" });
      try {
        await page.getByRole("button", { name: /^Измерить заново: FRX\.831К\.КБ1\.3$/ }).click({ timeout: 15000 });
        await page.getByRole("form", { name: "Повторное измерение" }).waitFor();
      } catch (error) {
        await page.screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}-fail.png`) });
        console.error(`${name} ${vp.tag}: ${String(error.message).slice(0, 200)}`);
        continue;
      }
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}.png`) });
      continue;
    }
    if (name === "passports") {
      await page.goto(`${BASE}/?section=quality&tab=passports`, { waitUntil: "networkidle" });
      await page.getByText("591К.3").first().click();
      await page.getByRole("dialog", { name: "Паспорта — проект 591К.3" }).waitFor();
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}.png`) });
      continue;
    }
    await page.goto(`${BASE}/?section=quality&tab=vna`, { waitUntil: "networkidle" });
    await page.locator(".analyser-card .vna-bench").first().waitFor({ timeout: 15000 }).catch(async (error) => { await page.screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}-fail.png`) }); throw error; });
    if (name === "series") await page.getByRole("table", { name: "Подключения" }).waitFor();
    if (["ready", "pick", "menu", "remeasure-refused"].includes(name)) {
      await page.getByLabel("Скан этикетки или номер").fill("СИ.015");
      await page.getByRole("button", { name: "Найти" }).click();
      await page.getByText("подобран по разъёмам").first().waitFor();
    }
    if (["run", "pass", "fail", "remeasure", "remeasure-empty"].includes(name)) await page.getByRole("group", { name: "Цепочка подключения" }).waitFor();
    if (name === "remeasure" || name === "remeasure-empty") {
      await page.getByRole("button", { name: "Перемерить" }).click();
      await page.waitForTimeout(500);
      // До 0258 «Перемерить» сразу запускал замер — поля нет; после — форма причины (крупные кнопки частых причин).
      if (name === "remeasure") await page.getByRole("button", { name: "Загрязнение", exact: true }).click({ timeout: 1500 }).catch(() => {});
    }
    if (name === "remeasure-refused") {
      await page.getByRole("button", { name: "Измерить", exact: true }).click();
      await page.getByRole("form", { name: "Повторное измерение" }).waitFor({ timeout: 5000 });
    }
    if (name === "pick") await page.locator(".vna-replace > summary").first().click();
    if (name === "menu") await page.locator(".vna-head .vna-more > summary").click();
    if (name === "border" || name === "kb") {
      await page.getByLabel("СИ или КБ — скан или номер").fill(name === "kb" ? "ПЗ-0001/3" : "СИ.035");
      await page.getByRole("button", { name: "Найти" }).click();
      await (name === "kb" ? page.getByRole("button", { name: "Открыть сеанс для КБ" }) : page.getByText("На границе допуска")).waitFor();
    }
    if (name === "legacy") {
      await page.getByLabel("Скан этикетки или номер").fill("ПЗ-0001/3");
      await page.getByRole("button", { name: "Найти" }).click();
      await page.getByRole("region", { name: "Изделия КБ1" }).waitFor();
    }
    if (name === "journal" || name === "journal-reason") {
      await page.getByRole("button", { name: "Журнал замеров" }).click();
      await page.getByRole("table", { name: "Замеры прибора" }).waitFor();
    }
    if (name.startsWith("held")) {
      await page.getByLabel("Скан этикетки или номер").fill("ПЗ-0001/3");
      await page.getByRole("button", { name: "Найти" }).click();
      await page.locator(".vna-verdict-word").waitFor();
      if (name === "held") await page.getByLabel("Причина подтверждения").fill("переходы проверены по паспорту поставщика");
    }
    if (name === "pair") {
      await page.getByText(/^Оснастка и частота/).click();
      await page.getByLabel("Парный переход (деление пары)").waitFor();
      await page.getByRole("group", { name: "Половины пары" }).waitFor();
    }
    if (name.startsWith("fixture-")) {
      await page.getByText(/^Оснастка и частота/).click();
      await page.locator(".vna-bench-chain select").first().waitFor();
    }
    if (name === "checks") await page.getByRole("tab", { name: "Проверки" }).click();
    if (name === "screens" || name === "screen-edit") {
      await page.getByRole("tab", { name: "Экраны" }).click();
      await page.getByRole("table", { name: "Экраны ВАЦ" }).waitFor();
    }
    if (name === "screen-edit") {
      await page.getByText("ОТК — переход", { exact: true }).click();
      await page.getByRole("dialog").last().waitFor();  // the screen editor over the analyser card
      await page.getByLabel("График 1: шкала").selectOption("manual");
      await page.getByLabel("График 1: деление").fill("0,02");
      await page.getByLabel("График 1: уровень").fill("1");
      await page.getByLabel("График 1: позиция").fill("0");
    }
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}.png`) });
    // Весь экран целиком: страница прокручивается внутри приложения, поэтому на время снимка окно выше.
    await page.setViewportSize({ width: vp.width, height: 2400 });
    await page.waitForTimeout(200);
    await page.locator(name === "screen-edit" ? ".page-window >> nth=-1" : ".vna-bench").screenshot({ path: path.join(OUT, `vna-bench-${name}-${vp.tag}-full.png`) });
    await page.setViewportSize({ width: vp.width, height: vp.height });
  }
  await context.close();
}
await browser.close();
console.log("shots in", OUT);
