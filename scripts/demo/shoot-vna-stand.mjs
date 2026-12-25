#!/usr/bin/env node
// Shots of the VNA stand window (docs/screens/vna-stand-1222): every state in `scenes`, at 2560, 1920, 1366, 1024 and 390 wide, over a MOCKED
// /api/production/vna-bench/* (never a real instrument). Everything else comes from a local ERP (own ports, e.g. api 8265 /
// web 5465, login preview / Preview-2026!). Inventory numbers, serials and ГРН below are invented.
//   ERP_URL=http://127.0.0.1:5465 SHOTS_DIR=<dir> [WIDTHS=2560,1366] [THEME=dark] node scripts/demo/shoot-vna-stand.mjs [state ...]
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
const BASE = process.env.ERP_URL || "http://127.0.0.1:5465";
const OUT = process.env.SHOTS_DIR || "/tmp/erp-shots";
mkdirSync(OUT, { recursive: true });

const at = (time, day = "2026-12-22") => `${day}T${time}:00+01:00`;   // берлинское время, как у сервера
const part = (number, name, text, article, serial, grn) => ({ number, name, text, article, serial_number: serial, grn });
const cables = [part("ВО.918", "Кабель измерительный", "SMA вилка – N вилка", "C50SMNM.2", "TST-0417", "FRX.26.901204"), part("ВО.919", "Кабель измерительный", "SMA вилка – N вилка", "C50SMNM.2", "TST-0418", "")];
const fixed = [part("ВО.912", "Переход коаксиальный", "3,5 мм вилка – 3,5 мм розетка", "ADP1A-35M-35F", "TST-912", "FRX.26.901190"), part("ВО.913", "Переход коаксиальный", "3,5 мм вилка – 3,5 мм розетка", "ADP1A-35M-35F", "TST-913", "FRX.26.901191")];
const device = { pc_name: "ОТК-ВАЦ", agent_online: true, vna_online: true, agent_version: "2.14.0", instrument_number: "ВО.902", instrument_id: "vna", model: "Planar S50180", serial: "99000001",
  s2vna_ready: true, warmup_min: 52, temperatures: { vna_c: [23.4, 23.2], acm_c: 23.1 }, acm: { model: "ACM2520-111", serial: "99000002" }, refusal: null, read_at: at("14:20") };
