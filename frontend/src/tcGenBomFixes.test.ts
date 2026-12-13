// @vitest-environment node
import { describe, expect, it } from "vitest";
import { autoConfig, generatorData, refsFromRecords, type BatchBom, type BatchRefs } from "./tcGenBatch";
import { initState, makeGen, rotaryMachineByDia, updateEndpoint } from "./tcGenLogic";

// Прогон 25.10 по 95 производственным сборкам без техкарт (tcGenBatch.autoConfig — то же, что «Создать»): состав
// приходит как GET /api/techcards/kitsets/{project}/bom/{index}, со справочным названием `title` у каждой позиции.
const REFS: BatchRefs = { templates: [], op: [], ter: [], coax: [], wire_dia: [], kab_coax: [] };
const comp = (id: string, type: string, art: string, qty: number | string, title = "") => ({ id, type, name: art, art, qty, ...(title ? { title } : {}) });
const bom = (name: string, components: BatchBom["components"], calc_ops: BatchBom["calc_ops"] = []): BatchBom =>
  ({ index: "КБ1", name, run: "1", part_qty: "1", components, calc_ops });
const run = (b: BatchBom, refs: BatchRefs = REFS) => {
  const D = generatorData(refsFromRecords(refs), b);
  return { D, S: initState(D), ...autoConfig(D) };
};
/** Конфиг и предупреждения без выбора шаблонов (справочник шаблонов в тестах пуст). */
const built = (b: BatchBom, refs: BatchRefs = REFS) => {
  const { D, S } = run(b, refs);
  const g = makeGen(D, S), cfg = g.buildConfig();
  return { S, cfg, warnings: g.bomWarnings_(cfg) };
};

describe("название из справочника — запасной ход при распознавании", () => {
  const usb = bom("Кабельная сборка USB-AM to MicroUSB-m 100mm", [
    comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"),
    comp("k1", "Соед", "microUSB 5BM", 1, "Корпус micro-USB B 5 конт."),
    comp("k2", "Провод", "CCCU-4G", 0.11),
  ]);

  it("USB-A вилка с артикулом DS1107-W паяется — по названию «USB-A вилка под пайку»", () => {
    const { S } = run(usb);
    const ep = S.endpoints.find((e) => e.connId === "k0")!;
    expect(ep.method).toBe("solder");
    expect(ep.sdrTmpl).toBe("SDR_USB_A_2.0");
  });

  it("без названия артикул не опознан — как было (название только запасной ход)", () => {
    const bare = bom(usb.name, usb.components.map(({ title: _title, ...rest }) => rest));
    expect(run(bare).S.endpoints.find((e) => e.connId === "k0")!.method).toBe("crimp");
  });

  it("артикул сильнее названия", () => {
    const b = bom(usb.name, [comp("k0", "Соед", "GX12-4", 1, "USB-A вилка под пайку"), usb.components[2]]);
    expect(run(b).S.endpoints.find((e) => e.connId === "k0")!.sdrTmpl).toBe("SDR_GX12");
  });

  it("наконечник без «НШВИ» в артикуле опознан по названию «наконечник втулочный»", () => {
    const b = bom("Кабельная сборка X", [comp("a", "Др", "КВТ-77", 2, "наконечник втулочный"), comp("w", "Провод", "ПВАМ 0,35", 0.3)]);
    const { D, S } = run(b);
    expect(makeGen(D, S).bomLists().terms.map((c) => c.id)).toEqual(["a"]);
  });
});

