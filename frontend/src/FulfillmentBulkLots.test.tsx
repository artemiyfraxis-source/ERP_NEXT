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

it("candidates table: «Доступно» stands right after «ГРН» and shows each quantity with its unit in Russian format", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/issues/lots")) return json({ lots: [lot("a", "PPM.26.000015", "м", "100"), lot("b", "PPM.26.000016", "м", "2500"), lot("c", "PPM.26.000017", "м", "12.5")] });
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const position: BulkPosition = { article: "НВ4 0,5", name: "Провод НВ4 0,5 мм²", unit: "м", kbs: [] };
  render(<BulkLotsPanel project="713К.4" position={position} versionKey="1" busy={false} run={() => {}} onClose={() => {}} />);
  await screen.findByRole("checkbox", { name: "ГРН PPM.26.000015" });
  const heads = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
  expect(heads.slice(0, 4)).toEqual(["", "Наименование", "ГРН", "Доступно"]);
  const cell = (grn: string) => screen.getByRole("checkbox", { name: `ГРН ${grn}` }).closest("tr")!.querySelector("td.lot-avail")!.textContent;
  expect(cell("PPM.26.000015")).toBe("100\u00a0м");
  expect(cell("PPM.26.000016")).toBe("2\u202f500\u00a0м");
  expect(cell("PPM.26.000017")).toBe("12,5\u00a0м");
  expect(screen.getAllByRole("table")[0]).toHaveClass("lot-grid");
});

/* «Есть, не заведено…» → «Сколько есть?» (обход 12.12): окошко поверх окна, фокус в поле, Esc и Enter. */
function Host({ onConfirm, onCancel, onClose }: { onConfirm: (quantity: string | null) => void; onCancel: () => void; onClose: () => void }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  return <PageWindow label="Набор" close={onClose}>
    <button onClick={(event) => setAnchor(event.currentTarget)}>Есть, не заведено…</button>
    <button onClick={onClose}>Отмена окна</button>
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

describe("OffBookQtyPopover: количество, якорь, нажатие мимо", () => {
  const field = () => screen.getByRole("textbox", { name: "Сколько есть" });
  const standalone = (props: { max?: number; unit?: string; onConfirm?: (q: string | null) => void; onCancel?: () => void } = {}) => {
    const anchor = document.createElement("button");
    document.body.appendChild(anchor);
    const view = render(<OffBookQtyPopover anchor={anchor} name="Клемма" unit={props.unit ?? "м"} max={props.max ?? 10} busy={false}
      onConfirm={props.onConfirm ?? (() => {})} onCancel={props.onCancel ?? (() => {})} />);
    return { anchor, view };
  };
  const send = (text: string) => { fireEvent.change(field(), { target: { value: text } }); fireEvent.submit(field().closest("form") as HTMLFormElement); };

  it("запятая — десятичная точка; крошечное число не уходит на сервер как «1e-7»", () => {
    const onConfirm = vi.fn();
    standalone({ onConfirm });
    send("2,5");
    expect(onConfirm).toHaveBeenLastCalledWith("2.5");
    send("0,0000001");
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите число больше нуля");
    expect(onConfirm).toHaveBeenCalledTimes(1);
    send("0,0000015");
    expect(onConfirm).toHaveBeenLastCalledWith("0.000002");
    expect(onConfirm.mock.calls.every(([sent]) => !/e/i.test(String(sent)))).toBe(true);
  });

  it("штуки — только целое, даже если «ждут» дробное число", () => {
    const onConfirm = vi.fn();
    standalone({ unit: "шт", max: 2.5, onConfirm });
    send("1,5");
    expect(screen.getByRole("alert")).toHaveTextContent("В штуках — целое число");
    expect(onConfirm).not.toHaveBeenCalled();
    send("2");
    expect(onConfirm).toHaveBeenCalledWith("2");
  });

  it("строка пропала (якорь вышел из документа) — окошко закрывается", () => {
    const onCancel = vi.fn();
    const { anchor, view } = standalone({ onCancel });
    anchor.remove();
    view.rerender(<OffBookQtyPopover anchor={anchor} name="Клемма" unit="м" max={10} busy={false} onConfirm={() => {}} onCancel={onCancel} />);
    expect(onCancel).toHaveBeenCalled();
  });

  it("кнопку прокрутили за видимую часть таблицы — окошко закрывается; пока она видна — остаётся", () => {
    const onCancel = vi.fn();
    const wrap = document.createElement("div");
    wrap.style.overflowY = "auto";
    const anchor = document.createElement("button");
    wrap.appendChild(anchor);
    document.body.appendChild(wrap);
    const rect = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 100, width: 100, height: bottom - top, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
    vi.spyOn(wrap, "getBoundingClientRect").mockReturnValue(rect(100, 300));
    const at = vi.spyOn(anchor, "getBoundingClientRect").mockReturnValue(rect(150, 180));
    const props = { name: "Клемма", unit: "м", max: 10, busy: false, onConfirm: () => {}, onCancel };
    render(<OffBookQtyPopover anchor={anchor} {...props} />);
    expect(onCancel).not.toHaveBeenCalled();
    at.mockReturnValue(rect(400, 430));
    fireEvent.scroll(wrap);
    expect(onCancel).toHaveBeenCalled();
    wrap.remove();
  });

  it("при перерисовке окошко встаёт по новому месту кнопки", () => {
    const { anchor, view } = standalone();
    const rect = (top: number) => ({ top, bottom: top + 30, left: 500, right: 600, width: 100, height: 30, x: 500, y: top, toJSON: () => ({}) }) as DOMRect;
    const at = vi.spyOn(anchor, "getBoundingClientRect").mockReturnValue(rect(100));
    view.rerender(<OffBookQtyPopover anchor={anchor} name="Клемма" unit="м" max={10} busy={false} onConfirm={() => {}} onCancel={() => {}} />);
    const before = screen.getByRole("dialog", { name: /Сколько есть/ }).style.top;
    at.mockReturnValue(rect(300));
    view.rerender(<OffBookQtyPopover anchor={anchor} name="Клемма" unit="м" max={10} busy={true} onConfirm={() => {}} onCancel={() => {}} />);
    expect(screen.getByRole("dialog", { name: /Сколько есть/ }).style.top).not.toBe(before);
  });

  it("нажатие на кнопку окна под окошком («Отмена» внизу) только закрывает окошко, окно остаётся", () => {
    const calls = { confirm: vi.fn(), cancel: vi.fn(), close: vi.fn() };
    render(<Host onConfirm={calls.confirm} onCancel={calls.cancel} onClose={calls.close} />);
    fireEvent.click(screen.getByRole("button", { name: "Есть, не заведено…" }));
    const under = screen.getByRole("button", { name: "Отмена окна" });
    fireEvent.mouseDown(under);
    fireEvent.click(under);
    expect(calls.cancel).toHaveBeenCalledTimes(1);
    expect(calls.close).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: /Сколько есть/ })).toBeNull();
    fireEvent.click(under);  // следующий щелчок — уже обычный
    expect(calls.close).toHaveBeenCalledTimes(1);
  });
});

