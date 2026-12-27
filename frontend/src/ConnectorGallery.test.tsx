import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectorGallery, countsText, strictSections, terminalRows, wireText } from "./ConnectorGallery";
import { ApiError, referencesApi, type ConnectorSeries, type ConnectorTerminal } from "./api";
import { connectorModel, hasModel } from "./connectorModel";
import { blockLines, listHeads } from "./test/blocks";

/* «База данных → Разъёмы» по сериям (владелец 10.10.2026): список серий → серия со всеми корпусами, вилками на плату,
   терминалами; «Проверить артикул» открывает серию и подсвечивает корпус. */

const ghBody = { extra: 2.5, h: 2.85, len: 5.7, lock_inset: 2.5, lock_h: 1.3, win: [0.7, 1.2] };
const gh = (n: number) => ({
  art: `GHR-0${n}V-S`, family: "jst-gh", title: "JST GH", pitch: 1.25, rows: 1, cols: n, n, kind: "grid", color: "#efe6cf",
  latch: "ramp", cavity: "square", labels: null, grid: [Array.from({ length: n }, (_, i) => i + 1)], round: null,
  conf: "high", src: "JST eGH, Housing", note: "", body: ghBody, model: "plate",
});
const housing = (n: number) => ({ article: `GHR-0${n}V-S`, n, housing: gh(n), headers: [
  { title: "Вилка на плату SMD, вертикальная", article: `BM0${n}B-GHS-TBT` },
  { title: "Вилка на плату SMD, угловая", article: `SM0${n}B-GHS-TB` },
] });
const GH: ConnectorSeries = {
  id: "jst-gh", title: "JST GH", maker: "JST", range_checked: true, range_src: "JST eGH, Housing",
  datasheet: "https://www.jst-mfg.com/product/pdf/eng/eGH.pdf", note: "",
  variants: [{ title: "Корпус", family: "jst-gh", housings: [housing(2), housing(3), housing(4)] }],
  terminals: [{ article: "SSHL-002T-P0.2", maker: "JST", product: "GHD, GH", series: "GHDR, GHR", kind: "гнездо",
    awg_from: "30", awg_to: "26", mm2_from: "0,05", mm2_to: "0,12", strip: "1,7", applicator: "S4/M4/A4", crimp_height: "26 AWG: 0,62; 28 AWG: 0,70", pull_force: "26 AWG: 15; 28 AWG: 12",
    ins_crimp_height: "26 AWG: 1,35–1,50" }],
  wire: { awg_thin: 30, awg_thick: 26, mm2_min: 0.05, mm2_max: 0.12 },
  housing_count: 3, counts: [2, 3, 4], pitch: 1.25, color: "#efe6cf", checked: true, sample: housing(2),
  category: "Провод — плата", catalog: [],
};
const MINIFIT: ConnectorSeries = {
  ...GH, id: "molex-minifit-jr", title: "Molex Mini-Fit Jr.", maker: "Molex", range_checked: false, range_src: "", datasheet: "",
  variants: [{ title: "Molex Mini-Fit Jr.", family: "molex-minifit-jr", housings: [{ article: "39012080", n: 8, headers: [],
    housing: { ...gh(4), art: "39012080", family: "molex-minifit-jr", title: "Molex Mini-Fit Jr.", rows: 2, cols: 4, n: 8, model: "",
      grid: [[8, 7, 6, 5], [4, 3, 2, 1]], pitch: 4.2 } }] }],
  terminals: [], wire: null, housing_count: 1, counts: [8], pitch: 4.2,
};
MINIFIT.sample = MINIFIT.variants[0].housings[0];
// A series known only from БД.ТЕР: no housings, the picture of the closest shape, one terminal.
const MQS: ConnectorSeries = {
  ...GH, id: "te-mqs", title: "TE MQS", maker: "TE", category: "Автомобильные", range_checked: false, range_src: "", datasheet: "",
  variants: [], housing_count: 0, counts: [], pitch: null, checked: false, wire: null,
  terminals: [{ ...GH.terminals[0], article: "929939-3", maker: "TE", product: "MQS", series: "MQS" }],
  sample: { ...housing(2), article: "" },
};

