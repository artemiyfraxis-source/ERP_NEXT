import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { ProjectTechcard } from "./api";
import { EtkStationTop } from "./EtkOperationStation";
import { etkFigure } from "./etkDraw";
import { etkConnectorName, etkConnectorText, etkEndName, etkOperationEndpoint, etkTwinArticles } from "./etkEndpoint";
import { etkFigContext } from "./etkFigContext";
import { etkSolderContacts } from "./etkFigSolder";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkOpShortLabel } from "./etkSheetModel";
import { etkPinLinkInfo, etkPinLinks, etkSolderLayoutNote, etkStationPins, etkTopologyTarget } from "./etkStationData";

// Придуманные данные той же формы, что документы ЭТК «Сложной сборки»: три одинаковые 6-гнёздные колодки «Ф-6» и паяльный
// разъём «РМ-18» (физическая схема: концы — объекты с `epId`) или колодки «Ф-6» на сторонах А и В (концы — строки «А1» / «В1»).
type Row = Record<string, unknown>;
afterEach(cleanup);

const SERVICE = (count: number, end: string) => `провод 1, жила 1, конец ${end}; провод 1, жила 2, конец ${end}; всего концов: ${count} · № 0123456789abcdef`;
const wires = (pins: number[], name = "МГТФ 0,5") => [{ name, art: name, pins }];
const six = [1, 2, 3, 4, 5, 6];

/** Физическая схема: гнездо p колодки k → контакт (k-1)·6 + (7-p) разъёма X10 (перекрёст внутри колодки). */
function physicalDoc(): Row {
  const ids = ["b1", "e2", "e3"];
  const connections = ids.flatMap((epId, k) => six.map((pin, unit) => ({
    idx: 0, unit: k * 6 + unit, wire: "МГТФ 0,5",
    from: { end: { idx: 0, unit: k * 6 + unit, side: "A" }, kind: "pin", epId: "a1", pin: k * 6 + 7 - pin, conn: "РМ-18", label: "X10" },
    to: { end: { idx: 0, unit: k * 6 + unit, side: "B" }, kind: "pin", epId, pin, conn: "Ф-6", label: `X${k + 1}` },
  })));
  const insert = (k: number): Row => ({
    position: 2 + k, type: "insTerm", side: "B", connector: SERVICE(6, "В"), connector_article: "Ф-6", opKey: `insTermB${k + 1}`,
    operation_key: `INS::op:insTermB${k + 1}::B`, title: `Монтаж контактов в разъём X${k + 2} «X${k + 1}» — Ф-6`,
    fields: { wires: wires(six), pinout: true, epId: ids[k] },
  });
  const solder: Row = {
    position: 1, type: "solderConn", side: "A", connector: SERVICE(18, "А"), connector_article: "РМ-18", opKey: "solderConnA1",
    fields: { wires: wires(connections.map((item) => item.from.pin)), pinout: true, epId: "a1",
      links: connections.map((item) => ({ pin: item.from.pin, wire: item.wire, dir: "to", peer: item.to })) },
  };
  return { connections, operations: [solder, insert(0), insert(1), insert(2)] };
}

/** Ключи генератора: колодка А_k гнездо p → В_k гнездо 7-p; обозначения А — X1…X3, В — X4…X6. */
function keyDoc(latin = false): Row {
  const key = (side: string, k: number) => `${latin ? (side === "А" ? "A" : "B") : side}${k}`;
  const connections = [1, 2, 3].flatMap((k) => six.map((pin) => ({
    wire: "МГТФ 0,5",
    from: { end: key("А", k), conn: "Ф-6", label: `X${k}`, pin },
    to: { end: key("В", k), conn: "Ф-6", label: `X${k + 3}`, pin: 7 - pin },
  })));
  const insert = (side: "A" | "B", k: number, position: number): Row => ({
    position, type: "insTerm", side, connector: "Ф-6", connector_article: "Ф-6", opKey: `insTerm${side}${k}`, title: "INS | Монтаж терминалов",
    fields: { wires: wires(six), pinout: true },
  });
  return { connections, operations: [insert("A", 1, 1), insert("A", 2, 2), insert("A", 3, 3), insert("B", 1, 4), insert("B", 2, 5), insert("B", 3, 6)] };
}

