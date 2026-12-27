import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import type { Shipment } from "./api";
import type { DispatchShipment } from "./productionIntakeApi";
import { hasUnsaved } from "./EditSection";
import { Banners, BoxesEditor, overdue, ShipWithoutDataWindow, useMutate } from "./ShipmentCard";

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

const shipment: Shipment = {
  id: "s1", number: "ОТГ-1", version: 3, receiver: "Организация", shipping_point: "Москва",
  contact: "Иван", phone: "123", carrier: "СДЭК", terms: "ДОСТАВКА ТК", deadline: null, note: "",
  inherited: [], delivery_snapshot_at: "2026-11-16T09:00:00",
  created_at: "2026-11-16T09:00:00", status: "Собрана", customer: "Заказчик",
  upd_type: "ЭДО", upd_number: "", upd_date: null, upd_url: "", pl_number: "", dn_number: "", track_number: "",
  packed_at: null, shipped_at: null, manager: "Менеджер", tk_note: "", places: 0, weight: "", boxes: [], lines: [],
  missing_data: [], missing_ship: [],
};

const gappy: DispatchShipment = {
  ...shipment, status: "Упакована", phone: "", missing_ship: ["телефон получателя", "трек-номер"], missing_data: ["телефон получателя"],
  ready_to_ship: false, no_upd_offered: false, no_upd_approved_by: "", no_upd_approved_at: null,
  lines: [{ id: "l1", project: "663К.1", item_index: "КБ1", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: "ГП.1" }],
} as unknown as DispatchShipment;

/** INT-10: одно название «Отметить отгруженной без данных» в заголовке и кнопке; разрешение без УПД — предупреждением над кнопкой. */
function Bare({ value }: { value: DispatchShipment }) {
  const { report } = useMutate(vi.fn());
  return <ShipWithoutDataWindow shipment={value} gaps={value.missing_ship} report={report} close={vi.fn()} />;
}

it("«Отметить отгруженной без данных»: причина обязательна, затем уходят missing_reason и дата отгрузки", async () => {
  const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ shipment: gappy, closed: false })));
  vi.stubGlobal("fetch", fetcher);
  render(<Bare value={{ ...gappy, no_upd_offered: true }} />);
  expect(screen.getByRole("heading", { name: /^Отметить отгруженной без данных · / })).toBeInTheDocument();
  expect(screen.getByText("телефон получателя", { selector: "li" })).toBeInTheDocument();
  const warning = screen.getByText("Без УПД — разрешение запишется на ваше имя");
  expect(warning).toHaveClass("warning-inline");
  const submit = screen.getByRole("button", { name: "Отметить отгруженной" });
  expect(warning.compareDocumentPosition(submit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "  внесём после отпуска  " } });
  fireEvent.change(screen.getByLabelText("Дата отгрузки"), { target: { value: "2026-11-17" } });
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  await waitFor(() => expect(fetcher).toHaveBeenCalled());
  expect(fetcher.mock.calls[0][0]).toBe("/api/shipping/shipments/s1/ship");
  expect(JSON.parse(String(fetcher.mock.calls[0][1]?.body))).toEqual({ version: 3, missing_reason: "внесём после отпуска", ship_date: "2026-11-17" });
});

it("«Отметить отгруженной без данных» не говорит о разрешении без УПД, когда УПД есть", () => {
  render(<Bare value={gappy} />);
  expect(screen.queryByText(/разрешение запишется/)).toBeNull();
});

it("окно «Отгрузить без УПД» не предлагает человека без разрешительного ПИН и говорит об этом", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ approvers: [] }))));
  const { NoUpdWindow } = await import("./ShipmentCard");
  render(<NoUpdWindow shipment={gappy} close={vi.fn()} report={vi.fn()} />);
  expect(await screen.findByText(/ни у одного уполномоченного не задан разрешительный ПИН/)).toBeInTheDocument();
  // Разрешить некому — формы ПИН нет вовсе.
  expect(screen.queryByRole("button", { name: "Разрешить отгрузку без УПД" })).toBeNull();
  expect(screen.queryByLabelText("Разрешительный ПИН")).toBeNull();
  expect(screen.queryByLabelText("Кто разрешает")).toBeNull();
});