describe("коаксиал: длина кабеля без длины в наименовании", () => {
  const parts = [
    comp("k0", "Соед", "T-A112/5D", 1, "RP-TNC-male 5D-FB"), comp("k1", "Соед", "T-212/5D", 1, "TNC-female 5D-FB"),
    comp("k2", "Провод", "5D-FB", "1.05", "Кабель 5D-FB"), comp("k3", "ТУТ", "ТУТ 10/5мм, черная", "0.06"),
  ];
  const NAME = "Кабельная сборка RP-TNC-Male to TNC-Female 5D-FB";
  const cutRow = (l: string, req: string) => ({ code: "CUT_COAX+2strip", comp: "5D-FB", n: "1", l, req });
  const coaxRefs: BatchRefs = { ...REFS, coax: [
    { "Артикул": "T-A112/5D", "Тип/Серия": "RP-TNC", "Провод": "5D-FB", "L+": "10" },
    { "Артикул": "T-212/5D", "Тип/Серия": "TNC", "Провод": "5D-FB", "L+": "10" },
  ] };
  const coaxOf = (cfg: Record<string, unknown>) => (cfg.coax || {}) as { cableLength?: unknown };

  it("447К.9 КБ2: длина резки — из строки CUT_COAX расчёта, L+ не прибавляется", () => {
    const r = built(bom(NAME, parts, [cutRow("1,05", "L=1050мм")]), coaxRefs);
    expect(coaxOf(r.cfg).cableLength).toBe(1050);
    expect(r.S.coax.len).toBe("1050");
    expect(r.warnings).toContain("Длина кабеля взята из расчёта (в наименовании сборки её нет) — сверьте с КД.");
    expect(r.warnings.join("|")).not.toContain("Не указана длина кабеля");
  });

  it("расчёт сильнее состава: резка 1000 мм при метраже 1,05 м — берётся 1000", () => {
    expect(built(bom(NAME, parts, [cutRow("1", "L=1000мм")]), coaxRefs).S.coax.len).toBe("1000");
  });

  it("расчёта нет — метраж кабеля в составе: 1,05 м → 1050 мм (800К. КБ1: 10,05 м → 10050)", () => {
    const r = built(bom(NAME, parts), coaxRefs);
    expect(coaxOf(r.cfg).cableLength).toBe(1050);
    expect(r.warnings).toContain("Длина кабеля взята из состава (в наименовании сборки её нет) — сверьте с КД.");
    const long = built(bom(NAME, parts.map((c) => (c.id === "k2" ? { ...c, qty: "10.05" } : c))), coaxRefs);
    expect(long.S.coax.len).toBe("10050");
  });

  it("длина есть в наименовании — как раньше: длина + L+ разъёмов, без предупреждения", () => {
    const r = built(bom(NAME + " 1m", parts, [cutRow("5", "L=5000мм")]), coaxRefs);
    expect(Number(r.S.coax.len)).toBeGreaterThan(1000);
    expect(r.S.coax.len).not.toBe("5000");
    expect(r.S.coaxLenFrom).toBeUndefined();
    expect(r.warnings.join("|")).not.toContain("Длина кабеля взята");
  });
});

describe("наконечники на свободных концах, а не гильзы сростков", () => {
  const labels = (b: BatchBom) => { const r = built(b); const g = makeGen(run(b).D, r.S); return { r, ops: g.getActiveOps() }; };

  it("533К.13 КБ1: НШВИ 0.34-8 ×2 обжимаются на свободных концах (В), предупреждения про сростки нет", () => {
    const b = bom("Кабельная сборка CCW 0.4", [
      comp("k0", "Соед", "XHP-2", 1), comp("k1", "Терминал", "SXH-001T-P0.6", 2), comp("k2", "Провод", "ПВВС 2x0,35", "0.45"),
      comp("k3", "ТУТ", "ТУТ 6/3мм, черная", "0.08"), comp("k4", "Др", "НШВИ 0.34-8", 2, "наконечник втулочный"),
    ]);
    const { r, ops } = labels(b);
    expect(r.S.endpoints.map((e) => [e.side, e.connId, e.termId])).toEqual([["A", "k0", "k1"], ["B", "", "k4"]]);
    expect(ops.filter((o) => o.type === "prsTerm").map((o) => o.label)).toEqual(["Опрессовка терминалов А1", "Опрессовка наконечников В1"]);
    expect(r.warnings.join("|")).not.toContain("Гильза");
  });

  it("663К.1 КБ10: паяный разъём А не берёт наконечник терминалом; НШВИ, РПИ-П, РПИ-М — свои точки на свободных концах", () => {
    const b = bom("Кабельная сборка БЦТС.002.01.03400.222.00", [
      comp("k0", "Др", "НШВИ 0.5-8", 2), comp("k1", "Др", "РПИ-П 1.5-(4.8)", 1), comp("k2", "Др", "РПИ-М 1.5-(4.8)", 1),
      comp("k3", "Соед", "SA812/S4", 1), comp("k4", "Провод", "ПВАМ 0,35 красный", "0.2"), comp("k5", "Провод", "ПВАМ 0,35 черный", "0.4"),
    ]);
    const { r, ops } = labels(b);
    expect(r.S.endpoints.map((e) => [e.side, e.connId, e.termId])).toEqual([["A", "k3", ""], ["B", "", "k0"], ["B", "", "k1"], ["B", "", "k2"]]);
    expect(ops.filter((o) => o.type === "prsTerm").map((o) => o.label)).toEqual(
      ["Опрессовка наконечников В1", "Опрессовка наконечников В2", "Опрессовка наконечников В3"]);
    expect(ops.some((o) => o.type === "solderConn")).toBe(true);
  });

  it("с разъёмом на обеих сторонах свободных концов нет — лишних точек не появляется", () => {
    const b = bom("Кабель X", [comp("k0", "Соед", "XHP-2", 2), comp("k1", "Терминал", "SXH-001T-P0.6", 4), comp("k2", "Провод", "ПВАМ 0,35", "0.3"),
      comp("k3", "Др", "НШВИ 0.34-8", 2)]);
    expect(run(b).S.endpoints.every((e) => e.connId)).toBe(true);
  });

  it("сростки есть — НШВИ по-прежнему гильза сростка", () => {
    const b = bom("Кабель X", [comp("k0", "Соед", "XHP-2", 1), comp("k1", "Терминал", "SXH-001T-P0.6", 2), comp("k2", "Провод", "ПВАМ 0,35", "0.3"),
      comp("k3", "Др", "НШВИ 0.34-8", 2)]);
    const { D, S } = run(b);
    expect(makeGen(D, S).spliceSleeveComps_()).toEqual([]);
    const spliced = { ...S, spl: { ...S.spl, enabled: true, count: "2" } };
    expect(makeGen(D, spliced).spliceSleeveComps_().map((c) => c.art)).toEqual(["НШВИ 0.34-8"]);
  });
});

