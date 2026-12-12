import { describe, expect, it } from "vitest";
import { etkContactArticle, etkPinLinks, etkTopologyTarget } from "./etkStationData";

// Демо-данные: колодка 999-A (сторона A) соединена со сростком и с колодкой 999-B; провода названы.
const document = {
  topology: {
    nodes: [{ id: "999-A", conn: "999-A", side: "A" }, { id: "Сростки", conn: "Сростки ×2", side: "" }, { id: "999-B", conn: "999-B", side: "B" }],
    edges: [
      { from: "999-A", to: "Сростки", wires: ["ПВАМ 0,35 красный", "ПВАМ 0,5 черный"] },
      { from: "999-A", to: "999-B", wires: ["ПВАМ 0,5 черный", "ПВАМ 0,35 зеленый"] },
    ],
  },
  operations: [
    { position: 1, type: "prsTerm", components: [{ art: "T-100" }] },
    { position: 2, type: "insTerm", connector_article: "999-A", side: "A", semis: [{ name: "Терминалы обжаты", source: "операция 1" }] },
  ],
};
const operation = document.operations[1];

describe("etkTopologyTarget", () => {
  it("провод в одном ребре разъёма — узел на другом конце", () => {
    const target = etkTopologyTarget(document, operation);
    expect(target("ПВАМ 0,35 красный")).toBe("Сростки");
    expect(target("пвам 0,35  зеленый")).toBe("999-B");
  });

  it("одноимённые провода в двух рёбрах и неизвестный провод — ничего", () => {
    const target = etkTopologyTarget(document, operation);
    expect(target("ПВАМ 0,5 черный")).toBe("");
    expect(target("ПВАМ 9 синий")).toBe("");
  });

  it("узла разъёма в схеме нет — ничего", () => {
    expect(etkTopologyTarget(document, { ...operation, connector_article: "000" })("ПВАМ 0,35 красный")).toBe("");
  });
});

describe("etkPinLinks: рёбра схемы только по запросу экрана", () => {
  const row = { connector: "999-A · A", pin: 1, wire: "ПВАМ 0,35 красный", color: "", section: "" };

  it("печать (без параметра) без таблицы соединений связей не показывает", () => {
    expect(etkPinLinks(document, operation)(row)).toBe("");
  });

  it("экран берёт узел с другого конца ребра", () => {
    expect(etkPinLinks(document, operation, { topology: true })(row)).toBe("999-A:1 → Сростки");
  });

  it("таблица соединений документа главнее рёбер", () => {
    const withTable = { ...document, connections: [{ from: { conn: "999-A", pin: "1", end: "A" }, to: { conn: "X2", pin: "2", end: "" }, wire: "ПВАМ 0,35 красный" }] };
    expect(etkPinLinks(withTable, operation, { topology: true })(row)).toBe("X2:2");
  });
});

describe("etkContactArticle", () => {
  it("артикул контакта — из операции обжима, которая отдаёт полуфабрикат", () => {
    expect(etkContactArticle(document, operation)).toBe("T-100");
  });

  it("из названий полуфабрикатов, когда источника нет; разные контакты — пусто", () => {
    const named = { semis: [{ name: "ПВАМ 0,5, обжатый терминал 173681-1" }, { name: "ПВАМ 0,35, обжатый терминал 173681-1" }] };
    expect(etkContactArticle({}, named)).toBe("173681-1");
    expect(etkContactArticle({}, { semis: [{ name: "а, обжатый терминал 1" }, { name: "б, обжатый терминал 2" }] })).toBe("");
    expect(etkContactArticle({}, { semis: [] })).toBe("");
  });
});

describe("etkPinLinks: дальний конец связи", () => {
  const end = (conn: string, pin: string, label = "") => ({ conn, pin, label, end: "A" });
  const near = end("999-A", "1", "X1");
  const row = (wire: string, pin = 1) => ({ connector: "999-A · A", pin, wire, color: "", section: "" });
  const doc = (connections: unknown[]) => ({ connections, operations: [] });

  it("разъём — «X2:1», сросток — его имя, свободный хвост — «свободный конец»", () => {
    const connections = [
      { wire: "ПВАМ 0,35 красный", from: near, to: end("999-B", "1", "X2") },
      { wire: "ПВАМ 0,5 черный", from: { ...near, pin: "2" }, to: { end: "С1", kind: "splice", label: "Сросток 1", conn: "" } },
      { wire: "ПВАМ 0,5 синий", from: { ...near, pin: "3" }, to: { end: "хвост", kind: "free", label: "", conn: "" } },
    ];
    const link = etkPinLinks(doc(connections), operation);
    expect(link(row("ПВАМ 0,35 красный", 1))).toBe("X2:1");
    expect(link(row("ПВАМ 0,5 черный", 2))).toBe("С1");
    expect(link(row("ПВАМ 0,5 синий", 3))).toBe("свободный конец");
  });

  it("гнездо стоит в конце «куда» — дальним будет «откуда»", () => {
    const link = etkPinLinks(doc([{ wire: "ПВАМ 0,35 красный", from: end("999-B", "4", "X3"), to: near }]), operation);
    expect(link(row("ПВАМ 0,35 красный"))).toBe("X3:4");
  });

  it("два одноимённых провода в одном гнезде — оба дальних конца, каждый в своей строке; без связи — пусто", () => {
    const connections = [
      { wire: "ПВАМ 0,5 черный", from: near, to: end("999-B", "1", "X2") },
      { wire: "ПВАМ 0,5 черный", from: near, to: { end: "С2", kind: "splice", label: "", conn: "" } },
    ];
    const link = etkPinLinks(doc(connections), operation);
    expect(link(row("ПВАМ 0,5 черный"))).toBe("X2:1\nС2");
    expect(link(row("ПВАМ 0,5 черный", 5))).toBe("");
    expect(link(row("ПВАМ 9 синий"))).toBe("");
  });

  it("без таблицы соединений рёбра схемы работают как раньше", () => {
    expect(etkPinLinks(document, operation, { topology: true })({ connector: "", pin: 1, wire: "ПВАМ 0,35 зеленый", color: "", section: "" })).toBe("999-A:1 → 999-B");
  });
});
