import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ProjectTechcard } from "./api";
import { EtkStationTop } from "./EtkOperationStation";
import { withCoreColors } from "./etkCoreColors";
import type { EtkHousing } from "./etkDraw";
import { etkFigure } from "./etkDraw";
import { etkFigHousing } from "./etkFigures";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkStationPins } from "./etkStationData";

// Цепи жил в «Присоединениях» и рисунке колодки: шнур с четырьмя одноцветными жилами. Данные выдуманные.
type Row = Record<string, unknown>;
const housing: EtkHousing = { title: "Connfly DS1071", art: "DS1071-04F", rows: 1, cols: 4, n: 4, kind: "grid", color: "#efe6cf", latch: "ramp",
  cavity: "square", labels: null, grid: [[1, 2, 3, 4]], round: null, conf: "high", note: "", pitch: 2.54 };
const cable = (extra: Row = {}) => ({ art: "SRV-4", name: "SRV-4", qty: 1, cores: 4, length: 300, ...extra });

function doc(cableExtra: Row, pinout: Row = {}, pins = [1, 2, 3, 4]): Row {
  return {
    kit: { project: "999К.1", index: "КБ1", name: "Шнур", part_quantity: "10" },
    build_config: { wires: [cable(cableExtra)], pinout },
    operations: [{ position: 1, type: "insTerm", side: "A", connector: "X1", connector_article: "DS1071-04F", housing,
      fields: { wires: [{ art: "SRV-4", name: "SRV-4", qty: 1, length: 300, pins }] } }],
  };
}
const WHITE = { coreColors: ["белый", "белый", "белый", "белый"] };
const NETS = [{ pos: 0, unit: 2, net: "MCU.RX" }, { pos: 0, unit: 3, net: "MCU.TX" }, { pos: 0, unit: 1, net: "MCU.0V" }];
const opOf = (document: Row) => withCoreColors(document.operations as Row[], document)[0];

describe("цепи жил в присоединениях", () => {
  it("цепи по жилам доходят до гнёзд: жила k — в гнезде pins[k]", () => {
    const rows = etkStationPins(opOf(doc(WHITE, { nets: NETS })));
    expect(rows.filter((row) => !row.empty).map((row) => [row.pin, row.net])).toEqual([[1, undefined], [2, "MCU.0V"], [3, "MCU.RX"], [4, "MCU.TX"]]);
  });

  it("цепи без цветов жил тоже читаются", () => {
    const rows = etkStationPins(opOf(doc({}, { nets: NETS })));
    expect(rows.find((row) => row.pin === 3)?.net).toBe("MCU.RX");
  });

  it("экран: цепь жилы по номеру в контактах — кабель с гнёздами не по порядку", () => {
    const rows = etkStationPins(opOf(doc(WHITE, { nets: [{ pos: 0, unit: 0, net: "A" }] }, [4, 3, 2, 1])));
    expect(rows.find((row) => row.pin === 4)?.net).toBe("A");
    expect(rows.find((row) => row.pin === 1)?.net).toBeUndefined();
  });

  const top = (document: Row) => render(<EtkStationTop operation={opOf(document)} allOps={[opOf(document)]} document={document} />);

  it("экран: колонка «Цепь» есть, когда цепь задана хотя бы у одного гнезда", () => {
    top(doc(WHITE, { nets: [{ pos: 0, unit: 1, net: "MCU.0V" }] }));
    const table = screen.getAllByRole("table").find((item) => within(item).queryByRole("columnheader", { name: "Гнездо" }))!;
    expect(within(table).getByRole("columnheader", { name: "Цепь" })).toBeTruthy();
    expect(within(table).getByText("MCU.0V")).toBeTruthy();
    expect(screen.queryByText(/жилы одного цвета/)).toBeNull();
  });

  it("экран: одноцветные жилы без цепей — колонки нет, под таблицей заметка", () => {
    top(doc(WHITE));
    expect(screen.queryByRole("columnheader", { name: "Цепь" })).toBeNull();
    expect(screen.getByText("жилы одного цвета — соответствие гнёздам по чертежу")).toBeTruthy();
  });

  it("экран: разноцветные жилы без цепей — как раньше, ни колонки, ни заметки", () => {
    top(doc({ coreColors: ["красный", "чёрный", "жёлтый", "зелёный"] }));
    expect(screen.queryByRole("columnheader", { name: "Цепь" })).toBeNull();
    expect(screen.queryByText(/жилы одного цвета/)).toBeNull();
  });

  it("рисунок колодки: цепь после названия провода в списке и на виде сверху; без цепей — как раньше", () => {
    const svg = etkFigHousing(opOf(doc(WHITE, { nets: NETS })) as never);
    expect(svg.match(/MCU\.RX/g)?.length).toBe(2);
    expect(svg.replace(/<[^>]+>/g, "")).toContain("SRV-4, белый · MCU.TX");
    const plain = etkFigHousing(opOf(doc(WHITE)) as never);
    expect(plain).not.toContain("MCU");
    expect(plain).toContain("SRV-4, белый");
    expect(etkFigure(opOf(doc(WHITE, { nets: NETS })) as never)).toContain("MCU.RX");
  });

  it("печать листа: колонка «Цепь», заметка об одноцветных жилах, документ без цепей и цветов — без обеих", () => {
    const html = (document: Row) => etkStationDocumentHtml("Л", { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Шнур", revision: 1, status: "Выдана", updated_at: "2026-12-12T10:00:00Z", document } as unknown as ProjectTechcard);
    const withNets = html(doc(WHITE, { nets: NETS }));
    expect(withNets).toContain("<th>Цепь</th>");
    expect(withNets).toContain("<b>MCU.RX</b>");
    expect(withNets).not.toContain("жилы одного цвета");
    const same = html(doc(WHITE));
    expect(same).not.toContain("<th>Цепь</th>");
    expect(same).toContain("жилы одного цвета — соответствие гнёздам по чертежу");
    const old = html(doc({}));
    expect(old).not.toContain("<th>Цепь</th>");
    expect(old).not.toContain("жилы одного цвета");
  });
});
