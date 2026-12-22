import { describe, expect, it } from "vitest";
import { pinoutEnds, pinUnits } from "./pinoutCheck";
import { DSA, fullHarness } from "./tcGenRealHarness.fixture";
import { pinConns, pinCountFromName, pinRows, pinSpan, quickPins } from "./tcGenPinTable";
import {
  addEndpoint, complexByHand, configDiff_, connDesignation_, GEN_RULES_, GEN_RULES_GROUPS_, initState as initOld, makeGen, updateEndpoint, wireDiaFromRecords, type Comp, type GenData, type GenState,
} from "./tcGenLogic";

/* 17.12 (технолог на стенде, выдуманные данные той же формы): разъём не из базы в «Сложной сборке» — число контактов и
   строка «Контакты по порядку» (e1/d2); ТУТ на чашки — по Ø провода и выбору у разъёма (b6/d9); одно имя разъёма в
   названиях операций (b2/b3); ложное «соединения по порядку» (b10); состав вне операций (b9). */

const dia = (awg: string, gost: string, mgtf: string) => ({ "По старой таблице": "", AWG: awg, "ГОСТ": gost, "Ø жилы": "0,8", "МГТФ": mgtf });
const WIRE_DIA = wireDiaFromRecords([dia("20", "0,5", "1,35"), dia("17", "1", "1,7")]);
const BASE: Comp[] = [
  { id: "w", type: "Провод", name: "МГТФ 0,5", art: "МГТФ 0,5", qty: 2 },
  { id: "ca", type: "Соед", name: "Розетка 2РМ24КПН19Г1В1", art: "2РМ24КПН19Г1В1", qty: 1 },
  { id: "cb", type: "Соед", name: "Колодка КЛ-6", art: "КЛ-6", qty: 1 },
  { id: "t", type: "Терминал", name: "Контакт КЛ", art: "КЛ-К", qty: 12 },
];
const TUBES: Comp[] = [
  { id: "t1", type: "ТУТ", name: "ТУТ 12/6мм, черная", art: "ТУТ 12/6мм, черная", qty: 0.5 },
  { id: "t2", type: "ТУТ", name: "ТУТ 2/1мм, черная", art: "ТУТ 2/1мм, черная", qty: 0.2 },
  { id: "t3", type: "ТУТ", name: "ТУТ 40/20мм, черная", art: "ТУТ 40/20мм, черная", qty: 0.1 },
];
const TEMPLATES = ["CUT_WIRE+2strip | Резка с разделкой", "CUT_WIRE_auto | Резка", "CUT_TUT_short | Резка ТУТ", "INS_TUT | Надеть ТУТ", "HEAT_TYT_short | Усадка ТУТ",
  "SDR_W_W | Пайка", "PRS_TERMINAL | Опрессовка терминалов"].map((title, i) => ({ id: `t${i}`, title, category: title.split("| ")[1] }));
const data = (components: Comp[], extra: Partial<GenData> = {}): GenData => ({
  components, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут демо" }, templates: TEMPLATES, ops: [], terRecords: [], coaxRecords: [],
  wireDia: WIRE_DIA, coaxCableDia: null, calcOps: [], ...extra,
});
/** Новая форма — правила 17.12 (GEN_RULES_); снимок выданной карты без версии — прежние (см. «пересборка без правок»). */
const initState = (D: GenData): GenState => ({ ...initOld(D), genRules: GEN_RULES_ });
const solderA = (D: GenData, S0 = initState(D), patch: Record<string, unknown> = {}) =>
  updateEndpoint(D, S0, S0.endpoints.find((e) => e.side === "A")!.id, { method: "solder", methodAuto: false, ...patch });