const ops = (document: Row) => document.operations as Row[];
const row = (pin: number, wire = "МГТФ 0,5") => ({ connector: "", pin, wire, color: "", section: "" });

describe("Откуда → куда: свой физический разъём, а не все колодки с этим артикулом", () => {
  it("физическая схема (epId): у каждой из трёх одинаковых колодок — один дальний конец на гнездо", () => {
    const document = physicalDoc();
    [1, 2, 3].forEach((k) => {
      const link = etkPinLinks(document, ops(document)[k]);
      six.forEach((pin) => expect(link(row(pin))).toBe(`X10:${(k - 1) * 6 + 7 - pin}`));
    });
    expect(etkOperationEndpoint(document, ops(document)[2])).toMatchObject({ how: "epId", label: "X2", ambiguous: false });
    // Паяльный разъём: контакт 6 — гнездо 1 колодки X1.
    expect(etkPinLinks(document, ops(document)[0])(row(6))).toBe("X1:1");
    expect(etkPinLinks(document, ops(document)[0])(row(12))).toBe("X2:1");
  });

  it("ключи генератора «А2» / «В2» (кириллица и латиница): своя колодка и перекрёст 1 → 6", () => {
    for (const latin of [false, true]) {
      const document = keyDoc(latin);
      expect(etkPinLinks(document, ops(document)[1])(row(1))).toBe("X5:6");
      expect(etkPinLinks(document, ops(document)[4])(row(6))).toBe("X2:1");
      expect(etkOperationEndpoint(document, ops(document)[4])).toMatchObject({ how: "key", label: "X5" });
    }
  });

  it("ключ берётся и из operation_key, когда opKey нет", () => {
    const document = keyDoc();
    const operation = { ...ops(document)[2], opKey: undefined, operation_key: "INS_terminal_1.00::op:insTermA3::A" };
    expect(etkPinLinks(document, operation)(row(2))).toBe("X6:5");
  });

  it("один артикул на обеих сторонах без обозначений: дальний конец со стороной, перекрёст 1 → 4", () => {
    const connections = [1, 2, 3, 4].map((pin) => ({ wire: "МГТФ 0,5", from: { end: "А1", conn: "Ф-4", label: "", pin }, to: { end: "В1", conn: "Ф-4", label: "", pin: 5 - pin } }));
    const document = { connections, operations: [] };
    const a = { type: "insTerm", side: "A", connector_article: "Ф-4", opKey: "insTermA1", fields: { wires: wires([1, 2, 3, 4]) } };
    const b = { ...a, side: "B", opKey: "insTermB1" };
    expect(etkPinLinks(document, a)(row(1))).toBe("Ф-4 (сторона В):4");
    expect(etkPinLinks(document, b)(row(4))).toBe("Ф-4 (сторона А):1");
    // Прежний код находил гнездо 1 и как «откуда», и как «куда» и давал два конца; теперь — только свой.
    expect(etkPinLinks(document, a)(row(4)).split("\n")).toHaveLength(1);
  });

  it("два провода в одном гнезде, сросток и свободный конец — каждый на своей строке", () => {
    const document = {
      connections: [
        { wire: "ПВАМ 0,5 красный", from: { end: "А1", conn: "Ф-6", label: "X1", pin: 1 }, to: { end: "В1", conn: "Ф-6", label: "X4", pin: 1 } },
        { wire: "ПВАМ 0,5 синий", from: { end: "А1", conn: "Ф-6", label: "X1", pin: 1 }, to: { end: "С1", kind: "splice", label: "Сросток 1", conn: "" } },
        { wire: "ПВАМ 0,5 белый", from: { end: "А1", conn: "Ф-6", label: "X1", pin: 2 }, to: { end: "хвост", kind: "free", label: "", conn: "" } },
      ],
      operations: [],
    };
    const operation = { type: "insTerm", side: "A", connector_article: "Ф-6", opKey: "insTermA1", fields: { wires: [...wires([1], "ПВАМ 0,5 красный"), ...wires([1], "ПВАМ 0,5 синий"), ...wires([2], "ПВАМ 0,5 белый")] } };
    const link = etkPinLinks(document, operation);
    expect(link(row(1, "ПВАМ 0,5 красный"))).toBe("X4:1");
    expect(link(row(1, "ПВАМ 0,5 синий"))).toBe("С1");
    expect(link(row(2, "ПВАМ 0,5 белый"))).toBe("свободный конец");
    // Провод строки назван иначе, а в гнезде два провода — чужой конец не подставляется.
    expect(link(row(1, "ПВАМ 9 зелёный"))).toBe("");
  });

  it("название поставщика в строке и одна связь у гнезда — это она", () => {
    const document = keyDoc();
    const operation = { ...ops(document)[0], fields: { wires: wires(six, "Автомобильный провод ПВАМ (медный)") } };
    expect(etkPinLinks(document, operation)(row(1, "Автомобильный провод ПВАМ (медный)"))).toBe("X4:6");
    const named = { connections: (keyDoc().connections as Row[]).map((item) => ({ ...item, wire: "ПВАМ 0,35 красный" })), operations: [] };
    expect(etkPinLinks(named, operation)(row(1, "Автомобильный провод ПВАМ (медный)"))).toBe("X4:6");
  });

  it("старый документ без ключа и epId: один разъём с артикулом — его концы; несколько — названы все и «не определён»", () => {
    const one = { connections: [{ wire: "", from: { end: "A", conn: "Ф-6", label: "X1", pin: 1 }, to: { end: "B", conn: "Ф-2", label: "X9", pin: 2 } }], operations: [] };
    const plain = { type: "insTerm", side: "A", connector_article: "Ф-6", fields: { wires: wires(six) } };
    expect(etkPinLinkInfo(one, plain).link(row(1))).toBe("X9:2");
    expect(etkPinLinkInfo(one, plain).ambiguous).toBe(false);
    const many = keyDoc();
    const unknown = { type: "insTerm", side: "A", connector_article: "Ф-6", fields: { wires: wires(six) } };
    const info = etkPinLinkInfo(many, unknown);
    expect(info.ambiguous).toBe(true);
    expect(info.link(row(1)).split("\n")).toEqual(["X1:1 → X4:6", "X2:1 → X5:6", "X3:1 → X6:6"]);
  });

  it("таблицы соединений нет — концы из связей самой операции (`fields.links`)", () => {
    const document = physicalDoc();
    const solder = ops(document)[0];
    expect(etkPinLinks({ operations: [] }, solder)(row(13))).toBe("X3:6");
  });

  it("ни связей, ни своих концов: рёбра схемы; два одинаковых узла — пусто и «не определён»", () => {
    const topology = {
      nodes: [{ id: "n1", conn: "Ф-6", side: "A" }, { id: "n2", conn: "Ф-6", side: "A" }, { id: "s", conn: "Сростки", side: "" }],
      edges: [{ from: "n1", to: "s", wires: ["МГТФ 0,5"] }, { from: "n2", to: "s", wires: ["МГТФ 0,5"] }],
    };
    const operation = { type: "insTerm", side: "A", connector_article: "Ф-6", fields: { wires: wires(six) } };
    expect(etkTopologyTarget({ topology }, operation)("МГТФ 0,5")).toBe("");
    expect(etkPinLinkInfo({ topology }, operation, { topology: true })).toMatchObject({ ambiguous: true });
    const single = { nodes: topology.nodes.filter((node) => node.id !== "n2"), edges: topology.edges.slice(0, 1) };
    expect(etkPinLinks({ topology: single }, operation, { topology: true })(row(1))).toBe("Ф-6:1 → s");
    expect(etkPinLinks({}, operation, { topology: true })(row(1))).toBe("");
  });
});

