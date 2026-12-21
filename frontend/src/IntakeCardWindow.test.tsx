import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useUnsavedGuard } from "./EditSection";
import { IntakeCardWindow } from "./IntakeCardWindow";

afterEach(() => cleanup());

/** A card without a shipment (production column): the window has no shipment data, only the KB list. */
const CARD = { id: "c1", column: "production", group: "started", project: "800К.1", customer: "Тест", kbs: [], started: [], blockers: [], action: null } as never;
const RIGHTS = { canEdit: true, canHistory: false, canWarehouse: false, canRollback: false };

function Host() {
  const [open, setOpen] = useState(true);
  useUnsavedGuard(true, "Правка", undefined);
  return open ? <IntakeCardWindow card={CARD} rights={RIGHTS} focus={null} busy={false} docLink={() => null} piecesReady={() => 0}
    onAccept={vi.fn()} shares={() => []} onAction={vi.fn()} onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()}
    onRollback={vi.fn()} onPrintLabel={vi.fn()} close={() => setOpen(false)} /> : <p>закрыто</p>;
}

it("a card without a shipment: «Закрыть» over an unsaved edit shows the question once, and leaving closes the card", async () => {
  render(<Host />);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(await screen.findAllByRole("button", { name: "Уйти без сохранения" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
  expect(screen.queryByText("закрыто")).toBeNull();
  fireEvent.click(screen.getAllByRole("button", { name: "Закрыть окно" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  await waitFor(() => expect(screen.getByText("закрыто")).toBeInTheDocument());
});

/* INT-12: одна отправка — одно окно. Редкие действия — в «⋯» окна, поля — только на месте; «Действия…» с формой документов нет. */
vi.mock("./shippingPrint", () => ({ openShippingForms: vi.fn(), openBoxLabels: vi.fn(), fetchBoxLabels: vi.fn(async () => ({ labels: [] })) }));

const line = (over: Record<string, unknown> = {}) => ({ id: "l1", good_id: "g1", project: "900К.1", item_index: "КБ2", article: "", name: "Жгут питания блока", requested: "15", picked: "15", shortage: "0", unit: "шт", grn: "ГП.26.0000001", ...over });
const shipment = (over: Record<string, unknown> = {}) => ({
  id: "s1", number: "ОТГ-20261218-01", version: 5, created_at: "2026-12-10T09:00:00", status: "Отгружена", customer: "ООО «Тестовый заказчик»", receiver: "ООО «Тестовый заказчик»",
  shipping_point: "г. Тест, ул. Примерная, 1", contact: "Иванов И. И.", phone: "+7 900 000-00-00", terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: "2026-12-20",
  upd_type: "ЭДО", upd_number: "УПД-1", upd_date: "2026-12-17", upd_url: "", pl_number: "PL900К.1-1", dn_number: "DN900К.1-1", track_number: "1048822031",
  packed_at: "2026-12-16", shipped_at: "2026-12-18", manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], inherited: [], delivery_snapshot_at: "2026-12-16T09:00:00",
  missing_data: [], missing_ship: [], ready_for_track: false, ready_to_ship: false, no_upd_offered: false, no_upd_approved_by: "", no_upd_approved_at: null,
  lines: [line()], ...over,
});
const shipCard = (value: Record<string, unknown>) => ({ id: `s:${value.id}`, column: value.status === "Отгружена" ? "shipped" : "packed", project: "900К.1", customer: "ООО «Тестовый заказчик»",
  kbs: [], started: [], blockers: [], action: null, extra: [], shipment: value }) as never;
const FULL = { canEdit: true, canHistory: true, canWarehouse: true, canRollback: true };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function ShipHost({ value, rights = FULL, onHistory = vi.fn(), onReload = vi.fn() }: { value: Record<string, unknown>; rights?: typeof FULL; onHistory?: () => void; onReload?: () => void }) {
  return <IntakeCardWindow card={shipCard(value)} rights={rights} focus={null} busy={false} docLink={() => null} piecesReady={() => 0}
    onAccept={vi.fn()} shares={() => []} onAction={vi.fn()} onShipment={vi.fn()} onHistory={onHistory} onConflict={vi.fn()} onDelivery={vi.fn()}
    onReload={onReload} onRollback={vi.fn()} onPrintLabel={vi.fn()} close={vi.fn()} />;
}
const openMenu = () => fireEvent.click(screen.getByRole("button", { name: /^Ещё действия: / }));
const menuItems = () => screen.getAllByRole("menuitem").map((item) => item.textContent);
let fetcher: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/print?document=")) return json({ forms: [] });
    return json({ shipment: shipment() });
  });
  vi.stubGlobal("fetch", fetcher);
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const sent = () => fetcher.mock.calls.map(([input, init]) => ({ url: String(input), method: (init as RequestInit | undefined)?.method ?? "GET", body: (init as RequestInit | undefined)?.body ? JSON.parse(String((init as RequestInit).body)) : undefined }));

it("отгруженная: «⋯» окна — печать, перевыпуск, история, откат; «Заказано» не правится, формы документов нет", () => {
  render(<ShipHost value={shipment()} />);
  openMenu();
  expect(menuItems()).toEqual(["Печать PL", "Печать DN", "Печать этикеток коробов", "Перевыпустить PL/DN…", "Исправить историю…", "Откатить отгрузку…"]);
  expect(screen.queryByRole("textbox", { name: /Заказано/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Сохранить документы" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Отгрузить без данных/ })).toBeNull();
});

it("без прав руководителя в «⋯» нет ни отката, ни истории, ни «без данных»", () => {
  render(<ShipHost value={shipment()} rights={{ ...FULL, canHistory: false, canRollback: false }} />);
  openMenu();
  expect(menuItems()).toEqual(["Печать PL", "Печать DN", "Печать этикеток коробов", "Перевыпустить PL/DN…"]);
});

it("печать из «⋯» — тот же запрос печати PL, что был у кнопки «Печать PL»", async () => {
  render(<ShipHost value={shipment()} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Печать PL" }));
  await waitFor(() => expect(sent().map((call) => call.url)).toContain("/api/shipping/shipments/s1/print?document=pl"));
});

it("«Исправить историю…» ведёт в то же окно истории", () => {
  const onHistory = vi.fn();
  render(<ShipHost value={shipment()} onHistory={onHistory} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Исправить историю…" }));
  expect(onHistory).toHaveBeenCalledOnce();
});

it("«Откатить отгрузку…»: без причины ничего не уходит; с причиной — тот же /unship с версией", async () => {
  const onReload = vi.fn();
  render(<ShipHost value={shipment()} onReload={onReload} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Откатить отгрузку…" }));
  const go = screen.getByRole("button", { name: "Откатить в «Упакована»" });
  expect(go).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/^Причина отката /), { target: { value: "   " } });
  expect(go).toBeDisabled();
  expect(sent().filter((call) => call.method !== "GET")).toEqual([]);
  fireEvent.change(screen.getByLabelText(/^Причина отката /), { target: { value: " груз на складе " } });
  fireEvent.click(go);
  await waitFor(() => expect(sent().some((call) => call.url.endsWith("/unship"))).toBe(true));
  expect(sent().find((call) => call.url.endsWith("/unship"))).toEqual({ url: "/api/shipping/shipments/s1/unship", method: "POST", body: { version: 5, reason: "груз на складе" } });
  expect(await screen.findByText(/Отгрузка откатена/)).toBeInTheDocument();
  expect(onReload).toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Откатить в «Упакована»" })).toBeNull();
});

it("«Перевыпустить PL/DN…» спрашивает, как раньше; «Отмена» в вопросе ничего не шлёт", async () => {
  render(<ShipHost value={shipment()} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN…" }));
  const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "Перевыпустить" }));
  expect(ask).toHaveBeenCalledWith(expect.stringMatching(/^Перевыпустить PL900К\.1-1 и DN900К\.1-1\?/));
  expect(sent()).toEqual([]);
  ask.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Перевыпустить" }));
  await waitFor(() => expect(sent().map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/boxes"]));
});

it("упакованная с пробелами: «Отметить отгруженной без данных…» — у руководителя, окно с тем же названием", () => {
  const packed = shipment({ status: "Упакована", shipped_at: null, track_number: "", missing_ship: ["трек-номер"] });
  const { unmount } = render(<ShipHost value={packed} rights={{ ...FULL, canRollback: false }} />);
  openMenu();
  expect(menuItems()).not.toContain("Отметить отгруженной без данных…");
  unmount();
  render(<ShipHost value={packed} />);
  openMenu();
  expect(menuItems()).not.toContain("Откатить отгрузку…");
  fireEvent.click(screen.getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
  expect(screen.getByRole("heading", { name: /^Отметить отгруженной без данных · / })).toBeInTheDocument();
});

it("INT-07: окно показывает недобор — заказано 999, набрано 5, недобор 994", () => {
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null, lines: [line({ requested: "999", picked: "5", shortage: "994" })] })} />);
  expect(screen.getByRole("button", { name: /Позиции \(1\)/ })).toHaveTextContent("недобор 994 шт");
  const row = screen.getByRole("cell", { name: "КБ2" }).closest("tr")!;
  expect(within(row).getByText("999 шт")).toBeInTheDocument();
  expect(within(row).getByText("5 шт")).toBeInTheDocument();
  expect(within(row).getByText("994 шт")).toHaveClass("tone-warn");
});

it.each([null, ""])("окно отправки не падает, когда ТК, адрес, трек, организация, получатель и телефон — %j (самовывоз и пропуски)", (empty) => {
  const blank = { carrier: empty, shipping_point: empty, track_number: empty, receiver: empty, contact: empty, phone: empty };
  for (const value of [shipment(blank), shipment({ ...blank, terms: "САМОВЫВОЗ" }), shipment({ ...blank, status: "Упакована", shipped_at: null, missing_ship: ["адрес"] })]) {
    const { unmount } = render(<ShipHost value={value} />);
    openMenu();
    expect(screen.getAllByRole("menuitem").length).toBeGreaterThan(0);
    unmount();
  }
});