describe("оплётка XP-n / XS-n", () => {
  it("394К.10 КБ2: «XP-3» (Др, 0,57) — оплётка в засеве обёртки, длина 570 мм", () => {
    const b = bom("Кабельная сборка X", [
      comp("k0", "Соед", "SMR-02V-B", 2), comp("k1", "Терминал", "SYM-001T-P0.6", 4),
      comp("k2", "Провод", "Силикон 22AWG красный", "0.65"), comp("k3", "Провод", "Силикон 22AWG черный", "0.65"),
      comp("k4", "ТУТ", "ТУТ 6/3мм", "0.06"), comp("k5", "Др", "XP-3", "0.57"),
    ]);
    const { D, S } = run(b);
    expect(S.wrap.enabled).toBe(true);
    expect(S.wrap.slots[0]).toMatchObject({ mat: "k5", kind: "braid", len: "570" });
    expect(makeGen(D, S).getActiveOps().some((o) => o.type === "insWrap" && o.wrapKind === "braid")).toBe(true);
  });

  it("663К.1 КБ3: «XP-3» 0,2 при проводах МС16-13; «Оплетка XS-5» и название «оплётка» — тоже оплётка", () => {
    const b = bom("Кабельная сборка Y", [comp("k0", "Соед", "GHR-06V-S", 2), comp("k1", "Провод", "МС16-13 0,12 красный", "0.3"), comp("k2", "Др", "XP-3", "0.2")]);
    expect(run(b).S.wrap.slots[0]).toMatchObject({ mat: "k2", kind: "braid", len: "200" });
    for (const [art, title] of [["Оплетка XS-5", ""], ["Z-77", "Рукав-оплётка"]]) {
      const alt = bom("Кабельная сборка Y", [comp("k0", "Соед", "GHR-06V-S", 2), comp("k1", "Провод", "МС16-13 0,12 красный", "0.3"), comp("k2", "Др", art, "0.2", title)]);
      expect(run(alt).S.wrap.slots[0]).toMatchObject({ mat: "k2", kind: "braid" });
    }
  });

  it("обычная «Др» без признаков оплётки обёрткой не становится", () => {
    const b = bom("Кабельная сборка Y", [comp("k0", "Соед", "GHR-06V-S", 2), comp("k1", "Провод", "МС16-13 0,12 красный", "0.3"), comp("k2", "Др", "XPS-ключ", "1")]);
    expect(run(b).S.wrap.enabled).toBe(false);
  });
});