describe("число контактов разъёма не из базы (e1)", () => {
  it("подсказка — только когда название говорит число однозначно", () => {
    expect(pinCountFromName("2РМТ30КПН19Г1В1В")).toBe(19);
    expect(pinCountFromName("Р2РМ30БПН19Ш1В1")).toBe(19);
    expect(pinCountFromName("2РМ22Б4Ш3В1")).toBe(4);
    expect(pinCountFromName("DHS-44M")).toBe(44);
    expect(pinCountFromName("Розетка MF-6F")).toBe(6);
    expect(pinCountFromName("Вилка 26 конт.")).toBe(26);
    expect(pinCountFromName("Header 40 pin")).toBe(40);
    // Ни одного числа контактов или два разных — подсказки нет.
    expect(pinCountFromName("Molex 39012060")).toBeNull();
    expect(pinCountFromName("TS-1 Banana")).toBeNull();
    expect(pinCountFromName("Корпус DS1045-50PA1")).toBeNull();
    expect(pinCountFromName("DHS-44M 26 конт.")).toBeNull();
  });

  it("своё число главнее базы, база — подсказки; не известно — 0, а список идёт за занятые и по строке на жилу", () => {
    const end = { id: "a1", key: "А1", side: "A" as const, conn: "2РМ24КПН19Г1В1", wires: [{ pins: [1] }] } as never;
    const S = { endpoints: [{ id: "a1", label: "X5", pinCount: "" }] } as unknown as GenState;
    const [hint] = pinConns([end], S, {});
    expect([hint.count, hint.countFrom]).toEqual([19, "name"]);
    const [base] = pinConns([end], S, { a1: 24 });
    expect([base.count, base.countFrom]).toEqual([24, "base"]);
    const [own] = pinConns([end], { endpoints: [{ id: "a1", label: "X5", pinCount: "21" }] } as unknown as GenState, { a1: 24 });
    expect([own.count, own.countFrom, own.own]).toEqual([21, "own", "21"]);
    const [none] = pinConns([{ ...(end as object), conn: "Banana" } as never], S, {});
    // До 17.12: «максимум занятых» — один занятый контакт давал список из одного «контакт 1».
    expect([none.count, none.countFrom, none.used]).toEqual([0, "", 1]);
    expect(pinSpan(none, 48)).toBe(48);
    expect(pinSpan({ count: 0, used: 60 }, 48)).toBe(61);
  });
});

/** «Сложная сборка»: 24 жилы МГТФ, А — паяльная розетка не из базы, В — четыре колодки по 6. */
function complex24(components: Comp[] = BASE): { D: GenData; S: GenState } {
  const D = data(components);
  let S = complexByHand(initState(D));
  S = addEndpoint(addEndpoint(addEndpoint(S, "B"), "B"), "B");
  S.endpoints.forEach((ep, i) => {
    S = updateEndpoint(D, S, ep.id, ep.side === "A" ? { connId: "ca", label: "X5" } : { connId: "cb", termId: "t", termAuto: false, label: `X${i}` });
  });
  S = solderA(D, S);
  return { D, S: { ...S, wires: [{ idx: 0, compId: "w", length: 400, qty: 24 }], nextWireIdx: 1 } };
}
function table(D: GenData, S: GenState) {
  const gen = makeGen(D, S);
  const ends = pinoutEnds(gen, S);
  const units = pinUnits(gen, S);
  const conns = pinConns(ends, S, {}, { a1: "2РМ24КПН19Г1В1" });
  return { conns, rows: pinRows(conns, units, S, ends) };
}