/** Колодка А1 «Р-8» (X1): контакты 1–4 → В1 «Р-4» (X2), 5–8 → В2 «Р-4» (X3). Строк через В1 в таблице нет (сборщик не пишет
 *  провода через операцию, правленную вручную, и жилы с контактом на одном разъёме); свои концы В1 — в `fields.links`. */
function droppedDoc(physical: boolean, withLinks: boolean, edited = false): { document: Row; b1: Row } {
  const end = (side: "А" | "В", k: number, i: number) => (physical
    ? { end: { idx: 0, unit: i, side: side === "А" ? "A" : "B" }, kind: "pin", epId: `${side === "А" ? "a" : "b"}${k}` }
    : { end: `${side}${k}` });
  const pair = (i: number) => {
    const k = i < 4 ? 1 : 2, pin = (i % 4) + 1;
    return { wire: "МГТФ 0,5", from: { ...end("А", 1, i), conn: "Р-8", label: "X1", pin: i + 1 }, to: { ...end("В", k, i), conn: "Р-4", label: `X${k + 1}`, pin } };
  };
  const all = [0, 1, 2, 3, 4, 5, 6, 7].map(pair);
  const b1: Row = { position: 2, type: "insTerm", side: "B", connector: physical ? SERVICE(4, "В") : "Р-4", connector_article: "Р-4", opKey: "insTermB1",
    ...(edited ? { edited: { at: "17.12.2026" } } : {}),
    fields: { wires: wires([1, 2, 3, 4]), pinout: true, ...(physical ? { epId: "b1" } : {}),
      ...(withLinks ? { links: all.slice(0, 4).map((item) => ({ pin: item.to.pin, wire: item.wire, dir: "from", peer: item.from })) } : {}) } };
  return { document: { connections: all.slice(4), operations: [b1] }, b1 };
}

