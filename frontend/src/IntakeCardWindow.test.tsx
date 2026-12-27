import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hasUnsaved, useUnsavedGuard } from "./EditSection";
import { nextPress, useOutcomes, type Outcomes } from "./actionOutcomes";
import { IntakeCardWindow } from "./IntakeCardWindow";
import { setRightsPrincipal } from "./rights";

afterEach(() => cleanup());

/** A card without a shipment (production column): the window has no shipment data, only the KB list. */
const CARD = { id: "c1", column: "production", group: "started", project: "800К.1", customer: "Тест", kbs: [], started: [], blockers: [], action: null } as never;
const RIGHTS = { canEdit: true, canHistory: false, canWarehouse: false, canRollback: false };

function Host() {
  const [open, setOpen] = useState(true);
  useUnsavedGuard(true, "Правка", undefined);
  return open ? <IntakeCardWindow card={CARD} rights={RIGHTS} focus={null} busy={false} docLink={() => null} piecesReady={() => 0}
    onAccept={vi.fn()} shares={() => []} onAction={vi.fn()} onShipment={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()}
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

type Rights = typeof FULL & { canManage?: boolean; viewing?: boolean };
function ShipHost({ value, rights = FULL, onReload = vi.fn(), freeOf, close = vi.fn(), outcomes, action = null }: { value: Record<string, unknown>; rights?: Rights; onReload?: () => void; freeOf?: () => number | null; close?: () => void;
  outcomes?: Outcomes; action?: unknown }) {
  return <IntakeCardWindow card={{ ...(shipCard(value) as object), action } as never} rights={rights} outcomes={outcomes} focus={null} busy={false} docLink={() => null} piecesReady={() => 0}
    onAccept={vi.fn()} shares={() => []} onAction={vi.fn()} onShipment={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()}
    onReload={onReload} onRollback={vi.fn()} onPrintLabel={vi.fn()} freeOf={freeOf} close={close} />;
}
const openMenu = () => fireEvent.click(screen.getByRole("button", { name: /^Ещё действия: / }));
const menuItems = () => screen.queryAllByRole("menuitem").map((item) => item.textContent?.replace(/\u00a0/g, " "));
/** «⋯» пустого меню не рисуется: тогда и пунктов нет. */
const openMenuIfAny = () => { const button = screen.queryByRole("button", { name: /^Ещё действия: / }); if (button) fireEvent.click(button); };
let fetcher: ReturnType<typeof vi.fn>;
beforeEach(() => {
  // Отправка старше месяца открывается иначе: «сегодня» тестов — 27.12.2026, а не день запуска.
  vi.useFakeTimers({ now: new Date("2026-12-27T10:00:00Z"), toFake: ["Date"] });
  fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/print?document=")) return json({ forms: [] });
    if (url.includes("/box-labels") || url.includes("/labels")) return json({ labels: [] });
    return json({ shipment: shipment() });
  });
  vi.stubGlobal("fetch", fetcher);
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers(); setRightsPrincipal(null); });
const sent = () => fetcher.mock.calls.map(([input, init]) => ({ url: String(input), method: (init as RequestInit | undefined)?.method ?? "GET", body: (init as RequestInit | undefined)?.body ? JSON.parse(String((init as RequestInit).body)) : undefined }));

const writes = () => sent().filter((call) => call.method !== "GET");
const PRINTS = ["Печать PL", "Печать DN"];
const REPRINTS = ["Печать этикеток коробов…", "Перевыпустить PL/DN…"];