describe("«Контакты по порядку» у разъёма (d2)", () => {
  it("«1-19» ставит контакты по порядку на жилы без контакта; строки и дальше правятся поштучно", () => {
    const { D, S } = complex24();
    const t = table(D, S);
    const res = quickPins(D, S, t.conns, t.rows, "a1", "1-19");
    expect(res.error).toBe(false);
    expect(res.note).toBe("Расставлено 19: № 1.1…1.19 → контакты 1…19");
    const after = table(D, res.state);
    expect(after.rows.slice(0, 19).map((r) => r.cells.A.text)).toEqual(Array.from({ length: 19 }, (_, k) => `X5·${k + 1}`));
    expect(after.rows[19].cells.A.value).toBe("");
  });

  it("колодки стороны В заполняются по очереди: каждая — следующие свободные жилы", () => {
    const { D, S } = complex24();
    let state = S;
    ["b1", "b2", "b3", "b4"].forEach((id) => {
      const t = table(D, state);
      const id2 = state.endpoints.filter((e) => e.side === "B")[Number(id[1]) - 1].id;
      const res = quickPins(D, state, t.conns, t.rows, id2, "1-6");
      expect(res.error).toBe(false);
      state = res.state;
    });
    const rows = table(D, state).rows;
    expect(rows.map((r) => r.cells.B.text)).toEqual(["X1", "X2", "X3", "X4"].flatMap((x) => Array.from({ length: 6 }, (_, k) => `${x}·${k + 1}`)));
  });

  it("повторная строка переставляет контакты этого разъёма, лишние жилы снимает", () => {
    const { D, S } = complex24();
    let t = table(D, S);
    const first = quickPins(D, S, t.conns, t.rows, "a1", "1-6").state;
    t = table(D, first);
    const res = quickPins(D, first, t.conns, t.rows, "a1", "3, 1, 2");
    expect(res.note).toBe("Расставлено 3: № 1.1…1.3 → контакты 3…2, снято 3");
    expect(table(D, res.state).rows.slice(0, 6).map((r) => r.cells.A.text)).toEqual(["X5·3", "X5·1", "X5·2", "—", "—", "—"]);
  });

  it("таблица из чертежа в две колонки ставит провод на свой контакт", () => {
    const { D, S } = complex24();
    const t = table(D, S);
    const res = quickPins(D, S, t.conns, t.rows, "a1", "№\tКонт.\n1\t2\n2\t5\n3\t3\n");
    expect(res.error).toBe(false);
    expect(table(D, res.state).rows.slice(0, 4).map((r) => r.cells.A.text)).toEqual(["X5·2", "X5·5", "X5·3", "—"]);
  });

  it("ошибки — ничего не меняется: контакт вне корпуса, дважды, занят, не прочитано, больше, чем жил", () => {
    const { D, S } = complex24();
    const t = table(D, S);
    expect(quickPins(D, S, t.conns, t.rows, "a1", "1-20")).toMatchObject({ state: S, error: true, note: "Контакт 20 вне разъёма X5: контактов 19" });
    // Обжимная колодка: два провода в контакт — только подтверждённый двойной обжим.
    const b = S.endpoints.find((e) => e.side === "B")!.id;
    expect(quickPins(D, S, t.conns, t.rows, b, "1, 2, 1")).toMatchObject({ state: S, error: true, confirm: "Да, двойной обжим", note: "Контакт 1 дважды: № 1.1 и № 1.3 — если это двойной обжим, подтвердите. Ничего не расставлено." });
    expect(quickPins(D, S, t.conns, t.rows, "a1", "абв").error).toBe(true);
    const b1 = S.endpoints.find((e) => e.side === "B")!.id;
    const own = updateEndpoint(D, S, b1, { pinCount: "40" });
    const t2 = table(D, own);
    expect(quickPins(D, own, t2.conns, t2.rows, b1, "1-30").note).toBe("Свободных жил на стороне Б — 24, контактов в строке — 30");
    const placed = quickPins(D, S, t.conns, t.rows, "a1", "1\t4").state;
    const t3 = table(D, placed);
    // Паяльная чашка: второй провод в контакт можно, третий — нет.
    // Чашка 4 уже занята № 1.1: без согласия — прежний отказ «занята проводом», с согласием — второй провод.
    expect(quickPins(D, placed, t3.conns, t3.rows, "a1", "2\t4")).toMatchObject({ state: placed, error: true, confirm: "Да, два провода в чашке",
      note: "Чашка 4 (№ 1.1) разъёма X5 занята проводом — второй провод в чашку? Подтвердите. Ничего не расставлено." });
    const two = quickPins(D, placed, t3.conns, t3.rows, "a1", "2\t4", { doubles: true });
    expect(two).toMatchObject({ error: false, note: "Расставлено 1: № 1.2 → контакты 4; 2 провода в чашке: 4" });
    // Два провода в одну чашку внутри одной вставки — без вопроса.
    expect(quickPins(D, S, t.conns, t.rows, "a1", "1\t7\n2\t7")).toMatchObject({ error: false });
    const t4 = table(D, two.state);
    expect(t4.rows[0].problems.filter((p) => /занят/.test(p))).toEqual([]);
    expect(t4.rows[0].notes).toEqual(["2 провода в чашке X5·4"]);
    expect(quickPins(D, two.state, t4.conns, t4.rows, "a1", "3\t4")).toMatchObject({ error: true, note: "Контакт 4 разъёма X5: 3 провода (№ 1.1, 1.2, 1.3) — больше двух в один контакт нельзя. Ничего не расставлено." });
  });
});

