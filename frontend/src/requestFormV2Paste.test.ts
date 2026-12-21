import { describe, expect, it } from "vitest";
import {
  chooseProject, emptyHeader, emptyLine, pasteIntoForm, payloadV2, tidyNumber, validateForm, type FormPaste, type Header,
} from "./requestFormV2Logic";
import type { Draft } from "./requestGridLogic";

const MOSCOW = "г. Москва, ул. 6-я Радиальная, д. 17";
const RAMENSKOE = "г. Раменское, ул. 100-й Свирской Дивизии, д. 52";
const UNITS = ["шт", "кг", "м", "уп", "компл"];
const TODAY = "2026-12-21";

function pasted(text: string, lines: Draft[] = [emptyLine()], row = 0, key: Parameters<typeof pasteIntoForm>[2] = "name"): FormPaste {
  const result = pasteIntoForm(lines, row, key, text, UNITS);
  if ("error" in result) throw new Error(result.error);
  return result;
}

/* ── Oracle: main's (ddc247e) resolveLine + payloadV2, copied verbatim. A valid request must go out byte for byte. ── */
function mainResolveLine(line: Draft, header: Header): Draft {
  return {
    ...line,
    purpose: line.purpose || header.purpose,
    project_reference: line.project_reference || header.project_reference,
    delivery_point: line.delivery_point || header.delivery_point,
    procurement_deadline: line.procurement_deadline || header.procurement_deadline,
    planned_date: line.planned_date || header.planned_date,
    category: "",
    quality_document: line.quality_document || header.quality_document,
  };
}
function mainPayloadV2(line: Draft, header: Header): Record<string, string> {
  const resolved = mainResolveLine(line, header);
  const entries = Object.entries(resolved)
    .map(([key, value]) => [key, key === "quantity" || key === "price" || key === "price_with_vat" ? value.replace(",", ".") : value.trim()] as const)
    .filter(([, value]) => value !== "");
  return Object.fromEntries(entries);
}
/** main's validateRow number rules: quantity Number(q.replace(",", ".")) > 0, prices Number(trim) >= 0. */
function mainAccepts(line: Draft): boolean {
  const quantity = Number(line.quantity.replace(",", "."));
  if (!line.quantity.trim() || !Number.isFinite(quantity) || quantity <= 0) return false;
  return (["price", "price_with_vat"] as const).every((key) => {
    const value = line[key].trim();
    return !value || (Number.isFinite(Number(value)) && Number(value) >= 0);
  });
}

describe("payload equality with main", () => {
  const headers: Header[] = [
    { ...chooseProject(emptyHeader(), "c:621К.2"), delivery_point: MOSCOW },
    { ...chooseProject(emptyHeader(), "i:FRX"), delivery_point: RAMENSKOE, procurement_deadline: "2026-12-28", planned_date: "2027-01-10" },
    { ...chooseProject(emptyHeader(), "p:ВП-001", [{ number: "ВП-001", name: "Стенд", purpose: "RND" }]), delivery_point: MOSCOW, quality_document: "Да" },
  ];
  const quantities = ["1", "2", "2,5", "2.5", "10", "0.25", "1000", "007", "5.", ".5", "12,000"];
  const prices = ["", "0", "120", "120.5", "120.50", "1200.50", "0.01", "99999.99"];
  const texts: Array<Partial<Draft>> = [
    {},
    { item_type: "Расходники", design_article: "АБВГ.123", link: "https://example.test/a", comment: " срочно " },
    { quality_document: "Да", planned_date: "2027-02-01" },
    { name: "  Разъём DB-9  ", unit: "кг" },
  ];

  it("sends the same bytes as main for every input main accepted (typed, nothing hidden in the line)", () => {
    let compared = 0;
    for (const header of headers) for (const quantity of quantities) for (const price of prices) for (const extra of texts) {
      const line: Draft = { ...emptyLine(), name: "Кабель КСПВГ 4×0,5", unit: "шт", quantity, price, price_with_vat: price, ...extra };
      if (!mainAccepts(line)) continue;
      expect(JSON.stringify(payloadV2(line, header))).toBe(JSON.stringify(mainPayloadV2(line, header)));
      // the same line after the person leaves the cells («1200.50» shown as «1 200,50») still goes out as main's bytes
      const tidy = { ...line, quantity: tidyNumber("quantity", quantity), price: tidyNumber("price", price), price_with_vat: tidyNumber("price_with_vat", price) };
      expect(JSON.stringify(payloadV2(tidy, header))).toBe(JSON.stringify(mainPayloadV2(line, header)));
      compared += 1;
    }
    expect(compared).toBeGreaterThan(900);
  });

  it("Russian numbers that main refused go out in the server's format", () => {
    const header = headers[0];
    const line = { ...emptyLine(), name: "Тест", unit: "шт", quantity: "1 000,5", price: "120,50", price_with_vat: "1 200,50 ₽" };
    expect(validateForm([line], header, UNITS, TODAY).rows[0]).toEqual({});
    expect(payloadV2(line, header)).toMatchObject({ quantity: "1000.5", price: "120.50", price_with_vat: "1200.50" });
  });
});

