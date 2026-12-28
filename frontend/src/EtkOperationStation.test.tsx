import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkOperationStation, ETK_GAP, etkMergeEnds, etkStationNumbers, type EtkStationSlots } from "./EtkOperationStation";
import { EtkSheet } from "./ProjectEtk";
import { etkSheetModeKey } from "./etkSheetMode";
import { EtkFigureZoom } from "./EtkFigureZoom";
import fixture from "./fixtures/ds1071OpenEndKb2.json";
import { opsGroup78, opsGroupGap, opsSdrUnknown } from "./etkFigOpsFixtures";

type Row = Record<string, unknown>;

const wireDoc = fixture.document as unknown as Row;
const wireOps = wireDoc.operations as Row[];

/** Все ЭТК-фикстуры репозитория: документ с операциями (сам или в `document`). */
const ETK_FIXTURES = Object.entries(import.meta.glob(["./fixtures/*.json", "./__fixtures__/*.json"], { eager: true, import: "default" }))
  .map(([name, value]) => {
    const own = value as Row;
    const doc = (own && typeof own === "object" && !Array.isArray(own) && own.document && typeof own.document === "object" ? own.document : own) as Row;
    return { name, doc };
  })
  .filter(({ doc }) => doc && !Array.isArray(doc) && Array.isArray(doc.operations) && (doc.operations as unknown[]).length > 0);

const tool = (section: string, name: string, inventory_number = "") => ({ section, name, inventory_number });

/** Операция выдуманного «999К.1 Жгут датчиков ЖД-1» с картой: шаги «Операция» и «Контроль». */
function op(type: string, fields: Row, extra: Row = {}): Row {
  return {
    position: 1, type, code: "", side: "A", connector: "", connector_article: "",
    card: {
      name: "Операция", safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nРаботать в очках.", defects: "",
      steps: [
        { number: "1", kind: "Операция", text: "Выполнить по шапке карты.", tolerance: "" },
        { number: "2", kind: "Контроль", text: "Измерить микрометром высоту опрессовки.", tolerance: "IPC/WHMA-A-620F (Раздел 5)" },
        { number: "3", kind: "Контроль", text: "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: Осмотреть.", tolerance: "Согласно КД" },
      ],
      tooling: [tool("Инструмент", "MK-1 | Микрометр для высоты обжима", "СИ.999"), tool("Оборудование", "Пресс ручной", "ОБ.999")],
    },
    components: [{ art: "T-999-01", name: "Контакт", unit: "Шт.", norm: "100" }],
    result: [{ name: "Готово", norm: "100", unit: "Шт." }],
    times: { operation_seconds: "6", setup_seconds: "120" },
    fields, ...extra,
  };
}

const crimpEnd = (over: Row = {}) => ({ ends: ["A"], art: "T-999-01", section: "0,35 мм²", applicator: "A9", crimpHeight: "0,99–1,10", pullForce: "30", strip: "3", ...over });

function station(operation: Row, document: Row | null = null, allOps: Row[] = [operation], slots?: EtkStationSlots) {
  return render(<EtkOperationStation operation={operation} allOps={allOps} document={document} number={Number(operation.position) || 1} total={allOps.length} slots={slots} />);
}

/** Лужение: карточка «Лужение» в ванне (режим пайки читается по названию и оборудованию карты). */
function tinOp(): Row {
  const operation = op("tin", { wires: [{ name: "НВ4 0,2 красный", art: "НВ4 0,2 красный" }] });
  Object.assign(operation.card as Row, { name: "Лужение", tooling: [tool("Оборудование", "Ванна лужения", "ОБ.100")] });
  return operation;
}

