import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { InstrumentVnaChecks } from "./InstrumentVnaChecks";
import type { VnaChecksSnapshot } from "./api";

const record = {
  id: "c1", kind: "session", kind_label: "Проверка калибровки", passed: false, performed_at: "2026-11-18T09:00:00Z",
  recorded_at: "2026-11-18T09:01:00Z", source: "vna-check-1", operator: "otk", actor: "Контролёр", calibration_id: "cal-1",
  acm_serial: "26140008", profile: "ОТК — переход", vna_temperature_c: 31.2, acm_temperature_c: 29, confidence_passed: true,
  confidence_tx_dev_db: 0.031, confidence_rx_dev_db: null, load_p1_vswr: 1.071, load_p2_vswr: 1.021, standard_inventory: null,
  reference: "", vswr_dev: null, vswr_limit: null, s21_dev_db: null, s21_limit_db: null, kit_ratio: null, note: "",
} as const;
const snapshot: VnaChecksSnapshot = {
  instrument_id: "vna", applicable: true, records: [record],
  due: [
    { kind: "control_standard", label: "Контрольный переход (еженедельно)", last_at: null, last_passed: null, due_at: null, status: "never", status_label: "Контроль просрочен — ещё не выполнялся" },
    { kind: "kit_standards", label: "Меры 6650F27 (ежемесячно)", last_at: "2026-11-10T09:00:00Z", last_passed: true, due_at: "2026-12-10T09:00:00Z", status: "ok", status_label: "В срок" },
  ],
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("shows overdue control, due date and one value per journal column", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(snapshot));
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  expect(await screen.findByText("Контроль просрочен — ещё не выполнялся")).toHaveClass("tone-warn");
  expect(screen.getByText(/^В срок, до /)).toHaveClass("tone-ok");
  const table = screen.getByRole("region", { name: "Записи журнала проверок ВАЦ" });
  expect(within(table).getAllByText("Не годен").some((node) => node.classList.contains("tone-danger"))).toBe(true);
  expect(within(table).getByText("1,071")).toBeInTheDocument();
  expect(within(table).getByRole("cell", { name: "Калибровка АКМ" })).toBeInTheDocument();
});

it("hides the journal on a card that is not a VNA and shows a Russian error on failure", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...snapshot, applicable: false, records: [] }));
  const { container, unmount } = render(<InstrumentVnaChecks instrumentId="adapter" refreshKey={0} />);
  await vi.waitFor(() => expect(container.querySelector(".instrument-vna-checks")).toBeNull());
  unmount();
  fetch.mockImplementation(async () => json({ detail: "СИ не найдено" }, 404));
  render(<InstrumentVnaChecks instrumentId="gone" refreshKey={0} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("СИ не найдено");
});

const failed = { ...record, id: "k1", kind: "kit_standards" as const, kind_label: "Меры 6650F27 (ежемесячно)", passed: false, kit_ratio: 1.31,
  note: "Доля допуска √(U²+δ²) по мерам: ХХ п.1 0,33; перемычка 1,31",
  confidence_passed: null, confidence_tx_dev_db: null, load_p1_vswr: null, load_p2_vswr: null, performed_at: "2026-12-22T14:05:00Z" };
const stopped = (annul: unknown): VnaChecksSnapshot => ({ ...snapshot, records: [{ ...failed, annul } as never],
  due: [snapshot.due[0], { ...snapshot.due[1], status: "failed", status_label: "Последняя проверка не пройдена — замеры остановить" }] });
const annulled: VnaChecksSnapshot = { ...snapshot,
  records: [{ ...failed, annul: null, annulment: { by: "Васильев А.", at: "2026-12-23T09:15:00Z", reason: "предел перемычки не учитывал её потерь" } }],
  due: [snapshot.due[0], { ...snapshot.due[1], last_at: null, last_passed: null, due_at: null, status: "never", annulled: true,
    status_label: "Последняя проверка аннулирована — нужна новая" }] };
const serve = (...answers: unknown[]) => vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
  const next = answers.length > 1 && init?.method !== "POST" ? answers[0] : answers[answers.length - 1];
  return next instanceof Response ? next.clone() : json(next);
});
const table = () => screen.getByRole("region", { name: "Записи журнала проверок ВАЦ" });
const press = (name: string) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });

