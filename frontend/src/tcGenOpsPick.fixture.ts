import { assignPinJoined } from "./tcGenSplices";
import {
  addEndpoint, complexByHand, initState, updateEndpoint, type Comp, type GenData, type GenState, type OpRec, type TerRec, type Tmpl,
} from "./tcGenLogic";

/*
 * Справочник операций в двух состояниях (ревизия БД.ОП 17.12) и выдуманный жгут «Пример-6», на котором видно каждое правило
 * подбора: шаг терминала, слитые строки (MR10 / MR30, GX12 / GX16, оплётка), лента, зачищенные провода под обжим, разъём без
 * своей карты пайки и корпуса. Коды — как в справочнике; id карт, разъёмы, терминалы и изделие выдуманы.
 *
 * NOW — справочник сейчас: все пять строк монтажа терминалов, MR30, GX12 и INS_NEYLON ещё действуют.
 * AFTER — после прохода по данным: шесть строк в архиве, заведены общие «Пайка разъёма» и «Монтаж корпуса разъёма».
 */
const T = (code: string, name: string, category: string): Tmpl => ({
  id: code.toLowerCase().replace(/[^a-z0-9а-яё]+/gi, "-").replace(/^-|-$/g, ""), title: `${code} | ${name}`, category,
});
const O = (code: string, name: string, tOp: string, tPrep = "120"): OpRec => ({ opNumber: code, opName: name, tOp, tPrep, tMachine: "" });

/** Карты и строки, которые подбор читает (по коду). Остальные строки справочника на подбор не влияют. */
const BASE: Array<[string, string, string, string]> = [
  ["CUT_WIRE_auto", "Резка", "Резка", "3,5"], ["CUT_WIRE+1strip", "Резка с разделкой", "Резка с разделкой", "5"],
  ["CUT_WIRE+2strip", "Резка с разделкой", "Резка с разделкой", "6,5"], ["CUT_WIRE+1crimp", "Автомат резка + опрессовка", "Автомат резка + опрессовка", "4"],
  ["CUT_TUT_short", "Резка", "Резка", "1"], ["CUT_TUT_long", "Резка линейных материалов", "Резка линейных материалов", "3,5"],
  ["CUT_NEYLON", "Резка линейных материалов", "Резка линейных материалов", "4,5"],
  ["INS_TUT", "Монтаж", "Монтаж", "3"], ["HEAT_TYT_short", "Усадка", "Усадка", "9"], ["HEAT_TTK_short", "Усадка", "Усадка", "12"],
  ["INS_TUT_long", "Монтаж длинной трубки", "Монтаж", "25"], ["HEAT_TYT_long", "Усадка", "Усадка", "15"],
  ["STRIP_WIRE", "Разделка", "Разделка", "5"], ["STRIP_CABLE", "Разделка", "Разделка", "10"], ["SDR_tin", "Лужение", "Лужение", "5"],
  ["PRS_TERMINAL_auto", "Опрессовка терминалов", "Опрессовка терминалов", "6"],
  ["PRS_TERMINAL_double", "Опрессовка терминалов", "Опрессовка терминалов", "19"],
  ["PRS_TERMINAL_hand", "Опрессовка терминалов", "Опрессовка терминалов", "35"],
  ["PRS_TERMINAL_multi", "Опрессовка терминалов", "Опрессовка терминалов", "10"],
  ["PRS_TERMINAL_press", "Опрессовка терминалов на станке без зачистки", "Опрессовка терминалов", "6"],
  ["INS_terminal_1.00", "Монтаж терминалов", "Монтаж терминалов", "10"],
  ["INS_terminal_1.25", "Монтаж терминалов", "Монтаж терминалов", "8"],
  ["INS_terminal_1.5", "Монтаж терминалов", "Монтаж терминалов", "8"],
  ["INS_terminal_2", "Монтаж терминалов", "Монтаж терминалов", "8"],
  ["INS_terminal_2,54-6,3", "Монтаж терминалов", "Монтаж терминалов", "8"],
  ["SDR_GX12", "Пайка", "Пайка", "10"], ["SDR_GX16", "Пайка", "Пайка", "10"],
  ["SDR_MR10", "Пайка", "Пайка", "25"], ["SDR_MR30", "Пайка разъёма MR30", "Пайка", "25"], ["SDR_XT60", "Пайка", "Пайка", "35"],
  ["INS_housing_GX", "Монтаж корпуса", "Монтаж корпуса", "45"],
  ["INS_BRAID", "Монтаж оплётки", "Монтаж оплётки", "18"], ["INS_NEYLON", "Монтаж", "Монтаж", "30"],
  ["INS_WRAP", "Монтаж", "Монтаж", "30"], ["INS_tape", "Монтаж", "Монтаж", "30"],
];
/** Шесть строк, которые проход по данным уносит в архив (отчёт 17.12, раздел 1). */
export const ARCHIVED_CODES = ["INS_terminal_1.25", "INS_terminal_1.5", "INS_terminal_2", "SDR_MR30", "SDR_GX12", "INS_NEYLON"];
/** Общие строки (отчёт 17.12, № 12), которые заводит проход по данным. */
const GENERAL: Array<[string, string, string, string]> = [
  ["SDR_CONN", "Пайка разъёма", "Пайка", "30"], ["INS_housing_CONN", "Монтаж корпуса разъёма", "Монтаж корпуса", "30"],
];
const refsOf = (rows: Array<[string, string, string, string]>) => ({
  templates: rows.map(([code, name, category]) => T(code, name, category)),
  ops: rows.map(([code, name, , tOp]) => O(code, name, tOp)),
});
export const REF_NOW = refsOf(BASE);
export const REF_AFTER = refsOf([...BASE.filter(([code]) => !ARCHIVED_CODES.includes(code)), ...GENERAL]);
/** Справочник сейчас и уже заведённые общие строки (архива ещё нет). */
export const REF_NOW_GENERAL = refsOf([...BASE, ...GENERAL]);
export const tmplIdOf = (code: string) => T(code, "", "").id;