describe("ТУТ на чашки паяльного разъёма (b6)", () => {
  it("по Ø провода: из 12/6, 2/1 и 40/20 на МГТФ 0,5 (Ø 1,35) садится только 2/1 — она, без вопроса", () => {
    const D = data([...BASE, ...TUBES]);
    const S = solderA(D);
    const gen = makeGen(D, S);
    const pick = gen.solderTutPick_(S.endpoints[0]);
    expect([pick.comp?.id, pick.note]).toEqual(["t2", ""]);
    const cut = gen.getActiveOps().find((o) => o.opKey === "cutTut")!;
    expect(cut.tutArt).toBe("ТУТ 2/1мм, черная");
    expect(cut.tutParts).toBeUndefined();
    expect(gen.validate().warnings.some((w) => w.startsWith("ТУТ на чашки"))).toBe(false);
  });

  it("подходят две или ни одной, Ø не известен — взята прежняя и вопрос технологу; выбор у разъёма главнее", () => {
    const two = data([...BASE, ...TUBES, { id: "t4", type: "ТУТ", name: "ТУТ 2,4/0,8мм", art: "ТУТ 2,4/0,8мм", qty: 0.2 }]);
    const S2 = solderA(two);
    const p2 = makeGen(two, S2).solderTutPick_(S2.endpoints[0]);
    expect(p2.comp?.id).toBe("t2");
    expect(p2.note).toBe("на провод Ø 1,35 мм подходят ТУТ 2/1мм, черная, ТУТ 2,4/0,8мм — взята ТУТ 2/1мм, черная");
    expect(makeGen(two, S2).validate().warnings).toContain(`ТУТ на чашки А1: ${p2.note}. Выберите трубку у разъёма.`);

    const none = data([...BASE, TUBES[0], TUBES[2]]);
    const Sn = solderA(none);
    expect(makeGen(none, Sn).solderTutPick_(Sn.endpoints[0])).toMatchObject({ comp: { id: "t1" }, note: "ни одна ТУТ состава не садится на провод Ø 1,35 мм — взята ТУТ 12/6мм, черная" });

    const blind = data([...BASE, ...TUBES], { wireDia: null });
    const Sb = solderA(blind);
    expect(makeGen(blind, Sb).solderTutPick_(Sb.endpoints[0]).comp?.id).toBe("t1");
    expect(makeGen(blind, Sb).solderTutPick_(Sb.endpoints[0]).note).toMatch(/^Ø МГТФ 0,5 не известен — взята ТУТ 12\/6мм, черная/);

    const chosen = solderA(blind, initState(blind), { tutMat: "t3" });
    expect(makeGen(blind, chosen).solderTutPick_(chosen.endpoints[0])).toMatchObject({ comp: { id: "t3" }, note: "" });
    expect(makeGen(blind, chosen).getActiveOps().find((o) => o.opKey === "cutTut")!.tutArt).toBe("ТУТ 40/20мм, черная");
  });

  it("одна ТУТ в составе — она, как до 17.12; разные трубки у разных разъёмов — отрезки по трубкам", () => {
    const one = data([...BASE, TUBES[0]]);
    const S1 = solderA(one);
    expect(makeGen(one, S1).solderTutPick_(S1.endpoints[0])).toMatchObject({ comp: { id: "t1" }, note: "" });

    const D = data([...BASE, ...TUBES]);
    let S = solderA(D, initState(D), { tutLen: "10" });
    const b = S.endpoints.find((e) => e.side === "B")!;
    S = updateEndpoint(D, S, b.id, { method: "solder", methodAuto: false, tutMat: "t1", tutLen: "20" });
    const cut = makeGen(D, S).getActiveOps().find((o) => o.opKey === "cutTut")!;
    expect(cut.tutParts).toEqual([
      { art: "ТУТ 2/1мм, черная", name: "ТУТ 2/1мм, черная", count: 6, len: "10" },
      { art: "ТУТ 12/6мм, черная", name: "ТУТ 12/6мм, черная", count: 6, len: "20" },
    ]);
  });
});