describe("своего конца нет в таблице соединений — соседняя колодка с тем же артикулом не подставляется", () => {
  for (const physical of [true, false]) {
    for (const edited of [false, true]) {
      it(`${physical ? "физическая схема" : "ключи «В1»"}${edited ? ", операция правлена вручную" : ""}: концы из fields.links, иначе пусто`, () => {
        const withLinks = droppedDoc(physical, true, edited);
        expect(etkPinLinks(withLinks.document, withLinks.b1)(row(1))).toBe("X1:1");
        expect(etkPinLinks(withLinks.document, withLinks.b1)(row(4))).toBe("X1:4");
        const bare = droppedDoc(physical, false, edited);
        const info = etkPinLinkInfo(bare.document, bare.b1, { topology: true });
        expect([1, 2, 3, 4].map((pin) => info.link(row(pin)))).toEqual(["", "", "", ""]);
        expect(info.ambiguous).toBe(false);
        // Заголовок и подпись рисунка — без чужого обозначения X3.
        expect(etkConnectorName(bare.document, bare.b1)).toBe("Р-4");
        expect(etkFigContext(bare.document, bare.b1).designation).toBeUndefined();
        expect(etkOperationEndpoint(bare.document, bare.b1)).toMatchObject({ label: "", how: "none" });
      });
    }
  }
});