describe("paste from Excel", () => {
  const walk = [
    "Назначение *\tЦель\tТочка отгрузки\tНаименование *\tКатегория\tКоличество *\tЕдиница *\tСрок закупки\tЦена",
    "RND\t\t\tExcel А паяльник\tОП\t1\tшт\t\t120.5",
    `Хоз деятельность\t\t${RAMENSKOE}\tExcel А перчатки\t\t2\tшт\t01.01.2020\t`,
  ].join("\n");

  it("RQ-04: hidden purpose / project / warehouse / deadline / category are not taken, and it says so", () => {
    const result = pasted(walk);
    expect(result.filled).toBe(2);
    for (const line of result.positions) {
      expect(line).toMatchObject({ purpose: "", project_reference: "", delivery_point: "", procurement_deadline: "", category: "" });
    }
    // «ОП» is not kept, so its rule does not set Док. качества either
    expect(result.positions[0].quality_document).toBe("");
    expect(result.positions[0].price).toBe("120,5");
    expect(result.notes).toEqual(["Не перенесены — их задаёт шапка «Общее для всех позиций»: Назначение, Точка отгрузки, Категория, Срок закупки"]);
  });

  it("RQ-04: without a project in the header the form refuses; the header warehouse and deadline go out", () => {
    const { positions } = pasted(walk);
    const bare = { ...emptyHeader(), delivery_point: MOSCOW };
    expect(validateForm(positions, bare, UNITS, TODAY).project).toBe("Выберите проект: заказчика или внутренний");
    const header = { ...chooseProject(bare, "c:621К.2"), procurement_deadline: "2026-12-28" };
    const errors = validateForm(positions, header, UNITS, TODAY);
    expect(errors.project).toBeUndefined();
    expect(errors.rows).toEqual([{}, {}]);
    expect(payloadV2(positions[1], header)).toMatchObject({
      purpose: "Коммерческий проект", project_reference: "621К.2", delivery_point: MOSCOW, procurement_deadline: "2026-12-28",
    });
  });

  it("a line purpose left in an old draft no longer counts as a chosen project", () => {
    const old = { ...emptyLine(), name: "Х", quantity: "1", unit: "шт", purpose: "RND", delivery_point: RAMENSKOE };
    const header = { ...emptyHeader(), delivery_point: MOSCOW };
    expect(validateForm([old], header, UNITS, TODAY).project).toBeTruthy();
    expect(payloadV2(old, { ...chooseProject(header, "i:FRX") })).toMatchObject({ purpose: "FRX", delivery_point: MOSCOW });
  });

  it("splits units glued to numbers, reads roubles, keeps what does not read in its cell", () => {
    const text = [
      "Наименование\tКол-во\tЦена\tЦена с НДС\tДок. качества\tПлан. дата",
      "Провод МГТФ 0,35\t2,5м\t1 200,50 ₽\t1440,6 руб.\tда\t31.01.27",
      "Разъём DB-9\t10 шт\t12 $\t\tможет быть\tзавтра",
      "Трубка ТУТ\tмного\t\t\t\t",
    ].join("\n");
    const { positions } = pasted(text);
    expect(positions[0]).toMatchObject({ quantity: "2,5", unit: "м", price: "1\u202f200,50", price_with_vat: "1\u202f440,6", quality_document: "Да", planned_date: "2027-01-31" });
    expect(positions[1]).toMatchObject({ quantity: "10", unit: "шт", price: "12 $", quality_document: "может быть", planned_date: "завтра" });
    expect(positions[2].quantity).toBe("много");
    const header = { ...chooseProject(emptyHeader(), "c:621К.2"), delivery_point: MOSCOW };
    const rows = validateForm(positions, header, UNITS, TODAY).rows;
    expect(rows[0]).toEqual({});
    expect(rows[1]).toEqual({
      price: "«12 $» — нужна цена в рублях, например 120,50",
      quality_document: "«может быть» — выберите Да или Нет",
      planned_date: "«завтра» — не дата, например 31.12.2026",
    });
    expect(rows[2]).toEqual({ quantity: "«много» — не число, например 2,5", unit: "Укажите единицу" });
  });

  it("a glued unit that contradicts the row's unit stays as pasted, never silently dropped", () => {
    const { positions } = pasted("Наименование\tЕдиница\tКоличество\nПровод\tшт\t2,5м");
    expect(positions[0]).toMatchObject({ unit: "шт", quantity: "2,5м" });
    const header = { ...chooseProject(emptyHeader(), "c:621К.2"), delivery_point: MOSCOW };
    expect(validateForm(positions, header, UNITS, TODAY).rows[0].quantity).toBe("«2,5м» — только число, единица — в «Ед.»");
  });

  it("reads quoted cells with line breaks and quotes, skips a title row and empty rows, names nameless columns", () => {
    const text = [
      "Заявка на закупку декабрь\t\t",
      "",
      "Наименование\tКол-во\t\tЕд.",
      "\"Кабель \"\"КСПВГ\"\"\n4×0,5\"\t3\tлишнее\tм",
      "\t\t\t",
      "Стяжка\t100\t\tшт",
    ].join("\r\n");
    const result = pasted(text);
    expect(result.positions.map((line) => line.name)).toEqual(["Кабель \"КСПВГ\" 4×0,5", "Стяжка"]);
    expect(result.positions[0]).toMatchObject({ quantity: "3", unit: "м" });
    expect(result.notes).toEqual(["Пропущено строк над заголовками: 2", "Столбцы без заголовка не перенесены: №3"]);
  });

  it("names unknown headers, keeps the 100-position limit, says what did not fit", () => {
    const rows = Array.from({ length: 105 }, (_, i) => `Позиция ${i + 1}\t1\tкрасный`);
    const result = pasted(["Наименование\tКоличество\tЦвет", ...rows].join("\n"));
    expect(result.positions).toHaveLength(100);
    expect(result.dropped).toBe(5);
    expect(result.notes).toContain("Не распознаны (пропущены): Цвет");
  });

  it("a block without headers fills from the focused cell; cells past «Примечание» are counted, merged blanks keep values", () => {
    const start = [{ ...emptyLine(), name: "Старое", unit: "м", price: "5" }];
    const result = pasted("1 000,5\t\tНет\n7 шт\tкг", start, 0, "quantity");
    expect(result.positions[0]).toMatchObject({ name: "Старое", quantity: "1\u202f000,5", unit: "м", quality_document: "Нет", price: "5" });
    expect(result.positions[1]).toMatchObject({ quantity: "7 шт", unit: "кг" }); // unit cell wins, the clash stays visible
    const wide = pasted("а\tб\tв\tг\tд\tе\tж\tз\tи\tк\tл\tм\tн", [emptyLine()], 0, "name");
    expect(wide.positions[0].comment).toBe("л");
    expect(wide.notes).toEqual(["Не поместилось справа от «Примечание» значений: 2"]);
  });
});