it("окно коробов: количество в месте читается через parseDecimal, «abc» — отказ под полем, «Сформировать» недоступна", async () => {
  const { BoxesEditor } = await import("./ShipmentCard");
  const value = { ...gappy, boxes: [] } as unknown as Shipment;
  render(<BoxesEditor shipment={value} busy="" mutate={vi.fn()} onDone={vi.fn()} />);
  const input = screen.getByLabelText("КБ1 в месте 1") as HTMLInputElement;
  fireEvent.change(input, { target: { value: "abc" } });
  expect(screen.getByText("введите число, например 12 или 12,5")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сформировать" })).toBeDisabled();
  fireEvent.change(input, { target: { value: "1 000" } });
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(input, { target: { value: "1,5" } });
  expect(screen.getByText("штуки — только целым числом")).toBeInTheDocument();
});

it("«просрочена» считается по дню цеха: в 23:30 UTC 10.12 в цехе уже 11.12, срок 10.12 прошёл", () => {
  vi.useFakeTimers({ now: new Date("2026-12-10T23:30:00Z") });
  expect(overdue({ ...shipment, deadline: "2026-12-10", status: "Новая" })).toBe(true);
  expect(overdue({ ...shipment, deadline: "2026-12-11", status: "Новая" })).toBe(false);
});

/** Окно с общими баннерами: слова сервера — из ответа, без отдельного кода у каждого действия. */
function Window({ value, children }: { value: DispatchShipment; children: (mutate: ReturnType<typeof useMutate>["mutate"], report: ReturnType<typeof useMutate>["report"]) => React.ReactNode }) {
  const { error, notice, said, mutate, report } = useMutate(vi.fn());
  return <div key={value.id}><Banners error={error} notice={notice} said={said} />{children(mutate, report)}</div>;
}
const yellow = (text: string) => expect(screen.getByText(text).closest(".warning-inline")).toBeInTheDocument();

it("перевыпуск коробов: «брутто меньше нетто» — жёлтой плашкой", async () => {
  const word = "Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес";
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ shipment: gappy, warnings: [word] }))));
  render(<Window value={gappy}>{(mutate) => <BoxesEditor shipment={gappy} busy="" mutate={mutate} onDone={vi.fn()} />}</Window>);
  fireEvent.click(screen.getByRole("button", { name: "Сформировать" }));
  expect(await screen.findByText("Отгрузочные документы сформированы")).toHaveClass("success-banner");
  yellow(word);
});

it("уехала, но не закрылась: причина сервера рядом с «Отмечена отгруженной»", async () => {
  const word = "Нельзя закрыть: приложенный файл — не УПД. Замените его на PDF, фото или файл ЭДО";
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ shipment: { ...gappy, status: "Отгружена", not_closed_why: word }, closed: false }))));
  render(<Window value={gappy}>{(_mutate, report) => <ShipWithoutDataWindow shipment={gappy} gaps={["трек-номер"]} report={report} close={vi.fn()} />}</Window>);
  fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
  fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
  await screen.findByText(/^Отмечена отгруженной без данных/);
  yellow(word);
});

it("INT-08: «без данных» с набранной причиной и раскладка с правкой спрашивают перед закрытием, нетронутые — нет", async () => {
  const close = vi.fn(), onDone = vi.fn();
  const view = render(<ShipWithoutDataWindow shipment={gappy} gaps={["трек-номер"]} report={vi.fn()} close={close} />);
  fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).toBeInTheDocument();
  view.unmount();
  render(<BoxesEditor shipment={gappy} busy="" mutate={vi.fn()} onDone={onDone} />);
  expect(hasUnsaved("s1")).toBe(false);
  fireEvent.change(screen.getByLabelText("Габариты, место 1"), { target: { value: "30х30х30" } });
  expect(hasUnsaved("s1")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(onDone).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
});

it("перевыпуск: дробь, записанная до правила, не держит правку габаритов; новая дробь — отказ", async () => {
  const mutate = vi.fn(async (_key: string, operation: () => Promise<unknown>) => { await operation(); return true; });
  const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ shipment: gappy })));
  vi.stubGlobal("fetch", fetcher);
  const boxes = ["2.5", "2.5"].map((quantity, at) => ({ place: at + 1, kind: "Короб", dims: "", net: "", gross: "", seal: "", items: [{ item_index: "КБ1", quantity }] }));
  render(<BoxesEditor shipment={{ ...gappy, boxes } as unknown as Shipment} busy="" mutate={mutate} onDone={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Габариты, место 1"), { target: { value: "30х30х30" } });
  fireEvent.click(screen.getByRole("button", { name: "Сформировать" }));
  await waitFor(() => expect(fetcher).toHaveBeenCalled());
  expect(JSON.parse(String(fetcher.mock.calls[0][1]?.body)).boxes.map((box: { items: Array<{ quantity: string }> }) => box.items[0].quantity)).toEqual(["2.5", "2.5"]);
  fireEvent.change(screen.getByLabelText("КБ1 в месте 1"), { target: { value: "1,5" } });
  fireEvent.change(screen.getByLabelText("КБ1 в месте 2"), { target: { value: "3,5" } });
  expect(screen.getAllByText("штуки — только целым числом")).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Сформировать" })).toBeDisabled();
});

