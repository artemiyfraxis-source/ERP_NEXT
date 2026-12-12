import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PageWindow } from "./PageWindow";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BulkLotsPanel, OffBookQtyPopover, type BulkPosition } from "./FulfillmentBulkLots";

/* «ГРН на все КБ» (ревью #1297): партия в другой единице видна до выбора — пометка «другая единица», отметить нельзя. */

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const lot = (id: string, grn: string, unit: string, available: string) => ({
  id, warehouse: "ЦАР", grn, package: "", article: "НВ4 0,5", name: "Провод НВ4 0,5 мм²", unit, storage_location: "1F6", available,
});

it("a lot in another unit is marked «другая единица» and cannot be ticked; the same unit spelled otherwise can", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/issues/lots")) return json({ lots: [lot("a", "PPM.26.000015", "шт", "200"), lot("b", "PPM.26.000016", "пог. м", "500")] });
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const position: BulkPosition = { article: "НВ4 0,5", name: "Провод НВ4 0,5 мм²", unit: "м", kbs: [] };
  render(<BulkLotsPanel project="713К.4" position={position} versionKey="1" busy={false} run={() => {}} onClose={() => {}} />);
  const other = await screen.findByRole("checkbox", { name: "ГРН PPM.26.000015" });
  expect(other).toBeDisabled();
  expect(screen.getByText("другая единица")).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "ГРН PPM.26.000016" })).toBeEnabled();  // «пог. м» is «м»
});

/* «Есть, не заведено…» → «Сколько есть?» (обход 12.12): окошко поверх окна, фокус в поле, Esc и Enter. */
function Host({ onConfirm, onCancel, onClose }: { onConfirm: (quantity: string | null) => void; onCancel: () => void; onClose: () => void }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  return <PageWindow label="Набор" close={onClose}>
    <button onClick={(event) => setAnchor(event.currentTarget)}>Есть, не заведено…</button>
    {anchor && <OffBookQtyPopover anchor={anchor} name="Клемма" unit="шт" max={160} busy={false} onConfirm={onConfirm} onCancel={() => { onCancel(); setAnchor(null); }} />}
  </PageWindow>;
}

describe("OffBookQtyPopover", () => {
  const open = () => {
    const calls = { confirm: vi.fn(), cancel: vi.fn(), close: vi.fn() };
    render(<Host onConfirm={calls.confirm} onCancel={calls.cancel} onClose={calls.close} />);
    fireEvent.click(screen.getByRole("button", { name: "Есть, не заведено…" }));
    return calls;
  };

  it("рисуется в body (не внутри ячейки), поле в фокусе, значение выделено", () => {
    open();
    const pop = screen.getByRole("dialog", { name: "Сколько есть: Клемма" });
    expect(pop.parentElement).toBe(document.body);
    const field = screen.getByRole("textbox", { name: "Сколько есть" }) as HTMLInputElement;
    expect(field).toHaveFocus();
    expect([field.selectionStart, field.selectionEnd]).toEqual([0, 3]);
  });

  it("Enter отмечает введённое количество; нетронутое значение — всё ожидание (null)", () => {
    const calls = open();
    const field = screen.getByRole("textbox", { name: "Сколько есть" });
    fireEvent.change(field, { target: { value: "5" } });
    fireEvent.submit(field.closest("form") as HTMLFormElement);
    expect(calls.confirm).toHaveBeenCalledWith("5");
  });

  it("первый Esc закрывает только окошко, второй — окно; Esc с <body> при открытом окошке тоже", () => {
    const calls = open();
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Сколько есть" }), { key: "Escape" });
    expect(calls.cancel).toHaveBeenCalledTimes(1);
    expect(calls.close).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Сколько есть: Клемма" })).toBeNull();
    expect(screen.getByRole("button", { name: "Есть, не заведено…" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    expect(calls.close).toHaveBeenCalledTimes(1);
  });

  it("Esc с <body>, пока окошко открыто, закрывает окошко, а не окно", () => {
    const calls = open();
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(calls.cancel).toHaveBeenCalledTimes(1);
    expect(calls.close).not.toHaveBeenCalled();
  });

  it("Tab по кругу внутри окошка", () => {
    open();
    screen.getByRole("button", { name: "Отмена" }).focus();
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab" });
    expect(screen.getByRole("textbox", { name: "Сколько есть" })).toHaveFocus();
  });
});