describe("кабель с неверным типом в расчёте", () => {
  const b = () => bom("Кабельная сборка LP-12", [
    comp("k0", "Соед", "LP-12-C04PE-02-001", 1, "Разъём CNLINKO LP-12 вилка 4 конт."),
    comp("k1", "Соед", "LP-12-C02PE-02-001", 2, "Разъём CNLINKO LP-12 вилка 2 конт."),
    comp("k2", "Соед", "U/UTP 2x2x0,48", "27.2", "Кабель ParLan Patch U/UTP Cat5e 2x2x0,48"),
    comp("k3", "ТУТ", "ТУТ 3,0/1,5", "0.1"), comp("k4", "ТТК", "ТТК 6/2", "0.1"),
  ]);

  it("725К. КБ2: «Соед | U/UTP 2x2x0,48» — кабель, а не разъём", () => {
    const { D, S } = run(b());
    const g = makeGen(D, S);
    expect(g.wireComps_().map((c) => c.id)).toEqual(["k2"]);
    expect(g.bomLists().conns.map((c) => c.id)).toEqual(["k0", "k1"]);
    expect(S.wires.map((w) => w.compId)).toEqual(["k2"]);
    expect(S.endpoints.every((e) => e.connId !== "k2")).toBe(true);
  });

  it("узнаётся и по названию «Кабель…» при нейтральном артикуле, и по марке при пустом названии", () => {
    const byTitle = bom("X", [comp("k0", "Соед", "PL-5", 1, "Кабель ParLan"), comp("k1", "Соед", "XHP-2", 2)]);
    expect(makeGen(run(byTitle).D, run(byTitle).S).wireComps_().map((c) => c.id)).toEqual(["k0"]);
    const byArt = bom("X", [comp("k0", "Соед", "ПВВС 2x0,35", 1), comp("k1", "Соед", "XHP-2", 2)]);
    expect(makeGen(run(byArt).D, run(byArt).S).wireComps_().map((c) => c.id)).toEqual(["k0"]);
  });

  it("наконечник с «кабель» в типе («Наконечник кабельный | ПМ 2.5-6») — не провод", () => {
    const b = bom("Кабельная сборка Banana 4mm - НК 2,5-6", [
      comp("k0", "Соед", "Banana 4mm", 1), comp("k1", "Наконечник кабельный", "ПМ 2.5-6", 1, "Наконечник кабельный ПМ 2.5–6 (КВТ)"),
      comp("k2", "Провод", "ПВАМ 0,75 красный", "1.25"),
    ]);
    const { D, S } = run(b);
    expect(makeGen(D, S).wireComps_().map((c) => c.id)).toEqual(["k2"]);
    expect(S.wires.map((w) => w.compId)).toEqual(["k2"]);
  });

  it("настоящий разъём с названием «Разъём…» кабелем не становится", () => {
    const { D, S } = run(b());
    expect(makeGen(D, S).bomLists().conns.map((c) => c.art)).toEqual(["LP-12-C04PE-02-001", "LP-12-C02PE-02-001"]);
  });
});