const due = [{ kind: "weekly", due_at: at("00:00", "2026-12-21"), last_at: at("10:00", "2026-12-14"), status: "overdue" }, { kind: "monthly", due_at: at("00:00", "2027-01-16"), last_at: at("10:00"), status: "ok" }];
const calibration = { valid: true, calibrated_at: at("11:50"), valid_until: at("21:50"), reason: null, temperatures: null };
const noCalibration = { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
const step = (status) => [{ key: "calibration", status, result_text: null, refusal: null, finished_at: null }];
const session = (extra = {}) => ({ id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: at("13:49"), operator: "Петров И. С.", steps: step("passed"), command: null,
  items: [], checks: [], cables: [1, 2].map((port) => ({ port, cable: cables[port - 1], adapter: fixed[port - 1] })), ...extra });

const kinds = { ff: ["Переход ADP1A", "3,5 мм розетка – 3,5 мм розетка", "ADP1A-35F-35F", ["3,5 мм розетка", "3,5 мм розетка"], 26.5], mf: ["Переход коаксиальный", "SMA вилка – SMA розетка", "SMA-MF-A", ["SMA вилка", "SMA розетка"], 12.4], sf: ["Переход коаксиальный", "SMA розетка – SMA розетка", "SMA-FF-A", ["SMA розетка", "SMA розетка"], 12.4] };
const adapter = (number, kind, serial, grn) => ({ instrument_id: number, number, name: kinds[kind][0], text: kinds[kind][1], article: kinds[kind][2], serial_number: serial, grn, kind });
const [ff1, ff2, ff3, mf1, mf2, mf3, mf4, mf5] = [adapter("ВО.914", "ff", "TST-914", "FRX.26.901192"), adapter("ВО.915", "ff", "TST-915", "FRX.26.901193"), adapter("ВО.946", "ff", "TST-946", "FRX.26.901207"),
  adapter("ВО.941", "sf", "TST-941", "FRX.26.900871"), adapter("ВО.957", "sf", "TST-957", "FRX.26.900876"), adapter("ВО.943", "mf", "TST-943", "FRX.26.900881"), adapter("ВО.945", "mf", "TST-945", "FRX.26.900883"), adapter("ВО.958", "mf", "TST-958", "FRX.26.900889")];
/** Как отвечает сервер о звене стенда (`vna_stand_api._stand_view`). */
const link = (one, extra = {}, status = {}) => { const { kind, ...rest } = one; const [, , , faces, top] = kinds[kind];
  return { ...rest, order: 0, reversed: false, source: "picked", set_at: at("14:12"), confirmed: true, carried_over: false, f_max_ghz: top, resource_used: 288, resource_limit: 500, control_due: "2027-08-14", problem: null,
    ...extra, status: { faces, keys: [], f_max_ghz: top, top_ghz: 6, frequency_ok: true, frequency_text: "", resource_left: 212, resource_text: "", control_overdue: false, control_text: "", has_file: true, file_problem: "",
      file_text: "поправка учтётся", rf_unconfirmed: false, ...status } }; };
const overdue = link(mf1, { set_at: at("14:26"), resource_used: 112, control_due: "2026-12-01" }, { control_overdue: true, control_text: "контроль просрочен с 02.12.2026" });
const worn = link(mf2, { set_at: at("14:26"), resource_used: 500, control_due: "2027-03-03" }, { resource_left: 0, resource_text: "ресурс исчерпан: 500 из 500" });
const stand = (one = [], two = [], unused = [null, null]) => ({ source: "session", ports: [1, 2].map((port) => ({ port, cables: [cables[port - 1]], permanent: [fixed[port - 1]] })), mode: "two_port", version: 5, stored: true,
  carried_over: false, carried_from: null, problem: null, links: [{ port: 1, links: one, unused: unused[0] }, { port: 2, links: two, unused: unused[1] }] });
/** `port_adapter` порта, как его присылает сервер: `why` — почему с переходом нельзя; `now` — с чем открыт сеанс. */
const offer = (ports, now = null, why = [null, null], own = fixed) => ports.map((one, index) => ({ ...one, port_adapter: { instrument_id: own[index].number, ...own[index],
  with: { ok: !now && !why[index], reason: now ? "сеанс уже открыт так" : why[index] ?? "" }, without: { ok: !now, reason: now ? "сеанс уже открыт так" : "" }, now } }));
const skeleton = { source: "card", ports: offer(stand().ports), port_adapter_problem: null };
/** В работе один переход: сервер ни на одном порту его не рисует и говорит, почему сеанс так не откроется. */
const lonely = (why, own) => ({ source: "card", ports: offer(stand().ports.map((one) => ({ ...one, permanent: [] })), null, why, own),
  port_adapter_problem: "У ВАЦ найден один постоянный переход порта (ВО.912); нужны два — по одному на порт" });

/** КСВН сборки — сложение отражений двух разъёмов через 0,3 м кабеля (та же модель, что в макете). */
const assembly = (top, peak, width, drift) => { const points = [];
  for (let f = 1; f <= 6000; f += 4) { const env = Math.exp(-(((f - peak) / width) ** 2)) * 0.9 + 0.1, k = (2 * Math.PI * (f - peak)) / 347 + (drift * (f - peak)) / 6000;
    points.push([f, env * Math.hypot(0.058 + 0.037 * Math.cos(k), 0.037 * Math.sin(k)) + 0.0022 * Math.cos((2 * Math.PI * (f - peak)) / 97)]); }
  const max = Math.max(...points.map((point) => point[1])), want = (top - 1) / (top + 1);
  return points.map(([mhz, gamma]) => { const v = (Math.abs(gamma) * want) / max; return { mhz, vswr: (1 + v) / (1 - v) }; }); };
const trace = assembly(1.21, 4870, 2200, 0), earlierTraces = [assembly(1.23, 4520, 2500, 1.9), assembly(1.19, 5210, 2300, -2.1)];
const TASK = "6f1c2a52-3b7e-4d0a-9a1e-0c2b7d5e8f11";
const kb = { kind: "assembly", task_id: TASK, task_number: "ПЗ-0412", position: 3, serial: "FRX.990К.КБ2.3", name: "Сборка кабельная SMA вилка – SMA вилка угловая 90°, RG-316, 300 мм", item: "990К.КБ2", operation_id: "op1" };
const planned = (end, one) => { const { kind, ...rest } = one; return { ...rest, end, characterized: true, corrected: true }; };
const choice = (one) => { const { kind, ...rest } = one; return rest; };
const plan = (adapters, extra = {}) => ({ screen_name: "ОТК — кабельная сборка", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: -5, traces: [{ label: "КСВН S11", scale: "1,0–1,5" }], norm_vswr: 1.35, norm_source: "по разъёмам",
  uncertainty: 0.02, connection_hint: "Изделие FRX.990К.КБ2.3: сторона А — к порту 1, сторона Б — к порту 2", refusal: null, adapters, adapter_choices: { port1: [choice(ff1), choice(ff2), choice(ff3)], port2: [choice(ff1), choice(ff2), choice(ff3)] }, ...extra });
const usual = plan([planned("A", ff1), planned("B", ff2)]);
const item = (extra = {}) => ({ id: "i1", version: 4, target: kb, plan: usual, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null, recorded_at: null, recorded_to: null, label_instrument_id: null, ...extra });
const LOG = [["14:21", "FRX.990К.КБ2.2", 1.19], ["14:15", "FRX.990К.КБ2.1", 1.23], ["13:55", "ВО.946", 1.07], ["13:31", "FRX.991К.КБ1.5", 1.52, "fail"], ["13:20", "FRX.991К.КБ1.4", 1.28], ["13:12", "FRX.991К.КБ1.3", 1.26], ["13:04", "FRX.991К.КБ1.2", 1.31],
  ["12:47", "FRX.992К.120001/АА.12", 1.31, "held"], ["12:38", "FRX.992К.120001/АА.11", 1.24], ["11:58", "ВО.915", 1.06], ["17:40", "FRX.993К.34.226.3", 1.22, "pass", "2026-12-21"], ["17:31", "FRX.993К.34.226.2", 1.24, "pass", "2026-12-21"], ["17:22", "FRX.993К.34.226.1", 1.2, "pass", "2026-12-21"], ["16:50", "FRX.993К.34.225.4", 1.27, "pass", "2026-12-21"]];
const history = { truncated: false, rows: LOG.map(([time, factory, vswr, verdict = "pass", day]) => ({ id: time, measured_at: at(time, day), factory_number: factory,
  serial_number: factory, product: "Сборка", item: "КБ2", project: "990К", task_number: "ПЗ-0412", position: 1, attempt: 1, verdict, max_vswr: vswr, max_vswr_mhz: 4820, norm_vswr_max: 1.35, operator: "Петров И. С." })) };
const good = [link(ff1), link(ff2, { resource_used: 41 })];
const near = [link(mf3, { resource_used: 187, control_due: "2027-05-19" }, { resource_left: 313 }), link(mf4, { resource_used: 154, control_due: "2027-05-19" })];   // SMA вилка – розетка next to the item
const third = [link(mf5, { resource_used: 21, control_due: "2027-05-19" }), link(adapter("ВО.961", "mf", "TST-961", "FRX.26.900877"), { resource_used: 9, control_due: "2027-05-19" })];
const done = item({ connections: [{ no: 1, status: "passed", max_vswr: 1.21, max_mhz: 4870, measured_at: at("14:34") }], trace, recorded_at: at("14:34"), recorded_to: "изделие FRX.990К.КБ2.3",
  verdict: { code: "pass", worst_vswr: 1.21, worst_mhz: 4870, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true } });
const refused = (code, message, problems = []) => ({ ...usual, traces: [], norm_vswr: null, norm_source: null, uncertainty: null, connection_hint: null, refusal: { code, message, problems } });
const verdict = (code, vswr, mhz, extra = {}) => ({ code, worst_vswr: vswr, worst_mhz: mhz, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true, ...extra });
const bump = trace.map((point) => ({ ...point, vswr: point.vswr + 0.445 * Math.exp(-(((point.mhz - 3480) / 260) ** 2)) })), peak = Math.max(...bump.map((point) => point.vswr));
const spike = bump.map((point) => ({ ...point, vswr: 1 + (point.vswr - 1) * 0.56 / (peak - 1) }));
const earlier = [1, 2].map((position) => item({ id: `p${position}`, target: { ...kb, position, serial: `FRX.990К.КБ2.${position}` }, recorded_at: at("13:58"), trace: earlierTraces[position - 1],
  connections: [{ no: 1, status: "passed", max_vswr: 1.2, max_mhz: 5000, measured_at: at("13:58") }], verdict: verdict("pass", 1.2, 5000) }));
const withEarlier = (extra = {}) => session({ items: earlier, ...extra });
const both = stand([good[0]], [good[1]]);
const si = { kind: "instrument", instrument_id: "si-935", number: "ВО.935", name: "Переход ADP1A 3,5 мм вилка – 3,5 мм вилка", serial_number: "TST-935" };
const chainPlan = plan([planned("A", ff1), planned("A", mf3), planned("B", ff2), planned("B", mf4)]);
const wearing = { ...chainPlan, resource_warnings: [{ instrument_id: "ВО.943", number: "ВО.943", port: 1, used: 440, limit: 500, text: "ВО.943: ресурс: осталось 60 из 500", status: "warning" }, { instrument_id: "ВО.945", number: "ВО.945", port: 2, used: 9, limit: null, text: "ВО.945: ресурс: предел не задан", status: "unknown" }] };
const siPlan = { ...plan(undefined, { band_mhz: [1, 18000], norm_vswr: 1.1, norm_source: "ADP1A, изготовитель", connection_hint: "Сторона 1 (отмечена точкой) → к порту 1 ВАЦ, сторона 2 → к порту 2" }),
    fixture_suggestion: { left: [{ instrument_id: "ВО.914", reversed: false }], right: [{ instrument_id: "ВО.915", reversed: false }], choices: { left: [ff1, ff3].map((one) => ({ ...choice(one), reversed: false, measured: true })), right: [ff2, ff3].map((one) => ({ ...choice(one), reversed: false, measured: true })) } } };
const siDone = (extra) => ({ ...done, target: si, plan: siPlan, recorded_to: "карточка ВО.935", label_instrument_id: "si-935", label_instrument_ids: ["si-935"], trace: assembly(1.06, 4870, 2200, 0).map((point) => ({ ...point, mhz: point.mhz * 3 })),
  connections: [{ no: 1, status: "passed", max_vswr: 1.06, max_mhz: 14610, measured_at: at("14:34") }], verdict: { code: "pass", worst_vswr: 1.06, worst_mhz: 14610, norm_vswr: 1.1, uncertainty: 0.02, reason: null, final: true }, ...extra });
// СИ с концом чужой серии: меряется в паре (`plan.pair_choices`, `pair_with`)
const tnc = { kind: "instrument", instrument_id: "si-tnc", number: "ВО.935", name: "Переход коаксиальный SMA вилка – TNC вилка", serial_number: "TST-935" };
const mate = (number) => ({ instrument_id: number, number, name: "Переход коаксиальный", article: "TNC-SMA-FM", serial_number: `TST-${number.slice(-3)}`, grn: `FRX.26.900${number.slice(-3)}`, text: "TNC розетка – SMA вилка" });
const pairPlan = { ...plan(undefined, { band_mhz: [1, 11000], norm_vswr: 1.15, norm_source: "паспорт изготовителя", connection_hint: "Пара ВО.935 (SMA→TNC) + ВО.972 (TNC→SMA), свинчена по TNC" }), pair_series: "TNC", pair_choices: [mate("ВО.972"), mate("ВО.973")] };
// как отвечает сервер #1598: `plan.stand` — чем сторона встаёт на порт и что закроет место
const closing = (number, measured) => ({ ...mate(number), text: "SMA вилка – TNC розетка", reversed: true, measured });
const side = (port, item_face, on_port, port_face, fits, reason = "", adapters = []) => ({ port, item_face, port_face, on_port, fits, reason, adapters });
const itemStand = (reason, adapters) => ({ can_build: false, reason, ports: [side(1, "SMA вилка", "ВО.914", "3,5 мм розетка", true), side(2, "TNC вилка", "ВО.915", "3,5 мм розетка", false, reason, adapters)] });
const refusedSide = (reason, adapters) => ({ ...pairPlan, norm_vswr: 1.15, traces: [], stand: itemStand(reason, adapters), refusal: { code: "no_adapter", message: reason, problems: [{ instrument_id: null, port: 2, code: "no_adapter", text: reason }] } });
const pairSaid = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.915, 3,5 мм розетка) — подходит переход SMA вилка – TNC розетка (ВО.972, ВО.973), но файла замера у него нет: измерьте изделие в паре с ним";
const sideSaid = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.915, 3,5 мм розетка) — поставьте переход SMA вилка – TNC розетка (ВО.973)";
const unknown = [1, 2].map((port) => `Сторона ${port} изделия: тип разъёма не указан — проверьте сами, что он стыкуется`);
// случай владельца 22.12.2026: порт 2 без перехода (вилка), пара «SMA вилка – TNC розетка» на него не встаёт
const partners = [{ ...mate("ВО.975"), article: "TNC-SMA-FF", text: "SMA розетка – TNC розетка" }, mate("ВО.974")].map((one, index) => ({ ...one, f_max_ghz: 11, resource_used: [12, 64][index], resource_limit: 500, control_due: "2027-06-11" }));
const facts = { ...pairPlan, pair_choices: partners };
const aloneSaid = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.913, 3,5 мм вилка) — подходит переход SMA розетка – TNC розетка (ВО.975), но файла замера у него нет: измерьте изделие в паре с ним";
const plugSaid = "ВО.974 (SMA вилка) не стыкуется с портом 2 (ВО.913, 3,5 мм вилка) — поставьте переход 3,5 мм розетка – 3,5 мм розетка (ВО.915) или возьмите в пару переход SMA розетка – TNC розетка (ВО.975)";
const no = (message, port2) => ({ ...facts, traces: [], refusal: { code: "no_adapter", message, problems: [{ instrument_id: null, port: 2, code: "no_adapter", text: message }] },
  stand: { can_build: false, reason: message, ports: [side(1, "SMA вилка", "ВО.914", "3,5 мм розетка", true), port2] } });