it("отгруженная: «⋯» — печать | этикетки и перевыпуск | откат, группы разделены; «Заказано» не правится, формы документов нет", () => {
  render(<ShipHost value={shipment()} />);
  openMenu();
  expect(menuItems()).toEqual([...PRINTS, ...REPRINTS, "Откатить отгрузку…"]);
  expect(screen.getAllByRole("separator")).toHaveLength(2);
  expect(screen.queryByRole("textbox", { name: /Заказано/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Изменить: Заказано/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Сохранить документы" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Вернуть на склад/ })).toBeNull();
});

it("без прав руководителя в «⋯» нет ни отката, ни «без данных»; без права склада — нет набора", () => {
  render(<ShipHost value={shipment()} rights={{ ...FULL, canHistory: false, canRollback: false }} />);
  openMenu();
  expect(menuItems()).toEqual([...PRINTS, ...REPRINTS]);
});

it("INT-12: «Исправить историю…» — ссылкой в блоке «Получатель»; форма открывается сразу и в той же карточке, второго окна нет", async () => {
  const close = vi.fn(), onReload = vi.fn();
  fetcher.mockImplementation(async () => json({ shipment: shipment({ version: 6, phone: "" }), warnings: ["Перепечатайте PL900К.1-1"] }));
  render(<ShipHost value={shipment()} close={close} onReload={onReload} />);
  openMenu();
  expect(menuItems()).not.toContain("Исправить историю…");
  fireEvent.click(screen.getByRole("button", { name: /^Исправить историю / }));
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(screen.getByRole("heading", { name: /^Исправление истории / })).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Исправить Телефон"));
  fireEvent.click(screen.getByRole("button", { name: "Очистить Телефон" }));
  fireEvent.change(screen.getByLabelText("Причина исправления"), { target: { value: "Ошибка" } });
  fireEvent.change(screen.getByLabelText("Источник правильных данных"), { target: { value: "Накладная" } });
  // Esc и «Отмена» с набранным спрашивают; остались — всё на месте.
  for (const leave of [() => fireEvent.keyDown(document.body, { key: "Escape" }), () => fireEvent.click(screen.getByRole("button", { name: "Отмена" }))]) {
    leave();
    fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
    expect(screen.getByLabelText("Причина исправления")).toHaveValue("Ошибка");
  }
  fireEvent.click(screen.getByRole("button", { name: "Проверить исправление" }));
  fireEvent.click(screen.getByRole("button", { name: "Записать исправление" }));
  expect(await screen.findByText("Исправление истории сохранено.")).toHaveClass("success-banner");
  expect(screen.getByText("Перепечатайте PL900К.1-1").closest(".warning-inline")).toBeInTheDocument();
  expect(onReload).toHaveBeenCalledOnce();
  await waitFor(() => expect(hasUnsaved("s1")).toBe(false));  // записанное больше не «несохранённое»: закрывается без вопроса
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  expect(screen.getByRole("region", { name: "Документы" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});

it("печать PL из «⋯» — тот же запрос печати, что был у кнопки «Печать PL»", async () => {
  render(<ShipHost value={shipment()} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Печать PL" }));
  await waitFor(() => expect(sent().map((call) => call.url)).toContain("/api/shipping/shipments/s1/print?document=pl"));
});

it("печатает только документ с номером: DN без PL — только «Печать DN», PL без DN — без «Печать DN»", () => {
  const dnOnly = render(<ShipHost value={shipment({ status: "Собрана", pl_number: "", dn_number: "DN900К.1-1" })} />);
  openMenu();
  expect(menuItems()).toContain("Печать DN");
  expect(menuItems()).not.toContain("Печать PL");
  dnOnly.unmount();
  render(<ShipHost value={shipment({ pl_number: "PL900К.1-1", dn_number: "" })} />);
  openMenu();
  expect(menuItems()).toContain("Печать PL");
  expect(menuItems()).not.toContain("Печать DN");
});

it("перепечатка: один клик по «Печать этикеток коробов…» или «Перевыпустить PL/DN…» ничего не шлёт до подтверждения", async () => {
  render(<ShipHost value={shipment()} />);
  const native = vi.spyOn(window, "confirm");
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Печать этикеток коробов…" }));
  const question = screen.getByRole("dialog", { name: "Напечатать этикетки коробов PL900К.1-1?" });
  expect(question).toHaveTextContent("Мест: 1. Откроется окно печати.");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN…" }));
  fireEvent.click(screen.getByRole("button", { name: "Перевыпустить" }));
  const reissue = () => screen.getByRole("dialog", { name: "Перевыпустить PL900К.1-1 и DN900К.1-1?" });
  fireEvent.click(within(reissue()).getByRole("button", { name: "Отмена" }));
  expect(sent()).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Перевыпустить" }));
  fireEvent.click(within(reissue()).getByRole("button", { name: "Перевыпустить" }));
  await waitFor(() => expect(writes().map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/boxes"]));
  expect(native).not.toHaveBeenCalled();
});

it("этикетки коробов после «Да» — тот же запрос этикеток, что был у кнопки «Печать этикеток»", async () => {
  const { fetchBoxLabels } = await import("./shippingPrint");
  render(<ShipHost value={shipment()} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Печать этикеток коробов…" }));
  expect(fetchBoxLabels).not.toHaveBeenCalledWith("s1");
  fireEvent.click(screen.getByRole("button", { name: "Напечатать" }));
  await waitFor(() => expect(fetchBoxLabels).toHaveBeenCalledWith("s1"));
});

it("«Откатить отгрузку…»: без причины ничего не уходит; с причиной — тот же /unship с версией", async () => {
  const onReload = vi.fn();
  render(<ShipHost value={shipment()} onReload={onReload} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Откатить отгрузку…" }));
  const go = screen.getByRole("button", { name: "Откатить в «Упаковано»" });
  expect(go).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/^Причина отката /), { target: { value: "   " } });
  expect(go).toBeDisabled();
  expect(writes()).toEqual([]);
  fireEvent.change(screen.getByLabelText(/^Причина отката /), { target: { value: " груз на складе " } });
  fireEvent.click(go);
  await waitFor(() => expect(sent().some((call) => call.url.endsWith("/unship"))).toBe(true));
  expect(sent().find((call) => call.url.endsWith("/unship"))).toEqual({ url: "/api/shipping/shipments/s1/unship", method: "POST", body: { version: 5, reason: "груз на складе" } });
  expect(await screen.findByText(/Отгрузка откатена/)).toBeInTheDocument();
  expect(onReload).toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Откатить в «Упаковано»" })).toBeNull();
});

it("«Отметить отгруженной без данных…» — у руководителя, пока пробелы держат отгрузку; у готовой к отгрузке — нет", () => {
  const packed = shipment({ status: "Упакована", shipped_at: null, track_number: "", missing_ship: ["трек-номер"] });
  const noBoss = render(<ShipHost value={packed} rights={{ ...FULL, canRollback: false }} />);
  openMenu();
  expect(menuItems()).not.toContain("Отметить отгруженной без данных…");
  noBoss.unmount();
  const ready = render(<ShipHost value={{ ...packed, missing_ship: [], ready_to_ship: true }} />);
  openMenu();
  expect(menuItems()).not.toContain("Отметить отгруженной без данных…");
  ready.unmount();
  render(<ShipHost value={packed} />);
  openMenu();
  expect(menuItems()).not.toContain("Откатить отгрузку…");
  fireEvent.click(screen.getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
  expect(screen.getByRole("heading", { name: /^Отметить отгруженной без данных · / })).toBeInTheDocument();
});

it("«Отменить заявку…» — у менеджера, с прежним вопросом; «Нет» ничего не шлёт", async () => {
  const assembled = shipment({ status: "Собрана", shipped_at: null, pl_number: "", dn_number: "" });
  const { unmount } = render(<ShipHost value={assembled} />);
  openMenuIfAny();
  expect(menuItems()).not.toContain("Отменить заявку…");
  unmount();
  render(<ShipHost value={assembled} rights={{ ...FULL, canManage: true }} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
  const question = screen.getByRole("dialog", { name: /^Отменить заявку .*\?$/ });
  expect(question).toHaveTextContent("Набранное вернётся на склад.");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  expect(writes()).toEqual([]);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
  fireEvent.click(screen.getByRole("button", { name: "Отменить заявку" }));
  await waitFor(() => expect(writes().map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/cancel"]));
});

it("INT-07: окно показывает недобор — заказано 999, набрано 5, недобор 994", () => {
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null, lines: [line({ requested: "999", picked: "5", shortage: "994" })] })} />);
  expect(screen.getByRole("button", { name: /Позиции \(1\)/ })).toHaveTextContent("недобор 994 шт");
  const row = screen.getByRole("cell", { name: "КБ2" }).closest("tr")!;
  expect(within(row).getByText("999 шт")).toBeInTheDocument();
  expect(within(row).getByText("5 шт")).toBeInTheDocument();
  expect(within(row).getByText("994 шт")).toHaveClass("tone-warn");
});

const short = (over: Record<string, unknown> = {}) => shipment({ status: "Собрана", shipped_at: null, pl_number: "", dn_number: "", lines: [line({ requested: "999", picked: "5", shortage: "994" })], ...over });

it("«Набрать со склада»: при недоборе и свободных штуках — кнопка «Набрать 10 шт» у недобора и пункт «⋯»; тот же /pick с версией, без вопроса", async () => {
  render(<ShipHost value={short()} freeOf={() => 10} />);
  openMenu();
  expect(menuItems()).toContain("Набрать со склада · до 10 шт");
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Набрать до 10\u00a0шт" }));
  await waitFor(() => expect(writes()).toEqual([{ url: "/api/shipping/shipments/s1/pick", method: "POST", body: { version: 5 } }]));
});

it("«Набрать со склада» недоступен с причиной: свободных штук нет или отправка уже упакована; без права склада его нет", () => {
  const none = render(<ShipHost value={short()} freeOf={() => 0} />);
  openMenu();
  expect(screen.getByRole("menuitem", { name: "Набрать со склада — на складе нет свободных штук этих КБ" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: /^Набрать до/ })).toBeNull();
  none.unmount();
  const packed = render(<ShipHost value={short({ status: "Упакована" })} freeOf={() => 10} />);
  openMenu();
  expect(screen.getByRole("menuitem", { name: /^Набрать со склада — упакованную не добрать/ })).toBeDisabled();
  packed.unmount();
  render(<ShipHost value={short()} rights={{ ...FULL, canWarehouse: false }} freeOf={() => 10} />);
  openMenuIfAny();
  expect(screen.queryByRole("button", { name: /^Набрать до/ })).toBeNull();
  expect(menuItems().some((item) => item?.startsWith("Набрать"))).toBe(false);
});

it("«Заказано» до отгрузки правится на месте: дробные штуки, «abc», «0» и меньше набранного — отказ без запроса; «7,0» уходит как 7", async () => {
  render(<ShipHost value={short({ lines: [line({ requested: "15", picked: "5", shortage: "10" })] })} />);
  fireEvent.click(screen.getByRole("button", { name: "Изменить: Заказано КБ2" }));
  const input = screen.getByLabelText("Заказано КБ2") as HTMLInputElement;
  for (const [typed, message] of [["1,5", "штуки — только целым числом"], ["abc", "введите число, например 12 или 12,5"], ["0", "количество должно быть больше 0"], ["4", "уже набрано 5 — сначала верните на склад"]] as const) {
    fireEvent.change(input, { target: { value: typed } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(input.value).toBe(typed);
  }
  expect(writes()).toEqual([]);
  fireEvent.change(input, { target: { value: "7,0" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(writes()).toEqual([{ url: "/api/shipping/shipments/s1/lines/l1", method: "PUT", body: { version: 5, quantity: "7" } }]));
});

it("«Вернуть на склад» в строке набранной отправки спрашивает, как раньше; у упакованной кнопки нет", async () => {
  const { unmount } = render(<ShipHost value={short({ status: "Упакована" })} />);
  expect(screen.queryByRole("button", { name: "Вернуть на склад КБ2" })).toBeNull();
  unmount();
  render(<ShipHost value={short()} />);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть на склад КБ2" }));
  const question = screen.getByRole("dialog", { name: "Вернуть на склад КБ2?" });
  expect(question).toHaveTextContent("Набранное снимется с отправки: 5 шт.");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  expect(writes()).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть на склад КБ2" }));
  fireEvent.click(screen.getByRole("button", { name: /^Вернуть 5\sшт$/ }));
  await waitFor(() => expect(writes()).toEqual([{ url: "/api/shipping/shipments/s1/unpick", method: "POST", body: { version: 5, line_id: "l1" } }]));
});

it("шаг «УПД» называет, кто разрешил отгрузку без УПД и когда (как прежняя шапка «Действия…»)", () => {
  render(<ShipHost value={shipment({ upd_type: "БЕЗ УПД", upd_number: "", no_upd_approved_by: "Иванов И.", no_upd_approved_at: "2026-12-17T23:54:00" })} />);
  expect(screen.getByText(/без УПД — разрешил Иванов И\., 17\.12\.2026/)).toBeInTheDocument();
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

const viewer = { user: { id: "u2", email: "v@example.test", name: "Наблюдатель", department: "Склад" }, roles: ["admin"], access_level: "admin", permissions: {} };

it("этикетки коробов и перевыпуск — только с правом отгрузки; у наблюдателя остаётся обычная печать PL/DN", () => {
  render(<ShipHost value={shipment()} rights={{ ...FULL, canEdit: false, canWarehouse: false, canRollback: false, canHistory: false }} />);
  openMenu();
  expect(menuItems()).toEqual(PRINTS);
});

it("«Смотреть как сотрудник»: группы этикеток и перевыпуска нет, печати тоже нет", () => {
  setRightsPrincipal({ ...viewer, viewing: { viewer: { id: "u9", name: "Руководитель" }, until: null } } as never);
  render(<ShipHost value={shipment()} rights={{ ...FULL, viewing: true }} />);
  openMenu();
  for (const label of [...PRINTS, ...REPRINTS]) expect(menuItems()).not.toContain(label);
});

it("несохранённая правка блока: «Перевыпустить PL/DN…» и «Откатить отгрузку…» сначала спрашивают «Уйти без сохранения?»", async () => {
  render(<ShipHost value={shipment()} />);
  const documents = within(screen.getByRole("region", { name: "Документы" }));
  fireEvent.click(documents.getByRole("button", { name: "Редактировать: Документы" }));
  fireEvent.change(documents.getByRole("textbox", { name: "№ УПД" }), { target: { value: "УПД-2" } });
  for (const item of ["Перевыпустить PL/DN…", "Откатить отгрузку…"]) {
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: item }));
    expect(await screen.findByRole("heading", { name: "Уйти без сохранения?" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    expect(screen.queryByRole("button", { name: "Перевыпустить" })).toBeNull();
    expect(screen.queryByLabelText(/^Причина отката/)).toBeNull();
    expect(within(screen.getByRole("region", { name: "Документы" })).getByRole("textbox", { name: "№ УПД" })).toHaveValue("УПД-2");
  }
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN…" }));
  fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
  expect(await screen.findByRole("button", { name: "Перевыпустить" })).toBeInTheDocument();
});

it("отказ под «Заказано» считается несохранённой правкой: закрыть окно — вопрос «Уйти без сохранения?»", async () => {
  render(<ShipHost value={short({ lines: [line({ requested: "15", picked: "5", shortage: "10" })] })} />);
  fireEvent.click(screen.getByRole("button", { name: "Изменить: Заказано КБ2" }));
  const input = screen.getByLabelText("Заказано КБ2");
  fireEvent.change(input, { target: { value: "1,5" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(await screen.findByText("штуки — только целым числом")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(await screen.findByRole("heading", { name: "Уйти без сохранения?" })).toBeInTheDocument();
});

it("«Заказано»: Enter и уход из поля — один запрос; «Вернуть на склад…» во время сохранения отказывает словами, без запроса", async () => {
  let finish: (value: Response) => void = () => undefined;
  fetcher.mockImplementation(async (input: RequestInfo | URL) => String(input).includes("/lines/") ? new Promise<Response>((done) => { finish = done; }) : json({ shipment: shipment() }));
  render(<ShipHost value={short({ lines: [line({ requested: "15", picked: "5", shortage: "10" })] })} />);
  fireEvent.click(screen.getByRole("button", { name: "Изменить: Заказано КБ2" }));
  const input = screen.getByLabelText("Заказано КБ2");
  fireEvent.change(input, { target: { value: "20" } });
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.blur(input);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть на склад КБ2" }));
  expect(screen.queryByRole("dialog", { name: /^Вернуть на склад/ })).toBeNull();
  expect(await screen.findByText(/КБ2: подождите — сохраняется «Заказано»/)).toHaveTextContent(/^Вернуть на склад: /);
  expect(writes().map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/lines/l1"]);
  finish(json({ shipment: shipment() }));
  expect(await screen.findByText(/Заказанное количество сохранено/)).toBeInTheDocument();
  expect(writes()).toHaveLength(1);
});

it("две строки одной КБ не считают свободный остаток дважды: «Набрать до 12 шт»; набрано меньше — окно так и говорит", async () => {
  const twin = short({ lines: [line({ id: "l1", requested: "15", picked: "5", shortage: "10" }), line({ id: "l2", requested: "10", picked: "0", shortage: "10" })] });
  fetcher.mockImplementation(async () => json({ shipment: { ...twin, lines: [line({ id: "l1", requested: "15", picked: "11", shortage: "4" }), line({ id: "l2", requested: "10", picked: "0", shortage: "10" })] } }));
  render(<ShipHost value={twin} freeOf={() => 12} />);
  fireEvent.click(screen.getByRole("button", { name: "Набрать до 12\u00a0шт" }));
  await waitFor(() => expect(writes().map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/pick"]));
  expect(await screen.findByRole("alert")).toHaveTextContent("Набрано 6 шт из 12 шт: больше свободных штук на складе не нашлось");
});

it("«Взять данные КБ» — в «⋯» окна у активной отправки со снимком доставки: тот же /head с refresh_delivery", async () => {
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null })} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Взять данные КБ" }));
  await waitFor(() => expect(writes()).toEqual([{ url: "/api/shipping/shipments/s1/head", method: "PUT", body: { version: 5, refresh_delivery: true } }]));
  expect(await screen.findByText("Доставка обновлена")).toHaveClass("success-banner");
  expect(screen.getByText("Перепечатайте этикетки и документы").closest(".warning-inline")).toBeInTheDocument();
  cleanup();
  fetcher.mockImplementation(async () => json({ shipment: shipment({ status: "Упакована", shipped_at: null }), warnings: ["Перепечатайте PL-1", "Проверьте трек"] }));
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null })} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Взять данные КБ" }));
  expect(await screen.findByText("Доставка обновлена")).toHaveClass("success-banner");
  expect([...screen.getByText("Проверьте трек").closest(".warning-inline")!.children].map((line) => line.textContent)).toEqual(["Перепечатайте PL-1", "Проверьте трек"]);
  cleanup();
  render(<ShipHost value={shipment()} />);
  openMenu();
  expect(menuItems()).not.toContain("Взять данные КБ");
});

it("окно возвращает шапку «Действия…»: срок с «просрочено на N дн.», дата упаковки, места и вес", () => {
  vi.useFakeTimers({ now: new Date("2026-12-23T10:00:00Z"), toFake: ["Date"] });
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null, deadline: "2026-12-20", packed_at: "2026-12-16", places: 3, weight: "14,2" })} />);
  const strip = within(screen.getByRole("region", { name: "Срок и комментарии" }));
  expect(strip.getByText("· просрочено на 3 дн.", { exact: false })).toHaveClass("tone-danger");
  expect(within(strip.getByText("Упакована").closest(".intake-field") as HTMLElement).getByText("16.12.2026")).toBeInTheDocument();
  const delivery = within(screen.getByRole("region", { name: "Доставка" }));
  expect(within(delivery.getByText("Мест").closest(".intake-field") as HTMLElement).getByText("3")).toBeInTheDocument();
  expect(within(delivery.getByText("Вес брутто, кг").closest(".intake-field") as HTMLElement).getByText("14,2")).toBeInTheDocument();
});

it("старая отправка без boxes, places, weight, missing_ship, missing_data, created_at и снимка доставки: окно, «⋯» и перевыпуск не падают", () => {
  const old: Record<string, unknown> = shipment({ status: "Упакована", shipped_at: null, track_number: "", missing_ship: ["трек-номер"] });
  for (const key of ["boxes", "places", "weight", "missing_ship", "missing_data", "missing_ship_codes", "missing_data_codes", "created_at", "delivery_snapshot_at", "ready_to_ship", "ready_for_track", "no_upd_offered"]) delete old[key];
  render(<ShipHost value={old} />);
  openMenu();
  expect(menuItems()).toContain("Печать этикеток коробов…");
  expect(menuItems()).toContain("Перевыпустить PL/DN…");
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN…" }));
  expect(screen.getByRole("button", { name: "Перевыпустить" })).toBeInTheDocument();
});

/* ── «Исправить позицию…» (0272): вход из строки отправки и из строки акта остатка, запись об исправлении в карточке ── */

const LOTS = [{ grn: "FRX.26.000002", quantity: "2", act_id: "a1" }, { grn: "FRX.26.000009", quantity: "13", act_id: "a2" }];
const NOTE = { id: "c1", version: 1, from: "КБ2", to: "КБ5", from_grn: "FRX.26.000009", to_grn: "FRX.26.000018", quantity: "13", total: "13", unit: "шт",
  reason: "приняли КБ5 как КБ2", actor: "Руководитель", created_at: "2026-12-22T12:10:00+01:00", undone_at: null, undone_by: "", undo_reason: "" };
const fixButtons = () => screen.queryAllByRole("button", { name: /^Исправить позицию/ });

const openFixFromMenu = () => { openMenu(); fireEvent.click(screen.getByRole("menuitem", { name: "Исправить позицию…" })); };
const optionsOf = (box: HTMLElement) => within(box).getAllByRole("option").map((option) => option.textContent?.replace(/\u00a0/g, " "));

it("«Исправить позицию…» — пункт «⋯» отправки у руководителя; в строках ссылки нет, лишней колонки тоже", () => {
  render(<ShipHost value={shipment({ status: "Закрыта", lines: [line({ lots: LOTS }), line({ id: "l2", item_index: "КБ3" })] })} />);
  openMenu();
  expect(menuItems()?.slice(-2)).toEqual(["Исправить позицию…", "Откатить отгрузку…"]);
  expect(fixButtons()).toEqual([]);
  expect(screen.queryByRole("columnheader", { name: "Действия" })).toBeNull();
  for (const [value, rights] of [
    [shipment({ lines: [line({ lots: LOTS })] }), { ...FULL, canRollback: false }],
    [shipment({ lines: [line({ lots: LOTS })] }), { ...FULL, viewing: true }],
    [shipment({ lines: [line()] }), FULL],  // старый сервер: без `lots`
    [shipment({ lines: [line({ lots: [{ grn: "ГП.26.1", quantity: "5", act_id: null }] })] }), FULL],  // без акта исправлять нечего
    [shipment({ status: "Отменена", lines: [line({ lots: LOTS })] }), FULL],
  ] as const) {
    cleanup();
    render(<ShipHost value={value} rights={rights} />);
    openMenuIfAny();
    expect(menuItems()).not.toContain("Исправить позицию…");
  }
});

it("в строке «Исправить позицию…» — только у КБ, которые уже исправляли", () => {
  const lines = [line({ lots: LOTS }), line({ id: "l2", item_index: "КБ5", lots: [{ grn: "FRX.26.000018", quantity: "13", act_id: "a3" }] }), line({ id: "l3", item_index: "КБ3", lots: [{ grn: "FRX.26.000020", quantity: "5", act_id: "a4" }] })];
  render(<ShipHost value={shipment({ status: "Закрыта", lines, corrections: [NOTE] })} />);
  expect(fixButtons().map((button) => button.getAttribute("aria-label"))).toEqual(["Исправить позицию КБ2", "Исправить позицию КБ5"]);
  fireEvent.click(fixButtons()[1]);
  expect(screen.getByRole("dialog", { name: "Исправить позицию 900К.1 КБ5" })).toBeInTheDocument();
});

it("из «⋯» окно открывается на месте карточки без выбранной позиции, акт двух строк — один раз; закрыли — карточка снова на месте", () => {
  const shared = { grn: "FRX.26.000030", quantity: "4", act_id: "a5" };
  render(<ShipHost value={shipment({ status: "Закрыта", pl_number: "PL900К.1-1", lines: [line({ lots: LOTS }), line({ id: "l2", item_index: "КБ3", lots: [shared] }), line({ id: "l3", item_index: "КБ3", lots: [{ ...shared, quantity: "3" }] })] })} />);
  openFixFromMenu();
  const fix = screen.getByRole("dialog", { name: "Исправить позицию PL900К.1-1" });
  expect(optionsOf(fix)).toEqual(["выберите позицию", "КБ2 · FRX.26.000002 · 2 шт", "КБ2 · FRX.26.000009 · 13 шт", "КБ3 · FRX.26.000030 · 7 шт"]);
  expect(within(fix).getByRole("combobox")).toHaveValue("");
  expect(screen.queryByRole("button", { name: /^Ещё действия: / })).toBeNull();
  fireEvent.click(within(fix).getByRole("button", { name: "Закрыть окно" }));
  expect(screen.queryByRole("dialog", { name: /^Исправить позицию/ })).toBeNull();
  expect(screen.getByRole("button", { name: /^Ещё действия: / })).toBeInTheDocument();
});

it("исправления отправки видят все, отменяет руководитель; после отмены — сообщение в карточке и перечитанный список", async () => {
  const value = shipment({ status: "Закрыта", lines: [line({ lots: LOTS })], corrections: [NOTE] });
  render(<ShipHost value={value} rights={{ ...FULL, canRollback: false }} />);
  const list = screen.getByRole("region", { name: "Исправления позиций" });
  expect(list).toHaveTextContent("КБ2 → КБ5");
  expect(list).toHaveTextContent("приняли КБ5 как КБ2");
  expect(within(list).queryByRole("button", { name: /^Отменить исправление/ })).toBeNull();
  cleanup();
  const onReload = vi.fn();
  render(<ShipHost value={value} onReload={onReload} />);
  const change = (item: string) => ({ good_id: item, project: "900К.1", item_index: item, name: "Жгут", unit: "шт", ordered: "15", before: { accepted: "2", packed: "2", sent: "2" }, after: { accepted: "15", packed: "15", sent: "15" } });
  fetcher.mockImplementation(async (input: RequestInfo | URL) => json(String(input).includes("/undo") ? {
    id: "c1", version: 2, applied: true, undo: true, replayed: false, undone: true, token: "", project: "900К.1", quantity: "13", unit: "шт", reason: "", source: change("КБ2"), target: change("КБ5"),
    source_act: { grn: "FRX.26.000009", before: "0", after: "13" }, target_act: { grn: "FRX.26.000018", quantity: "13" }, places: [], on_stock: "0", shipments: [], limits: [], warnings: [], standing: [] } : {}));
  fireEvent.click(screen.getByRole("button", { name: "Отменить исправление КБ2 → КБ5, FRX.26.000018" }));
  fireEvent.change(await screen.findByRole("textbox", { name: "Почему отменяете" }), { target: { value: "выбрали не ту КБ" } });
  fireEvent.click(screen.getByRole("button", { name: /^Отменить исправление 13/ }));
  expect(await screen.findByText(/^Исправление отменено: КБ2 → КБ5/)).toBeInTheDocument();
  await waitFor(() => expect(onReload).toHaveBeenCalledOnce());
  expect(sent().at(-1)).toEqual({ url: "/api/shipping/item-corrections/c1/undo", method: "POST", body: { version: 1, reason: "выбрали не ту КБ" } });
});

it("карточка остатка: «Исправить позицию…» — у акта рядом с «Откатить…», исправления актов — под строками КБ", async () => {
  const act = { grn: "FRX.26.000009", quantity: "58", received_at: "2026-12-15", location: "", actor: "Кладовщик", corrections: [NOTE] };
  const kb = { project: "900К.1", customer: "", deadline: null, item_index: "КБ2", name: "Жгут", unit: "шт", stage: "", project_stage: "", needed: "60", launched: "0", delivered: "0", accepted: "58", packed: "0", sent: "0", tasks: [], acts: [act] };
  const card = { id: "p:900К.1:accepted", column: "accepted", project: "900К.1", customer: "", kbs: [kb], started: [], blockers: [], action: null } as never;
  const host = (rights: Rights) => <IntakeCardWindow card={card} rights={rights} focus={null} busy={false} docLink={() => null} piecesReady={() => 0} onAccept={vi.fn()}
    shares={() => [{ act: act as never, quantity: 58, grn: act.grn }]} onAction={vi.fn()} onShipment={vi.fn()} onConflict={vi.fn()} onDelivery={vi.fn()}
    onReload={vi.fn()} onRollback={vi.fn()} onPrintLabel={vi.fn()} close={vi.fn()} />;
  const { rerender } = render(host({ ...FULL, canRollback: false }));
  expect(fixButtons()).toEqual([]);
  expect(screen.getByRole("region", { name: "Исправления позиций" })).toHaveTextContent("КБ2 → КБ5");
  rerender(host(FULL));
  expect(screen.getByRole("button", { name: "Откатить акт приёмки FRX.26.000009" })).toBeInTheDocument();
  fetcher.mockImplementation(async () => json({ detail: "Акт приёмки FRX.26.000009 не найден" }, 404));
  fireEvent.click(screen.getByRole("button", { name: "Исправить позицию КБ2, акт FRX.26.000009" }));
  expect(await screen.findByText("Акт приёмки FRX.26.000009 не найден")).toBeInTheDocument();
  expect(sent().at(-1)?.url).toBe("/api/shipping/item-corrections?grn=FRX.26.000009");  // один акт — открыт сразу он
});

it("при открытом перевыпуске вопросы из «⋯» показываются сразу и после ответа работают дальше", async () => {
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null })} rights={{ ...FULL, canManage: true }} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Перевыпустить PL/DN…" }));
  expect(screen.getByRole("button", { name: "Перевыпустить" })).toBeInTheDocument();
  for (const [item, title] of [["Отменить заявку…", /^Отменить заявку .*\?$/], ["Печать этикеток коробов…", /^Напечатать этикетки коробов/], ["Отменить заявку…", /^Отменить заявку .*\?$/]] as const) {
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: item }));
    fireEvent.click(within(screen.getByRole("dialog", { name: title })).getByRole("button", { name: "Отмена" }));
    await Promise.resolve();
  }
  expect(writes()).toEqual([]);
});

/* Уехала со всеми данными, но файл — не УПД (F13, 27.12.2026): причину сервер говорит только в ответе об одной отправке. */
const NOT_UPD = "Нельзя закрыть: приложенный файл — не УПД. Замените его на PDF, фото или файл ЭДО";
const FILE = { upd_url: "/api/shipping/files/f1" };
const tile = () => document.querySelector<HTMLElement>('[data-step="УПД"]')!;

it("файл — не УПД: карточка спрашивает об одной отправке, плитка без галочки, причина вверху; закрылась — ничего нет", async () => {
  fetcher.mockImplementation(async (input: RequestInfo | URL) => json(String(input).includes("?shipment=s1") ? { shipments: [shipment({ ...FILE, not_closed_why: NOT_UPD })] } : {}));
  const view = render(<ShipHost value={shipment(FILE)} />);
  const reason = await screen.findByText(NOT_UPD);
  expect(reason.closest(".warning-inline")).toBeInTheDocument();
  expect(reason.compareDocumentPosition(tile()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(tile()).toHaveTextContent("файл — не УПД");
  expect(tile()).not.toHaveTextContent("✓");
  expect(tile()).toHaveClass("is-warn");
  expect(tile()).not.toHaveClass("is-done");
  view.rerender(<ShipHost value={shipment({ ...FILE, version: 6, status: "Закрыта" })} />);
  expect(screen.queryByText(NOT_UPD)).toBeNull();
  expect(tile()).toHaveTextContent("✓");
});

it("о закрытии не спрашивает, когда по полям видно, чего не хватает, и у неотгруженной", () => {
  for (const value of [shipment(), shipment({ ...FILE, upd_number: "" }), shipment({ ...FILE, status: "Упакована", shipped_at: null }), shipment({ ...FILE, status: "Закрыта" })]) {
    render(<ShipHost value={value} />);
    cleanup();
  }
  expect(sent().filter((call) => call.url.includes("?shipment="))).toEqual([]);
});

it("№ → причина → новый файл: причины больше нет нигде", async () => {
  const left = shipment({ ...FILE, upd_number: "" });
  fetcher.mockImplementation(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/documents")) return json({ shipment: shipment({ ...FILE, version: 6, not_closed_why: NOT_UPD }) });
    if (url.endsWith("/upd-scan/file")) return json({ id: "j1", status: "done", result: { scan_file: "f.pdf", recognised: { upd_number: "", upd_date: "", invoice_number: "" } } });
    if (url.endsWith("/upd-scan/apply")) return json({ status: "applied", invoice: "", shipment: shipment({ ...FILE, version: 7, status: "Закрыта" }) });
    return json({});
  });
  function Live() {
    const [value, setValue] = useState<Record<string, unknown>>(left);
    return <IntakeCardWindow card={shipCard(value)} rights={FULL} focus={null} busy={false} docLink={() => null} piecesReady={() => 0} onAccept={vi.fn()} shares={() => []} onAction={vi.fn()}
      onShipment={(next) => setValue(next as unknown as Record<string, unknown>)} onConflict={vi.fn()} onDelivery={vi.fn()} onReload={vi.fn()} onRollback={vi.fn()} onPrintLabel={vi.fn()} close={vi.fn()} />;
  }
  render(<Live />);
  fireEvent.click(screen.getByRole("button", { name: /^внести: № УПД/ }));
  const number = screen.getByRole("textbox", { name: /№ УПД/ });
  fireEvent.change(number, { target: { value: "УПД-1" } });
  fireEvent.keyDown(number, { key: "Enter" });
  expect(await screen.findAllByText(NOT_UPD)).toHaveLength(1);  // одна причина — одно место
  fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["%PDF-1.4"], "upd.pdf", { type: "application/pdf" })] } });
  await waitFor(() => expect(tile()).toHaveTextContent("✓"));
  expect(screen.queryByText(NOT_UPD)).toBeNull();
  expect(screen.queryByText("Сохранено")).toBeNull();
});

/* ── Одна отправка — одна карточка, одно слово, итог в том же окне (обход 26.12.2026) ── */

/** Карточка на странице: итоги — в хранилище страницы, оно живёт дольше карточки. */
function OnPage({ value, tell }: { value: Record<string, unknown>; tell: (outcomes: Outcomes) => void }) {
  const outcomes = useOutcomes();
  return <><button type="button" onClick={() => tell(outcomes)}>ответ экрану</button><ShipHost value={value} outcomes={outcomes} rights={{ ...FULL, canManage: true }} /></>;
}
const alerts = () => screen.queryAllByRole("alert").map((item) => item.textContent);
const S1 = { id: "s1", title: "900К.1 · КБ2 · PL900К.1-1" };

it("INT-06: отказ и успех действия экрана видны в самой карточке", () => {
  let next: Parameters<Outcomes["tell"]>[2] = { error: "Отгрузка изменилась" };
  render(<OnPage value={shipment()} tell={({ tell }) => tell("ship:s1", S1, next, nextPress())} />);
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.click(screen.getByRole("button", { name: "ответ экрану", hidden: true }));
  expect(dialog.getByRole("alert")).toHaveTextContent("Отгрузить: Отгрузка изменилась");
  next = { done: "Отгружена 1 отправка", said: ["перепечатайте DN"] };
  fireEvent.click(screen.getByRole("button", { name: "ответ экрану", hidden: true }));
  expect(dialog.queryByRole("alert")).toBeNull();
  expect(dialog.getByText(/Отгружена 1 отправка/)).toHaveClass("success-banner");
  expect(dialog.getByText("перепечатайте DN").closest(".warning-inline")).toBeInTheDocument();
});

it("INT-06: отказ стоит, пока своё действие не удастся или его не закроют: ни правка на месте, ни чужое действие его не снимают", async () => {
  const packed = shipment({ status: "Упакована", shipped_at: null, track_number: "", missing_ship: ["трек-номер"], missing_ship_codes: ["track_number"], ready_for_track: true });
  render(<OnPage value={packed} tell={({ tell }) => tell("ship:s1", S1, { error: "Отгрузка изменилась" }, nextPress())} />);
  fetcher.mockImplementation(async (input: RequestInfo | URL) => String(input).endsWith("/cancel") ? json({ detail: "Заявку уже отгружают" }, 409) : json({ shipment: { ...packed, version: 6, track_number: "1048822031" } }));
  fireEvent.click(screen.getByRole("button", { name: "ответ экрану", hidden: true }));
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
  fireEvent.click(screen.getByRole("button", { name: "Отменить заявку" }));
  const both = ["Отгрузить: Отгрузка изменилась", "Отменить заявку: Заявку уже отгружают"];
  await waitFor(() => expect(alerts()).toEqual(both));
  fireEvent.click(screen.getByRole("button", { name: /^внести: Трек-номер/ }));
  const input = screen.getByRole("textbox", { name: "Трек-номер" });
  fireEvent.change(input, { target: { value: "1048822031" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Трек-номер" })).toBeNull());
  expect(alerts()).toEqual(both);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сообщение: Отгрузить" }));
  expect(alerts()).toEqual([both[1]]);
});

it("ожидание отказывает своим действием и чужого отказа не закрывает", async () => {
  fetcher.mockImplementation(async (input: RequestInfo | URL) => String(input).includes("/lines/") ? new Promise<Response>(() => undefined) : json({ shipment: shipment() }));
  render(<OnPage value={short({ lines: [line({ requested: "15", picked: "5", shortage: "10" })] })} tell={({ tell }) => tell("ship:s1", S1, { error: "Отгрузка изменилась" }, nextPress())} />);
  fireEvent.click(screen.getByRole("button", { name: "Изменить: Заказано КБ2" }));
  const input = screen.getByLabelText("Заказано КБ2");
  fireEvent.change(input, { target: { value: "20" } });
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.click(screen.getByRole("button", { name: "ответ экрану", hidden: true }));
  fireEvent.click(screen.getByRole("button", { name: "Вернуть на склад КБ2" }));
  await waitFor(() => expect(alerts()).toEqual(["Отгрузить: Отгрузка изменилась", "Вернуть на склад: КБ2: подождите — сохраняется «Заказано»; повторите после него"]));
});

it("INT-07: отмена заявки говорит, какая отправка отменена", async () => {
  render(<ShipHost value={shipment({ status: "Собрана", shipped_at: null, pl_number: "PL900К.1-1" })} rights={{ ...FULL, canManage: true }} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
  fireEvent.click(screen.getByRole("button", { name: "Отменить заявку" }));
  expect(await screen.findByText("Заявка отменена: 900К.1 · КБ2 · PL900К.1-1 — набранное вернулось на склад")).toHaveClass("success-banner");
});

it("INT-08: набранная причина отката — несохранённое: Esc спрашивает; пустая — закрывает", async () => {
  const close = vi.fn();
  render(<ShipHost value={shipment()} close={close} />);
  openMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "Откатить отгрузку…" }));
  const reason = screen.getByLabelText(/^Причина отката /);
  fireEvent.change(reason, { target: { value: "груз на складе" } });
  fireEvent.keyDown(reason, { key: "Escape" });
  expect(await screen.findByRole("heading", { name: "Уйти без сохранения?" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
  fireEvent.change(reason, { target: { value: " " } });
  fireEvent.keyDown(reason, { key: "Escape" });
  expect(close).toHaveBeenCalledOnce();
});

it("INT-09: сервер отклонил трек: Esc отменяет поле, карточка стоит; × с отказом в поле спрашивает", async () => {
  const close = vi.fn();
  fetcher.mockImplementation(async () => json({ detail: "Трек занят другой отправкой" }, 422));
  const packed = shipment({ status: "Упакована", shipped_at: null, track_number: "", missing_ship: ["трек-номер"], missing_ship_codes: ["track_number"], ready_for_track: true });
  render(<ShipHost value={packed} close={close} />);
  const refuse = async () => {
    fireEvent.click(screen.getByRole("button", { name: /^внести: Трек-номер/ }));
    const input = screen.getByRole("textbox", { name: "Трек-номер" });
    fireEvent.change(input, { target: { value: "1048822031" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText("Трек занят другой отправкой")).toBeInTheDocument();
    expect(input).toHaveFocus();
    return input;
  };
  fireEvent.keyDown(await refuse(), { key: "Escape" });
  expect(screen.queryByRole("textbox", { name: "Трек-номер" })).toBeNull();
  expect(close).not.toHaveBeenCalled();
  await refuse();
  await waitFor(() => expect(hasUnsaved("s1")).toBe(true));  // отказ на экране раньше эффекта, который ставит охрану
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(await screen.findByRole("heading", { name: "Уйти без сохранения?" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});

it("INT-17: в шапке — слово этапа доски, статус записи — в подсказке", () => {
  render(<ShipHost value={shipment({ status: "Упакована", shipped_at: null, ready_to_ship: true })} />);
  const chip = document.querySelector(".board-window-head .status-chip")!;
  expect(chip).toHaveTextContent("На отгрузку");
  expect(chip).toHaveAttribute("title", "Статус «Упакована»: упакована");
});

it("INT-25: отгруженная ЭДО с № без файла: шаг «УПД» ждёт файл, одна строка говорит, почему не закрыта", () => {
  render(<ShipHost value={shipment()} />);
  expect(tile()).toHaveTextContent("ЭДО № УПД-1 · ждём файл");
  expect(tile()).toHaveClass("is-warn");
  expect(tile()).not.toHaveTextContent("✓");
  expect(screen.getByText("Не закрыта: нет файла УПД")).toHaveClass("warning-inline");
  expect(within(tile()).getByRole("button", { name: "Загрузить УПД…" })).toBeInTheDocument();
  cleanup();
  render(<ShipHost value={shipment({ upd_type: null, upd_number: "", track_number: "" })} />);
  expect(tile()).toHaveTextContent("ждём № и файл");
  expect(screen.getByText("Не закрыта: нет № УПД, файла УПД, трек-номера")).toBeInTheDocument();
  expect(within(tile()).getByRole("button", { name: "Внести УПД…" })).toBeInTheDocument();
  cleanup();
  // Главная кнопка внизу уже «Загрузить УПД…» — в шаге второй такой нет.
  render(<ShipHost value={shipment()} action={{ id: "enter-upd-file", label: "Загрузить УПД…" }} />);
  expect(screen.getAllByRole("button", { name: "Загрузить УПД…" })).toHaveLength(1);
  expect(tile()).toHaveTextContent("ждём файл");
  cleanup();
  // До отгрузки файл ЭДО не держит, закрытая ничего не ждёт.
  for (const value of [shipment({ status: "Упакована", shipped_at: null }), shipment({ ...FILE, status: "Закрыта" })]) {
    render(<ShipHost value={value} />);
    expect(tile()).toHaveClass("is-done");
    expect(screen.queryByText(/^Не закрыта/)).toBeNull();
    cleanup();
  }
});

it("INT-12: старше месяца — та же карточка: печать, документы и история — да; откат, перевыпуск и исправление позиций — нет, сказано почему", () => {
  render(<ShipHost value={shipment({ shipped_at: "2026-11-01", upd_type: "БУМАГА", lines: [line({ lots: LOTS })] })} />);
  openMenu();
  expect(menuItems()).toEqual([...PRINTS, "Сканировать УПД…"]);
  expect(screen.getByText(/^Отправка старше 30 дней: позицию в ней исправляет руководитель/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Редактировать: Документы" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Исправить историю / })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Доставка КБ/ })).toBeNull();
  cleanup();
  for (const shipped_at of [null, "2027-01-15"]) {  // даты нет или она впереди: «старше 30 дней» сказать не с чего
    render(<ShipHost value={shipment({ shipped_at })} />);
    expect(screen.queryByText(/^Отправка старше/)).toBeNull();
    cleanup();
  }
  for (const status of ["Закрыта", "Отменена"]) {  // править нечего — карточка только для чтения
    render(<ShipHost value={shipment({ status, shipped_at: status === "Закрыта" ? "2026-11-01" : null, upd_type: null, pl_number: "", dn_number: "", missing_ship: ["тип УПД"], missing_data: ["тип УПД"] })} rights={{ ...FULL, canManage: true }} />);
    expect(screen.queryByRole("button", { name: /^(Редактировать|Внести|Вписать|Загрузить|внести|загрузить|Доставка КБ|Ещё действия)/ })).toBeNull();
    cleanup();
  }
});

describe("«Сканировать УПД…»", () => {
  const paper = (over: Record<string, unknown> = {}) => shipment({ upd_type: "БУМАГА", upd_number: "", ...over });
  it("пункт есть у бумажной и у ещё не выбранной, у ЭДО и «Без УПД» его нет", () => {
    for (const [value, shown] of [[paper(), true], [paper({ upd_type: null }), true], [shipment(), false], [paper({ upd_type: "БЕЗ УПД" }), false], [paper({ status: "Закрыта" }), false]] as const) {
      render(<ShipHost value={value} />);
      openMenu();
      expect([value.upd_type, menuItems().includes("Сканировать УПД…")]).toEqual([value.upd_type, shown]);
      cleanup();
    }
  });
});