describe("одно имя разъёма в названиях операций (b2/b3)", () => {
  it("обозначение по чертежу — это X…; название и надпись метки — нет", () => {
    expect(["X8", "XS1", "XP12", "Х3", "X79"].map(connDesignation_)).toEqual(["X8", "XS1", "XP12", "Х3", "X79"]);
    expect(["GIMBAL", "I3", "5", "", "А1"].map(connDesignation_)).toEqual(["", "", "", "", ""]);
  });

  it("«Межплатная»: обозначение разъёма — в названиях операций и в соединениях; без него — как раньше «В1»", () => {
    const D = data(BASE);
    const S0 = initState(D);
    expect(S0.tab).toBe("inter");
    const plain = makeGen(D, S0).getActiveOps().map((o) => o.label);
    expect(plain).toContain("Опрессовка терминалов В1");
    const b = S0.endpoints.find((e) => e.side === "B")!;
    const S = updateEndpoint(D, S0, b.id, { label: "X7" });
    const gen = makeGen(D, S);
    expect(gen.getActiveOps().map((o) => o.label)).toEqual(plain.map((l) => l.replaceAll(" В1", " X7")));
    expect(gen.connections_().list.every((c) => c.to.label === "X7")).toBe(true);
    // Подпись-название, оставшаяся от другой вкладки, соединений не меняет (обозначение — только X…).
    expect(makeGen(D, updateEndpoint(D, S0, b.id, { label: "PWR" })).connections_().list.every((c) => c.to.label === "")).toBe(true);
  });

  it("«Сложная сборка»: «Пайка разъёма X5», «Опрессовка терминалов X1» — не «А1»/«В1»", () => {
    const { D, S } = complex24();
    const labels = makeGen(D, S).getActiveOps().map((o) => o.label);
    expect(labels).toContain("Пайка разъёма X5 — 2РМ24КПН19Г1В1");
    expect(labels.filter((l) => /^Опрессовка терминалов/.test(l))).toEqual(["Опрессовка терминалов X1", "Опрессовка терминалов X2", "Опрессовка терминалов X3", "Опрессовка терминалов X4"]);
    expect(labels.filter((l) => /(^|\s)[АВ]\d+(\s|$)/.test(l))).toEqual([]);
  });
});

describe("соединения по порядку (b10)", () => {
  it("жилы кабеля разведены по разъёмам обеих сторон и у каждой есть пара — предупреждения нет; жила без пары — есть", () => {
    const { D, S } = complex24();
    const fill = (state: GenState, id: string, text: string) => { const t = table(D, state); return quickPins(D, state, t.conns, t.rows, id, text).state; };
    const bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
    let state = fill(S, "a1", "1-19");
    state = fill(state, bs[0], "1-6");
    // А: 19 жил на X5, В: 6 на X1 — у 13 жил нет пары.
    expect(makeGen(D, state).connections_().warnings).toHaveLength(1);
    bs.slice(1).forEach((id) => { state = fill(state, id, "1-6"); });
    const a2 = addEndpoint(state, "A");
    const x6 = a2.endpoints.filter((e) => e.side === "A").at(-1)!.id;
    let full = updateEndpoint(D, a2, x6, { connId: "ca", label: "X6" });
    full = fill(full, x6, "1-5");
    // До 17.12: «на А1 19 конт., на А2 + В1 + … 29 — соединения по порядку только для 24» при полной распиновке.
    expect(makeGen(D, full).connections_().warnings).toEqual([]);
  });
});

describe("состав вне операций (b9)", () => {
  it("строки, не вошедшие ни в одну операцию, — списком до сборки; вошедшие и обнулённые — нет", () => {
    expect(makeGen(DSA, { ...fullHarness(), genRules: GEN_RULES_ }).validate().unusedOther).toEqual([]);
    const extra: Comp[] = [
      { id: "pvc", type: "Др", name: "Трубка ТВ-40 12мм белая", art: "Трубка ТВ-40 12мм белая", qty: 1.4 },
      { id: "lak", type: "Др", name: "Лак УР-231", art: "Лак УР-231", qty: 0.02 },
      { id: "zero", type: "Др", name: "Нитки", art: "Нитки", qty: 0 },
    ];
    const D: GenData = { ...DSA, components: [...DSA.components, ...extra] };
    const check = makeGen(D, { ...fullHarness(D), genRules: GEN_RULES_ }).validate();
    expect(check.error).toBe("");
    expect(check.unusedOther).toEqual(["Трубка ТВ-40 12мм белая × 1,4 — др", "Лак УР-231 × 0,02 — др"]);
    // Контакты и провода — прежним списком (`unusedKit`), их там нет.
    expect(check.unusedKit).toEqual([]);
  });
});