const ownerPlans = (target) => !target?.pair_with ? no(aloneSaid, side(2, "TNC вилка", "ВО.913", "3,5 мм вилка", false, aloneSaid, [{ ...partners[0], reversed: true, measured: false }]))
  : target.right?.length || target.pair_with === "ВО.975" ? { ...facts, stand: { can_build: true, reason: "", ports: [side(1, "SMA вилка", "ВО.914", "3,5 мм розетка", true), side(2, "SMA вилка", "ВО.915", "3,5 мм розетка", true)] } }
    : no(plugSaid, side(2, "SMA вилка", "ВО.913", "3,5 мм вилка", false, plugSaid, [{ ...choice(ff2), reversed: false, measured: true }]));
const ownerBench = { state: { session: session(), stand: stand([good[0]]) }, scan: tnc, plan: ownerPlans, after: { session: session({ version: 6 }), stand: stand([good[0]], [link(ff2, { set_at: at("14:38"), resource_used: 41 })]) } };
const FACES = { "si-tnc": [["SMA", "вилка"], ["TNC", "вилка"]], "si-935": [["3,5 мм", "вилка"], ["3,5 мм", "вилка"]] };
/** Своя сборка с цепочкой от руки. */
const ownKb = { kind: "adhoc", number: "своя сборка", connector_a: "SMA-C316P", connector_b: "SMA-CR316P", cable: "RG-316", length_mm: 500, name: "SMA-C316P – SMA-CR316P, RG-316, 500 мм", chain1: ["x"], chain2: ["y"] };
const ownPlan = (adapters) => { const { adapter_choices, ...rest } = usual; return { ...rest, connection_hint: "", adapters, chain: { manual: true, warnings: [], ports: [1, 2].map((port) => { const end = port === 1 ? "A" : "B"; return { port, side: port === 1 ? "left" : "right", end, manual: true, plane: fixed[port - 1].number, item: `сторона ${port === 1 ? "А" : "Б"}`, add_options: [],
  adapters: adapters.filter((one) => one.end === end).map((one) => ({ ...one, usable: one.corrected, characterized: one.corrected, fits: true, reversed: false, options: [], problem: null })) }; }) } }; };
/** Набор мер: отсканирован как СИ; `kitView` — его открытый сеанс. */
const kitSi = { kind: "instrument", instrument_id: "ВО.904", number: "ВО.904", name: "Набор мер SMA-MF06", serial_number: "TST-904", kit: "SMA-MF06" };
const kitPieces = ["female", "male"].flatMap((gender) => ["OPEN", "SHORT", "LOAD", "THRU"].map((kind) => ({ id: `${kind}-${gender}`, label: `${kind}-${gender === "female" ? "F" : "M"}`, kind, gender, gender2: kind === "THRU" ? gender : null, name: `${kind} ${gender}`, f_min_hz: 0, f_max_hz: 6e9, version: 1,
  bands: ["low", "high"], fixtures_needed: gender === "female" ? 0 : kind === "THRU" ? 2 : 1, in_band: true, state: "none", active: false, captures: {}, preview: null, plane: "Плоскости вилок SMA тестовых кабелей", can_save: false, latest_revision: null })));
const kitView = { kit: { id: "ВО.904", number: "ВО.904", name: "Набор мер SMA-MF06", version: 1, generation: 0, hash: null, manifest: null }, band: "low", bands: [{ key: "low", label: "до 3 ГГц", start_mhz: 2, stop_mhz: 3000, points: 2999, step_mhz: 1 }, { key: "high", label: "3–6 ГГц", start_mhz: 3000, stop_mhz: 6000, points: 3001, step_mhz: 1 }],
  torque: "0,56 Н·м", pieces: kitPieces, missing: [], fixtures: [], fixture_choices: [{ instrument_id: "ВО.914", number: "ВО.914", name: "Переход ADP1A" }], can_activate: false, activation: null };