describe("имя разъёма вместо служебного текста сборщика", () => {
  it("обозначение и артикул; хвост «№ …» и перечень концов — не имя", () => {
    const document = physicalDoc();
    expect(etkConnectorName(document, ops(document)[1])).toBe("X1 — Ф-6");
    expect(etkConnectorName(document, ops(document)[0])).toBe("X10 — РМ-18");
    expect(etkConnectorText({ connector: "разделка · № 5ca1677c461f9490" })).toBe("разделка");
    expect(etkConnectorText({ connector: SERVICE(48, "А") })).toBe("");
    expect(etkConnectorText({ connector: "12" })).toBe("");
    expect(etkConnectorName(keyDoc(), { connector: "Ф-6", connector_article: "Ф-6", side: "A" })).toBe("Ф-6");
  });

  it("дальний конец — по обозначению, без него — артикул; ключ — только у одинаковых колодок", () => {
    const document = keyDoc();
    const twins = etkTwinArticles({ connections: [{ from: { end: "А1", conn: "Ф-6" }, to: { end: "В1", conn: "Ф-6" } }, { from: { end: "В2", conn: "Ф-6" }, to: { end: "А2", conn: "Ф-2" } }] });
    expect(etkEndName({ end: "В1", conn: "Ф-6", label: "X79", pin: 3 }, twins)).toBe("X79:3");
    expect(etkEndName({ end: "В1", conn: "Ф-6", label: "", pin: 3 }, twins)).toBe("Ф-6 (В1):3");
    expect(etkEndName({ end: "А1", conn: "Ф-6", label: "", pin: 3 }, twins)).toBe("Ф-6 (сторона А):3");
    expect(etkEndName({ end: "А2", conn: "Ф-2", label: "", pin: 1 }, twins)).toBe("Ф-2:1");
    expect(etkTwinArticles(document).get("Ф-6")?.size).toBe(6);
  });

  it("сросток физической схемы (конец — объект) — его обозначение, не «[object Object]»", () => {
    expect(etkEndName({ end: { idx: 0, unit: 2, side: "B" }, kind: "splice", spliceId: "s1", label: "С3" })).toBe("С3");
    expect(etkEndName({ end: { idx: 0, unit: 2, side: "B" }, kind: "splice", spliceId: "s1", label: "" })).toBe("сросток s1");
    expect(etkEndName({ end: "С2", kind: "splice", label: "Сросток 2" })).toBe("С2");
  });

  it("одинаковые колодки физической схемы без обозначений — с местом по ключу операции", () => {
    const document = physicalDoc();
    (document.connections as Row[]).forEach((item) => { (item.to as Row).label = ""; });
    expect(etkPinLinks(document, ops(document)[0])(row(6))).toBe("Ф-6 (В1):1");
    expect(etkPinLinks(document, ops(document)[0])(row(12))).toBe("Ф-6 (В2):1");
    expect(etkPinLinks(document, ops(document)[2])(row(1))).toBe("X10:12");
  });

  it("строки гнёзд несут артикул, а не перечень концов", () => {
    const document = physicalDoc();
    expect(etkStationPins(ops(document)[1])[0].connector).toBe("Ф-6 · B");
  });
});

describe("короткая строка операции не теряет типоразмер трубки", () => {
  it("«ТУТ 16/8мм, черное» остаётся целиком", () => {
    expect(etkOpShortLabel("Надеть трубки: ТУТ 16/8мм, черное на жгут — 8 шт; ТУТ 40/20мм, черная на жгут — 1 шт"))
      .toBe("Надеть трубки: ТУТ 16/8мм, черное на жгут");
    expect(etkOpShortLabel("Резка трубок — ТУТ 2,4/0,8 мм 48×10 мм")).toBe("Резка трубок");
    expect(etkOpShortLabel("Надеть трубку ТУТ 2,4/0,8 мм, 48×10 мм")).toBe("Надеть трубку ТУТ 2,4/0,8 мм");
    expect(etkOpShortLabel("Резка трубки ТВ-50 ПВХ 8мм, 120 мм")).toBe("Резка трубки ТВ-50 ПВХ");
  });
});

describe("пайка разъёма без раскладки в справочнике", () => {
  it("контакт на строку; больше шести — рисунка нет, над таблицей «расположение контактов — по чертежу»", () => {
    const document = physicalDoc();
    const solder = ops(document)[0];
    expect(etkSolderContacts(solder)).toHaveLength(18);
    expect(etkSolderContacts(solder).find((item) => item.pin === 6)).toMatchObject({ far: "X1:1" });
    expect(etkFigure(solder, 0, etkFigContext(document, solder))).toBe("");
    expect(etkSolderLayoutNote(solder)).toBe("расположение контактов — по чертежу");
  });

  it("раскладка есть в справочнике — пометки «по чертежу» нет", () => {
    const solder = { ...ops(physicalDoc())[0], housing: { art: "РМ-18", kind: "round", n: 18, round: [{ pin: 1, x: 0, y: 0 }] } };
    expect(etkSolderLayoutNote(solder)).toBe("");
  });

  it("мало контактов: свой контакт с обозначением, провод «от» дальнего конца, без выдуманного вида", () => {
    const document = physicalDoc();
    const few = { ...ops(document)[0], fields: { ...(ops(document)[0].fields as Row), wires: wires([6, 5]) } };
    const svg = etkFigure(few, 0, etkFigContext(document, few));
    expect(svg).toContain('data-fig="solder"');
    expect(svg).toContain("X10 РМ-18 · расположение контактов — по чертежу");
    const one = { ...few, fields: { ...(few.fields as Row), wires: wires([6]) } };
    expect(etkFigure(one, 0, etkFigContext(document, one))).not.toContain("по чертежу");
    expect(svg).toContain("→ X10:6");
    expect(svg).toContain("от X1:1");
    expect(svg).not.toMatch(/провод 1, жила|всего концов/);
    expect(etkSolderLayoutNote(few)).toBe("");
  });
});