it("a share just over the limit does not read as the limit: in the table and before the check is annulled", async () => {
  const held = stopped({ allowed: true, refusal: "", lifts: true });
  serve({ ...held, records: [{ ...held.records[0], kit_ratio: 1.004 }] });
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  expect(within(await screen.findByRole("region", { name: "Записи журнала проверок ВАЦ" })).getByText("1,004")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Аннулировать…" }));
  expect(screen.getByRole("dialog", { name: "Аннулировать результат проверки?" })).toHaveTextContent("не годен, худшая доля допуска 1,004");
});

it("the superadministrator annuls the check that holds the VNA: what failed, what follows, a reason — and the row stays failed", async () => {
  const fetch = serve(stopped({ allowed: true, refusal: "", lifts: true }), annulled);
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать…" }));
  const dialog = screen.getByRole("dialog", { name: "Аннулировать результат проверки?" });
  expect(dialog).toHaveTextContent(/Меры 6650F27 \(ежемесячно\), 22\.12\.2026.*не годен, худшая доля допуска 1,31/);
  expect(dialog).toHaveTextContent("по мерам: ХХ п.1 0,33; перемычка 1,31");   // какая мера: «Примечание» в таблице — за правым краем
  expect(dialog).toHaveTextContent("Замеры этим ВАЦ снова будут разрешены. Проверку проведите заново: аннулирование её не заменяет.");
  await press("Аннулировать");
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Не короче 10 знаков");
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "предел перемычки не учитывал её потерь" } });
  await press("Аннулировать");
  expect(await screen.findByText("Проверка аннулирована, замеры этим ВАЦ снова разрешены.")).toBeInTheDocument();
  const [url, init] = fetch.mock.calls.find(([, options]) => options?.method === "POST")!;
  expect([String(url), JSON.parse(String(init!.body))]).toEqual(["/api/production/instruments/vna/vna-checks/k1/annulment",
    { reason: "предел перемычки не учитывал её потерь" }]);
  expect(within(table()).getByText(/^Аннулирована: Васильев А\., 23\.12\.2026.* — предел перемычки не учитывал её потерь$/)).toBeInTheDocument();
  expect(within(table()).getByText("Не годен", { selector: "span" })).toHaveClass("muted-text");
  expect(within(table()).queryByText("Годен")).toBeNull();
  expect(screen.getByText("Последняя проверка аннулирована — нужна новая")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Аннулировать…" })).toBeNull();
});

it("an administrator sees the action closed and whom to ask; with nothing to annul there is no column at all", async () => {
  serve(stopped({ allowed: false, refusal: "Аннулирует суперадминистратор", lifts: true }));
  const view = render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  expect(await screen.findByRole("button", { name: "Аннулировать…" })).toBeDisabled();
  expect(within(table()).getByText("Аннулирует суперадминистратор")).toBeInTheDocument();
  view.unmount();
  for (const nobody of [null, undefined]) {   // остальные и прежний сервер без этих полей
    vi.restoreAllMocks();
    serve(stopped(nobody));
    const other = render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
    await screen.findByText("Последняя проверка не пройдена — замеры остановить");
    expect(screen.queryByRole("columnheader", { name: /Аннулирование/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Аннулировать…" })).toBeNull();
    other.unmount();
  }
});

it("a refused annulment says why, keeps the typed reason, and warns when another failed check still holds the VNA", async () => {
  const refusal = "Эта проверка уже аннулирована (Иванов И.) — обновите журнал";
  serve(stopped({ allowed: true, refusal: "", lifts: false }), json({ detail: refusal }, 409));
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать…" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Замеры останутся остановлены: есть ещё одна непройденная проверка.");
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "мера стояла не до конца" } });
  await press("Аннулировать");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(refusal));
  await press("Аннулировать…");
  expect(screen.getByRole("textbox", { name: "Причина" })).toHaveValue("мера стояла не до конца");
});

it("after the annulment says the VNA is still stopped when another failed check stands behind", async () => {
  serve(stopped({ allowed: true, refusal: "", lifts: false }), { ...annulled, due: [
    { ...snapshot.due[0], status: "failed", status_label: "Последняя проверка не пройдена — замеры остановить" }, annulled.due[1]] });
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать…" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "мера стояла не до конца" } });
  await press("Аннулировать");
  expect(await screen.findByText("Проверка аннулирована. Замеры остановлены: есть ещё одна непройденная.")).toBeInTheDocument();
});

it("says which check is in force when the last one was annulled", async () => {
  serve({ ...annulled, due: [snapshot.due[0], { ...snapshot.due[1], annulled: true }] });
  render(<InstrumentVnaChecks instrumentId="vna" refreshKey={0} />);
  expect(await screen.findByText(/^Действует: 10\.11\.2026.*, последняя аннулирована$/)).toBeInTheDocument();
});