it("отказ «Отметить отгруженной без данных» — в самом окне: набранное цело, 409 перечитывает отправку, повтор — со свежей версией", async () => {
  const close = vi.fn(), outer = vi.fn(), onStale = vi.fn();
  let answer = () => new Response(JSON.stringify({ detail: "Отгрузка изменилась после загрузки формы" }), { status: 409 });
  const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => answer());
  vi.stubGlobal("fetch", fetcher);
  const view = (value: DispatchShipment) => <ShipWithoutDataWindow shipment={value} gaps={["трек-номер"]} report={outer} close={close} onStale={onStale} />;
  const { rerender } = render(view(gappy));
  const press = () => fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
  fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
  press();
  const dialog = within(screen.getByRole("dialog"));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Отгрузка изменилась — данные обновлены, проверьте и повторите");
  expect(onStale).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("Почему без данных")).toHaveValue("позже");
  expect([close.mock.calls.length, outer.mock.calls.length]).toEqual([0, 0]);
  answer = () => new Response(JSON.stringify({ detail: "Дата отгрузки позже сегодняшней" }), { status: 422 });
  rerender(view({ ...gappy, version: 9 }));
  press();
  await waitFor(() => expect(dialog.getByRole("alert")).toHaveTextContent("Дата отгрузки позже сегодняшней"));
  expect(onStale).toHaveBeenCalledOnce();
  answer = () => new Response(JSON.stringify({ shipment: gappy, closed: false }));
  press();
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
  expect(outer).toHaveBeenCalledOnce();
  expect(fetcher.mock.calls.map(([, init]) => JSON.parse(String(init!.body)).version)).toEqual([3, 9, 9]);
});

/** Хозяин окна со своим долгим действием рядом. */
function Host({ reload, operation }: { reload: () => void; operation: () => Promise<unknown> }) {
  const { error, notice, said, mutate, report } = useMutate(reload);
  const [open, setOpen] = useState("bare");
  return <><Banners error={error} notice={notice} said={said} /><p data-testid="open">{open}</p>
    <button type="button" onClick={() => setOpen("упаковка")}>другое окно</button>
    <button type="button" onClick={() => void mutate("другое", operation, "Другое сохранено")}>другое действие</button>
    {open === "bare" && <ShipWithoutDataWindow shipment={gappy} gaps={[]} report={report} close={() => setOpen("")} />}</>;
}
const outside = (name: string) => fireEvent.click(screen.getByRole("button", { name, hidden: true }));
const markShipped = () => { fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } }); fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" })); };

it.each([
  ["отказ", { detail: "Отправка уже уехала" }, 422, "alert", "663К.1 · КБ1 · от 16.11 09:00: Отправка уже уехала"],
  ["успех", { shipment: gappy, closed: false }, 200, "status", "Отмечена отгруженной без данных: 663К.1 · КБ1 · от 16.11 09:00"],
] as const)("окно сменили другим, пока ждали ответа: %s говорит хозяин, а чужое окно не закрывается", async (_name, body, status, role, words) => {
  let finish: (value: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; })));
  render(<Host reload={vi.fn()} operation={async () => null} />);
  markShipped();
  outside("другое окно");
  finish(new Response(JSON.stringify(body), { status }));
  expect(await screen.findByRole(role)).toHaveTextContent(words);
  expect(screen.getByTestId("open")).toHaveTextContent("упаковка");
});

it("пока идёт другое действие, итог не теряется: дождался его, назван и список перечитан", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ shipment: gappy, closed: false }))));
  const reload = vi.fn();
  let finish: (failed?: boolean) => void = () => undefined;
  render(<Host reload={reload} operation={() => new Promise((resolve, reject) => { finish = (failed) => failed ? reject(new Error("Другое не сохранено")) : resolve(null); })} />);
  outside("другое действие");
  markShipped();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.queryByText(/^Отмечена отгруженной/)).toBeNull();
  finish(true);
  expect(await screen.findByText(/^Отмечена отгруженной без данных/)).toHaveClass("success-banner");
  expect(screen.getByRole("alert")).toHaveTextContent("Другое не сохранено");  // отказ того действия остаётся рядом
  expect(reload).toHaveBeenCalledOnce();
  expect(document.body.textContent).not.toMatch(/Подождите|повторите/);
});