describe("клеевая ТТК на корпусах паяных разъёмов", () => {
  const kb3 = (ttk = "ТТК 16/4мм, черная") => bom("Кабельная сборка USB-AM to USB-C 180mm", [
    comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"),
    comp("k1", "Соед", "USB3.1 TYPE-C 24PM-035", 1, "Корпус USB Type-C 24 конт., двухрядный"),
    comp("k2", "Провод", "CCCU-4G", "0.19"), comp("k3", "ТТК", ttk, "0.06"),
  ]);
  const shrinkOps = (b: BatchBom) => { const { D, S } = run(b); return { S, ops: makeGen(D, S).getActiveOps() }; };

  it("776К. КБ3: ТТК надета на оба паяных разъёма — отрезок, «надеть» и усадка, а не трубка на жилу", () => {
    const { S, ops } = shrinkOps(kb3());
    expect(S.endpoints.map((e) => [e.method, e.shrinkOn, e.shrinkMat])).toEqual([["solder", true, "k3"], ["solder", true, "k3"]]);
    const types = ops.map((o) => o.type);
    expect(types).toEqual(expect.arrayContaining(["cutTut", "insTut", "heatTut", "solderConn"]));
    expect(ops.find((o) => o.type === "cutTut")!.label).toBe("Резка ТТК поверх разъёма А1, В1 — 2×20 мм");
  });

  it("размер ТТК не важен: 12/4 — то же", () => {
    expect(shrinkOps(kb3("ТТК 12/4мм, черная")).S.endpoints.every((e) => e.shrinkOn)).toBe(true);
  });

  it("есть обычная ТУТ — она остаётся на пайку, ТТК на корпус не навешивается", () => {
    const b = kb3();
    const withTut = bom(b.name, [...b.components, comp("k4", "ТУТ", "ТУТ 3,0/1,5", "0.05")]);
    expect(run(withTut).S.endpoints.some((e) => e.shrinkOn)).toBe(false);
  });

  it("выключили засеянную термоусадку — трубка «на пайку» возвращается; ручной tutOff остаётся", () => {
    const { D, S } = run(kb3());
    const off = updateEndpoint(D, S, S.endpoints[0].id, { shrinkOn: false });
    const e0 = off.endpoints[0];
    expect([e0.shrinkOn, e0.tutOff]).toEqual([false, false]);
    expect(S.endpoints[1].tutOff).toBe(true); // второй разъём не тронут
    const types = makeGen(D, off).getActiveOps().map((o) => o.type);
    expect(types).toContain("insTut");
    // tutOff, поставленный руками, переживает выключение термоусадки
    const hand = updateEndpoint(D, updateEndpoint(D, S, S.endpoints[0].id, { tutOff: true }), S.endpoints[0].id, { shrinkOn: false });
    expect(hand.endpoints[0].tutOff).toBe(true);
    // и повторное включение не возвращает tutOff само
    expect(updateEndpoint(D, off, S.endpoints[0].id, { shrinkOn: true }).endpoints[0].tutOff).toBe(false);
  });

  it("обжимные разъёмы ТТК не получают", () => {
    const crimp = bom("X", [comp("k0", "Соед", "XHP-2", 2), comp("k1", "Терминал", "SXH-001T-P0.6", 4), comp("k2", "Провод", "ПВАМ 0,35", "0.3"), comp("k3", "ТТК", "ТТК 16/4мм", "0.06")]);
    expect(run(crimp).S.endpoints.some((e) => e.shrinkOn)).toBe(false);
  });
});

describe("строка, обнулённая в СПЯ, в сборку не идёт (владелец 25.10: «расчёт не правим, правим СПЯ в ERP»)", () => {
  it("776К.: ТТК 16/4 обнулена, добавлена 12/4 — на корпуса разъёмов идёт 12/4", () => {
    const { S } = run(bom("Кабельная сборка USB-AM to USB-C 180mm", [
      comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"),
      comp("k1", "Соед", "USB3.1 TYPE-C 24PM-035", 1, "Корпус USB Type-C 24 конт., двухрядный"),
      comp("k2", "Провод", "CCCU-4G", "0.19"), comp("k3", "ТТК", "ТТК 16/4мм, черная", "0"), comp("k4", "ТТК", "ТТК 12/4мм, черная", "0.06"),
    ]));
    expect(S.endpoints.map((e) => e.shrinkMat)).toEqual(["k4", "k4"]);
  });

  it("552К.5: N231 обнулён, добавлен N-231L — сторона В коакса N-231L", () => {
    const { S } = run(bom("Кабельная сборка SMA-Male to N-Female RG316 300mm", [
      comp("k0", "Соед", "SMA-C174P", 1), comp("k1", "Соед", "N231", "0"), comp("k2", "Провод", "RG316", "0.32"),
      comp("k3", "ТУТ", "ТУТ 4/2мм, черная", "0.04"), comp("k4", "Соед", "N-231L", "1"),
    ]));
    expect([S.coax.sideA?.art, S.coax.sideB?.art]).toEqual(["SMA-C174P", "N-231L"]);
  });

  it("пустое количество — не ноль: строка остаётся", () => {
    const { D, S } = run(bom("X", [comp("k0", "Соед", "XHP-2", ""), comp("k1", "Терминал", "SXH-001T-P0.6", 2), comp("k2", "Провод", "ПВАМ 0,35", "0.3")]));
    expect(makeGen(D, S).bomLists().conns.map((c) => c.id)).toContain("k0");
  });
});