const C = (id: string, type: string, art: string, qty: number, name = art): Comp => ({ id, type, name, art, qty });
export const PICK_COMPONENTS: Comp[] = [
  C("k0", "Соед", "GX12-5P гнездо", 1), C("k1", "Соед", "MR30-F Пример", 1), C("k2", "Соед", "Колодка Пример-2", 5),
  C("k3", "Соед", "Розетка Пример-РП5", 1, "Розетка Пример-РП5 под пайку"),
  C("t1", "Терминал", "КТ-125 Пример", 2), C("t2", "Терминал", "КТ-396 Пример", 2), C("t3", "Терминал", "КТ-080 Пример", 2),
  C("t4", "Терминал", "КТ-200 Пример", 2), C("t5", "Терминал", "КТ-254 Пример", 2), C("t6", "Терминал", "КТ-000 Пример", 2),
  C("w0", "Провод", "МПО 0,35", 10, "Провод МПО 0,35"),
  C("l0", "Др", "Лента тканевая 19 мм", 0.6), C("b0", "Др", "Оплётка ПЭТ Пример 8 мм", 0.4, "Оплётка ПЭТ Пример 8 мм"),
];
const ter = (article: string, step: string): TerRec => ({ article, step, strip: "3", lPlus: "4", lMinus: "", applicator: "", awgFrom: "", awgTo: "",
  mm2From: "0,2", mm2To: "0,5", fields: { terArticle: article, terSeries: "Пример" } });
/** Шаги — так, как они записаны в БД.ТЕР: с запятой, с точкой, с лишним нулём; у КТ-000 шага нет. */
export const PICK_TERS: TerRec[] = [
  ter("КТ-125 Пример", "1,25"), ter("КТ-396 Пример", "3.96"), ter("КТ-080 Пример", "0,80"), ter("КТ-200 Пример", "2"),
  ter("КТ-254 Пример", "2.540"), ter("КТ-000 Пример", ""),
];
export const pickData = (ref: { templates: Tmpl[]; ops: OpRec[] } = REF_NOW, extra: Partial<GenData> = {}): GenData => ({
  assemblyInfo: { "Индекс": "КБ6", "Наименование": "Жгут Пример-6", "Кол-во": "20" }, templates: ref.templates, ops: ref.ops,
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: PICK_COMPONENTS, terRecords: PICK_TERS, ...extra,
});

/** Терминал конца стороны В по порядку: КТ-125 (1,25), КТ-396 (3.96), КТ-080 (0,80), КТ-200 (2), КТ-254 (2.540), КТ-000 (шага нет). */
export const B_TERMS = ["t1", "t2", "t3", "t4", "t5", "t6"];

/**
 * «Пример-6»: сторона А — X1 GX12 (пайка, 6 проводов), X2 MR30 (пайка, 6 проводов); сторона В — шесть колодок по два провода,
 * у каждой свой терминал (B_TERMS); X5 (КТ-200) — «Без зачистки (ОТП)»: провод приходит на обжим зачищенным резкой.
 * Ствол — лента тканевая и оплётка. `general` — третий разъём А без своей карты пайки (Розетка Пример-РП5, с корпусом)
 * вместо MR30.
 */
export function pickHarness(D: GenData, opts: { rules?: number | null; general?: boolean } = {}): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false } };
  while (S.endpoints.filter((e) => e.side === "A").length < 2) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 6) S = addEndpoint(S, "B");
  S = { ...S, endpoints: [...S.endpoints.filter((e) => e.side === "A").slice(0, 2), ...S.endpoints.filter((e) => e.side === "B").slice(0, 6)] };
  S = { ...S, wires: [{ idx: 0, compId: "w0", length: 600, qty: 12 }], nextWireIdx: 1, advancedLength: true };
  const as = S.endpoints.filter((e) => e.side === "A").map((e) => e.id), bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
  S = updateEndpoint(D, S, as[0], { connId: "k0" });
  S = updateEndpoint(D, S, as[0], { label: "X1", method: "solder" });
  S = updateEndpoint(D, S, as[1], { connId: opts.general ? "k3" : "k1" });
  S = updateEndpoint(D, S, as[1], { label: "X2", method: "solder", ...(opts.general ? { housingOn: true } : {}) });
  bs.forEach((ep, i) => {
    S = updateEndpoint(D, S, ep, { connId: "k2" });
    S = updateEndpoint(D, S, ep, { label: `X${i + 3}`, termId: B_TERMS[i], termAuto: false, ...(i === 3 ? { otp: true } : {}) });
  });
  for (let u = 0; u < 6; u++) { S = assignPinJoined(D, S, as[0], 0, u, u + 1); S = assignPinJoined(D, S, as[1], 0, u + 6, u + 1); }
  bs.forEach((ep, k) => { for (let p = 1; p <= 2; p++) S = assignPinJoined(D, S, ep, 0, k * 2 + p - 1, p); });
  S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "l0", kind: "tape" as const, len: "500" }
    : i === 1 ? { mat: "b0", kind: "braid" as const, len: "400" } : { ...slot, mat: "" })) } };
  const rules = opts.rules === undefined ? null : opts.rules;
  return rules === null ? S : { ...S, genRules: rules };
}