// Keep the API fixture local: the Docker web stage does not include RF backend data.
const smaSpec = {
  title: "SMA",
  standard: [{ doc: "MIL-STD-348B", fig: "310-1 / 310-2",
    url: "https://landandmaritimeapps.dla.mil/Downloads/MilSpec/Docs/MIL-STD-348/std348.pdf" }],
  bodies: [
    { id: "sma-132114", title: "Вилка прямая под обжим, RG-174 / RG-316", gender: "male", angle: 0,
      pin_type: "пайка", shield_type: "обжим", cables: ["RG-174", "RG-316"], src: "Amphenol RF 132114", segments: [],
      sources: [{ title: "Amphenol RF 132114, чертёж A, лист 2 из 2", url: "https://www.amphenolrf.com/en-us/assets/file/4065789553/" }],
      interface: {
        depth: { min: .38, max: 1.14, src: "MIL-STD-348B, fig. 310-1, E: уступ штыря → REF" },
        thread: { value: "1/4-36 UNS-2B", src: "MIL-STD-348B, fig. 310-1" },
        hex: { value: 8, src: "Amphenol RF 132114, чертёж A, лист 2 из 2: 8.00 HEX" },
        ref_plane: { value: 0, src: "MIL-STD-348B, fig. 310-1: REF" },
      } },
    { id: "sma-132117", title: "Розетка прямая под обжим, RG-174 / RG-316", gender: "female", angle: 0,
      pin_type: "пайка", shield_type: "обжим", cables: ["RG-174", "RG-316"], src: "Amphenol RF 132117", segments: [],
      sources: [{ title: "Amphenol RF 132117, чертёж производителя", url: "https://www.amphenolrf.com/en-us/assets/file/4065786200/" }],
      interface: {
        depth: { min: 1.88, max: 2.23, src: "MIL-STD-348B, fig. 310-2: H+G" },
        thread: { value: "1/4-36 UNS-2A", src: "MIL-STD-348B, fig. 310-2" },
        ref_plane: { value: 0, src: "MIL-STD-348B, fig. 310-2: REF" },
      } },
  ],
};

const SMA: ConnectorSeries = {
  ...MQS, id: "rf-sma", category: "ВЧ", maker: "MIL-STD-348B / IEC 61169-15", terminals: [], sample: null,
  ...smaSpec, body_count: smaSpec.bodies.length,
  sources: smaSpec.standard.map((doc) => ({ title: `${doc.doc}, ${doc.fig}`, url: doc.url })),
  note: "Показаны документированные корпуса; полный модельный ряд и отсутствующие размеры не подтверждены.",
};
const MCX: ConnectorSeries = {
  ...SMA, id: "rf-mcx", title: "MCX", maker: "", bodies: [], body_count: 0, standard: [], sources: [], note: "",
};

function mockApi(series = [GH, MINIFIT, MQS]) {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    const body = path === "/api/techcards/connector-series" ? { series, match: null }
      : path === "/api/techcards/connector-series?article=GHR-03V-S" ? { series, match: { series: "jst-gh", article: "GHR-03V-S", housing: gh(3) } }
        : path.startsWith("/api/techcards/connector-series?article=") ? { series, match: null }
          : null;
    if (!body) throw new Error(`Unexpected request: ${path}`);
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return paths;
}

beforeEach(() => { window.history.replaceState(null, "", "/"); });
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState(null, "", "/"); });

// The series list is a table in blocks by type (25.10.2026): a row per series, a click opens it.
const rowOf = (title: string) => screen.getByText(title, { selector: "td.key strong" }).closest("tr") as HTMLElement;
const seriesRow = async (title: string) => (await screen.findByText(title, { selector: "td.key strong" })).closest("tr") as HTMLElement;
const cellOf = (row: HTMLElement, header: string) => row.querySelectorAll("td")[listHeads().findIndex((head) => head.textContent === header)];