describe("USB 2.0 — одна операция пайки, распиновка по КД (владелец 26.10)", () => {
  it("776К. КБ2: micro-USB паяется картой USB-A 2.0, а не монтажом терминалов", () => {
    const { S } = run(bom("Кабельная сборка USB-AM to MicroUSB-m 100mm", [
      comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"),
      comp("k1", "Соед", "microUSB 5BM", 1, "Корпус micro-USB B 5 конт."),
      comp("k2", "Провод", "CCCU-4G", "0.11"), comp("k3", "ТТК", "ТТК 12/4мм, черная", "0.06"),
    ]));
    expect(S.endpoints.map((e) => [e.method, e.sdrTmpl])).toEqual([["solder", "SDR_USB_A_2.0"], ["solder", "SDR_USB_A_2.0"]]);
  });

  it("776К. КБ4: USB-A розетка (USB-FA, «Корпус USB-A 2.0») паяется той же картой", () => {
    const { S } = run(bom("Кабельная сборка USB-AM to USB-AF 180mm", [
      comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"), comp("k1", "Соед", "USB-FA", 1, "Корпус USB-A 2.0 4 конт."),
      comp("k2", "Провод", "CCCU-4G", "0.19"),
    ]));
    expect(S.endpoints.map((e) => e.sdrTmpl)).toEqual(["SDR_USB_A_2.0", "SDR_USB_A_2.0"]);
  });
});