describe("ревью 1462", () => {
  it("карта без версии правил собирается как раньше и сама не переводится; окно перевода называет каждое отличие сборки", () => {
    const D = data([...BASE, ...TUBES]);
    const old = { ...initOld(D) };
    const a = old.endpoints.find((e) => e.side === "A")!;
    const S0 = updateEndpoint(D, old, a.id, { method: "solder", methodAuto: false, label: "X9" });
    const gen = makeGen(D, S0);
    // Прежние правила: первая ТУТ состава, «Пайка разъёма А1», состав вне операций не считается, версии в сборке нет.
    expect(gen.getActiveOps().find((o) => o.opKey === "cutTut")!.tutArt).toBe("ТУТ 12/6мм, черная");
    expect(gen.getActiveOps().map((o) => o.label)).toContain("Пайка разъёма А1 — 2РМ24КПН19Г1В1");
    expect(gen.solderTutPick_(S0.endpoints[0]).note).toBe("");
    expect(gen.buildConfig()).not.toHaveProperty("genRules");
    // Правка формы правил не меняет.
    expect(makeGen(D, updateEndpoint(D, S0, a.id, { solderStrip: "4" })).buildConfig()).not.toHaveProperty("genRules");
    const rows = gen.rulesDiff_();
    // Артикул и название трубки меняются одинаково — одной строкой.
    expect(rows).toContainEqual(expect.objectContaining({ what: "Операция «Резка ТУТ — 6×83мм (на пайку)»: трубка", before: "ТУТ 12/6мм, черная", after: "ТУТ 2/1мм, черная" }));
    expect(rows.filter((r) => r.what.startsWith("Операция «Резка ТУТ — 6×83мм (на пайку)»: трубка"))).toHaveLength(1);
    expect(rows.filter((r) => r.what === "Состав вне операций (в сборку, принять с причиной)").map((r) => r.after)).toEqual(["ТУТ 12/6мм, черная × 0,5 — тут", "ТУТ 40/20мм, черная × 0,1 — тут"]);
    // Полнота: каждое отличие сборки по новым правилам — строка окна.
    const next = makeGen(D, { ...S0, genRules: GEN_RULES_ });
    const { genRules, ...after } = next.buildConfig();
    expect(genRules).toBe(GEN_RULES_GROUPS_); // карты INS_TUT_long в этой библиотеке нет: метка 4 не ставится (правила 3)
    expect(rows.flatMap((r) => r.paths || (r.path ? [r.path] : [])).filter((p) => p !== "kitNotInOperations").sort()).toEqual(configDiff_(gen.buildConfig(), after).map((r) => r.path).sort());
    expect(rows).toContainEqual(expect.objectContaining({ what: "Название операции", before: "Пайка разъёма А1 — 2РМ24КПН19Г1В1", after: "Пайка разъёма X9 — 2РМ24КПН19Г1В1" }));
    expect(next.getActiveOps().find((o) => o.opKey === "cutTut")!.tutArt).toBe("ТУТ 2/1мм, черная");
    expect(next.rulesDiff_()).toEqual([]);
  });

  it("выбор трубки у разъёма — только ТУТ состава; ушедшая или чужая строка — вопрос, а не молча другая трубка", () => {
    const D = data([...BASE, ...TUBES, { id: "pvc", type: "Др", name: "Трубка ТВ-40 12мм", art: "Трубка ТВ-40 12мм", qty: 1 }]);
    const gone = solderA(D, initState(D), { tutMat: "gone:kit-6" });
    expect(makeGen(D, gone).solderTutPick_(gone.endpoints[0]).note).toBe("выбранной трубки нет в составе; ");
    const alien = solderA(D, initState(D), { tutMat: "pvc" });
    const pick = makeGen(D, alien).solderTutPick_(alien.endpoints[0]);
    expect(pick.comp?.id).toBe("t2");
    expect(pick.note).toBe("выбранная «Трубка ТВ-40 12мм» — не ТУТ состава; ");
  });

  it("кабель в оболочке: в чашки идут жилы — Ø оболочки не берётся, Ø жил не известен — вопрос", () => {
    const D = data([...BASE.filter((c) => c.id !== "w"), { id: "w", type: "Кабель", name: "U/UTP Cat5e 4x2x0,5", art: "U/UTP Cat5e 4x2x0,5", qty: 2 }, ...TUBES,
      { id: "t8", type: "ТУТ", name: "ТУТ 8/4мм, черная", art: "ТУТ 8/4мм, черная", qty: 0.1 }]);
    const S = solderA(D);
    const pick = makeGen(D, S).solderTutPick_(S.endpoints[0]);
    expect(pick.comp?.art).not.toBe("ТУТ 8/4мм, черная");
    expect(pick.note).toMatch(/^Ø жил U\/UTP Cat5e 4x2x0,5 не известен/);
  });

  it("трубка по самому толстому проводу не держит самый тонкий — вопрос", () => {
    const D = data([...BASE, { id: "w2", type: "Провод", name: "МГТФ 1,0", art: "МГТФ 1,0", qty: 2 }, TUBES[0],
      { id: "t5", type: "ТУТ", name: "ТУТ 2,4/1,6мм", art: "ТУТ 2,4/1,6мм", qty: 0.1 }]);
    let S = solderA(D);
    S = { ...S, wires: [{ idx: 0, compId: "w", length: 300, qty: 1 }, { idx: 1, compId: "w2", length: 300, qty: 1 }], nextWireIdx: 2 };
    const pick = makeGen(D, S).solderTutPick_(S.endpoints[0]);
    expect(pick.comp?.id).toBe("t5");
    expect(pick.note).toBe("на тонком проводе Ø 1,35 мм ТУТ 2,4/1,6мм не держит (после усадки 1,6 мм)");
  });

  it("подсказка числа контактов: ряды × контакты; коаксиальная серия — без подсказки", () => {
    expect(pinCountFromName("IDC 2x20 pin")).toBe(40);
    expect(pinCountFromName("Вилка 2x25 конт.")).toBe(50);
    expect(pinCountFromName("BNC-50-3F")).toBeNull();
    expect(pinCountFromName("SMA-50-7F")).toBeNull();
  });

  it("таблица из чертежа: один способ сопоставления, повтор провода и непрочитанные строки — отказ целиком, двойной — с подтверждением", () => {
    const { D, S } = complex24();
    const t = table(D, S);
    // № «1», «2» — строк с таким № нет («1.1»): вся таблица по номеру строки.
    const res = quickPins(D, S, t.conns, t.rows, "a1", "Провод\tКонт.\n1\t5\n2\t6\n");
    expect(res.error).toBe(false);
    expect(res.note).toBe("Расставлено 2: № 1.1, 1.2 → контакты 5, 6; строка «Провод\tКонт.» пропущена — шапка");
    expect(quickPins(D, S, t.conns, t.rows, "a1", "1\t5\n1\t6")).toMatchObject({ state: S, error: true, note: "Провод № 1.1 в таблице дважды (контакты 5 и 6). Ничего не расставлено." });
    expect(quickPins(D, S, t.conns, t.rows, "a1", "1\t5\nGND 6\n2\t7")).toMatchObject({ state: S, error: true, note: "Не прочитаны строки: «GND 6» — нужны две колонки: № провода и номер контакта. Ничего не расставлено." });
    // Смесь «1.2» (есть) и «30» (нет ни такого №, ни такой строки) — отказ, ничего не записано.
    expect(quickPins(D, S, t.conns, t.rows, "a1", "1.2\t5\n30\t6")).toMatchObject({ state: S, error: true });
    // Обжимная колодка В1: два провода в контакт — подтверждение двойного обжима; три — отказ (было «3 расставлено», а № 3 без контакта).
    const b = S.endpoints.find((e) => e.side === "B")!.id;
    const dbl = quickPins(D, S, t.conns, t.rows, b, "1\t3\n2\t3");
    expect(dbl).toMatchObject({ state: S, error: true, confirm: "Да, двойной обжим" });
    const yes = quickPins(D, S, t.conns, t.rows, b, "1\t3\n2\t3", { doubles: true });
    expect(yes.error).toBe(false);
    expect(table(D, yes.state).rows.slice(0, 2).map((r) => r.cells.B.text)).toEqual(["X1·3", "X1·3"]);
    expect(quickPins(D, S, t.conns, t.rows, b, "1\t3\n2\t3\n3\t3", { doubles: true })).toMatchObject({ state: S, error: true,
      note: "Контакт 3 разъёма X1: 3 провода (№ 1.1, 1.2, 1.3) — больше двух в один контакт нельзя. Ничего не расставлено." });
  });

  it("два разъёма никогда не получают одно имя: «X2» у А1 и номер по порядку «X2» у неподписанного А2", () => {
    const D = data([...BASE, { id: "cc", type: "Соед", name: "Колодка КЛ-4", art: "КЛ-4", qty: 1 }]);
    let S = complexByHand(initState(D));
    S = addEndpoint(S, "A");
    const [a1, a2] = S.endpoints.filter((e) => e.side === "A");
    S = updateEndpoint(D, S, a1.id, { connId: "cb", termId: "t", termAuto: false, label: "X2" });
    S = updateEndpoint(D, S, a2.id, { connId: "cc", termId: "t", termAuto: false, label: "" });
    S = { ...S, wires: [{ idx: 0, compId: "w", length: 300, qty: 2 }], nextWireIdx: 1 };
    const t = table(D, S);
    S = quickPins(D, S, t.conns, t.rows, a1.id, "1").state;
    const t2 = table(D, S);
    S = quickPins(D, S, t2.conns, t2.rows, a2.id, "1").state;
    const labels = makeGen(D, S).getActiveOps().map((o) => o.label).filter((l) => /разъём/.test(l));
    const names = labels.map((l) => /разъём (\S+)/.exec(l)?.[1]);
    expect(new Set(names).size).toBe(names.length);
    expect(names).toContain("X2");
    // Одно обозначение у двух разъёмов — ни один не берёт его в названия, вопрос технологу.
    const dup = updateEndpoint(D, S, a2.id, { label: "X2" });
    expect(makeGen(D, dup).designationWarnings_()).toEqual(["Обозначение X2 у 2 разъёмов (А1, А2) — в названиях операций они идут по ключам; задайте разные."]);
    const dupNames = makeGen(D, dup).getActiveOps().map((o) => /разъём (\S+)/.exec(o.label)?.[1]).filter(Boolean);
    expect(new Set(dupNames).size).toBe(dupNames.length);
  });

  it("два провода в паяльной чашке: одна ТУТ на чашку (правила 17.12), прежние правила — по проводу", () => {
    const { D, S } = complex24([...BASE, ...TUBES]);
    const t = table(D, S);
    const S2 = quickPins(D, S, t.conns, t.rows, "a1", "1\t1\n2\t1\n3\t2\n4\t3").state;
    const count = (state: GenState) => { const ops = makeGen(D, state).getActiveOps(); const op = ops.find((o) => o.opKey === "heatTut" || o.opKey === "insTut"); if (!op) throw new Error(ops.map((o) => `${o.opKey}:${o.tutCount}`).join(" ")); return op.tutCount; };
    expect(count(S2)).toBe(3);
    const old = { ...S2 };
    delete old.genRules;
    expect(count(old)).toBe(4);
  });

  it("уже стоящая согласованная пара — не вопрос: «4→7» рядом с двумя проводами в чашке 5 проходит сразу", () => {
    const { D, S } = complex24();
    let t = table(D, S);
    const agreed = quickPins(D, S, t.conns, t.rows, "a1", "1\t5\n2\t5").state;
    t = table(D, agreed);
    expect(quickPins(D, agreed, t.conns, t.rows, "a1", "4\t7")).toMatchObject({ error: false, note: "Расставлено 1: № 1.4 → контакты 7" });
    // То же у обжимной колодки с подтверждённым двойным обжимом.
    const b = S.endpoints.find((e) => e.side === "B")!.id;
    t = table(D, S);
    const doubled = quickPins(D, S, t.conns, t.rows, b, "1\t2\n2\t2", { doubles: true }).state;
    t = table(D, doubled);
    expect(quickPins(D, doubled, t.conns, t.rows, b, "4\t4")).toMatchObject({ error: false });
  });
});