describe("ConnectorGallery — разъёмы по сериям", () => {
  it("shows documented SMA bodies, dimensions and sources without an empty section drawing", async () => {
    mockApi([SMA, MCX]);
    render(<ConnectorGallery />);
    const row = await seriesRow("SMA");
    expect(cellOf(row, "Состояние")).toHaveTextContent("по MIL-STD-348B");
    expect(cellOf(row, "Корпусов")).toHaveTextContent(/^2$/);
    expect(screen.getByText(/2 серии · 2 корпуса/)).toBeInTheDocument();
    fireEvent.click(row);
    const view = document.querySelector(".conn-series-view") as HTMLElement;
    expect(within(view).getByText("по MIL-STD-348B")).toHaveClass("order-chip");
    expect(within(view).queryByText("корпуса не добавлены")).toBeNull();
    const table = within(within(view).getByRole("region", { name: "Корпуса SMA" })).getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((head) => head.textContent?.replace(/[↑↓↕]/g, "").trim()))
      .toEqual(["Исполнение", "Вилка / розетка", "Тип контакта", "Тип экрана", "Кабели", "Заглубление", "Резьба", "Ключ", "Источник"]);
    for (const [index, body] of smaSpec.bodies.entries()) {
      const bodyRow = within(table).getByText(body.title).closest("tr")!;
      const cells = within(bodyRow).getAllByRole("cell");
      expect(cells.slice(0, 8).map((cell) => cell.textContent)).toEqual([
        body.title, index === 0 ? "вилка (штыри)" : "розетка (гнёзда)", "пайка", "обжим", "RG-174 / RG-316",
        index === 0 ? "0,38…1,14 мм" : "1,88…2,23 мм", body.interface.thread.value, index === 0 ? "8 мм" : "—",
      ]);
      expect(within(bodyRow).getByText(index === 0 ? "0,38…1,14 мм" : "1,88…2,23 мм"))
        .toHaveAttribute("title", body.interface.depth.src);
      for (const source of body.sources) expect(within(bodyRow).getByRole("link", { name: source.title }))
        .toHaveAttribute("href", source.url);
    }
    expect(within(view).queryByRole("img", { name: /^Разрез:/ })).toBeNull();
    expect(view.querySelector(".conn-housing")).toBeNull();
  });

  it("keeps MCX without bodies in the missing-body filter and warning state", async () => {
    mockApi([SMA, MCX]);
    render(<ConnectorGallery />);
    await seriesRow("MCX");
    fireEvent.click(screen.getByRole("button", { name: /^Корпуса не добавлены · 1/ }));
    expect(screen.queryByText("SMA", { selector: "td.key strong" })).toBeNull();
    const row = rowOf("MCX");
    expect(cellOf(row, "Состояние")).toHaveTextContent("корпуса не добавлены");
    fireEvent.click(row);
    const view = document.querySelector(".conn-series-view") as HTMLElement;
    expect(within(view).getByText("корпуса не добавлены")).toHaveClass("tone-warn");
    expect(within(view).queryByRole("region", { name: "Корпуса MCX" })).toBeNull();
  });

  it("draws a documented section when segments are present, using the sourced REF coordinate", async () => {
    // Synthetic geometry exercises rendering, not SMA dimensions.
    const body = { ...SMA.bodies![0], segments: [
      { part: "body" as const, x_from: 0, x_to: 10, r_in: 1, r_out: 3, src: "Тест" },
      { part: "contact" as const, x_from: 1, x_to: 9, r_in: 0, r_out: .5, src: "Тест" },
    ], interface: { ...SMA.bodies![0].interface, ref_plane: { value: 2, src: "Тест" } } };
    mockApi([{ ...SMA, bodies: [body], body_count: 1 }]);
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("SMA"));
    const section = screen.getByRole("img", { name: `Разрез: ${body.title}` });
    expect(section.querySelector('[data-contact="pin"]')).not.toBeNull();
    expect(section).toHaveTextContent("заглубление 0,38…1,14 мм");
    expect(section).toHaveTextContent("REF");
    const dimension = section.querySelector('[data-part="contact-depth"] line');
    expect(Number(dimension?.getAttribute("x1"))).toBeGreaterThan(40);
  });

  it("lists series, not housings, with their contact range and check state", async () => {
    mockApi();
    render(<ConnectorGallery />);
    const row = await seriesRow("JST GH");
    expect(listHeads().map((head) => head.textContent)).toEqual(["Серия", "Производитель", "Шаг, мм", "Контактов", "Корпусов", "Терминалов", "Провод", "Состояние"]);
    expect(["Шаг, мм", "Контактов", "Корпусов", "Состояние"].map((header) => cellOf(row, header).textContent))
      .toEqual(["1,25", "2–4", "3", "по каталогу JST"]);
    expect(cellOf(rowOf("Molex Mini-Fit Jr."), "Состояние")).toHaveTextContent("диапазон не сверен");
    expect(screen.getByText(/3 серии · 4 корпуса/)).toBeInTheDocument();
    expect(screen.queryByText("GHR-03V-S")).toBeNull();
  });

  it("puts the series in a block per type with a count; the search goes through every block, also by a terminal article", async () => {
    mockApi();
    render(<ConnectorGallery />);
    await seriesRow("JST GH");
    expect(blockLines()).toEqual(["Провод — плата · 2", "Автомобильные · 1"]);
    // the quick filters say what a series lacks
    fireEvent.click(screen.getByRole("button", { name: /^Корпуса не добавлены · 1/ }));
    expect(blockLines()).toEqual(["Автомобильные · 1"]);
    fireEvent.click(screen.getByRole("button", { name: /^Все · 3/ }));
    fireEvent.change(screen.getByLabelText("Серия или артикул корпуса"), { target: { value: "929939" } });
    expect(blockLines()).toEqual(["Автомобильные · 1"]); // an empty block is not shown
    expect(screen.queryByText("JST GH", { selector: "td.key strong" })).toBeNull();
  });

  it("shows a series without housings as «корпуса не добавлены» with its terminals", async () => {
    mockApi();
    render(<ConnectorGallery />);
    const card = await seriesRow("TE MQS");
    expect(cellOf(card, "Терминалов")).toHaveTextContent(/^1$/);
    expect(cellOf(card, "Состояние")).toHaveTextContent("корпуса не добавлены");
    fireEvent.click(card);
    expect(screen.getByRole("heading", { name: "TE MQS", level: 2 })).toBeInTheDocument();
    const view = document.querySelector(".conn-series-view") as HTMLElement;
    expect(within(view).getByText("корпуса не добавлены")).toBeInTheDocument();
    expect(within(view).getByText("929939-3")).toBeInTheDocument();
    expect(screen.queryByText("нумерация не сверена с чертежом")).toBeNull();
  });

  it("opens a series with every housing, its board headers, terminals, wire range and the maker drawing", async () => {
    mockApi();
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("JST GH"));
    expect(screen.getByRole("heading", { name: "JST GH", level: 2 })).toBeInTheDocument();
    for (const article of ["GHR-02V-S", "GHR-03V-S", "GHR-04V-S"]) expect(screen.getByText(article)).toBeInTheDocument();
    expect(screen.getByText("BM04B-GHS-TBT")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Чертёж производителя (PDF)" })).toHaveAttribute("href", GH.datasheet);
    expect(screen.getByText("провод AWG 30–26 · 0,05–0,12 мм²")).toBeInTheDocument();
    expect(screen.getByText("SSHL-002T-P0.2")).toBeInTheDocument();
    for (const title of ["Обжим по жиле, мм", "Обжим по изоляции, мм", "Отрыв, Н", "AWG"]) expect(screen.getByText(title)).toBeInTheDocument();
    // a row per section: the AWG in its own column, the values bare (the unit is in the header), the contact once
    const table = screen.getByText("SSHL-002T-P0.2").closest("table") as HTMLElement;
    const rows = within(table).getAllByRole("row").slice(1).map((row) => Array.from(row.querySelectorAll("td")).map((cell) => cell.textContent));
    const heads = within(table).getAllByRole("columnheader").map((head) => head.textContent);
    const at = (row: number, head: string) => rows[row][heads.indexOf(head)];
    expect(rows).toHaveLength(2);
    expect([at(0, "AWG"), at(1, "AWG")]).toEqual(["26", "28"]);
    expect([at(0, "Обжим по жиле, мм"), at(1, "Обжим по жиле, мм")]).toEqual(["0,62", "0,70"]);
    expect([at(0, "Обжим по изоляции, мм"), at(1, "Обжим по изоляции, мм")]).toEqual(["1,35–1,50", "—"]);
    expect([at(0, "Отрыв, Н"), at(1, "Отрыв, Н")]).toEqual(["15", "12"]);
    expect(at(0, "Артикул контакта")).toBe("SSHL-002T-P0.2");
    expect(at(1, "Артикул контакта")).toBe("");
    expect(screen.getAllByRole("img", { name: /^Вид сверху GHR/ })).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "← Все серии" }));
    expect(await seriesRow("JST GH")).toBeInTheDocument();
  });

  it("draws a housing without a drawing template the same way: top view and the numbered face", async () => {
    mockApi();
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("Molex Mini-Fit Jr."));
    const card = screen.getByText("39012080").closest(".conn-housing") as HTMLElement;
    expect(within(card).getByRole("img", { name: "Вид сверху 39012080" })).toBeInTheDocument();
    expect(within(card).getByRole("img", { name: "Вид со стороны проводов" })).toBeInTheDocument();
    expect(screen.getByText("В «Терминалы» нет контактов этой серии.")).toBeInTheDocument();
  });

  it("keeps the opened series in the address: reload reopens it, going back to the list clears it", async () => {
    mockApi();
    const view = render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("JST GH"));
    expect(new URLSearchParams(window.location.search).get("series")).toBe(GH.id);
    view.unmount();
    render(<ConnectorGallery />);
    expect(await screen.findByRole("heading", { name: "JST GH", level: 2 })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← Все серии" }));
    expect(window.location.search).toBe("");
  });

  it("«Проверить артикул» opens the series and marks the housing", async () => {
    mockApi();
    render(<ConnectorGallery />);
    await seriesRow("JST GH");
    fireEvent.change(screen.getByLabelText("Серия или артикул корпуса"), { target: { value: "GHR-03V-S" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить артикул" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "JST GH", level: 2 })).toBeInTheDocument());
    expect(screen.getByText("GHR-03V-S").closest(".conn-housing")).toHaveClass("conn-hit");
    expect(screen.getByText("GHR-02V-S").closest(".conn-housing")).not.toHaveClass("conn-hit");

    fireEvent.click(screen.getByRole("button", { name: "← Все серии" }));
    fireEvent.change(screen.getByLabelText("Серия или артикул корпуса"), { target: { value: "XYZ-1" } });
    expect(screen.getByText("Среди показанных ничего не найдено — измените поиск")).toBeInTheDocument();
    expect(screen.getByText("«Проверить артикул» покажет, как ERP нарисует корпус.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Проверить артикул" }));
    expect(await screen.findByText("«XYZ-1» — серия не распознана: на схеме будет только название.")).toBeInTheDocument();
  });

  it("filters the series list by the typed series or article", async () => {
    mockApi();
    render(<ConnectorGallery />);
    await seriesRow("JST GH");
    fireEvent.change(screen.getByLabelText("Серия или артикул корпуса"), { target: { value: "3901" } });
    expect(screen.queryByText("JST GH", { selector: "td.key strong" })).toBeNull();
    expect(rowOf("Molex Mini-Fit Jr.")).toBeInTheDocument();
  });
});

