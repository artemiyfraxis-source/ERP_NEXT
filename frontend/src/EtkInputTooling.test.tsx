import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkStationDocumentHtml } from "./etkPrintStation";
import controlSteps from "./__fixtures__/etkControlSteps.json";
import { etkCheckNorm, etkHeadChips, etkStationNumbers } from "./etkStationData";
import { withStripFacts } from "./etkStrip";
import { etkRefDocs } from "./test/etkMainRenders";
import { etkCardLines, etkCheckRows, etkSheetCheckRows, etkShortSteps } from "./etkSheetModel";

/* Лист операции «У станка»: «Вход», «Оснастка», «Проверить» и «Текст карты» (владелец 28.12.2026: «доработка визуала входа и
   оборудования инструмента»). Карта резки — как на производстве (БД.ОП-ТК «CUT_WIRE+2strip», 22.10.2026). */

type Row = Record<string, unknown>;
const principal: Principal = { user: { id: "u-input", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: {} };
const step = (number: number, kind: string, text: string, tolerance = "") => ({ number: String(number), kind, text, tolerance });
const tool = (section: string, number: string, name: string, extra: Row = {}) => ({ section, number, name, inventory_number: "", program: "", parameters: "", norm: "", unit: "", ...extra });

const CUT_STEPS = [
  step(1, "Операция", "Включить станок."),
  step(2, "Операция", "Задать длину отрезка L, длину зачистки сторон А и В по КД.", "по КД"),
  step(3, "Операция", "Задать режим снятия изоляции по КД."),
  step(4, "Операция", "Отрезать и зачистить 2–3 пробных образца (тестовый рез).", "±3 мм"),
  step(5, "Контроль", "Проверить с лупой зачищенные концы и изоляцию пробных образцов: распушение жилы и подрезка проволочек не допускаются.", "ГОСТ 23592-96, п. 4.2.2; ГОСТ 23587-96, п. 5.5"),
  step(6, "Контроль", "Проверить длину L пробных образцов (тестовый рез): до 1000 мм — линейкой, свыше 1000 мм — рулеткой."),
  step(7, "Контроль", "Проверить длину зачистки сторон А и В штангенциркулем.", "по КД, при отсутствии в КД — по ДИ контакта"),
  step(8, "Операция", "Запустить автоматический цикл резки партии."),
  step(9, "Контроль", "Контролировать исполнителем длину, зачистку через каждые 50 шт., после замены бухты и после регулировки ножей.", "по КД"),
  step(10, "Операция", "Снять партию, уложить в тару без перегибов."),
];

const cut = (over: Row = {}): Row => ({
  position: 1, code: "CUT_WIRE+2strip", type: "cutWire", title: "Резка с разделкой",
  card: { name: "Резка с разделкой", steps: CUT_STEPS, tooling: [
    tool("Инструмент", "1", "Линейка металлическая ГОСТ 427-75"), tool("Инструмент", "2", "Штангенциркуль ШЦ-I ГОСТ 166-89"), tool("Инструмент", "3", "Лупа ГОСТ 25706-83, 4×–10×"),
    tool("Оборудование", "1", "EW-05F+M | Автомат мерной резки проводов", { inventory_number: "ОБ.915" }),
  ] },
  components: [{ art: "НВ4 1,5 красный", name: "Провод НВ-4 1,50 мм² красный", grn: "PPM.26.900037", kit_request: "REQ.26.0000123", norm: "21,6", unit: "М." }], semis: [],
  fields: { cutTolerance: "±3 мм", lengthKd: "216 мм", strip: { a: true, b: true, lenA: "4", lenB: "6" }, wires: [{ name: "НВ4 1,5 красный", art: "НВ4 1,5 красный", length: 216, qty: 1 }] },
  ...over,
});

const card = (...operations: Row[]): ProjectTechcard => ({ id: "t-input", project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 1,
  document: { kit: { part_quantity: "100" }, operations } }) as unknown as ProjectTechcard;

async function sheet(operation: Row, open = true) {
  const { container } = render(<EtkSheet card={card(operation)} principal={principal} onChange={() => undefined} />);
  await screen.findByLabelText(/^Операция 1/);
  const fold = (name: string) => [...container.querySelectorAll<HTMLDetailsElement>("details.etk-st-fold")].find((item) => item.querySelector("summary")?.textContent?.startsWith(name))!;
  if (open) ["Вход", "Оснастка", "Текст карты"].map(fold).filter(Boolean).forEach((item) => { item.open = true; fireEvent(item, new Event("toggle")); });
  return { container, fold, summary: (name: string) => fold(name).querySelector("summary")!.textContent };
}
const heads = (table: HTMLElement) => within(table).getAllByRole("columnheader").map((item) => item.textContent);
const plain = (text: string | null) => (text ?? "").replace(/[\u00a0\u202f\u2009]/g, " ");
const cells = (row: Element) => [...row.querySelectorAll("th, td")].map((item) => plain(item.textContent));

beforeEach(() => {
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("«Вход»", () => {
  it("одно значение — одна клетка: название, ГРН и источник стоят своими колонками", async () => {
    await sheet(cut());
    const table = screen.getByRole("table", { name: "Что взять" });
    expect(heads(table)).toEqual(["Что взять", "Наименование", "ГРН", "Сколько", "Откуда"]);
    expect(cells(within(table).getAllByRole("row")[1])).toEqual(["НВ4 1,5 красный", "Провод НВ-4 1,50 мм² красный", "PPM.26.900037", "21,6 м", "со склада по комплектации REQ.26.0000123"]);
    expect(table.querySelector("small")).toBeNull();
  });

  it("одна позиция: свёрнутая строка называет её, раскрытая не повторяет; несколько — «N позиций»", async () => {
    const { summary, fold } = await sheet(cut(), false);
    expect(fold("Вход").open).toBe(false);
    expect(summary("Вход")).toMatch(/^ВходВзять: НВ4 1,5 красный — 21,6\sм$/);
    fold("Вход").open = true; fireEvent(fold("Вход"), new Event("toggle"));
    expect(summary("Вход")).toBe("Вход");
    cleanup();
    const several = await sheet(cut({ components: [1, 2, 3, 4, 5].map((n) => ({ art: `ART-${n}`, norm: "1", unit: "Шт." })) }));
    expect(several.summary("Вход")).toMatch(/^Вход5\sпозиций$/);
  });

  it("ПФ помечен и назван целиком, рядом — с какой операции; пустая ячейка ГРН — «—», колонок без значений нет", async () => {
    const { container } = await sheet(cut({ semis: [{ name: "Провод 300 мм, обжатый терминал T-1", norm: "100", unit: "Шт.", source: "операция 03" }],
      components: [{ art: "ART-1", name: "Корпус", norm: "100", unit: "Шт.", grn: "PPM.26.900001 · 1, PPM.26.900002" }, { art: "ART-2", name: "ART-2", kd: "ART-9", norm: "", unit: "Шт." }] }));
    const table = screen.getByRole("table", { name: "Что взять" });
    expect(heads(table)).toEqual(["Что взять", "Наименование", "Аналог вместо", "ГРН", "Сколько", "Откуда"]);
    const semi = container.querySelector(".etk-pick-semi")!;
    expect(cells(semi)).toEqual(["ПФ Провод 300 мм, обжатый терминал T-1", "100 шт", "операция 03"]);
    expect(semi.querySelector("td")).toHaveAttribute("colspan", "4");
    const [, , first, second] = within(table).getAllByRole("row");
    expect([...first.querySelectorAll(".etk-pick-grn > span")].map((item) => item.textContent)).toEqual(["PPM.26.900001 · 1", "PPM.26.900002"]);
    expect(cells(second)).toEqual(["ART-2", "—", "ART-9", "—", "—", "со склада по комплектации"]);
  });

  it("телефон: источник, общий для соседних строк, стоит один раз — подписью над первой; свой источник остаётся в строке", async () => {
    const { container } = await sheet(cut({ components: ["REQ.1", "REQ.1", "REQ.2"].map((kit_request, n) => ({ art: `ART-${n}`, norm: "1", unit: "Шт.", kit_request })) }));
    const rows = [...container.querySelectorAll<HTMLElement>(".etk-pick tbody tr")];
    expect(rows.map((row) => row.dataset.source ?? "")).toEqual(["со склада по комплектации REQ.1", "", ""]);
    expect(rows.map((row) => Boolean(row.querySelector(".etk-pick-same")))).toEqual([true, true, false]);
    expect(rows.map((row) => row.querySelector(".etk-pick-from")!.textContent)).toEqual(["со склада по комплектации REQ.1", "со склада по комплектации REQ.1", "со склада по комплектации REQ.2"]);
  });

  it("строка, записанная до ГРН и заявок (только артикул и норма), читается", async () => {
    await sheet(cut({ components: [{ art: "ПВАМ 1,5 белый", name: "ПВАМ 1,5 белый", norm: "70", unit: "М." }], semis: undefined }));
    expect(heads(screen.getByRole("table", { name: "Что взять" }))).toEqual(["Что взять", "Сколько", "Откуда"]);
  });
});

describe("«Оснастка»", () => {
  const sections = (container: HTMLElement) => [...container.querySelectorAll(".etk-st-tools .tr-sec")].map((item) => plain(item.textContent));

  it("три раздела; пустой — одним словом «нет»; оборудование названо один раз — в списке раскрытого блока", async () => {
    const { container, summary } = await sheet(cut());
    expect(sections(container)).toEqual(["Инструмент1Линейка металлическая ГОСТ 427-752Штангенциркуль ШЦ-I ГОСТ 166-893Лупа ГОСТ 25706-83, 4×–10×", "Оборудование1EW-05F+M — Автомат мерной резки проводовОБ.915", "Расходникинет"]);
    expect(container.querySelectorAll(".tr-sec-none")).toHaveLength(1);
    expect(summary("Оснастка")).toBe("Оснастка");
    cleanup();
    window.localStorage.clear();
    const closed = await sheet(cut(), false);
    expect(closed.fold("Оснастка").open).toBe(false);
    expect(closed.summary("Оснастка")).toBe("ОснасткаEW-05F+M — Автомат мерной резки проводовОБ.915");
  });

  it("код аппликатора сравнивается целиком («A1» — не «A14»); норма расхода не округляется", async () => {
    const operation = { position: 1, code: "PRS", type: "prsTerm", title: "Обжим", components: [], semis: [], fields: { crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4", applicator: "A1", crimpHeight: "0,9", pullForce: "40", strip: "3" }] },
      card: { name: "Обжим", steps: [], tooling: [tool("Оборудование", "1", "Аппликатор A14"), tool("Расходники", "1", "Флюс", { norm: "0,0004", unit: "кг" })] } };
    expect(sections((await sheet(operation)).container).slice(1)).toEqual(["Оборудование1Аппликатор A142Аппликатор A1", "Расходники1Флюс0,0004 кг"]);
    cleanup();
    (operation.card.tooling[0] as Row).name = "Аппликатор A1 | сменный";
    expect(sections((await sheet(operation)).container)[1]).toBe("Оборудование1Аппликатор A1 — сменный");
  });

  it("аппликатор из свёрнутой строки есть и в списке; его нет в карте — «нет в карте»", async () => {
    const crimp = (applicator: string) => ({ position: 1, code: "PRS", type: "prsTerm", title: "Обжим", components: [], semis: [],
      fields: { crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4 0,5", applicator, crimpHeight: "0,9", pullForce: "40", strip: "3" }] },
      card: { name: "Обжим", steps: [], tooling: [tool("Оборудование", "1", "Пресс ручной", { inventory_number: "ОБ.999" }), tool("Расходники", "1", "Смазка", { norm: "0,02", unit: "кг" })] } });
    const { container } = await sheet(crimp("A14"));
    expect(sections(container).slice(1)).toEqual(["Оборудование1Пресс ручнойОБ.9992Аппликатор A14", "Расходники1Смазка0,02 кг"]);
    cleanup();
    expect(sections((await sheet(crimp(""))).container)[1]).toBe("Оборудование1Пресс ручнойОБ.9992Аппликатор — нет в карте");
  });

  it("пайка: жало и температура — обязательные строки, даже когда инструмента в карте нет", async () => {
    const solder = { position: 1, code: "SDR_CONN", type: "solderConn", title: "Пайка разъёма", components: [], semis: [], fields: {},
      card: { name: "Пайка разъёма", tooling: [], steps: [step(1, "Операция", "Припаять провод: клиновидное жало, t° 320–350 °C", "(+/-) 10 °C")] } };
    const { container } = await sheet(solder);
    const mode = screen.getByLabelText("Режим пайки");
    expect(mode).toHaveTextContent("Жало: Клиновидное, 2,4–3,2 мм");
    expect(mode).toHaveTextContent("Температура жала: 320–350 °C");
    expect(sections(container)).toEqual(["Инструментнет", "Оборудованиенет", "Расходникинет"]);
  });
});

describe("«Проверить»: одна проверка — одна строка со своей нормой", () => {
  it("концы разведены, повтор в ходе партии назван своими словами, «Длина отрезка» резки получает длину реза, номера — шагов карты", async () => {
    const { container } = await sheet(cut());
    const rows = [...container.querySelectorAll(".etk-st-checks tbody tr")].map((row) => [row.querySelector(".etk-st-step")!.textContent, row.querySelector("th")!.textContent, row.querySelector("td:last-child")!.textContent, row.className]);
    expect(rows).toEqual([
      ["5", "Проверить с лупой зачищенные концы и изоляцию пробных образцов: распушение жилы и подрезка проволочек не допускаются", "ГОСТ 23592-96, п. 4.2.2ГОСТ 23587-96, п. 5.5", ""],
      ["6", "КонтрольДлина реза", "216 ±3 мм", "etk-st-measure"],
      ["7", "КонтрольЗачистка конца А", "4 ±1 мм", "etk-st-measure"],
      ["7", "КонтрольЗачистка конца В", "6 ±1 мм", "etk-st-measure"],
      ["9", "КонтрольКонтролировать исполнителем длину, зачисткучерез каждые 50 шт., после замены бухты и после регулировки ножей", "длина реза 216 ±3 ммзачистка А 4 ±1 мм, В 6 ±1 мм", "etk-st-measure"],
    ]);
  });

  const screenOf = (steps: Row[], over: Row = {}) => etkSheetCheckRows({ ...cut(over), card: { ...(cut().card as Row), steps } });
  const checks = (steps: Row[], over: Row = {}) => screenOf(steps, over).map((row) => [row.what, row.norm]);
  const strip = (value: Row) => ({ fields: { ...(cut().fields as Row), strip: value } });

  it("концы собираются по всему шагу: «зачистки стороны А и длину зачистки и лужения стороны В» — обе строки (713К.4, шаг 8)", () => {
    const text = "ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить общую длину отрезков линейкой. Измерить длину зачистки стороны А и длину зачистки и лужения стороны В штангенциркулем.";
    expect(checks([step(8, "Контроль", text, "IPC/WHMA-A-620F (Раздел 3)")], strip({ a: true, b: true, lenA: "5", lenB: "3" }))).toEqual([["Длина реза", "216 ±3 мм"], ["Зачистка конца А", "5 мм"], ["Зачистка конца В", "3 мм"]]);
    for (const both of ["Проверить длину зачистки стороны А (под пайку) и стороны В штангенциркулем.", "Измерить длину зачистки стороны А (3 мм) и В.", "Измерить длину зачистки стороны А, у второй — так же.",
      "Проверить длину зачистки концов; со стороны А — без подреза."]) {
      expect(checks([step(1, "Контроль", both)]).map(([what]) => what), both).toEqual(["Зачистка конца А", "Зачистка конца В"]);
    }
  });

  it("шаг про один конец берёт только его норму; у конца нет числа — пробел карты, а не норма другого конца", () => {
    const onlyB = step(1, "Контроль", "Проверить длину зачистки стороны В штангенциркулем.", "по КД");
    expect(checks([onlyB])).toEqual([["Зачистка конца В", "6 мм"]]);
    const noB = strip({ a: true, b: true, lenA: "4", lenB: "" });
    expect(checks([onlyB], noB)).toEqual([["Зачистка конца В", ""]]);
    expect(checks([CUT_STEPS[6]], noB)).toEqual([["Зачистка конца А", "4 мм"], ["Зачистка конца В", ""]]);
    expect(screenOf([CUT_STEPS[8]], noB)[0]).toMatchObject({ norm: "длина реза 216 ±3 мм; зачистка А 4 мм", gaps: ["зачистка конца В"] });
    const optional = step(1, "Контроль", "Проверить длину зачистки стороны В штангенциркулем (если сторона В зачищается).", "по КД");
    expect(checks([optional])).toEqual([["Зачистка конца В", "6 мм"]]);
    expect(checks([optional], strip({ a: true, b: false, lenA: "4", lenB: "" }))).toEqual([["Проверить длину зачистки стороны В штангенциркулем (если сторона В зачищается)", "конец В не зачищается"]]);
  });

  it("равные длины — одной строкой; допуск «±» шага — к каждой длине; буква конца — документа", () => {
    expect(checks([CUT_STEPS[6]], strip({ a: true, b: true, lenA: "5", lenB: "5" }))).toEqual([["Зачистка концов А и В", "5 мм"]]);
    expect(checks([step(1, "Контроль", "Измерить длину зачистки.", "±0,5 мм")])).toEqual([["Зачистка конца А", "4 ±0,5 мм"], ["Зачистка конца В", "6 ±0,5 мм"]]);
    expect(checks([CUT_STEPS[6]], { endLetters: "АБ" }).map(([what]) => what)).toEqual(["Зачистка конца А", "Зачистка конца Б"]);
  });

  describe("кабель в оболочке: у каждой длины своё имя", () => {
    const cable = (over: Row, steps: Row[]) => ({ ...cut(), ...over, card: { ...(cut().card as Row), steps } });
    const measure = step(3, "Контроль", "Измерить штангенциркулем длину снятия оболочки, длину экрана и длину зачистки жил пробных образцов.", "L разделки — по КД (эскиз операции)");
    const rows = (operation: Row) => etkSheetCheckRows(operation).map((row) => [row.what, row.norm]);
    const byHand = { type: "stripCable", code: "STRIP_CABLE" };

    it("ручная разделка: оболочка и жилы — разными строками; мм только у жил", () => {
      expect(rows(cable({ ...byHand, fields: { strip: { a: true, b: true, lenA: "20", lenB: "25", coreA: "3,5", coreB: "3–4" } } }, [measure]))).toEqual([
        ["Снятие оболочки конца А", "20 мм"], ["Снятие оболочки конца В", "25 мм"], ["Зачистка жил конца А", "3,5 мм"], ["Зачистка жил конца В", "3–4 мм"]]);
      // Оболочку снимает другая операция — её длины здесь и не ждут; длины жил карта не несёт — пробел, а не длина оболочки.
      expect(rows(cable({ ...byHand, fields: { strip: { a: true, b: false, lenA: "", lenB: "", coreA: "4" } } }, [measure]))).toEqual([["Зачистка жил конца А", "4 мм"]]);
      expect(rows(cable({ ...byHand, fields: { strip: { a: true, b: false, lenA: "20", lenB: "" } } }, [measure]))).toEqual([["Снятие оболочки конца А", "20 мм"], ["Зачистка жил", ""]]);
    });

    it("резка кабеля и её повтор: «зачистку» не назвать длиной оболочки", () => {
      const strip = { a: true, b: true, lenA: "20", lenB: "25", coreA: "3", coreB: "" };
      const operation = cable({ code: "CUT_CABLE+2strip", type: "cutWireStrip", fields: { ...(cut().fields as Row), strip } }, [CUT_STEPS[6], CUT_STEPS[8]]);
      expect(etkSheetCheckRows(operation).map((row) => [row.number, row.what, row.norm, row.gaps ?? []])).toEqual([
        ["7", "Снятие оболочки конца А", "20 мм", []], ["7", "Снятие оболочки конца В", "25 мм", []], ["7", "Зачистка жил конца А", "3 мм", []], ["7", "Зачистка жил конца В", "", []],
        ["9", "Контролировать исполнителем длину, зачистку", "длина реза 216 ±3 мм; снятие оболочки А 20 мм, В 25 мм; зачистка жил А 3 мм", ["зачистка жил конца В"]]]);
      // Ротор снимает только оболочку (жилы — своей операцией): карта CUT_COAX без длин жил.
      expect(rows(cable({ code: "CUT_COAX+2strip", type: "cutWireStrip", fields: { ...(cut().fields as Row), strip: { a: true, b: true, lenA: "15", lenB: "10" } } }, [CUT_STEPS[6]]))).toEqual([
        ["Снятие оболочки конца А", "15 мм"], ["Снятие оболочки конца В", "10 мм"]]);
    });

    it("карта, собранная с 12.12: длины уже стоят в допуске шага — одна строка со словами шага и всеми нормами под своими именами", () => {
      const built = step(4, "Контроль", "Измерить штангенциркулем длину снятия оболочки, длину экрана и длину зачистки жил пробных образцов.", "L разделки — 20 мм (эскиз операции)");
      expect(rows(cable({ ...byHand, fields: { strip: { a: true, b: false, lenA: "20", lenB: "", coreA: "3,5" } } }, [built]))).toEqual([
        ["Измерить штангенциркулем длину снятия оболочки, длину экрана и длину зачистки жил пробных образцов", "L разделки — 20 мм (эскиз операции); снятие оболочки А 20 мм; зачистка жил А 3,5 мм"]]);
    });

    it("чипы и числа листа: «Разделка оболочки» без допуска по умолчанию, жилы — с ним", () => {
      const operation = cable({ code: "CUT_CABLE+1strip", type: "cutWireStrip", fields: { ...(cut().fields as Row), strip: { a: true, b: false, lenA: "20", lenB: "", coreA: "3" } } }, []);
      expect(etkStationNumbers(operation).rows.slice(0, 2).map((row) => [row.what, row.value])).toEqual([["Разделка оболочки", "20 мм"], ["Зачистка жил", "3 мм"]]);
      expect(etkShortSteps(operation).steps.map((item) => item.text)).toEqual(expect.arrayContaining(["Снять оболочку с конца А на 20 мм", "Зачистить жилы конца А на 3 мм"]));
    });

    it("допуск другого вида («срез экрана … 10–40 мм») не становится длиной зачистки", () => {
      const shield = step(4, "Контроль", "Измерить штангенциркулем длину снятия оболочки, расстояние от среза экрана до торца изоляции жил и длину зачистки жил пробных образцов.", "срез экрана — 10–40 мм");
      const [row] = etkSheetCheckRows(cable({ type: "stripCable", code: "STRIP_CABLE_sheld", fields: { strip: { a: true, b: false, lenA: "20", lenB: "", coreA: "3" } } }, [shield]));
      expect(row.what).toMatch(/^Измерить штангенциркулем длину снятия оболочки/);
      expect(row.norm).toContain("10–40 мм");
      expect(row.norm).toContain("снятие оболочки А 20 мм; зачистка жил А 3 мм");
    });
  });

  describe("допуск ±1 мм — только простому концу, о котором карта молчит", () => {
    const wire = (length: number, name = "НВ4 0,5 красный") => ({ name, art: name, length, qty: 1 });
    const cutting = (over: Row = {}): Row => ({ ...cut(), type: "cutWireStrip", card: { ...(cut().card as Row), steps: [CUT_STEPS[6]] },
      fields: { ...(cut().fields as Row), wires: [wire(216)], strip: { a: true, b: true, lenA: "2,5", lenB: "2,5" } }, ...over });
    const press = (over: Row = {}, entry: Row = {}): Row => ({ position: 2, type: "prsTerm", code: "PRS_TERMINAL_auto", side: "A", card: { steps: [] },
      fields: { wires: [wire(216)], crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4 0,5", crimpHeight: "0,9", pullForce: "40", strip: "", ...entry }] }, ...over });
    const strips = (operation: Row, others: Row[] = [], config: Row = {}) =>
      etkSheetCheckRows(withStripFacts(operation, { operations: [operation, ...others], build_config: config })).map((row) => [row.what, row.norm]);
    const BOTH = [["Зачистка концов А и В", "2,5 ±1 мм"]], BARE = [["Зачистка концов А и В", "2,5 мм"]], ONLY_B = [["Зачистка конца А", "2,5 мм"], ["Зачистка конца В", "2,5 ±1 мм"]];
    const says = (steps: Row[], defects = ""): Row => cutting({ card: { ...(cut().card as Row), defects, steps: [...steps, CUT_STEPS[6]] } });

    it("конец обжимают позже по маршруту: у него число карты, у свободного с той же длиной — ±1 мм; чипы, числа и печать — так же", () => {
      const operation = cutting(), document = { operations: [operation, press()] }, known = withStripFacts(operation, document);
      expect(strips(operation, [press()])).toEqual(ONLY_B);
      expect(etkHeadChips(known).flatMap((group) => group.chips.filter((chip) => chip.label === "зачистка").map((chip) => [group.end, chip.value]))).toEqual([["А", "2,5 мм"], ["В", "2,5 ±1 мм"]]);
      const printed = etkStationDocumentHtml("ТК", card(...document.operations)).split('<section class="op">')[1].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
      expect(printed).toContain("Зачистка А 2,5 мм Зачистка В 2,5 ±1 мм");
      expect(printed).toContain("Зачистка конца А Штангенциркуль ШЦ-I ГОСТ 166-89 2,5 мм");
    });

    it("своя операция обжимает или лудит конец — у него число карты", () => {
      expect(strips(cutting({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "A" }))).toEqual(ONLY_B);
      expect(strips(cutting({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp+tin", side: "A" }))).toEqual(BARE);
      expect(strips(cutting({ type: "cutWireCrimp", code: "CUT_WIRE+2crimp" }))).toEqual(BARE);
      expect(strips(cutting({ code: "CUT_WIRE+2strip+tin" }))).toEqual([["Зачистка конца А", "2,5 ±1 мм"], ["Зачистка конца В", "2,5 мм"]]);
    });

    it("маршрут: другой провод — не наш; провода обжима не названы, не нашлись или сборка по схеме — допуска нет; без карты — тоже", () => {
      const other = { ...cutting(), position: 3, fields: { ...(cutting().fields as Row), wires: [wire(400)] } };
      expect(strips(cutting())).toEqual(BOTH);
      expect(strips(cutting(), [other, press({ fields: { wires: [wire(400)] } })])).toEqual(BOTH);
      expect(strips(cutting(), [press({ fields: { wires: [wire(400)] } })])).toEqual(ONLY_B); // длины 400 среди резок нет — по названию это может быть он
      expect(strips(cutting(), [press({ fields: { wires: [wire(216, "ПВС 3×1")] } })])).toEqual(ONLY_B);
      expect(strips(cutting(), [press({ side: "B", fields: {} })])).toEqual([["Зачистка конца А", "2,5 ±1 мм"], ["Зачистка конца В", "2,5 мм"]]);
      expect(strips(cutting(), [press()], { tab: "complex" })).toEqual(BARE);
      expect(etkSheetCheckRows(cutting()).map((row) => [row.what, row.norm])).toEqual(BARE);
      expect(etkSheetCheckRows(withStripFacts(cutting(), { operations: [] })).map((row) => [row.what, row.norm])).toEqual(BARE);
    });

    it("свой диапазон или допуск карты — в поле, шаге или дефектах — сильнее; названный прямо диапазон конца и есть норма", () => {
      expect(strips(cutting({ fields: { ...(cutting().fields as Row), strip: { a: true, b: true, lenA: "3–4", lenB: "3,2 ±0,2" } } }))).toEqual([["Зачистка конца А", "3–4 мм"], ["Зачистка конца В", "3,2 ±0,2 мм"]]);
      expect(strips(says([step(2, "Операция", "Ввести длину зачистки стороны А и стороны В (под лужение, 2–3 мм).", "Сторона В: 2–3 мм")]))).toEqual([["Зачистка конца А", "2,5 ±1 мм"], ["Зачистка конца В", "2–3 мм"]]);
      expect(strips(says([step(2, "Операция", "Задать длину зачистки.", "L зачистки — 2,0 - 3,0 мм")]))).toEqual([["Зачистка концов А и В", "2,0–3,0 мм"]]);
      expect(strips(says([step(5, "Операция", "Погрузить конец на длину зачистки, оставить зазор.", "Время: ≤ 2,0 сек\n\nЗазор: 0,5 - 1,5 мм")]))).toEqual(BOTH);
      // Не прямо или противоречиво — число карты: ни допуска, ни диапазона.
      expect(strips(says([], "Длина зачистки вне допуска: зачищенный конец длиннее 3 мм."))).toEqual(BARE);
      expect(strips(says([step(2, "Операция", "Задать длину зачистки.", "Сторона В: 2–3 мм"), step(3, "Операция", "Задать длину зачистки.", "Сторона В: 3–4 мм")]))).toEqual([["Зачистка конца А", "2,5 ±1 мм"], ["Зачистка конца В", "2,5 мм"]]);
      // «Вылет жил» — мера обжима другого конца, а допуск тестового реза — длины реза: о зачистке карта молчит.
      expect(strips(says([], "Чрезмерный вылет жил. Допустимый вылет: от 0,10 до 0,50 мм."))).toEqual(BOTH);
      expect(strips(says([CUT_STEPS[3]]))).toEqual(BOTH);
    });

    it("допуск шага: «±0,5 мм» — к числу, свой допуск поля сильнее; слова сборщика «L зачистки — 5 мм» — строка как была", () => {
      const measure = (tolerance: string, strip: Row = {}) => strips(cutting({ card: { ...(cut().card as Row), steps: [step(1, "Контроль", "Измерить длину зачистки.", tolerance)] }, fields: { ...(cutting().fields as Row), strip: { a: true, b: true, lenA: "2,5", lenB: "2,5", ...strip } } }));
      expect(measure("±0,5 мм")).toEqual([["Зачистка концов А и В", "2,5 ±0,5 мм"]]);
      expect(measure("±0,5 мм", { lenB: "3,2 ±0,2" })).toEqual([["Зачистка конца А", "2,5 ±0,5 мм"], ["Зачистка конца В", "3,2 ±0,2 мм"]]);
      expect(measure("L зачистки — 5 мм")).toEqual([["Зачистка", "L зачистки — 5 мм"]]);
      const operation = cutting({ card: { ...(cut().card as Row), steps: [step(1, "Контроль", "Измерить длину зачистки.", "±0,5 мм")] } });
      expect(etkStationNumbers(withStripFacts(operation, { operations: [operation] })).rows[0]).toMatchObject({ what: "Зачистка", value: "2,5 мм" }); // допуск назвал шаг — ±1 не спорит
    });
  });

  it("из двух величин шага число есть у одной — у другой пробел; «зачистку и лужение» повтора называет и лужение", () => {
    const both = step(1, "Контроль", "Измерить общую длину отрезков линейкой. Измерить длину зачистки штангенциркулем.", "IPC/WHMA-A-620F (Раздел 3)");
    expect(checks([both], strip({ a: true, b: true, lenA: "", lenB: "" }))).toEqual([["Длина реза", "216 ±3 мм"], ["Зачистка", ""]]);
    const tinRepeat = step(9, "Контроль", "Контролировать исполнителем длину, зачистку и лужение через каждые 50 шт.", "по КД");
    expect(screenOf([tinRepeat])[0].gaps).toEqual(["лужение"]);
    const tinned = { code: "CUT_WIRE+2strip+tin", type: "cutWireStrip" };
    // Длины лужения в карте нет, а длина зачистки — не она: повтор называет пробел, общая строка шага остаётся прежней.
    expect(screenOf([tinRepeat], tinned)[0]).toMatchObject({ norm: "длина реза 216 ±3 мм; зачистка А 4 мм, В 6 мм", gaps: ["лужение"] });
    const both2 = step(1, "Контроль", "Измерить длину зачистки стороны А и длину лужения стороны В штангенциркулем.", "IPC/WHMA-A-620F (Раздел 3)");
    expect(checks([both2], tinned)).toEqual([["Зачистка, лужение", "А 4 мм, В 6 мм"]]);
  });

  it("повтор: чего в карте нет, названо пробелом; высота обжима стоит при «обжим»; у своего усилия остаётся «≥»", async () => {
    const repeat = (what: string, tolerance = "по КД") => step(9, "Контроль", `Контролировать исполнителем ${what} через каждые 50 шт., после замены бухты.`, tolerance);
    const [noStrip] = screenOf([repeat("длину, зачистку")], strip({ a: true, b: true, lenA: "", lenB: "" }));
    expect(noStrip).toMatchObject({ norm: "длина реза 216 ±3 мм", gaps: ["зачистка"], measured: true });
    const [nothing] = screenOf([repeat("длину, зачистку")], { fields: {} });
    expect(nothing).toMatchObject({ norm: "", gaps: ["длина реза", "зачистка"], measured: false });
    const crimped = { type: "cutWireCrimp", code: "CUT_WIRE+1crimp", fields: { ...(cut().fields as Row), crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4", crimpHeight: "0,9", pullForce: "40", strip: "4" }] } };
    expect(screenOf([repeat("длину, зачистку и обжим", "по КД, ДИ контакта")], crimped)[0]).toMatchObject({ norm: "длина реза 216 ±3 мм; зачистка А 4 мм, В 6 мм; высота обжима 0,9 мм", also: "по КД, ДИ контакта", gaps: [] });
    // Высота есть не у всех проводов: под «обжим» её не подставляем, а названную шагом подписываем проводом, второй провод — пробелом.
    const half = { ...crimped, fields: { ...crimped.fields, crimpEnds: [{ ends: ["A"], art: "T-1", wire: "w", section: "20 AWG", crimpHeight: "1,00" }, { ends: ["A"], art: "T-1", wire: "w", section: "2×22 AWG", crimpHeight: "" }] } };
    expect(screenOf([repeat("длину и обжим")], half)[0].norm).toBe("длина реза 216 ±3 мм");
    expect(screenOf([repeat("высоту обжима")], half)[0]).toMatchObject({ norm: "высота обжима 20 AWG: 1,00 мм", gaps: ["высота обжима 2×22 AWG"] });
    const hex = screenOf([step(1, "Контроль", "Измерить штангенциркулем размер обжатой гильзы по граням (HEX) через каждые 50–100 шт.", "По ДИ разъёма")], crimped)[0];
    expect(hex).toMatchObject({ norm: "По ДИ разъёма", measured: false }); // высота обжима терминала — не её норма
    expect(screenOf([step(1, "Контроль", "Проверить усилие отрыва на разрывной машине через каждые 50 шт.", "40 Н")], crimped)[0].norm).toBe("≥ 40 Н");
    const { container } = await sheet(cut({ fields: {}, card: { ...(cut().card as Row), steps: [repeat("длину, зачистку")] } }));
    expect([...container.querySelectorAll(".etk-st-checks .etk-st-gap")].map((item) => item.textContent)).toEqual(["длина реза — нет в карте", "зачистка — нет в карте"]);
  });

  it("шаг, повторённый слово в слово, — одна строка с двумя номерами; разные слова — разные строки со словами каждого шага", () => {
    const twice = screenOf([CUT_STEPS[6], { ...CUT_STEPS[6], number: "8" }]);
    expect(twice.map((row) => [row.number, row.what, row.norm])).toEqual([["7, 8", "Зачистка конца А", "4 мм"], ["7, 8", "Зачистка конца В", "6 мм"]]);
    const other = screenOf([CUT_STEPS[6], step(8, "Контроль", "Измерить длину зачистки на готовой партии.")]);
    expect(other.map((row) => [row.number, row.what, row.norm, row.rest])).toEqual([
      ["7", "Зачистка конца А", "4 мм", "Проверить длину зачистки сторон А и В штангенциркулем"], ["7", "Зачистка конца В", "6 мм", ""],
      ["8", "Зачистка конца А", "4 мм", "Измерить длину зачистки на готовой партии"], ["8", "Зачистка конца В", "6 мм", ""]]);
  });

  it("две величины одного шага — две строки, каждая со своим прибором", () => {
    const both = screenOf([step(1, "Контроль", "Измерить общую длину отрезков линейкой. Измерить длину зачистки штангенциркулем.", "IPC/WHMA-A-620F (Раздел 3)")]);
    expect(both.map((row) => [row.what, row.tool, row.norm])).toEqual([
      ["Длина реза", "Линейка металлическая ГОСТ 427-75", "216 ±3 мм"],
      ["Зачистка конца А", "Штангенциркуль ШЦ-I ГОСТ 166-89", "4 мм"], ["Зачистка конца В", "Штангенциркуль ШЦ-I ГОСТ 166-89", "6 мм"],
    ]);
  });

  it("карта не меняется; печать листа и экран показывают одни строки", () => {
    const operation = cut(), before = JSON.stringify(operation);
    etkSheetCheckRows(operation); etkCardLines(operation);
    expect(JSON.stringify(operation)).toBe(before);
    expect(etkCheckRows(operation).map((row) => [row.what, row.norm]).slice(1)).toEqual([["Длина отрезка", ""], ["Зачистка", "А 4 мм, В 6 мм"], ["Зачистка", "А 4 мм, В 6 мм"]]);
    // Печать листа — те же строки, что на экране.
    const printed = etkStationDocumentHtml("ТК", card(operation)).split("<h2>Проверить</h2>")[1].split("</section>")[0].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
    for (const row of etkSheetCheckRows(withStripFacts(operation, { operations: [operation] }))) { expect(printed).toContain(row.what); expect(printed).toContain(row.norm); expect(printed).toContain(row.rest); }
    expect(printed).not.toContain("нет в карте");
  });
});

/* Экран не показывает меньше карты: каждая норма, которую `etkCheckRows` даёт шагу (её печатает лист), стоит на экране в строке этого же
   шага; строка «Контроль» без нормы — только пробел «нет в карте». */
describe("ни одна норма не теряется", () => {
  const letterIn = (text: string, letter: string) => new RegExp(`(?<![\\p{L}\\d])[${letter === "А" ? "АA" : "ВБB"}](?![\\p{L}\\d])`, "u").test(text);
  /** «216 ±3 мм; А 4 мм, В 6 мм» → величины с буквой конца, где она есть. */
  const atoms = (norm: string) => norm.split(/;\s+/).map((part) => part.replace(/^(?:снятие оболочки|зачистка жил|оболочка \(L3\)|оплётка \(L2\)|диэлектрик \(L1\))\s+/, "")).flatMap((part) => part.split(/,\s+(?=[АВБ](?:\sи\s[АВБ])?(?:\s\([^)]*\))?\s\d)/)).filter(Boolean)
    .flatMap((part) => { const end = part.match(/^([АВБ])(?:\sи\s([АВБ]))?(?:\s\([^)]*\))?\s(\d.*)$/); return end ? [end[1], end[2]].filter(Boolean).map((letter) => ({ end: letter, value: end[3] })) : [{ end: "", value: part }]; });
  function lost(operation: Row): string[] {
    const steps = ((operation.card as Row).steps as Row[]).map((item, index) => ({ item, number: String(item.number || index + 1) })).filter(({ item }) => item.kind === "Контроль");
    const screenRows = etkSheetCheckRows(operation), out: string[] = [];
    screenRows.filter((row) => row.measured && !row.norm.trim()).forEach((row) => out.push(`контроль без нормы: ${row.what}`));
    etkCheckRows(operation).forEach((row, index) => {
      const { item, number } = steps[index], text = String(item.text), own = screenRows.filter((other) => other.number.split(", ").includes(number));
      if (!own.length) out.push(`нет строк шага ${number}: ${text}`);
      atoms(row.norm).forEach(({ end, value }) => {
        const shown = own.some((other) => { const all = `${other.what} ${other.norm} ${other.also ?? ""}`; return (all.includes(value) || all.includes(value.replace(/^(\d+(?:[.,]\d+)?) мм$/, "$1 ±1 мм"))) && (!end || letterIn(all, end)); });
        // Единственное исключение: каждая «зачистка» шага стоит при другом конце («зачистки стороны В») — норма этого конца ему чужая.
        const strips = text.match(/зачистк/gi)?.length ?? 0, bound = [...text.matchAll(/зачистк[а-яё]*(?:\s+и\s+лужени[а-яё]*)?\s+(?:сторон|конц)[а-яё]*\s+([АВБ])(?![\p{L}\d])/gu)].map((item) => item[1]);
        const foreign = Boolean(end) && strips > 0 && bound.length === strips && !letterIn(text, end) && !bound.includes(end);
        if (!shown && !foreign) out.push(`${number}: ${text} — потеряно «${end} ${value}», на экране: ${own.map((other) => `${other.what} · ${other.norm}`).join(" | ")}`);
      });
      // Пробел карты, который видел прежний экран, остаётся пробелом или получает число.
      if (etkCheckNorm(row).gap && !own.some((other) => other.norm || other.gaps?.length || etkCheckNorm(other).gap)) out.push(`${number}: пробел пропал — ${text}`);
    });
    // Норма разделённой строки — число, диапазон или число с допуском, а не обрывок слов карты.
    screenRows.filter((row) => /^(?:Зачистка(?: жил)?|Снятие оболочки) кон/.test(row.what) && row.norm)
      .forEach((row) => { if (!/^\d+(?:[.,]\d+)?(?:\s*[–-]\s*\d+(?:[.,]\d+)?|\s*±\s*\d+(?:[.,]\d+)?)?\s*мм$/.test(row.norm)) out.push(`не норма: ${row.what} · ${row.norm}`); });
    return out;
  }

  it.each(Object.entries(etkRefDocs()))("собранная карта %s: все нормы каждого шага на экране", (_name, doc) => {
    ((doc.operations ?? []) as Row[]).filter((operation) => Array.isArray((operation.card as Row | undefined)?.steps)).forEach((operation) => { expect(lost(operation)).toEqual([]); expect(lost(withStripFacts(operation, doc)).filter((line) => !/потеряно «[АВБ] 3 мм».*2–3 мм/.test(line))).toEqual([]); });
  });

  it.each(["713К.4", "ds1071"])("печать %s: каждая норма каждой операции — в напечатанном листе", (name) => {
    const doc = etkRefDocs()[name], operations = doc.operations as Row[];
    const pages = etkStationDocumentHtml("ТК", { ...card(), document: doc } as unknown as ProjectTechcard).split('<section class="op">').slice(1).map((page) => page.replace(/<svg[\s\S]*?<\/svg>/g, "").replace(/<[^>]+>/g, " ").replace(/&gt;/g, ">").replace(/&lt;/g, "<").replace(/&quot;/g, '"').replace(/\s+/g, " "));
    expect(pages).toHaveLength(operations.length);
    operations.forEach((operation, index) => {
      for (const row of etkSheetCheckRows(withStripFacts(operation, doc))) for (const text of [row.what, ...row.norm.split("; "), row.rest]) expect(pages[index], `${name}, операция ${index + 1}`).toContain(text.replace(/\s+/g, " ").trim());
      for (const row of etkCheckRows(operation)) for (const { end, value } of atoms(row.norm)) if (!(name === "713К.4" && index === 2 && end === "В")) expect([value, value.replace(/^(\d+(?:[.,]\d+)?) мм$/, "$1 ±1 мм")].some((text) => pages[index].includes(text.replace(/\s+/g, " "))), `${name}, операция ${index + 1}: ${end} ${value}`).toBe(true);
    });
  });

  it("713К.4, резка с лужением: у лужёного конца — «2–3 мм» карты, как в «Печати комплекта», у конца А под сросток — ±1 мм", () => {
    const doc = etkRefDocs()["713К.4"], operation = (doc.operations as Row[])[2];
    expect(etkSheetCheckRows(withStripFacts(operation, doc)).filter((row) => row.number === "8").map((row) => [row.what, row.norm])).toEqual([["Длина реза", "60 ±3 мм"], ["Зачистка конца А", "5 ±1 мм"], ["Зачистка конца В", "2–3 мм"]]);
  });

  const crimpEnds = [{ ends: ["A"], art: "T-1", wire: "НВ4 0,5", section: "0,5 мм²", crimpHeight: "0,9", pullForce: "40", strip: "4" }, { ends: ["B"], art: "T-2", wire: "НВ4 0,5", section: "0,35 мм²", crimpHeight: "0,8", pullForce: "30", strip: "6" }];
  const base = cut().fields as Row;
  const shapes: Array<[string, Row]> = [
    ["резка, оба конца", cut()], ["резка, буквы А и Б", cut({ endLetters: "АБ" })],
    ["резка, конец В не зачищен", cut({ fields: { ...base, strip: { a: true, b: false, lenA: "4", lenB: "" } } })],
    ["резка, у конца В нет длины", cut({ fields: { ...base, strip: { a: true, b: true, lenA: "4", lenB: "" } } })], ["резка, длины зачистки нет", cut({ fields: { ...base, strip: { a: true, b: true, lenA: "", lenB: "" } } })], ["резка без чисел", cut({ fields: {} })],
    ["обжим двух концов", cut({ type: "prsTerm", code: "PRS", fields: { crimpEnds } })], ["резка с обжимом", cut({ type: "cutWireCrimp", fields: { ...base, crimpEnds } })],
    ["резка, конец А обжат следующей операцией", { ...cut(), stripFacts: { A: { norm: "", plain: false }, B: { norm: "", plain: true } } }], ["лужение конца В", cut({ type: "cutWireStrip", code: "CUT_WIRE+2strip+tin" })],
    ["кабель, снята только оболочка", cut({ type: "cutWireStrip", code: "CUT_CABLE+2strip" })],
    ["кабель в оболочке", cut({ type: "stripCable", code: "STRIP_CABLE", fields: { strip: { a: true, b: true, lenA: "20", lenB: "25", coreA: "3", coreB: "3" } } })],
  ];
  const EXTRA = [["Проверить длину зачистки концов; со стороны А — без подреза.", "по КД"]];
  it.each(shapes)("%s: шаги «Контроль» шаблонов цеха, до и после подстановки длин сборщиком", (_name, operation) => {
    const found = [...(controlSteps as string[][]), ...EXTRA].flatMap(([text, tolerance]) => lost({ ...operation, card: { ...(operation.card as Row), steps: [step(1, "Контроль", text, tolerance)] } }));
    expect(found).toEqual([]);
  });
});

describe("«Текст карты»: номера карты без пропусков, допуск — в своём шаге", () => {
  it("шаги «Контроль» стоят ссылкой на своих местах; в заголовке — сколько шагов перечислено", async () => {
    const { container, summary } = await sheet(cut());
    const lines = [...container.querySelectorAll(".etk-st-card-steps li")].map((item) => [item.children[0].textContent, item.children[1].textContent]);
    expect(lines.map(([number]) => number)).toEqual(["1", "2", "3", "4", "5–7", "8", "9", "10"]);
    expect(lines[3][1]).toBe("Отрезать и зачистить 2–3 пробных образца (тестовый рез). допуск ±3 мм");
    expect(lines[4][1]).toBe("проверка — см. «Проверить»");
    expect(lines.some(([, text]) => /^\s*(?:допуск\s*)?±/.test(text ?? ""))).toBe(false);
    expect(summary("Текст карты")).toMatch(/^Текст карты 10\sшагов, из них 4 — в «Проверить»$/);
  });

  it("карта без номеров шагов и без контроля — номера по порядку, ссылок нет", () => {
    const operation = cut({ card: { steps: [{ kind: "Операция", text: "Первый" }, { kind: "Операция", text: "Второй" }] } });
    expect(etkCardLines(operation)).toEqual({ steps: 2, lifted: 0, lines: [
      { number: "1", text: "Первый", tolerance: "", lifted: false }, { number: "2", text: "Второй", tolerance: "", lifted: false }] });
  });
});