const scenes = {
  "pair-none": { state: { session: session(), stand: both }, scan: tnc, plan: pairPlan },
  pair: { state: { session: session(), stand: both }, scan: tnc, plan: pairPlan, steps: ["Выбрать парный переход", "Взять в пару ВО.972", "Подтвердить стенд"] },
  "pair-facts": { state: { session: session(), stand: both }, scan: tnc, plan: { ...pairPlan, pair_choices: pairPlan.pair_choices.map((one) => ({ ...one, f_max_ghz: 11, resource_used: 64, resource_limit: 500, control_due: "2027-06-11" })) }, steps: ["Выбрать парный переход", "Взять в пару ВО.972", "Подтвердить стенд"] },
  "pair-plug": { ...ownerBench, steps: ["Выбрать парный переход", "Взять в пару ВО.974", "Подтвердить стенд"] },
  "pair-again": { ...ownerBench, plan: (target) => target?.pair_with ? { ...ownerPlans(target), stand: null, refusal: { code: "pair_invalid", message: "ВО.974 — отмечен «Не используется»: в пару его не ставят, выберите другой переход" } } : ownerPlans(target), steps: ["Выбрать парный переход", "Взять в пару ВО.974"] },
  "pair-plug-choice": { ...ownerBench, steps: ["Выбрать парный переход"] },
  "pair-plug-list": { ...ownerBench, steps: ["Выбрать парный переход", "Взять в пару ВО.974", "Подтвердить стенд", ".vb-keys button.primary"] },
  "pair-plug-built": { ...ownerBench, steps: ["Выбрать парный переход", "Взять в пару ВО.974", "Подтвердить стенд", ".vb-keys button.primary", "Поставить ВО.915"] },
  "pair-refusal": { state: { session: session(), stand: both }, scan: tnc, plan: refusedSide(pairSaid, [closing("ВО.972", false), closing("ВО.973", false)]) },
  "side-adapter": { state: { session: session(), stand: both }, scan: tnc, plan: refusedSide(sideSaid, [closing("ВО.973", true), closing("ВО.972", false)]) },
  "side-window": { state: { session: session(), stand: both }, scan: tnc, plan: refusedSide(sideSaid, [closing("ВО.973", true), closing("ВО.972", false)]), click: ".vb-keys button.primary" },
  "side-unknown": { state: { session: session(), stand: both }, scan: { ...si, instrument_id: "si-bare", name: "Переход коаксиальный" }, plan: { ...siPlan, adapter_note: unknown.join("; "), stand: { can_build: null, reason: "", ports: [side(1, null, "ВО.914", "3,5 мм розетка", null, unknown[0]), side(2, null, "ВО.915", "3,5 мм розетка", null, unknown[1])] } } },
  "pair-window": { state: { session: session(), stand: both }, scan: tnc, plan: pairPlan, press: "Выбрать парный переход" },
  result: { state: { session: withEarlier({ items: [...earlier, done] }), stand: both }, plan: usual, count: 3 },
  ready: { state: { session: withEarlier(), stand: both }, scan: kb, plan: usual },
  chain2: { state: { session: withEarlier(), stand: stand([good[0], near[0]], [good[1], near[1]]) }, scan: kb, plan: chainPlan },
  wearing: { state: { session: withEarlier(), stand: stand([good[0], link(mf3, { resource_used: 440, control_due: "2027-05-19" }, { resource_left: 60 })], [good[1], link(mf4, { resource_used: 9, resource_limit: null, control_due: "2027-05-19" }, { resource_left: null })]) }, scan: kb, plan: wearing },
  chain3: { state: { session: withEarlier(), stand: stand([good[0], near[0], third[0]], [good[1], near[1], third[1]]) }, scan: kb,
    plan: plan([planned("A", ff1), planned("A", mf3), planned("A", mf5), planned("B", ff2), planned("B", mf4), { ...planned("B", mf5), instrument_id: "ВО.961", number: "ВО.961" }]) },
  unfit: { state: { session: withEarlier(), stand: stand([overdue], [worn], ["стенд не используется для замера: ВО.941: контроль просрочен с 02.12.2026, программа подберёт сама", "стенд не используется для замера: ВО.957: ресурс исчерпан: 500 из 500, программа подберёт сама"]) },
    scan: kb, plan: usual },
  nosession: { state: { session: null, calibration: noCalibration, stand: skeleton, due } },
  choice: { state: { session: null, calibration: noCalibration, due, stand: skeleton }, click: '.choice[data-port="1"] button:last-child' },
  "choice-single": { state: { session: null, calibration: noCalibration, due, stand: lonely([null, null], [fixed[0], fixed[0]]) } },
  "choice-single-one": { state: { session: null, calibration: noCalibration, due, stand: lonely([null, null], [fixed[0], fixed[0]]) }, click: '.choice[data-port="1"] button:last-child' },
  "choice-idle": { state: { session: null, calibration: noCalibration, due, stand: lonely([null, "ВО.913 отмечен «Не используется»"]) } },
  bare: { state: { session: withEarlier({ cables: [{ port: 1, cable: cables[0], adapter: null }, { port: 2, cable: cables[1], adapter: fixed[1] }] }), stand: stand([link(mf1)], [good[1]]) }, scan: kb, plan: plan([planned("A", mf1), planned("B", ff2)]) },
  uncal: { state: { session: session({ steps: step("pending") }), calibration: noCalibration, due, stand: { ...stand([link(ff1, { source: "carried-over", confirmed: false, carried_over: true, set_at: at("09:00", "2026-12-20") })]), ports: offer(stand().ports, "with") } } },
  confirm: { state: { session: session(), stand: stand([link(ff1, { source: "carried-over", confirmed: false, carried_over: true, set_at: at("09:00", "2026-12-20") })], [], ["стенд не используется для замера: переходы из прошлого раза не подтверждены, программа подберёт сама", null]) } },
  // набор мер
  "kit-scanned": { state: { session: session(), stand: { ...both, ports: offer(both.ports, "with") } }, scan: kitSi },
  "kit-confirm": { state: { session: session(), stand: { ...both, ports: offer(both.ports, "with") } }, scan: kitSi, steps: ["Открыть сеанс «Характеристика мер»"] },
  "kit-closed": { state: { session: null, calibration: noCalibration, stand: skeleton, due }, scan: kitSi, click: '.choice[data-port="1"] button:last-child' },
  "kit-refused": { state: { session: null, calibration: noCalibration, stand: skeleton, due }, scan: kitSi, refuse: { code: "station_setup", message: "Кабель порта 2 не найден в реестре с ролью «Тестовый кабель»" }, steps: ["Открыть сеанс «Характеристика мер»"] },
  "kit-calibrate": { state: { session: session({ steps: step("refused").map((one) => ({ ...one, refusal: { code: "refused", message: "АКМ не ответил за 60 с" } })), characterization: kitView }), calibration: noCalibration, stand: { ...stand(), ports: offer(stand().ports, "with") } } },
  "kit-open": { state: { session: session({ characterization: kitView }), stand: stand() } },
  "own-plain": { state: { session: session(), stand: stand([link(ff1, {}, { has_file: false, file_text: "нет файла снятия" })], [good[1]]) }, scan: ownKb, plan: ownPlan([{ ...planned("A", ff1), corrected: false }, planned("B", ff2)]) },
  "own-extra": { state: { session: session(), stand: both }, scan: ownKb, plan: ownPlan([planned("B", ff2)]) },
  "pair-reload": { state: { session: session({ items: [{ ...siDone(), target: { ...tnc, pair_with: "ВО.974", pair_number: "ВО.974" } }] }), stand: stand([good[0]], [link(ff2, { resource_used: 41 })]) }, plan: (target) => ownerPlans({ ...target, pair_with: "ВО.974" }), steps: ["Перемерить"] },
  "pair-other": { state: { session: session({ items: [{ ...siDone(), target: { ...tnc, pair_with: "ВО.974", pair_number: "ВО.974" } }] }), stand: stand([good[0]], [link(ff2, { set_at: at("14:38"), resource_used: 41 })]) }, plan: (target) => ownerPlans({ ...target, pair_with: "ВО.974" }), steps: ["Перемерить"] },
  "kit-cable": { state: { session: session({ steps: step("pending"), characterization: { ...kitView, band: "high", pieces: kitPieces.map((one) => ({ ...one, captures: { low: { command_id: "c", captured_at: at("13:40"), summary: "", current: true, fixtures: [] } } })) } }), calibration: noCalibration, stand: { ...stand(), ports: offer(stand().ports, "with") } }, scan: kb, plan: { ...usual, refusal: { code: "other_calibration", message: "Сеанс открыт под набор мер: сетка другая" } }, steps: ["Откалибровать под этот объект"] },
  "close-ask": { state: { session: withEarlier(), stand: both }, scan: kb, plan: usual, steps: [".vna-more > summary", "Закрыть сеанс"] },
  "fail-lost": { state: { session: withEarlier({ items: [...earlier, { ...done, trace: spike, verdict: { ...done.verdict, code: "fail", worst_vswr: 1.56 } }] }), stand: both }, planFails: true },
  "fail-refused": { state: { session: session({ items: [{ ...siDone(), target: tnc, verdict: { ...siDone().verdict, code: "fail", worst_vswr: 1.19 } }] }), stand: stand([good[0]]) }, plan: () => { const said = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.913, 3,5 мм вилка) — поставьте переход SMA розетка – TNC розетка (ВО.975)";
    return no(said, side(2, "TNC вилка", "ВО.913", "3,5 мм вилка", false, said, [{ ...partners[0], reversed: true, measured: true }])); } },
  expired: { state: { session: session({ items: [{ ...siDone({ label_status: "printed" }), verdict: { ...siDone().verdict, code: "fail", worst_vswr: 1.538 }, recorded_at: at("12:35"), connections: [{ no: 1, status: "passed", max_vswr: 1.538, max_mhz: 14610, measured_at: at("12:35") }] }] }), calibration: { valid: false, calibrated_at: at("09:00"), valid_until: at("13:00"), reason: "Истекли 4 часа", temperatures: null }, due, stand: stand([good[0]], [good[1]]) }, plan: siPlan },
  "expired-long": { state: { session: session({ items: [{ ...siDone({ label_status: "printed" }), target: { ...si, ports: "Сторона 1 → порт 1 ВАЦ, сторона 2 → порт 2; оснастка: ВО.914 на порту 1, ВО.915 на порту 2, развёрнут" }, recorded_at: at("12:35", "2026-12-21"), verdict: { ...siDone().verdict, code: "fail", worst_vswr: 1.538,
    instrument_check: { status: "ok", line: "Сверка с поправкой ВАЦ: расхождение КСВН ≤ 0,001 (на 17,4 ГГц), затухание ≤ 0,01 дБ (на 18 ГГц)" } } }] }), device: { ...device, agent_online: false }, calibration: { valid: false, calibrated_at: at("09:00", "2026-12-21"), valid_until: at("13:00", "2026-12-21"), reason: "Истекли 4 часа", temperatures: null }, due, stand: stand([good[0]], [good[1]]) }, plan: siPlan },
  "expired-next": { state: { session: session(), device: { ...device, agent_online: false }, calibration: { valid: false, calibrated_at: at("09:00"), valid_until: at("13:00"), reason: "Истекли 4 часа", temperatures: null }, due, stand: stand([good[0]], [good[1]]) }, scan: si, plan: siPlan },
  "recalibrating": { state: { session: session({ steps: step("running"), state: "running", command: { label: "калибровка", state: "running", since: new Date(Date.now() - 12000).toISOString() }, items: [{ ...siDone({ label_status: "printed" }), recorded_at: at("12:35") }] }), calibration: { valid: false, calibrated_at: at("09:00"), valid_until: at("13:00"), reason: "Истекли 4 часа", temperatures: null }, due, stand: stand() }, plan: siPlan },
  "recalibrated": { state: { session: withEarlier({ items: [...earlier, { ...done, recorded_at: at("08:40"), connections: [{ no: 1, status: "passed", max_vswr: 1.21, max_mhz: 4870, measured_at: at("08:40") }] }] }), stand: both } },
  "expired-off": { state: { session: session({ items: [{ ...siDone({ label_status: "printed" }), verdict: { ...siDone().verdict, code: "fail", worst_vswr: 1.538 }, recorded_at: at("12:35") }] }), device: { ...device, agent_online: false }, calibration: { valid: false, calibrated_at: at("09:00"), valid_until: at("13:00"), reason: "Истекли 4 часа", temperatures: null }, due, stand: stand([good[0]], [good[1]]) }, plan: siPlan },
  "fail-off": { state: { session: withEarlier({ items: [...earlier, { ...done, trace: spike, verdict: { ...done.verdict, code: "fail", worst_vswr: 1.56 } }] }), device: { ...device, vna_online: false }, stand: both } },
  "pair-taken": { ...ownerBench, steps: ["Выбрать парный переход", "Взять в пару ВО.974"] },
  "plan-lost": { state: { session: withEarlier(), stand: both }, scan: kb, planFails: true },
  "remeasure-unfit": { state: { session: withEarlier(), stand: stand([overdue], [good[1]], ["стенд не используется для замера: ВО.941 контроль просрочен с 02.12.2026", null]) }, scan: { ...kb, position: 2, serial: "FRX.990К.КБ2.2" }, plan: usual, steps: ["Перемерить"] },
  "failed-retry": { state: { session: withEarlier({ state: "recovery_required", can_retry: true, can_recover: true, failure: { text: "Команда не дошла до ВАЦ. Прибор её не выполнял, калибровка цела. Нажмите «Повторить».", detail: "The operation has timed out.", go_on: true, name: "FRX.990К.КБ2.3", target: { ...kb }, through: "через ВО.914 (порт 1), ВО.915 (порт 2)", chain_token: null, capture: null, check_id: null } }), stand: both }, scan: kb, plan: usual },
  "failed-other": { state: { session: withEarlier({ state: "recovery_required", can_retry: true, can_recover: true, failure: { text: "Команда не дошла до ВАЦ. Прибор её не выполнял, калибровка цела. Нажмите «Повторить».", detail: "The operation has timed out.", go_on: true, name: "FRX.990К.КБ2.2", target: { ...kb, position: 2, serial: "FRX.990К.КБ2.2" }, through: "через ВО.914 (порт 1), ВО.915 (порт 2)", chain_token: null, capture: null, check_id: null } }), stand: both }, scan: kb, plan: usual },
  "failed-stop": { state: { session: withEarlier({ state: "recovery_required", can_retry: false, can_recover: true, can_release_unrestored: true, failure: { text: "Прибор не вернулся к настройкам до сеанса. Нажмите «Прервать сеанс и вернуть прибор в состояние до сеанса».", detail: "Set-S2VNA: state file rejected (0x80004005)" } }), calibration: noCalibration, stand: both }, scan: kb, plan: usual },
  "failed-confirm": { state: { session: withEarlier({ state: "recovery_required", can_retry: true, can_recover: true, failure: { text: "Команда не дошла до ВАЦ. Прибор её не выполнял, калибровка цела. Нажмите «Повторить».", detail: null, go_on: true } }), stand: both }, scan: kb, plan: usual, steps: [".vna-more > summary", "Прервать сеанс и вернуть прибор в состояние до сеанса"] },
  "open-refused": { state: { session: null, calibration: noCalibration, due, stand: skeleton }, after: { session: null, calibration: noCalibration, due, stand: lonely([null, "ВО.913 отмечен «Не используется»"]) }, refuse: { code: "station_setup", message: "ВО.913 отмечен «Не используется» — откройте сеанс без перехода на порту 2" }, steps: ["Открыть сеанс"] },
  rework: { state: { session: withEarlier(), stand: both }, scan: kb, plan: usual, gap: 1 },
  idle: { state: { session: session(), stand: both, due } },
  measuring: { state: { session: withEarlier({ command: { label: "замер изделия", since: at("14:33"), state: "running" }, state: "running", items: [...earlier, item({ connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] })] }), stand: both }, plan: usual },
  fail: { state: { session: withEarlier({ items: [...earlier, { ...done, trace: spike, verdict: verdict("fail", 1.56, 3480), connections: [{ no: 1, status: "failed", max_vswr: 1.56, max_mhz: 3480, measured_at: at("14:34") }] }] }), stand: both }, plan: usual, count: 3 },
  held: { state: { session: withEarlier({ items: [...earlier, { ...done, recorded_at: null, recorded_to: null, verdict: verdict("pass", 1.21, 4870, { confirmation_needed: true, confirmation_text: "замер шёл через переход ВО.914 без подтверждённых данных производителя" }) }] }), stand: both }, plan: usual, count: 3 },
  nolink: { state: { session: withEarlier(), stand: both, device: { ...device, agent_online: false, vna_online: false, s2vna_ready: null, acm: null } }, scan: kb, plan: usual },
  si: { state: { session: session(), stand: stand([good[0]], [good[1]]) }, scan: si, plan: siPlan },
  label: { state: { session: session({ items: [siDone({ label_status: "waiting", label_message: "Этикетка в очереди принтера" })] }), stand: both }, plan: siPlan },
  labelfail: { state: { session: session({ items: [siDone({ label_status: "failed", label_message: "Этикетка не напечатана: принтер не отвечает" })] }), stand: both }, plan: siPlan },
  oneport: { state: { session: session(), stand: { ...stand([good[0]]), mode: "one_port" } }, scan: kb, plan: plan([planned("A", ff1)]) },
  blocked: { state: { session: withEarlier(), stand: stand([good[0], link(mf1, { control_due: "2027-03-03" }, {})], [good[1]]) }, scan: kb, plan: { ...refused("adapter_band", "Переход ВО.941 годен до 12,4 ГГц, а норма изделия до 18 ГГц",
    [{ instrument_id: "ВО.941", port: 1, code: "adapter_band", text: "Переход ВО.941 годен до 12,4 ГГц, а норма изделия до 18 ГГц" }]), adapters: [planned("A", ff1), planned("A", mf1), planned("B", ff2)] } },
  kb: { state: { session: withEarlier(), stand: stand([good[0]], [link(ff3, { resource_used: 41 }), link(mf3, { control_due: "2027-03-03" })], [null, "стенд не используется для этого изделия: по плану на стороне Б переходов 1, объявлено 2, замер — через переходы плана"]) },
    scan: kb, plan: usual },
  window: { state: { session: withEarlier(), stand: both }, scan: kb, plan: usual, press: "Изменить ВО.914" },
  changed: { state: { session: withEarlier(), stand: both }, scan: kb, plan: { ...usual, chain_token: "t1" }, press: "Измерить", capture: { code: "chain_changed", message: "Состав переходов изменился после показа плана: порт 2: ВО.915 (контроль просрочен) → ВО.946 — обновите план и проверьте, что стоит на портах" } },
};
const queueTask = (project, kbName, name, waiting, total, limit, ghz) => ({ task_id: `${project}${kbName}`, number: "ПЗ-0412", project, kb: kbName, name, quantity: total, state: "ok", state_text: "", norm_text: `≤ ${limit} до ${ghz} ГГц`, control_text: null, waiting, total,
  units: [{ serial_id: "u1", position: 1, factory_number: null, verdict: "none", verdict_name: "нет замера", measured_at: null }], units_more: 0 });