describe("connector series helpers", () => {
  it("writes contact ranges shortly", () => {
    expect(countsText([2, 3, 4, 5])).toBe("2–5");
    expect(countsText([1, 2, 3, 16, 20])).toBe("1–3, 16, 20");
    expect(countsText([8, 10, 12, 14])).toBe("8–14, чётные");
    expect(countsText([4])).toBe("4");
    expect(countsText([])).toBe("");
  });

  it("writes the wire range as AWG and mm²", () => {
    expect(wireText({ awg_thin: 32, awg_thick: 28, mm2_min: 0.03, mm2_max: 0.08 })).toBe("AWG 32–28 · 0,03–0,08 мм²");
    expect(wireText({ awg_thin: 16, awg_thick: 16, mm2_min: 1.5, mm2_max: 1.5 })).toBe("AWG 16 · 1,5 мм²");
    expect(wireText(null)).toBe("");
  });

  it("draws a model only for a checked template with the drawing's sizes", () => {
    expect(hasModel(gh(4))).toBe(true);
    expect(hasModel({ ...gh(4), model: "" })).toBe(false);
    expect(hasModel({ ...gh(4), body: null })).toBe(false);
    expect(connectorModel({ ...gh(4), model: "" }, 100, 60)).toBeNull();
    const plate = connectorModel(gh(4), 130, 84)!;
    const frame = connectorModel({ ...gh(4), model: "frame", body: { ...ghBody, lock_inset: 1.8, lock_h: 1.6 } }, 130, 84)!;
    expect(plate.body).toContain('fill="#d7322d"'); // contact 1 marked on the model too
    expect(frame.body).not.toBe(plate.body);
    const slotsBelow = connectorModel({ ...gh(4), model: "slots", latch: "windows" }, 130, 84)!;
    expect(slotsBelow.h).toBeLessThanOrEqual(84 + 1);
  });
});

