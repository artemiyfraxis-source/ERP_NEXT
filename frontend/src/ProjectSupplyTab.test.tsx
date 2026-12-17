import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SupplyTab, kbsText } from "./ProjectSupplyTab";
import { serverDay } from "./serverTime";

const kbs = Array.from({ length: 40 }, (_, index) => `КБ${index + 1}`);
const line = {
  key: "XHP-4", art: "XHP-4", name: "Колодка XHP-4", name_source: "", name_hint: "", state: "short", state_label: "Не хватает 40",
  state_tone: "danger", state_hint: "Нужно 40 → не хватает 40", kbs, need: "40", unit: "ШТ.", free: "0", off_book: "0", ordered: "0",
  kitted: "0", short: "40", grn: "", stage: "", received: false, rows: [],
};

function stub() {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ project: "713К.4", lines: [line] }), { status: 200 })));
}

const shift = (days: number) => {
  const date = new Date(`${serverDay(new Date())}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
};

describe("«Снабжение» проекта", () => {
  beforeEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); stub(); });

  it("прошедший дедлайн проекта не подставляется в «Срок закупки», поле не берёт прошлое", async () => {
    render(<SupplyTab project="713К.4" canOrder canSeeStock={false} deadline="2026-01-01" />);
    const input = await screen.findByLabelText("Срок закупки");
    expect(input).toHaveValue("");
    expect(input).toHaveAttribute("min", serverDay(new Date()));
    expect(screen.getByText(/Дедлайн проекта уже прошёл — укажите срок/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Заказать недостающее/ })).toBeDisabled();
    fireEvent.change(input, { target: { value: "2026-01-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Срок закупки уже прошёл");
    expect(screen.getByRole("button", { name: /Заказать недостающее/ })).toBeDisabled();
    fireEvent.change(input, { target: { value: shift(5) } });
    expect(screen.getByRole("button", { name: /Заказать недостающее/ })).toBeEnabled();
  });

  it("будущий дедлайн проекта подставляется как есть", async () => {
    const future = shift(30);
    render(<SupplyTab project="713К.4" canOrder canSeeStock={false} deadline={future} />);
    expect(await screen.findByLabelText("Срок закупки")).toHaveValue(future);
  });

  it("единица внутри чисел, «Стадия» без числа, КБ списком с «+N»", async () => {
    render(<SupplyTab project="713К.4" canOrder canSeeStock={false} deadline={shift(30)} />);
    const row = (await screen.findByText("Колодка XHP-4")).closest("tr") as HTMLElement;
    expect(within(row).getAllByText(/40\s?шт/).length).toBeGreaterThanOrEqual(2);
    expect(within(row).getByText("Не хватает")).toBeTruthy();
    expect(within(row).queryByText("Не хватает 40")).toBeNull();
    expect(within(row).getByText("КБ1, КБ2 +38")).toHaveAttribute("title", kbs.join(", "));
    await waitFor(() => expect(screen.queryByRole("columnheader", { name: /^Ед\.$/ })).toBeNull());
  });

  it("ниже 1600 px «Без ГРН», «В закупке», «В комплектации» скрыты (остаются в «Колонки»)", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    render(<SupplyTab project="713К.4" canOrder canSeeStock={false} deadline={shift(30)} />);
    await screen.findByText("Колодка XHP-4");
    expect(screen.queryByRole("columnheader", { name: /Без ГРН/ })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: /В закупке/ })).toBeNull();
    expect(screen.getByRole("columnheader", { name: /Не хватает/ })).toBeTruthy();
    vi.unstubAllGlobals();
  });

  it("Excel: «Ед.» скрыта на экране, но выгружается", async () => {
    let blob: Blob | null = null;
    vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:x"; });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    render(<SupplyTab project="713К.4" canOrder canSeeStock={false} deadline={shift(30)} />);
    await screen.findByText("Колодка XHP-4");
    expect(screen.queryByRole("columnheader", { name: /^Ед\.$/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    const [head, first] = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer()).split("\r\n");
    expect(head.split("\t")).toContain("Ед.");
    const cells = first.split("\t");
    expect(cells[head.split("\t").indexOf("Ед.")]).toBe("ШТ.");
    expect(cells[head.split("\t").indexOf("Нужно")]).toBe("40");
  });

  it("kbsText: до трёх — списком, больше — «+N»", () => {
    expect(kbsText(["КБ1", "КБ2", "КБ3"])).toBe("КБ1, КБ2, КБ3");
    expect(kbsText(kbs)).toBe("КБ1, КБ2 +38");
  });
});