const QUEUE = [["990К", "КБ2", "SMA вилка – SMA вилка угловая 90°, RG-316, 300 мм", 4, 6, "1,35", 6], ["991К", "КБ1", "SMA вилка – SMA вилка, RG-316, 500 мм", 3, 8, "1,35", 6], ["992К", "КБ4", "N вилка – SMA вилка, RG-223, 1 000 мм", 8, 8, "1,40", 3], ["994К", "КБ1", "BNC вилка – BNC вилка, RG-58, 1 500 мм", 2, 2, "1,30", 2],
  ["995К", "КБ1", "SMA вилка – SMA вилка, RG-402, 150 мм", 12, 12, "1,25", 18], ["995К", "КБ2", "SMA вилка – N вилка, RG-402, 200 мм", 6, 6, "1,30", 8], ["996К", "КБ4", "TNC вилка – SMA вилка, RG-142, 700 мм", 3, 5, "1,35", 6], ["997К", "КБ1", "FAKRA розетка – SMA вилка, RG-174, 2 000 мм", 5, 5, "1,50", 3],
  ["998К", "КБ3", "N вилка – N вилка, RG-213, 3 000 мм", 4, 4, "1,25", 6], ["999К", "КБ1", "MCX вилка – SMA розетка, RG-316, 250 мм", 9, 9, "1,40", 6], ["999К", "КБ2", "SMA вилка – SMA вилка, RG-316, 400 мм", 6, 8, "1,35", 6], ["985К", "КБ1", "SMA вилка – BNC вилка, RG-58, 1 200 мм", 7, 10, "1,30", 2],
  ["985К", "КБ3", "N вилка – TNC вилка, RG-223, 2 500 мм", 4, 4, "1,40", 3], ["987К", "КБ2", "SMA вилка угловая 90° – SMA розетка, RG-316, 180 мм", 10, 10, "1,35", 6], ["988К", "КБ1", "SMA вилка – SMA вилка, RG-405, 90 мм", 16, 16, "1,25", 18], ["988К", "КБ5", "N розетка – SMA вилка, RG-142, 350 мм", 2, 3, "1,30", 8],
  ["989К", "КБ1", "MMCX вилка угловая 90° – SMA розетка, RG-178, 120 мм", 5, 5, "1,40", 6], ["989К", "КБ4", "SMA вилка – SMA вилка, LMR-240, 5 000 мм", 3, 3, "1,35", 6]];