describe("кабель или провод — по списку БД.ПРОВ, разделка USB по концам (владелец 26.10)", () => {
  const CCCU = { cable_kind: "multi", fields: { "Марка": "CCCU-4G", "Число жил": "4", "Цвета": "", "Экран": "нет" } };
  const withProv = (...prov: NonNullable<BatchRefs["prov"]>): BatchRefs => ({ ...REFS, prov });
  const A_PLUG = comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку");
  const kb2 = () => bom("Кабельная сборка USB-AM to MicroUSB-m 100mm", [A_PLUG,
    comp("k1", "Соед", "microUSB 5BM", 1, "Корпус micro-USB B 5 конт."), comp("k2", "Провод", "CCCU-4G", "0.11"), comp("k3", "ТТК", "ТТК 12/4мм, черная", "0.06")]);
  const kb3 = () => bom("Кабельная сборка USB-AM to USB-C 180mm", [A_PLUG,
    comp("k1", "Соед", "USB3.1 TYPE-C 24PM-035", 1, "Корпус USB Type-C 24 конт., двухрядный"), comp("k2", "Провод", "CCCU-4G", "0.19"), comp("k3", "ТТК", "ТТК 12/4мм, черная", "0.06")]);
  const kb4 = () => bom("Кабельная сборка USB-AM to USB-AF 180mm", [A_PLUG,
    comp("k1", "Соед", "USB-FA", 1, "Корпус USB-A 2.0 4 конт."), comp("k2", "Провод", "CCCU-4G", "0.19"), comp("k3", "ТТК", "ТТК 12/4мм, черная", "0.06")]);
  const opsOf = (b: BatchBom, refs: BatchRefs) => { const { D, S } = run(b, refs); return { S, ops: makeGen(D, S).getActiveOps() }; };

  it("без БД.ПРОВ CCCU-4G — одиночный провод (как в выпущенных ЭТК): резка с зачисткой 5/5", () => {
    const { ops } = opsOf(kb2(), REFS);
    expect(ops[0]).toMatchObject({ type: "cutWireStrip", tmplHint: "CUT_WIRE+2strip", strip: { lenA: "5", lenB: "5" } });
  });

  it("776К. КБ2: CCCU-4G — многожильный из БД.ПРОВ: оболочка А 15 / В (micro) 10 мм, жилы 3–4 мм, карта USB 2.0", () => {
    const { S, ops } = opsOf(kb2(), withProv(CCCU));
    expect(S.endpoints.map((e) => [e.jacket, e.solderStrip])).toEqual([["15", "3–4"], ["10", "3–4"]]);
    expect(ops[0]).toMatchObject({ type: "cutWireStrip", tmplHint: "CUT_COAX+2strip", strip: { a: true, lenA: "15", b: true, lenB: "10" } });
    expect(ops[0].label).toContain("оболочка А 15 мм, В 10 мм");
    const cores = ops.filter((o) => o.opKey.startsWith("stripCores"));
    expect(cores.map((o) => [o.side, o.tmplHint, o.strip])).toEqual([
      ["A", "STRIP_CABLE_usb_2.0", { a: true, lenA: "3–4", b: false, lenB: "" }],
      ["B", "STRIP_CABLE_usb_2.0", { a: false, lenA: "", b: true, lenB: "3–4" }],
    ]);
  });

  it("776К. КБ2: зачистка жил 3–4 мм доходит до конфига — по стороне А и по стороне В (форма и batch собирают тот же buildConfig)", () => {
    const { cfg } = built(kb2(), withProv(CCCU));
    const cores = (cfg.ops as Array<Record<string, unknown>>).filter((o) => /^stripCores/.test(String(o.opKey)));
    expect(cores.map((o) => [o.opKey, o.opNum || o.templateId, o.strip])).toEqual([
      ["stripCoresA1", expect.anything(), { a: true, lenA: "", b: false, lenB: "", coreA: "3–4" }],
      ["stripCoresB1", expect.anything(), { a: false, lenA: "", b: true, lenB: "", coreB: "3–4" }],
    ]);
    // резка по-прежнему несёт оболочку 15/10
    expect((cfg.ops as Array<Record<string, any>>)[0].strip).toMatchObject({ lenA: "15", lenB: "10" });
  });

  it("жилы обычного многожильного (не USB) в конфиг не меняются — без strip у операции жил", () => {
    const b = bom("X", [comp("k0", "Соед", "XHP-4", 2), comp("k1", "Терминал", "SXH-001T-P0.6", 8), comp("k2", "Провод", "ПВВС 4x0,35", "0.45")]);
    const { cfg } = built(b, withProv({ cable_kind: "multi", fields: { "Марка": "ПВВС 4×0,35", "Число жил": "4" } }));
    const cores = (cfg.ops as Array<Record<string, unknown>>).filter((o) => /^stripCores/.test(String(o.opKey)));
    expect(cores.length).toBe(2);
    expect(cores.every((o) => !("strip" in o))).toBe(true);
  });

  it("776К. КБ4: USB-A розетка (USB-FA) — оболочка 10 мм; А-вилка 15 мм", () => {
    const { S, ops } = opsOf(kb4(), withProv(CCCU));
    expect(S.endpoints.map((e) => e.jacket)).toEqual(["15", "10"]);
    expect(ops[0]).toMatchObject({ strip: { lenA: "15", lenB: "10" } });
  });

  it("776К. КБ3: USB-C — прежний умолчательный размер (20 мм) и 5 мм под пайку, вилка А — 15 мм", () => {
    const { S, ops } = opsOf(kb3(), withProv(CCCU));
    expect(S.endpoints.map((e) => [e.jacket, e.solderStrip])).toEqual([["15", "3–4"], [undefined, ""]]);
    expect(ops[0]).toMatchObject({ strip: { lenA: "15", lenB: "20" } });
    expect(ops.find((o) => o.opKey === "stripCoresB1")!.strip).toMatchObject({ lenB: "5" });
  });

  it("свой размер у конца технолога не затирается засевом", () => {
    const { D, S } = run(kb2(), withProv(CCCU));
    const hand = updateEndpoint(D, S, S.endpoints[0].id, { jacket: "12" });
    expect(makeGen(D, hand).getActiveOps()[0].strip).toMatchObject({ lenA: "12", lenB: "10" });
  });

  it("список БД.ПРОВ «монтажный» важнее названия: «4x0,5» при cable_kind=wire — одна жила", () => {
    const b = bom("X", [comp("k0", "Соед", "XHP-2", 2), comp("k1", "Терминал", "SXH-001T-P0.6", 4), comp("k2", "Провод", "ПВАМ 4x0,5", "0.3")]);
    const wire = { cable_kind: "wire", fields: { "Марка": "ПВАМ 4x0,5", "Число жил": "1" } };
    const cores = (refs: BatchRefs) => { const { D, S } = run(b, refs); return makeGen(D, S).wireCores_(S.wires[0]); };
    expect(cores(REFS)).toBe(4);
    expect(cores(withProv(wire))).toBe(1);
  });

  it("«×» и «x» в марке — одно: ПВВС 4×0,35 из БД найден по ПВВС 4x0,35", () => {
    const b = bom("X", [comp("k0", "Соед", "XHP-4", 2), comp("k1", "Терминал", "SXH-001T-P0.6", 8), comp("k2", "Провод", "ПВВС 4x0,35", "0.45")]);
    const { D, S } = run(b, withProv({ cable_kind: "multi", fields: { "Марка": "ПВВС 4×0,35", "Число жил": "4", "Цвета": "" } }));
    const g = makeGen(D, S);
    expect(g.cableRecOf_(g.getCompById("k2"))?.kind).toBe("multi");
  });

  it("USB-кабель 3.x берёт карту STRIP_CABLE_usb_3.2", () => {
    const b = bom("Кабельная сборка USB 3.0", [A_PLUG, comp("k1", "Соед", "USB-FA", 1, "Корпус USB-A 3.0"),
      comp("k2", "Провод", "USB 3.0 кабель 4C", "0.2")]);
    const { ops } = opsOf(b, withProv({ cable_kind: "multi", fields: { "Марка": "USB 3.0 кабель 4C", "Число жил": "4" } }));
    expect(ops.find((o) => o.opKey === "stripCoresA1")!.tmplHint).toBe("STRIP_CABLE_usb_3.2");
  });
});