describe("dates and empties", () => {
  const header = { ...chooseProject(emptyHeader(), "c:621К.2"), delivery_point: MOSCOW };
  const line = { ...emptyLine(), name: "Х", quantity: "1", unit: "шт" };

  it("RQ-16: no deadline in the past, no plan date before the deadline", () => {
    expect(validateForm([line], { ...header, procurement_deadline: "2026-12-20" }, UNITS, TODAY).procurement_deadline).toBe("Срок закупки — не раньше сегодня");
    expect(validateForm([line], { ...header, procurement_deadline: TODAY }, UNITS, TODAY).procurement_deadline).toBeUndefined();
    const dated = { ...header, procurement_deadline: "2026-12-28" };
    expect(validateForm([line], { ...dated, planned_date: "2026-12-27" }, UNITS, TODAY).planned_date).toBe("Не раньше срока закупки 28.12.2026");
    expect(validateForm([{ ...line, planned_date: "2026-12-25" }], dated, UNITS, TODAY).rows[0].planned_date).toBe("Не раньше срока закупки 28.12.2026");
    expect(validateForm([{ ...line, planned_date: "2026-12-20" }], header, UNITS, TODAY).rows[0].planned_date).toBe("Не раньше сегодня");
    expect(validateForm([{ ...line, planned_date: "2026-12-28" }], dated, UNITS, TODAY).rows[0]).toEqual({});
  });

  it("RQ-17: an empty quantity says so instead of a grey «1» that is not a value", () => {
    expect(validateForm([{ ...line, quantity: "", unit: "" }], header, UNITS, TODAY).rows[0]).toEqual({ quantity: "Укажите количество", unit: "Укажите единицу" });
    expect(validateForm([{ ...line, quantity: "0" }], header, UNITS, TODAY).rows[0]).toEqual({ quantity: "Количество больше нуля" });
  });
});