const queue = { generated_at: at("14:40"), waiting_total: QUEUE.reduce((sum, row) => sum + row[3], 0), tasks: QUEUE.map((row) => queueTask(...row)),
  instruments: [["ВО.938", "SMA-MF-A", "2026-11-01", "overdue"], ["ВО.941", "SMA-FF-A", "2026-12-01", "overdue"], ["ВО.922", "SMA-MF-A", "2026-12-29", "soon"], ["ВО.935", "ADP1A-35M-SF", "2027-01-12", "soon"], ["ВО.961", "SN-MF-A", "2027-01-16", "soon"], ["ВО.963", "ST-MF-A", "2027-01-16", "soon"]]
    .map(([number, article, due_on, status]) => ({ instrument_id: number, inventory_number: number, article, name: "Переход", serial_number: `TST-${number.slice(-3)}`, due_on, matings_left: null, state: status, line: "" })) };
const serial = (position, latest) => ({ position, serial_id: `5a0d1c00-0000-4000-8000-00000000000${position}`, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.990К.КБ2.${position}`, status: "В работе", attempts: latest ? 1 : 0, in_sample: true, latest, passport_available: Boolean(latest) && latest.verdict !== "fail" });
const measured = (id, vswr) => ({ id, verdict: "pass", max_vswr: vswr, max_vswr_mhz: 5110, repeat_of: null, measured_at: at("13:58") });
const overview = (count, fail = false) => ({ task: { id: TASK, number: "ПЗ-0412", name: kb.name, quantity: 6, project: "990К", item: "КБ2" }, etk: { item_index: "990К.КБ2", revision: 1, current_revision: 1 },
  norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], length_m: 0.3, cable: "RG-316", ends: [{ side: "A", article: "SMA-C316P" }, { side: "B", article: "SMA-CR316P" }], loss: { status: "ok", loss_max_db: 1 } },
  control: { mode: "all", every: null }, required: { total: 6, measured: count }, serials: [1, 2, 3, 4, 5, 6].map((position) => serial(position, position <= count ? { ...measured(`m${position}`, [1.23, 1.19, fail ? 1.56 : 1.21][position - 1]), verdict: fail && position === 3 ? "fail" : "pass" } : null)) });
// План до сеанса (docs/design/vna-plan-before-2026-12-23): изделие выбрано, сеанса нет. С открытым сеансом окно прежнее — `ahead-uncal…`, `ahead-expired`.
const turnedTo = (one, port, corrected = true) => ({ ...planned(port === 1 ? "A" : "B", one), corrected, characterized: corrected, reversed: port === 2, side_to_port: 1, turnable: true });
const aheadKb = plan([turnedTo(ff1, 1), { ...turnedTo(ff2, 2), grn: "" }]), before = { session: null, calibration: noCalibration, stand: skeleton, due };
const pairAhead = (target) => target?.pair_with ? { ...pairPlan, pair_choices: partners, adapters: [turnedTo(ff1, 1)], stand: { can_build: true, reason: "", ports: [side(1, "SMA вилка", "ВО.912", "3,5 мм розетка", true), side(2, "SMA розетка", "ВО.913", "3,5 мм вилка", true)] } }
  : no(aloneSaid, side(2, "TNC вилка", "ВО.913", "3,5 мм вилка", false, aloneSaid, [{ ...partners[0], reversed: true, measured: false }]));
const noFile = "Переход ВО.915: файл снят до 5 000 МГц, норма изделия — до 6 000 МГц: не покрыто 5–6 ГГц";
const fileShort = { ...aheadKb, refusal: { code: "adapter_uncharacterized", message: noFile, problems: [{ instrument_id: "ВО.915", port: 2, code: "adapter_uncharacterized", text: noFile }] } };
/** СИ через выбранный или подобранный переход порта 1; порт 2 — ВО.915. */
const aheadSi = (target) => ({ ...siPlan, adapters: !target?.left ? [] : [turnedTo([ff1, ff3].find((one) => one.instrument_id === target.left[0]?.instrument_id) ?? ff1, 1), { ...turnedTo(ff2, 2), side_to_port: 2, reversed: false }] });
const siShort = "Переход ВО.915: файл снят до 12 000 МГц, норма изделия — до 18 000 МГц: не покрыто 12–18 ГГц";
const byPorts = (target, opens) => opens?.without_port_adapter?.includes(2) || !target?.left ? aheadSi(target) : { ...aheadSi(target), refusal: { code: "adapter_uncharacterized", message: siShort, problems: [{ instrument_id: "ВО.915", port: 2, code: "adapter_uncharacterized", text: siShort }] } };
const offline = { ...device, agent_online: false, vna_online: false, s2vna_ready: null, acm: null, temperatures: null };
/** Стороне TNC порта 2 нужен переход, и он снят: пара не нужна. */
const fit973 = { ...closing("ВО.973", true), text: "SMA розетка – TNC розетка", article: "SMA-TNC-FF" }, tncEnd = { ...fit973, end: "B", characterized: true, corrected: true, side_to_port: 1, turnable: false };
const addSaid = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 (ВО.913, 3,5 мм вилка) — поставьте переход SMA розетка – TNC розетка (ВО.973)";
const addPlan = (target) => { const sides = { pair_series: "TNC", pair_choices: partners }, one = turnedTo(ff1, 1);
  if (!target?.left) return { ...no(addSaid, side(2, "TNC вилка", "ВО.913", "3,5 мм вилка", false, addSaid, [fit973])), ...sides, adapters: null, fixture_suggestion: { ...siPlan.fixture_suggestion, right: [] } };
  if (target.right?.length) return { ...pairPlan, ...sides, adapters: [one, tncEnd], stand: { can_build: true, reason: "", ports: [side(1, "SMA вилка", "ВО.914", "3,5 мм розетка", true), side(2, "TNC вилка", "ВО.973", "TNC розетка", true)] } };
  return { ...no(addSaid, side(2, "TNC вилка", "ВО.913", "3,5 мм вилка", false, addSaid, [fit973])), ...sides, adapters: [{ ...one, characterized: false, corrected: undefined }] }; };
/** Выбран ВО.946, а сеанс принёс с прошлого раза ВО.914 и ВО.915: порт 1 — переставить, порт 2 — подтвердить. */
const carriedOver = (one) => link(one, { source: "carried-over", confirmed: false, carried_over: true, set_at: at("09:00", "2026-12-20") });
Object.assign(scenes, {
  "ahead-off": { state: { ...before, device: offline }, scan: kb, plan: aheadKb, closed: { code: "agent_offline", message: "Агент на ПК прибора не отвечает: проверьте, что ПК включён" } },
  "ahead-ready": { state: before, scan: kb, plan: aheadKb },
  "ahead-busy": { state: before, scan: kb, plan: aheadKb, closed: { code: "device_busy", message: "ВАЦ занят: идёт запись трассы с карточки прибора" } },
  "ahead-uncal": { state: { session: session({ steps: step("pending") }), calibration: noCalibration, due, stand: { ...stand(), ports: offer(stand().ports, "with") } }, scan: kb, plan: aheadKb },
  "ahead-uncal-pair": { state: { session: session({ steps: step("pending") }), calibration: noCalibration, due, stand: { ...stand(), ports: offer(stand().ports, "with") } }, scan: tnc, plan: pairAhead },
  "ahead-expired": { state: { session: withEarlier(), calibration: { ...noCalibration, reason: "Истекли 10 часов" }, due, stand: { ...stand(), ports: offer(stand().ports, "with") } }, scan: kb, plan: aheadKb },
  "ahead-bare": { state: before, scan: kb, plan: plan([]) },
  "ahead-si": { state: before, scan: si, plan: aheadSi },
  "ahead-add": { state: before, scan: tnc, plan: addPlan },
  "ahead-add-taken": { state: before, scan: tnc, plan: addPlan, steps: ["Поставить переход на порт 2", "Поставить ВО.973"] },
  "ahead-pair": { state: before, scan: tnc, plan: pairAhead },
  "ahead-pair-list": { state: before, scan: tnc, plan: pairAhead, press: "Выбрать парный переход" },
  "ahead-pair-taken": { state: before, scan: tnc, plan: pairAhead, steps: ["Выбрать парный переход", "Взять в пару ВО.975"] },
  "ahead-other": { state: before, scan: si, plan: aheadSi, press: "Другой вместо ВО.914" },
  "ahead-reset": { state: before, scan: si, plan: aheadSi, steps: ["Другой вместо ВО.914", "Поставить ВО.946", '.seg-tabs.choice[data-port="2"] button:last-child'] },
  "ahead-swap": { state: before, scan: si, plan: aheadSi, steps: ["Другой вместо ВО.914", "Поставить ВО.946", "Открыть сеанс"], after: { session: session(), calibration, stand: { ...stand([carriedOver(ff1)], [carriedOver(ff2)]), ports: offer(stand().ports, "with") } } },
  "ahead-nofile": { state: before, scan: kb, plan: fileShort },
  "ahead-ports": { state: before, scan: si, plan: byPorts },
  "ahead-noetk": { state: before, scan: kb, noNorm: true, plan: { ...refused("no_norm", "План замера КБ не готов: в ЭТК нет нормы КСВН"), adapters: [], band_mhz: null, points: null, ifbw_hz: null, power_dbm: null } },
  "ahead-lost": { state: before, scan: kb, planFails: true },
  "queue-empty": { state: before, queue: { generated_at: at("14:40"), waiting_total: 0, tasks: [], instruments: [] } },
});
// Кабели на портах (docs/design/vna-port-cables-2026-12-25): откуда расстановка и окно, где её меняют.
const inPlace = (one) => ({ instrument_id: one.number, ...one });
const portCables = (extra = {}, over = false) => { const turn = (pair) => (over ? [pair[1], pair[0]] : pair).map(inPlace); return { version: 0, stated_at: null, stated_by: null, problem: null, cables: turn(cables), adapters: turn(fixed), ...extra }; };
const swappedStand = { source: "card", port_adapter_problem: null, port_cables: portCables({ version: 1, stated_at: at("10:41"), stated_by: "Петров И. С." }, true),
  ports: offer([1, 2].map((port) => ({ port, cables: [cables[2 - port]], permanent: [fixed[2 - port]] })), null, [null, null], [fixed[1], fixed[0]]) };
const newCable = { ...cables[1], number: "ВО.957", serial_number: "TST-0455" }, spare = { ...fixed[0], number: "ВО.949", serial_number: "TST-949", grn: "FRX.26.901211" };
const cableGone = portCables({ version: 2, stated_by: "Петров И. С.", cables: [inPlace(cables[0]), null], choose: true, eligible: { cables: [cables[0], newCable].map(inPlace), adapters: fixed.map(inPlace) },
  problem: "На портах ВАЦ записан кабель, который убран из его карточки или не используется, — укажите заново, какой кабель на каком порту" });
const wornAdapter = { ...before, stand: { ...skeleton, ports: offer(stand().ports.map((one) => ({ ...one, permanent: [] })), null, ["ВО.912 отмечен «Не используется»", null]), port_cables: portCables({ version: 2, stated_by: "Петров И. С.", choose: true,
  adapters: [null, inPlace(fixed[1])], eligible: { cables: cables.map(inPlace), adapters: [fixed[1], spare].map(inPlace) }, problem: "На порту 1 записан ВО.912, он больше не используется, — укажите заново, что стоит на портах" }) } };
const turnCables = ["Поменять кабели местами…", "Поменять: ВО.919 на порту 1, ВО.918 на порту 2"];
const byNumber = { ...before, stand: { ...skeleton, port_cables: portCables() } };
Object.assign(scenes, {
  "cables-number": { state: byNumber },
  "cables-window": { state: byNumber, press: "Поменять кабели местами…" },
  "cables-stated": { state: { ...before, stand: swappedStand } },
  "cables-item": { state: byNumber, scan: kb, plan: aheadKb },
  "cables-gone": { state: { ...before, stand: { ...skeleton, port_cables: cableGone } } },
  "cables-gone-window": { state: { ...before, stand: { ...skeleton, port_cables: cableGone } }, press: "Указать кабели…" },
  // Отказы: слова сервера стоят над схемой, окно закрыто.
  "cables-refused-session": { state: byNumber, steps: turnCables, stated: { code: "session_open", message: "Закройте сеанс: кабели на портах меняют между сеансами" },
    after: { session: session({ steps: step("pending") }), calibration: noCalibration, stand: { ...stand(), ports: offer(stand().ports, "with") } } },
  "cables-refused-other": { state: byNumber, steps: turnCables, stated: { code: "cables_changed", message: "Расстановку уже изменил Петров И. С. в 10:41 — проверьте схему" }, after: { stand: swappedStand } },
  // Переход порта 1 износился, у ВАЦ появился третий: спрашивают, что на каком порту.
  "cables-third": { state: wornAdapter },
  "cables-third-window": { state: wornAdapter, press: "Указать кабели…" },
  "cables-many": { state: { ...before, stand: { source: "card", ports: [], port_adapter_problem: null, port_cables: portCables({ cables: [null, null], choose: true, problem: "В карточке ВАЦ больше двух тестовых кабелей — укажите, какой на каком порту", eligible: { cables: [...cables, newCable].map(inPlace), adapters: fixed.map(inPlace) } }) } }, press: "Указать кабели…" },
});
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(scenes);
const sizes = (process.env.WIDTHS ? process.env.WIDTHS.split(",").map(Number) : [2560, 1920, 1366, 1024, 390]).map((width) => [width, { 2560: 1440, 1920: 1080, 390: 844 }[width] ?? 768]);
const json = (route, body, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
const browser = await chromium.launch({ ignoreDefaultArgs: ["--hide-scrollbars"] });   // полосы прокрутки занимают место, как у оператора
let bad = 0;
for (const [width, height] of sizes) {
  const context = await browser.newContext({ viewport: { width, height } });
  if (process.env.THEME) await context.addInitScript((theme) => localStorage.setItem("erp-theme", theme), process.env.THEME);
  const login = await context.request.post(`${BASE}/api/auth/login`, { data: { login: "preview", password: "Preview-2026!" } });
  if (!login.ok()) throw new Error(`login ${login.status()}`);
  for (const name of names) {
    const scene = scenes[name];
    const page = await context.newPage(); let stood = false;
    await page.clock.setFixedTime(new Date("2026-12-22T14:40:00+01:00"));
    await page.route("**/api/production/vna-bench/**", (route) => {
      const { pathname } = new URL(route.request().url());
      const full = { device, calibration, due: [], restore_fence: null, stand: stand(), ...scene.state, ...(stood ? scene.after : {}) };
      if (pathname.endsWith("/items") && scene.capture) return json(route, { detail: scene.capture }, 409);
      if (pathname.endsWith("/queue")) return json(route, scene.queue ?? queue);
      if (pathname.endsWith("/history")) return json(route, history);
      if (pathname.endsWith("/resolve")) return json(route, { candidates: scene.scan ? [scene.scan] : [] });
      if (pathname.endsWith("/plan") && scene.planFails) return json(route, { detail: "Сервер не ответил" }, 503);
      if (pathname.endsWith("/plan")) { const { target, ...opens } = route.request().postDataJSON(), answer = typeof scene.plan === "function" ? scene.plan(target, opens) : scene.plan ?? usual;
        return json(route, pathname.includes("/sessions/") ? answer : { ...answer, target_refusal: answer.refusal ?? null, refusal: scene.closed ?? answer.refusal ?? null }); }
      if (scene.stated && pathname.endsWith("/port-cables")) { stood = true; return json(route, { detail: scene.stated }, 409); }
      if (scene.after && pathname.endsWith("/stand")) { stood = true; return json(route, { ...full, ...scene.after }); }
      if (scene.after && !scene.refuse && pathname.endsWith("/sessions")) { stood = true; return json(route, { ...full, ...scene.after }); }
      if (scene.refuse && pathname.endsWith("/sessions")) { stood = true; return json(route, { detail: scene.refuse }, 409); }
      if (pathname.endsWith("/state") || route.request().method() === "POST") return json(route, full);
      return json(route, { targets: [], screens: [["assembly", "ОТК — кабельная сборка"], ["adapter", "ОТК — переход"], ["one_port", "Один порт"], ["engineer", "Инженер"]].map(([purpose, name]) => ({ id: purpose, name, purpose, active: true, is_default: true, version: 1 })) });
    });
    await page.route("**/api/production/vswr/tasks/**", (route) => { const found = overview(scene.count ?? 2, name === "fail");
      if (scene.gap) Object.assign(found.serials[scene.gap - 1], { vswr_gap: "нужен новый замер после доработки", passport_available: false });
      if (scene.noNorm) { found.norm = { ...found.norm, status: "undefined", reason: "в ЭТК нет нормы КСВН", vswr_max: null, band_mhz: null }; found.serials.forEach((one) => { one.latest = null; }); } return json(route, found); });
    await page.route("**/api/production/instruments", (route) => route.request().method() === "GET" ? json(route, { instruments: [{ id: "si-tnc", inventory_number: "ВО.935", name: tnc.name, article: "SMA-TNC-MM", serial_number: "TST-935", warehouse_grn: "FRX.26.900935", files: [] }] }) : route.fallback());
    await page.route("**/api/production/instruments/*/rf-interfaces", (route) => { const own = FACES[decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-2))];
      return own ? json(route, { rf: { version: 1, role: "adapter", interfaces: own.map(([series, body]) => ({ series, body, center: "", impedance_ohm: 50, f_max_ghz: 18, f_confirmed: true, f_source: "" })) } }) : json(route, { detail: "нет" }, 404); });
    page.on("pageerror", (error) => { bad += 1; console.log("pageerror:", error.message); });
    page.on("response", (response) => { if (response.status() >= 400 && !scene.capture) console.log("http", response.status(), response.url().replace(BASE, "")); });
    await page.goto(`${BASE}/?section=quality&tab=vna`, { waitUntil: "networkidle" });
    await page.locator(".vb-console").waitFor({ timeout: 30000 });
    if (scene.scan) {
      await page.getByLabel("Скан этикетки или номер").fill(scene.scan.serial ?? scene.scan.number);
      await page.getByLabel("Скан этикетки или номер").press("Enter");
      await page.waitForTimeout(700);
    }
    for (const step of scene.steps ?? []) { await (step.startsWith(".") ? page.locator(step) : page.getByRole("button", { name: step, exact: true })).first().click(); await page.waitForTimeout(400); }
    if (scene.click) { await page.locator(scene.click).click(); await page.waitForTimeout(300); }
    if (scene.then) { await page.getByRole("button", { name: scene.press, exact: true }).click(); await page.getByRole("button", { name: scene.then, exact: true }).click(); await page.waitForTimeout(500); }
    else if (scene.press) { await page.getByRole("button", { name: scene.press, exact: true }).click(); await page.waitForTimeout(500); }
    await page.waitForTimeout(400);
    if (process.env.SCROLL) await page.evaluate((top) => { const box = document.querySelector(".page-window:has(.vb)"); box.scrollTop = Number(top); }, process.env.SCROLL);
    await page.screenshot({ path: path.join(OUT, `${name}-${width}.png`) });
    const seen = await page.evaluate(() => {
      const bench = document.querySelector(".vna-bench"), scheme = document.querySelector(".vb-scheme"), scroll = document.querySelector(".vb-scroll");
      const key = document.querySelector(".vb-keys button")?.getBoundingClientRect(), chart = document.querySelector(".vb-plot")?.getBoundingClientRect(), stand = document.querySelector(".vb-stand");
      const small = [...document.querySelectorAll(".vb-stand *")].filter((node) => node.childNodes.length && [...node.childNodes].some((child) => child.nodeType === 3 && child.textContent.trim()) && parseFloat(getComputedStyle(node).fontSize) < 13).length;
      const low = [...document.querySelectorAll(".vb-stand button, .vb-keys button")].filter((node) => node.offsetHeight && node.offsetHeight < 44).length;
      const list = document.querySelector(".vb-list");
      const front = document.querySelector(".vb-front")?.getBoundingClientRect(), out = front ? [...document.querySelectorAll(".vb-front *")].filter((node) => !node.closest(".visually-hidden-text") && node.getBoundingClientRect().right > front.right + 1).map((node) => node.className || node.tagName).slice(0, 3) : [];
      const over = [...bench.querySelectorAll("*")].filter((node) => !node.closest("svg *, .vb-scroll *, .vb-list, .visually-hidden-text") && node.getBoundingClientRect().right > bench.getBoundingClientRect().right + 1).slice(0, 4).map((node) => node.className || node.tagName);
      return { out, over, list: list ? list.scrollWidth - list.clientWidth : 0, tight: [...document.querySelectorAll(".vb-stand button, .vb-keys button")].filter((node) => node.scrollWidth > node.clientWidth + 1).map((node) => node.textContent), sideways: Math.max(bench.scrollWidth - bench.clientWidth, scroll ? scroll.scrollWidth - scroll.clientWidth : 0), junk: (bench.innerText.match(/\b(undefined|null|NaN)\b/g) ?? []).length, small, low, fold: scheme?.dataset.fold,
        cut: [...document.querySelectorAll(".vb-scheme .c")].filter((cell) => cell.scrollWidth > cell.clientWidth + 1).map((cell) => cell.textContent), stand: stand ? Math.round(stand.getBoundingClientRect().height) : 0, chart: chart ? Math.round(chart.height) : 0,
        chartSeen: !chart || chart.bottom <= innerHeight, keySeen: !key || key.bottom <= innerHeight, main: document.querySelectorAll(".vb-keys button.primary:not(:disabled)").length };
    });
    console.log(name, width, JSON.stringify(seen));
    if (seen.out.length || seen.junk || seen.small || seen.low || seen.main > 1 || (width > 1180 && (seen.sideways > 1 || seen.list > 1 || seen.tight.length || !seen.keySeen || !seen.chartSeen))) { bad += 1; console.log("  ^ check"); }
    await page.close();
  }
  await context.close();
}
await browser.close();
process.exit(bad ? 1 : 0);