describe("ConnectorGallery — каталоги производителей (12.10.2026)", () => {
  const DF1B: ConnectorSeries = {
    ...GH, id: "hirose-df1b", title: "Hirose DF1B", maker: "Hirose", range_src: "Hirose DF1B, каталог 01.07.2020",
    checked: false, datasheet: "https://datasheet.lcsc.com/df1b.pdf", terminals: [],
    sources: [{ title: "Hirose DF1B, каталог 01.07.2020", url: "https://datasheet.lcsc.com/df1b.pdf" }],
    contacts: [{ article: "DF1B-2428SCFA", wire: "гнездо, AWG 28–24, золото", in_base: true },
      { article: "DF1-PD2428SCFB", wire: "штырь, AWG 28–24, золото", in_base: false }],
  };

  it("labels each maker inside a section and shows the documents; the catalogue contacts block is gone (owner 17.10)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(
      JSON.stringify({ series: [GH, MINIFIT, DF1B], match: null }), { status: 200, headers: { "Content-Type": "application/json" } }));
    render(<ConnectorGallery />);
    await seriesRow("Hirose DF1B");
    // the maker is a column of the table (25.10.2026), in the server's order inside the block
    expect(["JST GH", "Molex Mini-Fit Jr.", "Hirose DF1B"].map((title) => cellOf(rowOf(title), "Производитель").textContent)).toEqual(["JST", "Molex", "Hirose"]);
    // GH and DF1B share the article list of the fixture: a housing in two series is counted once
    expect(screen.getByText(/3 серии · 4 корпуса/)).toBeInTheDocument();

    fireEvent.click(rowOf("Hirose DF1B"));
    const doc = await screen.findByRole("link", { name: "Hirose DF1B, каталог 01.07.2020" });
    expect(doc).toHaveAttribute("href", "https://datasheet.lcsc.com/df1b.pdf");
    expect(screen.queryByRole("link", { name: "Чертёж производителя (PDF)" })).toBeNull();
    expect(screen.queryByText(/Контакты по каталогу/)).toBeNull();
    expect(screen.queryByText("DF1-PD2428SCFB")).toBeNull();
    expect(screen.queryByRole("button", { name: /контактов нет в «Терминалы»/ })).toBeNull();
  });
});

