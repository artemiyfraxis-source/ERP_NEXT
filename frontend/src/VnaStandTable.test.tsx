import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaStandLink } from "./vnaBenchApi";

/* VNA-T4c: окно стенда целиком — каждое действие одна запись POST …/stand. Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
});

const good = { faces: ["SMA вилка", "3,5 мм розетка"], frequency_ok: true, frequency_text: "", resource_left: 212, resource_text: "", control_overdue: false, control_text: "", has_file: true,
  file_problem: "", file_text: "" };
const link = (id: string, number: string, extra: Partial<VnaStandLink> = {}): VnaStandLink => ({ instrument_id: id, number, name: "Переход ADP1A", text: "SMA вилка – 3,5 мм розетка",
  article: "ADP1A-35F-35F", serial_number: "TST-1", grn: "FRX.26.000008", reversed: false, source: "picked", set_at: null, confirmed: true, carried_over: false, status: good,
  f_max_ghz: 26.5, resource_used: 288, resource_limit: 500, control_due: "2027-08-14", problem: null, ...extra });
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+03:00",
  operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [], ...extra }) as VnaBenchSession;
const state = (one: VnaStandLink[], two: VnaStandLink[] = [], extra: { session?: VnaBenchSession; unused?: string } = {}) => ({
  device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "СИ.900", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:00:00+03:00", valid_until: "2026-12-21T14:00:00+03:00", reason: null, temperatures: null }, due: [],
  session: extra.session ?? session(),
  stand: { source: "session", ports: [], stored: true, links: [{ port: 1, links: one, unused: extra.unused ?? null }, { port: 2, links: two, unused: null }] } }) as unknown as VnaBenchState;
const table = () => screen.findByRole("table", { name: "Что стоит на портах" });
const carried = { source: "carried-over" as const, confirmed: false, carried_over: true };
const sent = (id: string, extra: object = {}) => ({ instrument_id: id, reversed: false, source: "picked", ...extra });

it("each row shows one value per column and its actions; the server's line heads the port", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { unused: "стенд не используется для замера: причина, программа подберёт сама" }));
  render(<VnaBench canEdit />);
  const row = within(await table()).getByRole("row", { name: /СИ\.008/ });
  const value = (label: string) => row.querySelector(`[data-label="${label}"]`)?.textContent;
  expect(["Номер", "Название", "Артикул", "Зав. №", "ГРН", "До, ГГц", "Ресурс", "Контроль до"].map(value))
    .toEqual(["СИ.008", "Переход ADP1A", "ADP1A-35F-35F", "TST-1", "FRX.26.000008", "26,5", "288 из 500", "14.08.2027"]);
  expect(value("К порту")).toContain("сторона 1, SMA вилка");
  expect(await table()).toHaveTextContent("Порт 1Стенд не используется для замера: причина, программа подберёт сама");
  expect(await table()).toHaveTextContent("Порт 2переходов нет");
});

it.each([
  ["Снять СИ.008", [sent("a2", { reversed: true })]],
  ["Снять СИ.041", [sent("a1")]],
  ["Развернуть СИ.008", [sent("a1", { reversed: true }), sent("a2", { reversed: true })]],
  ["Развернуть СИ.041", [sent("a1"), sent("a2")]],
])("«%s» is one declaration of the whole port with the session version", async (name, links) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008"), link("a2", "СИ.041", { reversed: true })]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state([], [], { session: session({ version: 4 }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(within(await table()).getByRole("button", { name }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, links));
  await waitFor(() => expect(within(screen.getByRole("table", { name: "Что стоит на портах" })).queryByText("СИ.008")).not.toBeInTheDocument());   // the answer is the new stand
});

it("confirms «из прошлого раза»: one adapter in its row, several by one button of the port", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state([link("a1", "СИ.008")]));
  const { unmount } = render(<VnaBench canEdit />);
  expect(document.querySelector(".vna-strip") ?? (await table(), document.querySelector(".vna-strip"))).toHaveTextContent("Переходы стоят с прошлого раза — подтвердите их или снимите");
  fireEvent.click(within(await table()).getByRole("button", { name: "Подтвердить СИ.008" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [sent("a1", { source: "carried-over" })]));
  unmount();
  read.mockResolvedValue(state([], [link("a1", "СИ.008", carried), link("a2", "СИ.041", carried)]));
  declared.mockClear();
  render(<VnaBench canEdit />);
  expect(within(await table()).queryByRole("button", { name: /^Подтвердить СИ/ })).not.toBeInTheDocument();
  fireEvent.click(within(await table()).getByRole("button", { name: "Подтвердить все 2" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 2, [sent("a1", { source: "carried-over" }), sent("a2", { source: "carried-over" })]));
});

const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" };
const plan = { screen_name: "КБ", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.01, connection_hint: "", refusal: null,
  adapters: [{ end: "A", instrument_id: "a1", number: "СИ.008", name: "Переход", text: "3,5 мм розетка – 3,5 мм розетка", characterized: true }],
  adapter_choices: { port1: [["a1", "СИ.008"], ["a3", "СИ.043"]].map(([instrument_id, number]) => ({ instrument_id, number, name: "Переход", text: "3,5 мм розетка – 3,5 мм розетка", article: "ADP1A-35F-35F" })),
    port2: [] } } as unknown as VnaBenchPlan;
const choose = async () => {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(planned).toHaveBeenCalled());
  return planned;
};

it("«Заменить» lists what the server offers for the place; the second 3,5 F–F is one press away and the plan is made again", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state([link("a3", "СИ.043")], [], { session: session({ version: 4 }) }));
  render(<VnaBench canEdit />);
  const planned = await choose();
  fireEvent.click(await screen.findByRole("button", { name: "Заменить СИ.008" }));
  const list = await screen.findByRole("table", { name: "Подходят на это место" });
  expect(within(list).getByRole("row", { name: /СИ\.008/ })).toHaveTextContent("стоит");
  const before = planned.mock.calls.length;
  await waitFor(() => expect(within(list).getByRole("button", { name: "Поставить СИ.043" })).toBeEnabled());
  fireEvent.click(within(list).getByRole("button", { name: "Поставить СИ.043" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [sent("a3")]));
  await waitFor(() => expect(planned.mock.calls.length).toBeGreaterThan(before));
  await waitFor(() => expect(vnaBenchApi.preview).toHaveBeenLastCalledWith("s1", 4, kb));   // the fresh session version, not the one before the change
  await waitFor(() => expect(screen.queryByRole("table", { name: "Подходят на это место" })).not.toBeInTheDocument());
});

it("puts any other adapter by its number or a scan: the server finds it and judges it; a wrong one is refused in the open choice", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  const resolve = vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ kind: "instrument", instrument_id: "a9", number: "СИ.050", name: "Переход", serial_number: null }] });
  const problems = [{ instrument_id: "a9", port: 1, code: "stand_refused", text: "СИ.050: снят с использования" }];
  const declared = vi.spyOn(vnaBenchApi, "stand").mockRejectedValueOnce(new ApiError("x", 422, { code: "invalid", message: "СИ.050: снят с использования", problems }));
  render(<VnaBench canEdit />);
  fireEvent.click(within(await table()).getByRole("button", { name: "Поставить переход на порт 1" }));
  const form = await screen.findByRole("form", { name: "Выбор перехода на порт 1" });
  expect(await table()).toHaveTextContent("список подходящих появится, когда выбрано изделие");
  fireEvent.change(within(form).getByLabelText("Скан или номер перехода"), { target: { value: " N8B140 " } });
  fireEvent.click(within(form).getByRole("button", { name: "Поставить" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [sent("a1"), sent("a9", { source: "scan" })]));
  expect(resolve).toHaveBeenCalledWith("N8B140");
  expect(await screen.findByRole("alert")).toHaveTextContent("СИ.050: снят с использования");
  expect(form).toBeInTheDocument();   // the choice stays open: the operator takes another one
  resolve.mockResolvedValue({ candidates: [] });
  fireEvent.click(within(form).getByRole("button", { name: "Поставить" }));
  expect(await screen.findByText("Переход «N8B140» в реестре СИ не найден")).toBeInTheDocument();
  expect(declared).toHaveBeenCalledTimes(1);
  fireEvent.keyDown(form, { key: "Escape" });
  expect(screen.queryByRole("form", { name: "Выбор перехода на порт 1" })).not.toBeInTheDocument();
});

it("422: the server's reason stands on the adapter it names; the stand is read again", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008"), link("a2", "СИ.041")]));
  vi.spyOn(vnaBenchApi, "stand").mockRejectedValue(new ApiError("x", 422, { code: "invalid", message: "СИ.041: нет в наличии",
    problems: [{ instrument_id: "a2", port: 1, code: "stand_refused", text: "СИ.041: нет в наличии" }] }));
  render(<VnaBench canEdit />);
  const press = within(await table()).getByRole("button", { name: "Развернуть СИ.008" });
  const reads = read.mock.calls.length;
  fireEvent.click(press);
  const alert = await screen.findByRole("alert");
  expect(alert.closest("tr")).toHaveTextContent("СИ.041");
  expect(alert).toHaveTextContent("Не принято: СИ.041: нет в наличии");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(read.mock.calls.length).toBeGreaterThan(reads);
});

it("409 stale: the new stand is read and the operator is told it changed; another refusal is shown as it comes", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockRejectedValueOnce(new ApiError("x", 409, { code: "stale", message: "Сессия изменилась" }));
  render(<VnaBench canEdit />);
  const press = within(await table()).getByRole("button", { name: "Снять СИ.008" });
  read.mockResolvedValue(state([link("a7", "СИ.077")], [], { session: session({ version: 9 }) }));
  fireEvent.click(press);
  expect(await screen.findByText("СИ.077", { selector: "th" })).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("Стенд уже изменился — показан новый. Проверьте и повторите");
  declared.mockRejectedValueOnce(new ApiError("x", 409, { code: "device_busy", message: "Дождитесь окончания команды" }));
  fireEvent.click(within(await table()).getByRole("button", { name: "Снять СИ.077" }));
  await waitFor(() => expect(declared).toHaveBeenLastCalledWith("s1", 9, 1, []));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Дождитесь окончания команды"));
});

it("while a command runs the buttons are off with the reason; a viewer has no buttons at all", async () => {
  const running = session({ state: "running", command: { label: "калибровка", state: "running", since: "2026-12-21T12:00:00+03:00" } });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: running }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(within(await table()).getAllByRole("button").every((button) => (button as HTMLButtonElement).disabled)).toBe(true);
  expect(screen.getByText(/^Прибор выполняет команду — переходы можно будет менять/)).toBeInTheDocument();
  unmount();
  render(<VnaBench canEdit={false} />);
  expect(within(await table()).queryAllByRole("button")).toHaveLength(0);
});

const changedText = "Состав переходов изменился после показа плана: порт 1: СИ.008 (ресурс исчерпан: 500 из 500) → СИ.043 — обновите план и проверьте, что стоит на портах";
it("chain_changed: the sentence stands on the stand, the plan and the stand are read again, nothing is measured by itself; the next press carries the new token", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  const measure = vi.spyOn(vnaBenchApi, "measure").mockRejectedValueOnce(new ApiError("x", 409, { code: "chain_changed", message: changedText })).mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockResolvedValue({ ...plan, chain_token: "new" });
  const press = await screen.findByRole("button", { name: "Измерить" });
  await waitFor(() => expect(press).toBeEnabled());
  const reads = read.mock.calls.length, plans = planned.mock.calls.length;
  fireEvent.click(press);
  expect(await screen.findByText(changedText)).toHaveAttribute("role", "alert");
  expect(measure.mock.calls[0][3]).toEqual(plan);   // the plan that was on screen
  await waitFor(() => expect(planned.mock.calls.length).toBeGreaterThan(plans));
  expect(read.mock.calls.length).toBeGreaterThan(reads);
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  expect(measure).toHaveBeenCalledTimes(1);
  expect(screen.getByText(changedText)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(2));
  expect(measure.mock.calls[1][3]).toMatchObject({ chain_token: "new" });
  await waitFor(() => expect(screen.queryByText(changedText)).not.toBeInTheDocument());
});

it("«Повторить» a lost sweep carries the token of the last plan shown for that item", async () => {
  const lost = session({ state: "recovery_required", can_retry: true, items: [{ id: "i1", version: 1, target: kb, plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null,
    recorded_at: null, recorded_to: null }] });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: lost }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, chain_token: "shown" });
  const again = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  await screen.findByRole("button", { name: "Заменить СИ.008" });
  fireEvent.click(await screen.findByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(again).toHaveBeenCalledExactlyOnceWith("s1", 3, expect.objectContaining({ chain_token: "shown" })));
});