const stepTexts = (container: HTMLElement) => [...container.querySelectorAll(".etk-st-steps li")].map((item) => item.textContent ?? "");

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("короткие шаги по видам операций", () => {
  it("резка: длина реза, зачистка и обжим с числами изделия", () => {
    const { container } = station(wireOps[0], wireDoc, wireOps);
    const steps = stepTexts(container);
    expect(steps).toContain("Задать длину реза 170 ±3 мм");
    expect(steps).toContain("Зачистить конец А на 3,2 мм под контакт");
    expect(steps.some((text) => /^Обжать конец А контактом T-DS1071-SC600/.test(text))).toBe(true);
  });

  it("разделка кабеля: оболочка и жилы", () => {
    const { container } = station(op("stripCable", { strip: { a: true, lenA: "20", coreA: "5" } }));
    expect(stepTexts(container)).toEqual(["Снять оболочку с конца А на 20 мм", "Зачистить жилы конца А на 5 мм"]);
  });

  it("обжим: зачистка и обжим с аппликатором и высотой", () => {
    const { container } = station(op("prsTerm", { crimpEnds: [crimpEnd()] }));
    expect(stepTexts(container)).toEqual([
      "Зачистить конец А на 3 мм под контакт",
      "Обжать конец А контактом T-999-01 (0,35 мм²): аппликатор A9, высота обжима 0,99–1,10 мм",
    ]);
  });

  it("лужение: температура ванны из карты и концы", () => {
    const operation = tinOp();
    (operation.card as { steps: Row[] }).steps.push({ number: "4", kind: "Операция", text: "Нагреть ванну до 260 °C.", tolerance: "" });
    const { container } = station(operation);
    expect(stepTexts(container)[0]).toMatch(/^Нагреть ванну до 260 °C/);
    expect(stepTexts(container)).toContain("Облудить концы: НВ4 0,2 красный");
  });

  it("свивка: пары и шаг", () => {
    const { container } = station(op("twist", { twist: { pitch: "20", count: 2 } }));
    expect(stepTexts(container)).toEqual(["Свить 2 пары с шагом 20 мм"]);
  });

  it("монтаж контактов: число контактов, гнёзда и таблица присоединений", () => {
    const { container } = station(wireOps[1], wireDoc, wireOps);
    expect(stepTexts(container)[0]).toMatch(/^Вставить 3 контакта в колодку I-DS1071-SCB01X3/);
    const table = container.querySelector(".etk-st-pins") as HTMLElement;
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Гнездо", "Цвет", "Провод", "Сечение, мм²"]);
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(table.querySelectorAll(".etk-core-swatch").length).toBe(3);
  });

  it("гнездо корпуса без провода в таблице присоединений названо «пусто»; число гнёзд неизвестно — гнёзд не выдумывается", () => {
    const wires = [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", pins: [1, 3] }];
    const housing = { n: 4, cols: 4, rows: 1, grid: [[1, 2, 3, 4]], color: "#fff" };
    const { container } = station(op("insTerm", { wires }, { connector: "X1", connector_article: "DS-04", housing }));
    const rows = within(container.querySelector(".etk-st-pins") as HTMLElement).getAllByRole("row").slice(1);
    expect(rows.map((row) => row.textContent)).toEqual([expect.stringContaining("НВ4"), "2пусто", expect.stringContaining("НВ4"), "4пусто"]);
    cleanup();
    // Три и больше пустых гнезда подряд — одной строкой «5–12», а не восемью.
    const big = station(op("insTerm", { wires }, { connector: "X1", connector_article: "DS-12", housing: { ...housing, n: 12 } }));
    const bigRows = within(big.container.querySelector(".etk-st-pins") as HTMLElement).getAllByRole("row").slice(1);
    expect(bigRows.map((row) => row.textContent)).toEqual([expect.stringContaining("НВ4"), "2пусто", expect.stringContaining("НВ4"), "4–12пусто"]);
    cleanup();
    const unknown = station(op("insTerm", { wires }, { connector: "X1", connector_article: "DS-04" }));
    expect(within(unknown.container.querySelector(".etk-st-pins") as HTMLElement).getAllByRole("row")).toHaveLength(3);
  });

  it("откуда → куда — по таблице соединений документа", () => {
    const operation = op("insTerm", { wires: [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", pins: [1] }] }, { connector: "X1", connector_article: "DS-04" });
    const document = { connections: [{ wire: "НВ4 0,5 красный", from: { end: "А4", label: "X1", conn: "DS-04", pin: 1 }, to: { end: "В2", label: "X2", conn: "DS-04", pin: 3 } }] };
    const { container } = station(operation, document);
    const table = container.querySelector(".etk-st-pins") as HTMLElement;
    expect(within(table).getByRole("columnheader", { name: "Откуда → куда" })).toBeInTheDocument();
    expect(table).toHaveTextContent("X2:3");
  });

  it("маркировка: надеть метку на место", () => {
    const { container } = station(op("insMark", { marks: [{ target: "X1", text: "A6", place: "30 мм от колодки", qty: "1" }] }));
    expect(stepTexts(container)).toEqual(["Надеть метку «A6» на X1, 30 мм от колодки"]);
  });

  it("вид без коротких шагов — шаги карты как есть, без шагов «Контроль»", () => {
    const operation = op("heatTut", {});
    const { container } = station(operation);
    expect(stepTexts(container)).toEqual(["Выполнить по шапке карты."]);
    expect(container.querySelectorAll(".etk-st-checks tbody tr")).toHaveLength(2);
  });
});

describe("числа этого изделия", () => {
  it("числа нет в карте — «нет в карте», без значения по умолчанию и без «не задано»", () => {
    const { container } = station(op("prsTerm", { crimpEnds: [crimpEnd({ applicator: "", crimpHeight: "", pullForce: "" })] }), null, undefined, { tooling: <p>оснастка</p> });
    const table = container.querySelector(".etk-st-numbers") as HTMLElement;
    const row = (name: string) => within(table).getByRole("rowheader", { name }).closest("tr") as HTMLElement;
    expect(row("Аппликатор")).toHaveTextContent(ETK_GAP);
    expect(row("Высота обжима")).toHaveTextContent(ETK_GAP);
    expect(row("Аппликатор").querySelector(".etk-st-gap")).not.toBeNull();
    expect(container).not.toHaveTextContent(/не задано|по умолчанию|уточнить/);
    // Оснастка видна строкой без раскрытия: аппликатора в карте нет — так и сказано.
    expect(container.querySelector(".etk-st-fold summary .etk-st-take")).toHaveTextContent(`Пресс ручнойОБ.999 · аппликатор${ETK_GAP}`);
    // Проверка высоты обжима без числа — пробел карты, а не ссылка на норму.
    const checks = container.querySelector(".etk-st-checks") as HTMLElement;
    expect(within(checks).getByRole("rowheader", { name: "Высота обжима" }).closest("tr")).toHaveTextContent("IPC/WHMA-A-620F (Раздел 5)");
  });

  it("шаг свивки не задан — «нет в карте», а не «по КД»", () => {
    const { container } = station(op("twist", { twist: { pitch: "", count: 2 } }));
    const table = container.querySelector(".etk-st-numbers") as HTMLElement;
    expect(within(table).getByRole("rowheader", { name: "Шаг свивки" }).closest("tr")).toHaveTextContent(ETK_GAP);
    expect(table).not.toHaveTextContent("по КД");
  });

  it("одинаковое на концах А и В — одной строкой, диаметры по проводам — таблицей без повторов", () => {
    const operation = op("prsTerm", {
      crimpEnds: [crimpEnd({ ends: ["A", "B"] })],
      wires: [
        { name: "ПВАМ 0,35 белый", art: "ПВАМ 0,35 белый", outerDiameter: 1.4, conductorDiameter: 0.64 },
        { name: "ПВАМ 0,35 красный", art: "ПВАМ 0,35 красный", outerDiameter: 1.4, conductorDiameter: 0.64 },
        { name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", outerDiameter: 1.6, conductorDiameter: 0.81 },
      ],
    });
    const numbers = etkStationNumbers(operation);
    expect(numbers.rows.find((row) => row.what === "Аппликатор")).toMatchObject({ where: "А и В", value: "A9" });
    expect(numbers.matrix?.columns).toEqual(["Внешний диаметр", "Диаметр жилы"]);
    expect(numbers.matrix?.rows.map((row) => row.name)).toEqual(["ПВАМ 0,35 белый, красный", "ПВАМ 0,5 черный"]);
  });

  it("время — в заголовке, а не строкой чисел; «Длина по КД» читается «Длина реза»", () => {
    const { container } = station(wireOps[0], wireDoc, wireOps);
    // Резка у станка — «на отрез» и «на партию (по скорости станка)» (L17, точное время до 10 с).
    expect(container.querySelector(".etk-st-sub")).toHaveTextContent(/4\s+с на отрез · подготовка 1\s+ч · на партию \(по скорости станка\)/);
    const table = container.querySelector(".etk-st-numbers") as HTMLElement;
    expect(within(table).queryByRole("rowheader", { name: "Время" })).toBeNull();
    expect(within(table).getByRole("rowheader", { name: "Длина реза" })).toBeInTheDocument();
    expect(table).not.toHaveTextContent("по КД");
  });

  // Режим пайки — чипами в шапке (ETK-MACHINE): «подпись: значение», значение ERP вместо карты — с пометкой «типовое».
  const chips = (container: HTMLElement) => [...container.querySelectorAll(".etk-st-chip")]
    .map((chip) => `${chip.firstElementChild?.textContent}: ${chip.querySelector("b")?.textContent}`);

  it("значение ERP вместо карты (температура лужения) помечено «типовое»", () => {
    const { container } = station(tinOp());
    expect(chips(container)).toEqual(expect.arrayContaining(["лужение: в ванне", "температура ванны: 240 °Cтиповое", "допуск: ±10 °Cтиповое"]));
    expect(container.querySelector(".etk-st-chips")).not.toHaveTextContent(/Паяльник|жало/i);
    // Режим известен — строки «не задано» нет; в «Числах» его нет, «по умолчанию» нигде.
    expect(container.querySelector(".etk-st-solder")).toBeNull();
    expect(container.querySelector(".etk-st-numbers")?.textContent ?? "").not.toMatch(/Температура|Ванна/);
    expect(container).not.toHaveTextContent(/по умолчанию/);
  });

  it("температура из карты без допуска в карте — допуск помечен «типовое», с допуском карты — нет", () => {
    const operation = tinOp();
    (operation.card as { steps: Row[] }).steps.push({ number: "4", kind: "Операция", text: "Нагреть ванну до 260 °C.", tolerance: "" });
    const { container } = station(operation);
    expect(chips(container)).toEqual(expect.arrayContaining(["температура ванны: 260 °C", "допуск: ±10 °Cтиповое"]));
    cleanup();
    (operation.card as { steps: Row[] }).steps[3].tolerance = "(+/-) 5 °C";
    const { container: own } = station(operation);
    expect(chips(own)).toEqual(expect.arrayContaining(["температура ванны: 260 °C", "допуск: ±5 °C"]));
  });
});

describe("расчётная норма", () => {
  it("пометка стоит один раз у каждого значения и выделена предупреждением", () => {
    const operation = op("prsTerm", { crimpEnds: [crimpEnd({ crimpHeightNote: "расчётная: ближайшее сечение +10 %" })] });
    const { container } = station(operation);
    const step = [...container.querySelectorAll(".etk-st-steps li")].find((item) => /^Обжать/.test(item.textContent ?? "")) as HTMLElement;
    expect(step.className).toContain("etk-st-calc");
    expect((step.textContent ?? "").match(/расчётная/g)).toHaveLength(1);
    const check = within(container.querySelector(".etk-st-checks") as HTMLElement).getByRole("rowheader", { name: /Высота обжима/ }).closest("tr") as HTMLElement;
    expect(check.className).toContain("etk-st-calc");
    expect((check.textContent ?? "").match(/расчётная/g)).toHaveLength(1);
    expect(check.querySelector(".etk-st-ctl")).toHaveTextContent("Контроль");
    const number = within(container.querySelector(".etk-st-numbers") as HTMLElement).getByRole("rowheader", { name: "Высота обжима" }).closest("tr") as HTMLElement;
    expect(number.className).toContain("etk-st-calc");
    expect((number.textContent ?? "").match(/расчётная/g)).toHaveLength(1);
  });
});

describe("проверки и «Сдать»", () => {
  it("измерение — строкой «Контроль», ссылка «Согласно КД» нормой у станка не печатается", () => {
    const { container } = station(op("prsTerm", { crimpEnds: [crimpEnd()] }));
    const rows = [...container.querySelectorAll(".etk-st-checks tbody tr")] as HTMLElement[];
    expect(rows[0].className).toContain("etk-st-measure");
    expect(rows[0]).toHaveTextContent("MK-1 — Микрометр для высоты обжима · СИ.999");
    expect(rows[0]).toHaveTextContent("0,99–1,10 мм");
    expect(rows[1].className).not.toContain("etk-st-measure");
    expect(rows[1]).toHaveTextContent("Визуальный контроль");
    expect(rows[1]).not.toHaveTextContent("КД");
  });

  it("«Сдать» с количеством и куда; без количества — без «null» и «0»", () => {
    const { container } = station(wireOps[0], wireDoc, wireOps);
    expect(container.querySelector(".etk-st-hand")).toHaveTextContent(/Сдать\s*Нарезанные и обжатые провода — 1\s500\sшт → ПФ 2 «/);
    cleanup();
    const route = { blocks: [{ key: "b1", name: "Провода", ops: [1], final: false }, { key: "b2", name: "Жгут", ops: [2], final: true }], edges: [{ from: "b1", to: "b2" }] };
    const operation = { ...op("heatTut", {}), result: [{ name: "Провода", norm: "", unit: "Шт." }] };
    const { container: own } = station(operation, { route });
    const hand = own.querySelector(".etk-st-hand") as HTMLElement;
    expect(hand).toHaveTextContent("Провода → ПФ 2 «Жгут»");
    expect(hand).not.toHaveTextContent(/null|undefined|NaN|\b0\s*шт/);
  });

  it("не последняя операция ПФ — без «Сдать»", () => {
    const route = { blocks: [{ key: "b1", name: "Провода", ops: [1, 2], final: true }], edges: [] };
    const { container } = station(op("heatTut", {}), { route }, [op("heatTut", {}), { ...op("heatTut", {}), position: 2 }]);
    expect(container.querySelector(".etk-st-hand")).toBeNull();
  });
});

describe("всё из полной карточки доступно", () => {
  it("безопасность, вход, оснастка, дефекты и результат — свёрнутыми блоками; «Взять» видно строкой", () => {
    render(<EtkOperationStation operation={op("prsTerm", { crimpEnds: [crimpEnd()] })} allOps={[]} number={1} total={1} slots={{
      input: <p>таблица входа</p>, tooling: <p>оснастка целиком</p>, defects: <details><summary>Типовые дефекты</summary></details>,
      result: <p>результат</p>, actions: <button type="button">Править операцию</button>, sketch: <p>эскиз технолога</p>,
    }} />);
    const folds = [...document.querySelectorAll(".etk-st-fold > summary")].map((item) => item.textContent);
    expect(folds).toEqual(["Требование безопасности", expect.stringMatching(/^ВходВзять: T-999-01 — 100\sшт$/), "ОснасткаПресс ручнойОБ.999 · аппликатор A9", expect.stringMatching(/^Текст карты · 3\sшага, из них 2 — в «Проверить»$/), "Результат и расчётное время"]);
    document.querySelectorAll<HTMLDetailsElement>(".etk-st-fold").forEach((fold) => expect(fold.open).toBe(false));
    expect(screen.getByText("Типовые дефекты")).toBeInTheDocument();
    expect(screen.getByText("эскиз технолога")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Править операцию" })).toBeInTheDocument();
    expect(screen.getByText("Работать в очках.", { exact: false })).toBeInTheDocument();
  });

  it("операция без карточки — предупреждение, как в полной карточке", () => {
    station({ ...op("heatTut", {}), card: null });
    expect(screen.getByText("Карточка операции отсутствует в библиотеке.")).toBeInTheDocument();
  });
});

describe("доступность", () => {
  it("заголовок операции h3, разделы h4, у таблиц заголовки колонок, у рисунка — кнопка увеличения", () => {
    const { container } = station(wireOps[1], wireDoc, wireOps);
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Монтаж терминалов");
    expect(screen.getAllByRole("heading", { level: 4 }).map((item) => item.textContent))
      // Порядок СТО (erp-screens §6): Ход (шаги, присоединения, проверки) → Эскиз (рисунок и «Числа этого изделия»).
      .toEqual([expect.stringMatching(/^Как делать\s3\sшага$/), "Присоединения I-DS1071-SCB01X3", "Проверить", "Эскиз", "Числа этого изделия"]);
    container.querySelectorAll("table").forEach((table) => expect(table.querySelectorAll("thead th[scope=col]").length).toBeGreaterThan(1));
    const zoom = screen.getByRole("button", { name: "Увеличить рисунок" });
    fireEvent.click(zoom);
    expect(screen.getByRole("dialog")).toHaveTextContent(/Рисунок операции: Монтаж терминалов/);
  });
});

describe("все ЭТК-фикстуры", () => {
  it("находит фикстуры", () => {
    expect(ETK_FIXTURES.map((item) => item.name)).toEqual(expect.arrayContaining(["./fixtures/ds1071OpenEndKb2.json", "./__fixtures__/coaxSerialEtk.json"]));
  });

  const sheetCard = (document: unknown) => ({ id: "fx", version: 1, project: "999К.9", item_index: "КБ1", product_name: "Демо", status: "Выдана", revision: 1,
    issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document }) as unknown as ProjectTechcard;
  const sheetUser = { user: { id: "u-fx", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "edit" } } as Principal;

  it.each(ETK_FIXTURES.map((item) => [item.name, item.doc] as const))("%s: на листе со всеми блоками (вход, оснастка, дефекты, результат, эскиз ПФ) каждая операция без ошибок", (_name, doc) => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const { container } = render(<EtkSheet card={sheetCard(doc)} principal={sheetUser} onChange={() => undefined} />);
    const buttons = container.querySelectorAll<HTMLButtonElement>(".etk-toc-op");
    expect(buttons.length).toBe((doc.operations as Row[]).length);
    buttons.forEach((button) => {
      fireEvent.click(button);
      const own = container.querySelector(".etk-st") as HTMLElement;
      expect(own).not.toBeNull();
      expect(own.textContent ?? "").not.toMatch(/\b(?:null|undefined|NaN)\b|\[object Object\]/);
      expect(own.querySelectorAll(".etk-st-fold").length).toBeGreaterThan(0);
      expect(own.querySelector(".etk-st-figure:empty")).toBeNull();
    });
  });

  it("операция без полей и без карточки — без ошибок, и сама, и на листе", () => {
    station({ position: 1 });
    expect(screen.getByText("Карточка операции отсутствует в библиотеке.")).toBeInTheDocument();
    cleanup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const { container } = render(<EtkSheet card={sheetCard({ operations: [{ position: 1 }, { position: 2, type: "insTerm" }] })} principal={sheetUser} onChange={() => undefined} />);
    container.querySelectorAll<HTMLButtonElement>(".etk-toc-op").forEach((button) => fireEvent.click(button));
    // Монтаж без колодки в данных — «нет в карте», без выдуманного артикула.
    expect(container.querySelector(".etk-st-numbers")).toHaveTextContent(`Колодка${ETK_GAP}`);
  });

  it.each(ETK_FIXTURES.map((item) => [item.name, item.doc] as const))("%s: каждая операция «У станка» без ошибок, без кодов и пустых значений", (_name, doc) => {
    const ops = doc.operations as Row[];
    ops.forEach((operation, index) => {
      const { container, unmount } = render(<EtkOperationStation operation={operation} allOps={ops} document={doc} number={index + 1} total={ops.length} />);
      const text = container.textContent ?? "";
      expect(text).not.toMatch(/\b(?:null|undefined|NaN)\b|\[object Object\]/);
      const own = [".etk-st-head", ".etk-st-numbers", ".etk-st-checks td", ".etk-st-hand"]
        .flatMap((selector) => [...container.querySelectorAll(selector)].map((item) => item.textContent ?? "")).join("\n");
      expect(own).not.toMatch(/по КД|по ДИ|по шапке карты|по умолчанию|уточнить|CUT_WIRE|\+crimp|insTerm|cutWire|prsTerm|coax[A-Z]/);
      unmount();
    });
  });
});

describe("лист ТК: режим меняет карточку операции", () => {
  const card = { id: "t1", version: 1, project: "999К.1", item_index: "КБ2", product_name: "Кабельная сборка", status: "Выдана", revision: 1,
    issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document: wireDoc } as unknown as ProjectTechcard;
  const principal = { user: { id: "u-st", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } } as Principal;

  beforeEach(() => {
    window.localStorage.clear();
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  });

  it("«У станка» — короткий лист, «Полный по СТО» — прежняя карточка; задание монтажника — то же: «У станка», в полном режиме прежняя", async () => {
    const { container } = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    expect(container.querySelector(".etk-st")).not.toBeNull();
    expect(container.querySelector(".etk-op")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
    expect(container.querySelector(".etk-st")).toBeNull();
    expect(container.querySelector(".etk-op")).not.toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "У станка" }));
    expect(container.querySelector(".etk-st")).not.toBeNull();
    cleanup();
    const station = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} task focus={{ position: 1 }} />);
    expect(station.container.querySelector(".etk-st")).not.toBeNull();
    expect(station.container.querySelector(".etk-op")).toBeNull();
    cleanup();
    window.localStorage.setItem(etkSheetModeKey(principal.user.id), "full");
    const task = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} task focus={{ position: 1 }} />);
    expect(task.container.querySelector(".etk-op")).not.toBeNull();
    expect(task.container.querySelector(".etk-st")).toBeNull();
    window.localStorage.removeItem(etkSheetModeKey(principal.user.id));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});

describe("второй круг (координатор и ревью #1396)", () => {
  it("A1: проверка — указание шага, вид проверки мелкой пометкой", () => {
    const { container } = station(op("prsTerm", { crimpEnds: [crimpEnd()] }));
    const visual = within(container.querySelector(".etk-st-checks") as HTMLElement).getByRole("rowheader", { name: /^Осмотреть/ });
    expect(visual.querySelector(".etk-st-kind")).toHaveTextContent("Визуальный контроль");
  });

  it("A2: у обжима нет длин реза; у монтажа в колодку — колодка и число контактов; у свивки — шаг и пары; у маркировки — надпись, место, количество", () => {
    const wires = [{ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", length: 300, qty: 1, pins: [1], outerDiameter: 1.6, conductorDiameter: 0.81 },
      { name: "ПВАМ 0,5 красный", art: "ПВАМ 0,5 красный", length: 440, qty: 1, pins: [2], outerDiameter: 1.6, conductorDiameter: 0.81 }];
    const crimp = etkStationNumbers(op("prsTerm", { crimpEnds: [crimpEnd()], wires, lengthKd: "300 мм ×1, 440 мм ×1", cutTolerance: "±3 мм" }));
    expect(crimp.rows.map((row) => row.what)).not.toContain("Длина реза");
    expect(crimp.rows.map((row) => row.what)).toEqual(expect.arrayContaining(["Терминал", "Аппликатор", "Высота обжима", "Отрыв", "Зачистка"]));
    const insert = etkStationNumbers(op("insTerm", { wires, lengthKd: "300 мм ×1, 440 мм ×1" }, { connector_article: "174047-2" }));
    expect(insert).toEqual({ rows: [expect.objectContaining({ what: "Колодка", value: "174047-2" }), expect.objectContaining({ what: "Контактов", value: "2" })], matrix: null });
    const twist = etkStationNumbers(op("twist", { twist: { pitch: "20", count: 3 }, wires }));
    expect(twist.rows.map((row) => row.what)).toEqual(["Шаг свивки", "Пар"]);
    expect(twist.matrix).toBeNull();
    const mark = etkStationNumbers(op("insMark", { marks: [{ target: "X1", text: "A6", place: "30 мм от колодки", qty: "1" }] }));
    expect(mark.rows).toEqual([expect.objectContaining({ what: "«A6»", where: "X1", value: "30 мм от колодки, 1 шт на изделие" })]);
  });

  it("A2: резка — одна строка длин с допуском у каждой, без отдельного «Допуск реза»; пустой блок не рисуется", () => {
    const wires = [150, 150, 440].map((length) => ({ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", length, qty: 1 }));
    const numbers = etkStationNumbers(op("cutWire", { wires, lengthKd: "150 мм ×2, 440 мм ×1", cutTolerance: "150 мм ±3 мм; 440 мм ±4 мм" }, { code: "CUT_WIRE_auto" }));
    expect(numbers.rows.find((row) => row.what === "Длина реза")?.value).toBe("150 ±3 мм ×2, 440 ±4 мм ×1");
    expect(numbers.rows.map((row) => row.what)).not.toContain("Допуск реза");
    const { container } = station(op("insMark", { marks: [] }));
    expect(container.querySelector(".etk-st-numbers")).toBeNull();
  });

  it("B1: одинаковое на А и В сливается, другой вид значения (карта / пробел) — две строки", () => {
    const rows = (core: string) => etkStationNumbers(op("stripCable", { strip: { a: true, b: true, lenA: "20", coreA: "5", lenB: "20", coreB: core } })).rows;
    expect(rows("5").filter((row) => row.what === "Зачистка жил").map((row) => [row.where, row.kind])).toEqual([["А и В", "ok"]]);
    expect(rows("").filter((row) => row.what === "Зачистка жил").map((row) => [row.where, row.kind])).toEqual([["А", "ok"], ["В", "gap"]]);
  });

  it("B1: значение карты и типовое с одним текстом не сливаются ни в одну, ни в другую сторону", () => {
    const row = (where: string, kind: "ok" | "typical") => ({ what: "Жало", where, value: "клин 2 мм", kind, calc: false });
    expect(etkMergeEnds([row("А", "ok")], [row("В", "typical")]).map((item) => [item.where, item.kind])).toEqual([["А", "ok"], ["В", "typical"]]);
    expect(etkMergeEnds([row("А", "typical")], [row("В", "ok")]).map((item) => [item.where, item.kind])).toEqual([["А", "typical"], ["В", "ok"]]);
    expect(etkMergeEnds([row("А", "typical")], [row("В", "typical")]).map((item) => [item.where, item.kind])).toEqual([["А и В", "typical"]]);
  });

  it("B2: откуда → куда — по проводу, только единственная связь, без артикула колодки — ничего", () => {
    const wire = (name: string, pins: number[]) => ({ name, art: name, pins });
    const link = (wireName: string, fromConn: string, pin: number, to: string) => ({ wire: wireName, from: { end: "A", label: "X1", conn: fromConn, pin }, to: { end: "B", label: to, conn: "DS-04", pin } });
    const document = { connections: [
      link("НВ4 0,5 красный", "DS-04", 1, "X2"), link("НВ4 0,5 черный", "DS-04", 1, "X3"), link("НВ4 0,5 синий", "DS-02", 2, "X4"),
    ] };
    const insert = (article: string, wires: Row[]) => op("insTerm", { wires }, { connector: "X1", connector_article: article });
    const cells = (container: HTMLElement) => [...container.querySelectorAll(".etk-st-pins tbody tr")].map((tr) => tr.lastElementChild?.textContent);
    // Двойной обжим: два провода в гнезде 1 — у каждого своя трасса.
    const { container } = station(insert("DS-04", [wire("НВ4 0,5 красный", [1]), wire("НВ4 0,5 черный", [1])]), document);
    expect(cells(container)).toEqual(["X2:1", "X3:1"]);
    cleanup();
    // Без артикула колодки (ручная операция) — гнездо 2 другого разъёма не подставляется.
    const { container: manual } = station(insert("", [wire("НВ4 0,5 синий", [2])]), document);
    expect(within(manual.querySelector(".etk-st-pins") as HTMLElement).queryByRole("columnheader", { name: "Откуда → куда" })).toBeNull();
    cleanup();
    // Два разъёма с одними номерами гнёзд: только связь своего разъёма; провод не тот — пусто.
    const { container: other } = station(insert("DS-02", [wire("НВ4 0,5 белый", [1]), wire("НВ4 0,5 синий", [2])]), document);
    expect(cells(other)).toEqual(["", "X4:2"]);
  });

  it("B3: у видов с короткими шагами текст карты — свёрнутым блоком со своими допусками; у прочих его нет", () => {
    const operation = op("prsTerm", { crimpEnds: [crimpEnd()] });
    (operation.card as { steps: Row[] }).steps.push({ number: "4", kind: "Операция", text: "Не перегибать провод у контакта.", tolerance: "± 1 мм" });
    const { container } = station(operation);
    const fold = [...container.querySelectorAll<HTMLDetailsElement>(".etk-st-fold")].find((item) => /^Текст карты/.test(item.querySelector("summary")?.textContent ?? "")) as HTMLDetailsElement;
    expect(fold.querySelector("summary")).toHaveTextContent(/^Текст карты · 4\sшага, из них 2 — в «Проверить»$/);
    expect(fold.open).toBe(false);
    expect(fold).toHaveTextContent("Не перегибать провод у контакта.");
    expect(fold.querySelector(".etk-st-tol")).toHaveTextContent("± 1 мм");
    cleanup();
    const { container: plainOp } = station(op("heatTut", {}));
    expect(plainOp.textContent).not.toMatch(/Текст карты/);
  });

  it("B4: крупная копия рисунка — свои id маркеров и ссылки на них", () => {
    const svg = '<svg><defs><marker id="etkA"><path d="M0,0"/></marker></defs><line marker-end="url(#etkA)"/><use href="#etkA"/></svg>';
    render(<EtkFigureZoom title="Схема" svg={svg} />);
    fireEvent.click(screen.getByRole("button", { name: "Увеличить рисунок" }));
    const dialog = screen.getByRole("dialog");
    const marker = dialog.querySelector("marker") as Element;
    expect(marker.id).not.toBe("etkA");
    expect(dialog.querySelector("line")?.getAttribute("marker-end")).toBe(`url(#${marker.id})`);
    expect(dialog.querySelector("use")?.getAttribute("href")).toBe(`#${marker.id}`);
    expect(document.querySelectorAll("#etkA")).toHaveLength(1);
  });

  it("A2: у обжима без длины зачистки в карте — строка «Зачистка» пробелом карты", () => {
    const numbers = etkStationNumbers(op("prsTerm", { crimpEnds: [crimpEnd({ strip: "" })] }));
    expect(numbers.rows.find((item) => item.what === "Зачистка")).toMatchObject({ where: "А", kind: "gap", value: ETK_GAP });
  });

  it("B5d: нет ни рисунка, ни картинки — нет и пустой рамки", () => {
    const { container } = station(op("heatTut", {}), null, undefined, { sketch: null });
    expect(container.querySelector(".etk-st-figure")).toBeNull();
  });
});

describe("печать листа операции", () => {
  it("кнопка «Печать листа» — только когда печать доступна, и нажатие зовёт печать этой операции", () => {
    station(op("heatTut", {}));
    expect(screen.queryByRole("button", { name: "Печать листа" })).toBeNull();
    cleanup();
    const print = vi.fn();
    station(op("heatTut", {}), null, undefined, { print });
    fireEvent.click(screen.getByRole("button", { name: "Печать листа" }));
    expect(print).toHaveBeenCalledTimes(1);
  });
});

describe("у станка: остаток требования проверки и присоединения по схеме", () => {
  it("строка проверки величины хранит остальной текст шага под названием; подпись «контакт … во всех гнёздах» и «куда» из схемы", () => {
    const insert = op("insTerm", { wires: [{ name: "ПВАМ 0,35 красный", art: "ПВАМ 0,35 красный", qty: 1, pins: [1] }, { name: "ПВАМ 0,35 черный", art: "ПВАМ 0,35 черный", qty: 1, pins: [2] }], pinout: true }, {
      connector: "999-A", connector_article: "999-A", side: "A",
      semis: [{ name: "Терминалы обжаты", source: "операция 1" }],
    });
    (insert.card as Row).steps = [{ number: "1", kind: "Контроль", text: "Проверить длину и положение трубки L. Трубка без надрывов и проколов; изоляция проводов не повреждена.", tolerance: "" }];
    const document = {
      operations: [{ position: 1, type: "prsTerm", components: [{ art: "T-100" }] }, insert],
      topology: { nodes: [{ id: "999-A", conn: "999-A", side: "A" }, { id: "Сростки", conn: "Сростки", side: "" }], edges: [{ from: "999-A", to: "Сростки", wires: ["ПВАМ 0,35 красный", "ПВАМ 0,35 черный"] }] },
    };
    render(<EtkOperationStation operation={insert} allOps={[insert]} document={document} number={2} total={2} />);
    expect(screen.getByText("Трубка без надрывов и проколов; изоляция проводов не повреждена")).toHaveClass("etk-st-rest");
    expect(screen.getByText("во всех гнёздах", { exact: false })).toHaveTextContent("контакт T-100 во всех гнёздах");
    expect(screen.getAllByText(/999-A:\d → Сростки/)).toHaveLength(2);
  });
});

describe("«У станка»: операции 389К.3", () => {
  afterEach(cleanup);
  const stationOf = (operation: Row) => render(<EtkOperationStation operation={operation} allOps={[operation]} document={{ operations: [operation] }} number={1} total={1} />);

  it("«× N»: таблица концов — 78 строк столбцами, обозначение один раз на свои провода; рисунок разъёма — один раз с «× 26»", () => {
    const { container } = stationOf(opsGroup78());
    const box = container.querySelector(".etk-st-group")!;
    expect(box.querySelector("h4")).toHaveTextContent(/Концы операции × 26\s*78 проводов/);
    expect(box.querySelectorAll("table")).toHaveLength(3);
    expect(box.querySelectorAll("tbody tr")).toHaveLength(78);
    expect(box.querySelectorAll("th.etk-st-group-label")).toHaveLength(26);
    // G3 (ревью 1495): разъём на несколько контактов — свой рисунок один раз, по контактам первого конца, с «× N».
    expect(container.querySelector('[data-fig="solder"]')).not.toBeNull();
    expect(container.querySelector('[data-times="1"]')).toHaveTextContent("× 26 концов");
  });

  it("«× N»: пустой провод или контакт — «нет в карте»", () => {
    const { container } = stationOf(opsGroupGap());
    expect(container.querySelectorAll(".etk-st-group .etk-st-gap")).toHaveLength(2);
  });

  it("пайка 2РМ без раскладки: рисунок есть и при 10 проводах", () => {
    const { container } = stationOf(opsSdrUnknown());
    expect(container.querySelector('[data-fig="sdr2rm"]')).not.toBeNull();
  });

  it("допуск со ссылкой в скобках: на листе нет «( , )»", () => {
    const operation = { ...opsSdrUnknown(), card: { steps: [{ number: "1", kind: "Контроль", text: "Проверить чашку.", tolerance: "чашка ≥ 75 % (ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2)" }] } };
    const { container } = stationOf(operation);
    expect(container.textContent).toContain("чашка ≥ 75 %");
    expect(container.textContent).not.toMatch(/\(\s*[,;]?\s*\)/);
  });
});

describe("время резки в шапке «У станка» (L17 → L07)", () => {
  it("точное время отреза «3,5 с на отрез» и партия «по скорости станка»; прочие операции — «на шт.»", () => {
    const cut = op("cutWire", { wires: [{ name: "НВ4 0,5", art: "НВ4 0,5" }] }, { times: { operation_seconds: "3.5", setup_seconds: "180" } });
    const { container } = station(cut);
    const head = container.querySelector(".etk-st-sub")!.textContent ?? "";
    expect(head).toMatch(/3,5\s*с на отрез/);
    expect(head).not.toMatch(/4\s*с на/);
    cleanup();
    const crimp = station(op("prsTerm", { crimp: [crimpEnd()] }));
    expect(crimp.container.querySelector(".etk-st-sub")!.textContent).toMatch(/6\s*с на шт\./);
  });
});