describe("ConnectorGallery — терминалы правятся в таблице карточки серии (owner 17.10)", () => {
  const EDITABLE: ConnectorSeries = {
    ...GH, terminals: [{ ...GH.terminals[0], id: "rec-1", raw: {
      terType: "Female", terGender: "Female", awgFrom: "30", awgTo: "26", mm2From: "0,05", mm2To: "0,12", terStrip: "1,7", terApplicator: "S4/M4/A4",
      terCrimpHeight: "26 AWG: 0,62; 28 AWG: 0,70", terInsCrimpHeight: "26 AWG: 1,35–1,50", terPullForceMin: "26 AWG: 15; 28 AWG: 12" } }],
  };
  function setup() {
    const calls: Array<{ path: string; method: string; body: unknown }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null });
      const body = method === "PATCH" ? { id: "rec-1", fields: {} } : { series: [EDITABLE], match: null };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    return calls;
  }
  const cellOf = (header: string) => {
    const row = screen.getByText("SSHL-002T-P0.2").closest("tr") as HTMLElement;
    const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === header);
    return row.querySelectorAll("td")[index] as HTMLElement;
  };
  const type = (cell: HTMLElement, value: string) => {
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    const input = within(cell).getByRole("textbox");
    fireEvent.change(input, { target: { value } });
    fireEvent.keyDown(input, { key: "Enter" });
  };

  // Crimp norms are written whole, exactly as stored: `old` is the stored text, `value` is what the user typed — never rebuilt from the table.
  const STORED = ["32 AWG: 0,38–0,42\n30 AWG: 0,40–0,44", "32 AWG: 0.38-0.42; 30 AWG: 0.40-0.44", "26 AWG: 0,62 (15 Н); 28 AWG: 0,70 (12 Н)", "AWG 32: 0,38", "0,62"];
  it.each(STORED)("saves the whole typed text of «Обжим по жиле» for %j, `old` is the stored text", async (stored) => {
    const calls: Array<{ path: string; method: string; body: unknown }> = [];
    const series = { ...EDITABLE, terminals: [{ ...EDITABLE.terminals[0], crimp_height: stored.replace(/\n/g, "; "), raw: { ...EDITABLE.terminals[0].raw, terCrimpHeight: stored } }] };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const method = init?.method ?? "GET";
      calls.push({ path: String(input), method, body: init?.body ? JSON.parse(String(init.body)) : null });
      return new Response(JSON.stringify(method === "PATCH" ? { id: "rec-1", fields: {} } : { series: [series], match: null }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(await screen.findByRole("button", { name: "Править обжим SSHL-002T-P0.2" }));
    const box = screen.getByLabelText("Обжим по жиле, мм") as HTMLTextAreaElement;
    expect(box.value).toBe(stored);
    fireEvent.change(box, { target: { value: `${stored} ` + "правка" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({ edits: [{ field: "terCrimpHeight", old: stored, value: `${stored} правка` }] }));
    await waitFor(() => expect(calls.filter((call) => call.path === "/api/techcards/connector-series")).toHaveLength(2));
  });
  it("saves «Отрыв» into terPullForceMin only, leaving the maximum alone", async () => {
    const calls = setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(await screen.findByRole("button", { name: "Править обжим SSHL-002T-P0.2" }));
    fireEvent.change(screen.getByLabelText("Отрыв, Н"), { target: { value: "26 AWG: 16; 28 AWG: 12" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({ edits: [{ field: "terPullForceMin", old: "26 AWG: 15; 28 AWG: 12", value: "26 AWG: 16; 28 AWG: 12" }] }));
  });
  it("shows a refusal of the server (403) as a readable message in the crimp window and keeps the typed text", async () => {
    setup();
    vi.spyOn(referencesApi, "editRecord").mockRejectedValue(new ApiError("Нет права править справочники", 403));
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(await screen.findByRole("button", { name: "Править обжим SSHL-002T-P0.2" }));
    fireEvent.change(screen.getByLabelText("Отрыв, Н"), { target: { value: "26 AWG: 16" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет права править справочники");
    expect(screen.getByLabelText("Отрыв, Н")).toHaveValue("26 AWG: 16");
  });
  // REF-W04: the crimp window keeps what was typed until the person says otherwise.
  async function typedCrimp() {
    setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(await screen.findByRole("button", { name: "Править обжим SSHL-002T-P0.2" }));
    fireEvent.change(screen.getByLabelText("Отрыв, Н"), { target: { value: "26 AWG: 16" } });
  }
  it.each([
    ["Esc", () => fireEvent.keyDown(screen.getByRole("dialog", { name: "Обжим SSHL-002T-P0.2" }), { key: "Escape" })],
    ["«Отмена»", () => fireEvent.click(screen.getByRole("button", { name: "Отмена" }))],
  ])("%s on a changed crimp text asks, «Остаться» keeps the text", async (_name, leave) => {
    await typedCrimp();
    leave();
    const ask = screen.getByRole("dialog", { name: "Закрыть без сохранения?" });
    fireEvent.click(within(ask).getByRole("button", { name: "Остаться" }));
    expect(screen.getByLabelText("Отрыв, Н")).toHaveValue("26 AWG: 16");
    leave();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("closes an untouched crimp window at once", async () => {
    setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(await screen.findByRole("button", { name: "Править обжим SSHL-002T-P0.2" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("REF-W21: the series card calls the two fields as «Терминалы» does", async () => {
    setup();
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("JST GH"));
    const table = screen.getByText("SSHL-002T-P0.2").closest("table") as HTMLElement;
    const heads = within(table).getAllByRole("columnheader").map((head) => head.textContent);
    expect(heads).toEqual(expect.arrayContaining(["Наименование", "Серия"]));
    expect(heads).not.toContain("Корпуса");
    const cells = within(screen.getByText("SSHL-002T-P0.2").closest("tr") as HTMLElement).getAllByRole("cell");
    expect([cells[heads.indexOf("Наименование")].textContent, cells[heads.indexOf("Серия")].textContent]).toEqual(["GHD, GH", "GHDR, GHR"]);
  });
  it("leaves the per-section cells read-only", async () => {
    setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    const cell = cellOf("Обжим по жиле, мм");
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    expect(within(cell).queryByRole("textbox")).toBeNull();
  });
  it("shows a text that cannot be split as one raw row with a quiet mark", async () => {
    const series = { ...EDITABLE, terminals: [{ ...EDITABLE.terminals[0], crimp_height: "AWG 32: 0,38", raw: { ...EDITABLE.terminals[0].raw, terCrimpHeight: "AWG 32: 0,38", terInsCrimpHeight: "", terPullForceMin: "" } }] };
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ series: [series], match: null }), { status: 200, headers: { "Content-Type": "application/json" } }));
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    expect(await screen.findByText("не разобрано по сечениям")).toBeInTheDocument();
    expect(screen.getByText("AWG 32: 0,38")).toBeInTheDocument();
    expect(screen.getByText("SSHL-002T-P0.2").closest("table")!.querySelectorAll("tbody tr")).toHaveLength(1);
  });

  it("splits the AWG range into «от AWG» and «до AWG»", async () => {
    const calls = setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    type(cellOf("Провод, AWG"), "28–24");
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({
      edits: [{ field: "awgFrom", old: "30", value: "28" }, { field: "awgTo", old: "26", value: "24" }],
    }));
  });

  it("keeps the article and the whole table read-only without the right to edit", async () => {
    setup();
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(cellOf("Провод, AWG"));
    fireEvent.keyDown(cellOf("Провод, AWG"), { key: "Enter" });
    expect(within(cellOf("Провод, AWG")).queryByRole("textbox")).toBeNull();
  });

  it("does not open the article for editing", async () => {
    setup();
    render(<ConnectorGallery canEdit />);
    fireEvent.click(await seriesRow("JST GH"));
    fireEvent.click(cellOf("Артикул контакта"));
    fireEvent.keyDown(cellOf("Артикул контакта"), { key: "Enter" });
    expect(within(cellOf("Артикул контакта")).queryByRole("textbox")).toBeNull();
  });
});

describe("terminals: one row per section (AWG)", () => {
  const term = (crimp: string, ins: string, pull: string) => ({ article: "A", crimp_height: crimp, ins_crimp_height: ins, pull_force: pull }) as ConnectorTerminal;
  it("makes a row per AWG of any crimp value, the contact's own values only on its first row", () => {
    const rows = terminalRows([term("26 AWG: 0,62; 28 AWG: 0,70", "28 AWG: 1,4", "26 AWG: 15; 30 AWG: 12")]);
    expect(rows.map((row) => [row.awg, row.first])).toEqual([["26 AWG", true], ["28 AWG", false], ["30 AWG", false]]);
  });
  it("keeps a contact with no section as one row", () => {
    expect(terminalRows([term("0,62", "", "")]).map((row) => row.awg)).toEqual([""]);
  });
  it("shows a text that cannot be split without a guess as ONE row, never paired with a guessed AWG", () => {
    for (const text of ["AWG 32: 0,38", "26 awg: 0,62", "0,62; 28 AWG: 0,70", "26 AWG: 0,62; 26 AWG: 0,64", "0,62: 26 AWG"]) {
      const rows = terminalRows([{ ...term(text, "", ""), raw: { terCrimpHeight: text } }]);
      expect(rows).toHaveLength(1);
      expect(rows[0]).toMatchObject({ plain: true, awg: "" });
    }
  });
  it("a contact whose cell is not for one wire is ONE row with the reason: «22 AWG: 1,10 (2 провода)» is no height of one 22 AWG wire", async () => {
    const reason = "в ячейке есть запись о нескольких проводах в контакте — для одного провода значение не взято";
    const text = "22 AWG: 1,05 ± 0,05\n22 AWG: 1,10 (2 провода)", held = { ...GH.terminals[0], crimp_height: text, pull_force: "22 AWG: 49", ins_crimp_height: "", crimp_gap: reason };
    expect(terminalRows([held, { ...held, crimp_gap: undefined, crimp_height: "22 AWG: 1,05" }]).map((row) => [row.awg, row.plain])).toEqual([["", true], ["22 AWG", false]]);
    mockApi([{ ...GH, terminals: [held] }]);
    render(<ConnectorGallery />);
    fireEvent.click(await seriesRow("JST GH"));
    const row = (await screen.findByText(reason)).closest("tr") as HTMLElement;
    const cell = (header: string) => row.querySelectorAll("td")[screen.getAllByRole("columnheader").findIndex((head) => head.textContent === header)];
    expect(cell("AWG")).toHaveTextContent(reason);
    const entries = Array.from(cell("Обжим по жиле, мм").querySelectorAll(".conn-crimp-plain.is-whole > span")).map((entry) => entry.textContent!.replace(/\u00a0/g, " "));
    expect(entries).toEqual(text.split("\n")); // whole, an entry a line: not cut before «(2 провода)»
    expect(cell("Отрыв, Н")).toHaveTextContent("22 AWG: 49");
    expect(screen.queryByText("не разобрано по сечениям")).toBeNull();
  });
  it("splits only unambiguous texts", () => {
    expect([...strictSections("26 AWG: 0,62 (15 Н); 28 AWG: 0,70 (12 Н)")!.keys()]).toEqual(["26 AWG", "28 AWG"]);
    expect([...strictSections("32 AWG: 0,38–0,42\n30 AWG: 0,40–0,44")!.keys()]).toEqual(["32 AWG", "30 AWG"]);
    expect([...strictSections("0,62")!.keys()]).toEqual([""]);
    expect(strictSections("AWG 32: 0,38")).toBeNull();
  });
});
