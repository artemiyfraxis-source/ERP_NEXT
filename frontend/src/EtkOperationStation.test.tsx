import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkOperationStation, ETK_GAP, etkStationNumbers, type EtkStationSlots } from "./EtkOperationStation";
import { EtkSheet } from "./ProjectEtk";
import fixture from "./fixtures/ds1071OpenEndKb2.json";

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

  it("откуда → куда — по таблице соединений документа", () => {
    const operation = op("insTerm", { wires: [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", pins: [1] }] }, { connector: "X1", connector_article: "DS-04" });
    const document = { connections: [{ wire: "W1", from: { end: "A", label: "X1", conn: "DS-04", pin: 1 }, to: { end: "B", label: "X2", conn: "DS-04", pin: 3 } }] };
    const { container } = station(operation, document);
    const table = container.querySelector(".etk-st-pins") as HTMLElement;
    expect(within(table).getByRole("columnheader", { name: "Откуда → куда" })).toBeInTheDocument();
    expect(table).toHaveTextContent("A X1:1 → B X2:3");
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
    expect(container.querySelector(".etk-st-sub")).toHaveTextContent(/4\s+с на шт\. · подготовка 1\s+ч/);
    const table = container.querySelector(".etk-st-numbers") as HTMLElement;
    expect(within(table).queryByRole("rowheader", { name: "Время" })).toBeNull();
    expect(within(table).getByRole("rowheader", { name: "Длина реза" })).toBeInTheDocument();
    expect(table).not.toHaveTextContent("по КД");
  });

  it("значение ERP вместо карты (температура лужения) помечено «типовое»", () => {
    const { container } = station(tinOp());
    expect(container.querySelector(".etk-st-solder")).toHaveTextContent("типовое");
    expect(container.querySelector(".etk-st-numbers")).toHaveTextContent("типовое");
    expect(container).not.toHaveTextContent(/по умолчанию/);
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
    expect(folds).toEqual(["Требование безопасности", expect.stringMatching(/^ВходВзять: T-999-01 — 100\sшт$/), "ОснасткаПресс ручнойОБ.999 · аппликатор A9", "Результат и расчётное время"]);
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
      .toEqual(["Числа этого изделия", "Присоединения I-DS1071-SCB01X3", expect.stringMatching(/^Как делать\s3\sшага$/), "Проверить"]);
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

  it("«У станка» — короткий лист, «Полный по СТО» — прежняя карточка; задание держит прежнюю", async () => {
    const { container } = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    expect(container.querySelector(".etk-st")).not.toBeNull();
    expect(container.querySelector(".etk-op")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
    expect(container.querySelector(".etk-st")).toBeNull();
    expect(container.querySelector(".etk-op")).not.toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "У станка" }));
    expect(container.querySelector(".etk-st")).not.toBeNull();
    cleanup();
    const task = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} task focus={{ position: 1 }} />);
    expect(task.container.querySelector(".etk-op")).not.toBeNull();
    expect(task.container.querySelector(".etk-st")).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});
