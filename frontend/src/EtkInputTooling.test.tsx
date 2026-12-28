import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkCardLines, etkCheckRows, etkScreenCheckRows } from "./etkSheetModel";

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
  it("концы разведены, повтор в ходе партии назван своими словами, «Длина отрезка» резки получает длину реза", async () => {
    const { container } = await sheet(cut());
    const rows = [...container.querySelectorAll(".etk-st-checks tbody tr")].map((row) => [row.querySelector("th")!.textContent, row.querySelector("td:last-child")!.textContent, row.className]);
    expect(rows).toEqual([
      ["Проверить с лупой зачищенные концы и изоляцию пробных образцов: распушение жилы и подрезка проволочек не допускаются", "ГОСТ 23592-96, п. 4.2.2ГОСТ 23587-96, п. 5.5", ""],
      ["КонтрольДлина реза", "216 ±3 мм", "etk-st-measure"],
      ["КонтрольЗачистка конца А", "4 мм", "etk-st-measure"],
      ["КонтрольЗачистка конца В", "6 мм", "etk-st-measure"],
      ["КонтрольКонтролировать исполнителем длину, зачисткучерез каждые 50 шт., после замены бухты и после регулировки ножей", "длина реза 216 ±3 ммзачистка А 4 мм, В 6 мм", "etk-st-measure"],
    ]);
    // Ни одной строки «Контроль» без нормы и ни одной пары одинаковых строк.
    expect(new Set(rows.map((row) => row.join("|"))).size).toBe(rows.length);
  });

  const checks = (steps: Row[], over: Row = {}) => etkScreenCheckRows({ ...cut(over), card: { ...(cut().card as Row), steps } }).map((row) => [row.what, row.norm]);

  it("шаг про один конец берёт только его норму; равные длины — одной строкой; допуск «±» шага — к каждой длине", () => {
    expect(checks([step(1, "Контроль", "Проверить длину зачистки стороны В штангенциркулем.", "по КД")])).toEqual([["Зачистка конца В", "6 мм"]]);
    const equal = { fields: { ...(cut().fields as Row), strip: { a: true, b: true, lenA: "5", lenB: "5" } } };
    expect(checks([CUT_STEPS[6]], equal)).toEqual([["Зачистка концов А и В", "5 мм"]]);
    expect(checks([step(1, "Контроль", "Измерить длину зачистки.", "±0,5 мм")])).toEqual([["Зачистка конца А", "4 ±0,5 мм"], ["Зачистка конца В", "6 ±0,5 мм"]]);
    expect(checks([CUT_STEPS[6]], { endLetters: "АБ" }).map(([what]) => what)).toEqual(["Зачистка конца А", "Зачистка конца Б"]);
  });

  it("один и тот же шаг дважды — одна строка; две величины одного шага — две строки, каждая со своим прибором", () => {
    expect(checks([CUT_STEPS[6], { ...CUT_STEPS[6], number: "8" }])).toEqual([["Зачистка конца А", "4 мм"], ["Зачистка конца В", "6 мм"]]);
    // Другими словами о том же — тоже одна строка, но слова второго шага не пропадают.
    const said = etkScreenCheckRows({ ...cut(), card: { ...(cut().card as Row), steps: [CUT_STEPS[6], step(8, "Контроль", "Измерить длину зачистки на готовой партии.")] } });
    expect(said.map((row) => [row.what, row.rest])).toEqual([["Зачистка конца А", "Измерить длину зачистки на готовой партии"], ["Зачистка конца В", ""]]);
    const both = etkScreenCheckRows({ ...cut(), card: { ...(cut().card as Row), steps: [step(1, "Контроль", "Измерить общую длину отрезков линейкой. Измерить длину зачистки штангенциркулем.", "IPC/WHMA-A-620F (Раздел 3)")] } });
    expect(both.map((row) => [row.what, row.tool, row.norm])).toEqual([
      ["Длина реза", "Линейка металлическая ГОСТ 427-75", "216 ±3 мм"],
      ["Зачистка конца А", "Штангенциркуль ШЦ-I ГОСТ 166-89", "4 мм"], ["Зачистка конца В", "Штангенциркуль ШЦ-I ГОСТ 166-89", "6 мм"],
    ]);
  });

  it("данные и печать не меняются: карта та же, лист печатается по прежним строкам", () => {
    const operation = cut(), before = JSON.stringify(operation);
    etkScreenCheckRows(operation); etkCardLines(operation);
    expect(JSON.stringify(operation)).toBe(before);
    expect(etkCheckRows(operation).map((row) => [row.what, row.norm]).slice(1)).toEqual([["Длина отрезка", ""], ["Зачистка", "А 4 мм, В 6 мм"], ["Зачистка", "А 4 мм, В 6 мм"]]);
    expect(etkStationDocumentHtml("ТК", card(operation))).not.toContain("Зачистка конца");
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