describe("станок резки на роторе — по Ø кабеля из БД.ПРОВ для любого кабеля (08.12, 663К.2 КБ9/12/15)", () => {
  // Кабель в оболочке на CUT_COAX+2strip: малый BZW-886+Q2 (ОБ.094) — «Ø до 5,5 мм» включительно, большой BZW-50X (ОБ.095) — свыше.
  const lan = (od?: string) => ({ cable_kind: "lan", fields: { "Марка": "ParLan Patch U/UTP Cat5e 4x2x0,60", "Число жил": "8", "Экран": "нет",
    ...(od ? { "Наружный диаметр, мм": od } : {}) } });
  const kb = () => bom("Кабельная сборка LAN", [comp("k0", "Соед", "DS1107-W", 1, "USB-A вилка под пайку"),
    comp("k1", "Соед", "USB-FA", 1, "Корпус USB-A 2.0 4 конт."), comp("k2", "Провод", "ParLan Patch U/UTP Cat5e 4x2x0,60", "0.5")]);
  const withLan = (od?: string): BatchRefs => ({ ...REFS, prov: [lan(od)] });
  const cutOf = (od?: string) => {
    const { D, S } = run(kb(), withLan(od));
    const g = makeGen(D, S), cut = g.getActiveOps()[0], cfg = g.buildConfig();
    return { cut, cfgCut: (cfg.ops as Array<Record<string, unknown>>)[0], warnings: g.rotaryMachineWarnings_() };
  };

  it("Ø 5,6 — большой ОБ.095, в конфиге станок с инв. номером", () => {
    const { cut, cfgCut, warnings } = cutOf("5,6");
    expect(cut).toMatchObject({ type: "cutWireStrip", tmplHint: "CUT_COAX+2strip", machine: "BZW-50X" });
    expect(cfgCut.machine).toEqual({ model: "BZW-50X", inventory: "ОБ.095", name: "Станок резки провода с роторной зачисткой больш." });
    expect(warnings).toEqual([]);
  });

  it("Ø 5,5 — ещё малый (граница «до 5,5» включительно), Ø 4 — малый ОБ.094", () => {
    expect(cutOf("5,5").cut.machine).toBe("BZW-886+Q2");
    expect((cutOf("4").cfgCut.machine as { inventory: string }).inventory).toBe("ОБ.094");
  });

  it("Ø неизвестен — станка нет (в ЭТК оба), мягкое предупреждение", () => {
    const { cut, cfgCut, warnings } = cutOf();
    expect(cut.tmplHint).toBe("CUT_COAX+2strip");
    expect(cut.machine).toBeUndefined();
    expect(cfgCut).not.toHaveProperty("machine");
    expect(warnings).toEqual([`${cut.label}: Ø кабеля неизвестен — станок резки выберет мастер`]);
  });

  it("одна функция для коаксиала и кабеля: 5,5 — малый, свыше — большой, 0 — нет выбора", () => {
    expect([0, 3, 5.5, 5.51, 9].map(rotaryMachineByDia)).toEqual(["", "small", "small", "big", "big"]);
  });
});