describe("экран и печать листа", () => {
  it("«У станка»: заголовок с обозначением, один конец на гнездо, служебного текста нет", () => {
    const document = physicalDoc();
    const { container } = render(<EtkStationTop operation={ops(document)[2]} allOps={ops(document)} document={document} />);
    const box = screen.getByRole("heading", { name: "Присоединения X2 — Ф-6" }).closest("section") as HTMLElement;
    expect(within(box).getAllByRole("row")[1]).toHaveTextContent("X10:12");
    expect(container.textContent).not.toMatch(/провод 1, жила|всего концов|№ 0123/);
    expect(within(box).queryByText(/не определён/)).toBeNull();
  });

  it("разъём не определён — предупреждение и концы каждого кандидата со своим именем", () => {
    const document = keyDoc();
    const unknown = { position: 9, type: "insTerm", side: "A", connector: "Ф-6", connector_article: "Ф-6", fields: { wires: wires(six), pinout: true } };
    render(<EtkStationTop operation={unknown} allOps={[...ops(document), unknown]} document={document} />);
    expect(screen.getByText(/Разъём операции не определён: показаны концы всех разъёмов Ф-6/)).toBeInTheDocument();
    expect(screen.getAllByText(/X1:1 → X4:6/).length).toBeGreaterThan(0);
  });

  it("печать и экран дают одно и то же «Откуда → куда», и по рёбрам схемы тоже", () => {
    const topology = { nodes: [{ id: "n1", conn: "Ф-6", side: "A" }, { id: "s", conn: "Сростки", side: "" }], edges: [{ from: "n1", to: "s", wires: ["МГТФ 0,5"] }] };
    const operation = { position: 1, type: "insTerm", side: "A", connector: "Ф-6", connector_article: "Ф-6", fields: { wires: wires([1, 2]), pinout: true } };
    const document: Row = { topology, operations: [operation] };
    const { container } = render(<EtkStationTop operation={operation} allOps={[operation]} document={document} />);
    const screenCells = Array.from(container.querySelectorAll(".etk-st-link")).map((cell) => cell.textContent);
    expect(screenCells).toEqual(["Ф-6:1 → s", "Ф-6:2 → s"]);
    const html = etkStationDocumentHtml("Л", { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 1, status: "Выдана", updated_at: "2026-12-10T10:00:00Z",
      document: { kit: { part_quantity: "1" }, ...document } } as unknown as ProjectTechcard);
    screenCells.forEach((cell) => expect(html).toContain(`<td>${cell}</td>`));
  });

  it("печать листа операции: тот же заголовок и концы, пометка «по чертежу» у пайки без рисунка", () => {
    const document = physicalDoc();
    const card = { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут ЖД-1", revision: 1, status: "Выдана", updated_at: "2026-12-10T10:00:00Z",
      document: { kit: { part_quantity: "3" }, ...document } } as unknown as ProjectTechcard;
    const html = etkStationDocumentHtml("Листы", card);
    expect(html).toContain("Присоединения X2 — Ф-6");
    expect(html).toContain("Присоединения X10 — РМ-18");
    expect(html).toContain("расположение контактов — по чертежу");
    expect(html).not.toMatch(/провод 1, жила|всего концов/);
    expect(html).not.toContain("X10:2<br>");
  });
});
