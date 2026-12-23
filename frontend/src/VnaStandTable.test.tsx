import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaStandLink } from "./vnaBenchApi";

/* VNA-T4c: окно стенда целиком — каждое действие одна запись POST …/stand. Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

/* Очередь стенда — свой блок со своим тестом (VnaQueue.test.tsx): здесь она пуста. */
vi.mock("./vnaQueueApi", () => ({ loadVnaQueue: async () => ({ generated_at: "", waiting_total: 0, tasks: [], instruments: [] }) }));
const lamp = (text: string) => waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent(text));
const console_ = () => document.querySelector(".vb-read") as HTMLElement;

// The queue under the stand has its own tests; without a server its banner has an alert and a «Повторить» of its own.
vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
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
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T08:00:00+01:00",
  operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [], ...extra }) as VnaBenchSession;
const state = (one: VnaStandLink[], two: VnaStandLink[] = [], extra: { session?: VnaBenchSession; unused?: string } = {}) => ({
  device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "СИ.900", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T08:00:00+01:00", valid_until: "2026-12-21T12:00:00+01:00", reason: null, temperatures: null }, due: [],
  session: extra.session ?? session(),
  stand: { source: "session", ports: [], stored: true, links: [{ port: 1, links: one, unused: extra.unused ?? null }, { port: 2, links: two, unused: null }] } }) as unknown as VnaBenchState;
const scheme = () => screen.findByRole("group", { name: "Цепочка подключения" });
/** Окно перехода открывается с самого перехода. */
const openLink = async (number: string) => { fireEvent.click(within(await scheme()).getByRole("button", { name: `Изменить ${number}` })); return screen.findByRole("dialog", { name: new RegExp(`^${number} на порту`) }); };
const carried = { source: "carried-over" as const, confirmed: false, carried_over: true };
const sent = (id: string, extra: object = {}) => ({ instrument_id: id, reversed: false, source: "picked", ...extra });

it("the drawing is the table: under the adapter one value per line, its own flaw red; the server's line says why the port is not used", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", { status: { ...good, control_overdue: true, control_text: "контроль просрочен с 02.12.2026" }, control_due: "2026-12-01", grn: "" })], [],
    { unused: "стенд не используется для замера: СИ.008: контроль просрочен с 02.12.2026, программа подберёт сама" }));
  render(<VnaBench canEdit />);
  const cells = Array.from((await scheme()).querySelectorAll(".c")).map((node) => node.textContent);
  expect(cells.filter(Boolean)).toEqual(["ADP1A-35F-35F", "TST-1", "не задан", "до 26,5 ГГц", "288 из 500", "просрочен с 02.12", "стоит", "ещё не выбрано"]);
  expect(Array.from((await scheme()).querySelectorAll(".lab")).map((node) => node.textContent)).toEqual(["Артикул", "Зав. №", "ГРН", "Частота", "Ресурс", "Контроль", "Стоит"]);
  expect((await scheme()).querySelectorAll(".bad")).toHaveLength(1);
  expect(screen.getByRole("region", { name: "Стенд" })).toHaveTextContent("Порт 1. Стенд не используется для замера: СИ.008: контроль просрочен с 02.12.2026, программа подберёт сама");
});

it.each([
  ["СИ.008", "Снять СИ.008", [sent("a2", { reversed: true })]],
  ["СИ.041", "Снять СИ.041", [sent("a1")]],
  ["СИ.008", "Развернуть", [sent("a1", { reversed: true }), sent("a2", { reversed: true })]],
])("%s: «%s» is one declaration of the whole port with the session version; the window closes on acceptance", async (number, action, links) => {
  const equal = { ...good, faces: ["3,5 мм розетка", "3,5 мм розетка"] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", { status: equal }), link("a2", "СИ.041", { reversed: true })]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state([], [], { session: session({ version: 4 }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(within(await openLink(number)).getByRole("button", { name: action }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, links));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(within(await scheme()).queryByRole("button", { name: /^Изменить/ })).not.toBeInTheDocument();   // the answer is the new stand
});

it("an adapter with different ends has no «Развернуть»: it mates one way only", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a2", "СИ.041")]));
  render(<VnaBench canEdit />);
  expect(within(await openLink("СИ.041")).queryByRole("button", { name: "Развернуть" })).not.toBeInTheDocument();
});

it("confirms «из прошлого раза»: the key of the console confirms both ports, one request each, the second with the new version", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)], [link("a2", "СИ.041", carried)]));
  const half = state([link("a1", "СИ.008")], [link("a2", "СИ.041", carried)], { session: session({ version: 4 }) }), done = state([link("a1", "СИ.008")], [link("a2", "СИ.041")], { session: session({ version: 5 }) });
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValueOnce(half).mockImplementationOnce(async () => { read.mockResolvedValue(done); return done; });
  render(<VnaBench canEdit />);
  await lamp("Проверьте стенд");
  expect(console_()).toHaveTextContent("стоит с прошлого разапорт 1СИ.008зав. № TST-1порт 2СИ.041зав. № TST-1");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await waitFor(() => expect(declared.mock.calls).toEqual([["s1", 3, 1, [sent("a1", { source: "carried-over" })]], ["s1", 4, 2, [sent("a2", { source: "carried-over" })]]]));
  await lamp("Стенд готов");
});

it("one port can be confirmed from the adapter's own window", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried), link("a2", "СИ.041", carried)]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state([link("a1", "СИ.008"), link("a2", "СИ.041")]));
  render(<VnaBench canEdit />);
  fireEvent.click(within(await openLink("СИ.008")).getByRole("button", { name: "Подтвердить все 2: СИ.008, СИ.041" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [sent("a1", { source: "carried-over" }), sent("a2", { source: "carried-over" })]));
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
  await openLink("СИ.008");
  const list = await screen.findByRole("table", { name: "Подходят на это место" });
  expect(within(list).getByRole("row", { name: /СИ\.008/ })).toHaveTextContent("стоит");
  const before = planned.mock.calls.length;
  await waitFor(() => expect(within(list).getByRole("button", { name: "Поставить СИ.043" })).toBeEnabled());
  fireEvent.click(within(list).getByRole("button", { name: "Поставить СИ.043" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [{ instrument_id: "a3", source: "picked" }]));   // the list does not say the side: neither do we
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
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Поставить переход на порт 1" }));
  const form = await screen.findByRole("form", { name: "Переход на порт 1" });
  expect(screen.getByRole("dialog")).toHaveTextContent("Список подходящих появится, когда выбрано изделие");
  fireEvent.change(within(form).getByLabelText("Скан или номер перехода"), { target: { value: " N8B140 " } });
  fireEvent.click(within(form).getByRole("button", { name: "Поставить" }));
  await waitFor(() => expect(declared).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [sent("a1"), { instrument_id: "a9", source: "scan" }]));
  expect(resolve).toHaveBeenCalledWith("N8B140");
  expect(await screen.findByRole("alert")).toHaveTextContent("СИ.050: снят с использования");
  expect(form).toBeInTheDocument();   // the choice stays open: the operator takes another one
  resolve.mockResolvedValue({ candidates: [] });
  fireEvent.click(within(form).getByRole("button", { name: "Поставить" }));
  expect(await screen.findByText("Переход «N8B140» в реестре СИ не найден")).toBeInTheDocument();
  expect(declared).toHaveBeenCalledTimes(1);
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("422: the server's reasons stand in the open window, the stand is read again, nothing closes", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008"), link("a2", "СИ.041")]));
  vi.spyOn(vnaBenchApi, "stand").mockRejectedValue(new ApiError("x", 422, { code: "invalid", message: "общий текст",
    problems: [{ instrument_id: "a2", port: 1, code: "stand_refused", text: "СИ.041: нет в наличии" }] }));
  render(<VnaBench canEdit />);
  const dialog = await openLink("СИ.008"), reads = read.mock.calls.length;
  fireEvent.click(within(dialog).getByRole("button", { name: "Снять СИ.008" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("СИ.041: нет в наличии");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(read.mock.calls.length).toBeGreaterThan(reads);
});

it("409 stale: the new stand is read and the operator is told it changed; another refusal is shown as it comes", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockRejectedValueOnce(new ApiError("x", 409, { code: "stale", message: "Сессия изменилась" }));
  render(<VnaBench canEdit />);
  const dialog = await openLink("СИ.008");
  read.mockResolvedValue(state([link("a7", "СИ.077")], [], { session: session({ version: 9 }) }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Снять СИ.008" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Стенд уже изменился — показан новый. Проверьте и повторите");
  expect(document.querySelector(".drawing")).toHaveTextContent("СИ.077");
  // The window still names the adapter that is gone: its actions are off, the operator closes it and opens the new one.
  expect(within(dialog).getByRole("button", { name: "Снять СИ.008" })).toBeDisabled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  declared.mockRejectedValueOnce(new ApiError("x", 409, { code: "device_busy", message: "Дождитесь окончания команды" }));
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Снять СИ.077" }));
  await waitFor(() => expect(declared).toHaveBeenLastCalledWith("s1", 9, 1, []));
  expect(await screen.findByRole("alert")).toHaveTextContent("Дождитесь окончания команды");
});

it("a failed step: the stand is changed as usual when the server lets it be left behind, else the reason names the button", async () => {
  const failed = (extra: object) => session({ state: "recovery_required", command: null, ...extra } as never);
  const at = vi.spyOn(vnaBenchApi, "state");
  for (const [extra, reason] of [[{ can_retry: true, failure: { text: "Команда не дошла.", detail: null, go_on: true } }, null], [{ can_retry: true, failure: { text: "Не вышло.", detail: null, go_on: false } }, "Сначала нажмите «Повторить» — кнопка вверху окна"],
    [{ can_retry: false, failure: { text: "Не вышло.", detail: null } }, "Сначала прервите сеанс — кнопка вверху окна"]] as const) {
    at.mockResolvedValue(state([link("a1", "СИ.008")], [], { session: failed(extra) }));
    const { unmount } = render(<VnaBench canEdit />);
    const change = within(await scheme()).getByRole("button", { name: "Изменить СИ.008" });
    if (reason) { expect(change).toBeDisabled(); expect(screen.getAllByText(reason).length).toBeGreaterThan(0); } else expect(change).toBeEnabled();
    expect(screen.queryByText(/^Прибор выполняет команду/)).not.toBeInTheDocument();
    unmount();
  }
});

it("while a command runs the buttons of the stand are off with the reason; a viewer has none", async () => {
  const running = session({ state: "running", command: { label: "калибровка", state: "running", since: "2026-12-21T10:00:00+01:00" } });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: running }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(within(await scheme()).getAllByRole("button").every((button) => (button as HTMLButtonElement).disabled)).toBe(true);
  expect(screen.getByText(/^Прибор выполняет команду — переходы можно будет менять/)).toBeInTheDocument();
  unmount();
  render(<VnaBench canEdit={false} />);
  expect(within(await scheme()).queryAllByRole("button")).toHaveLength(0);
});

it("a stand that differs from the plan: what to take off and put on, one key for both ports; an adapter that moves to the other port leaves the first one first", async () => {
  const twoPlan = { ...plan, adapters: [{ ...plan.adapters![0], instrument_id: "a5", number: "СИ.055" }, { ...plan.adapters![0], end: "B", instrument_id: "a1", number: "СИ.008" }] } as VnaBenchPlan;
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [link("a4", "СИ.044")]));
  const answer = (version: number) => state([link("a5", "СИ.055")], [link("a1", "СИ.008")], { session: session({ version }) });
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async (_id, version) => { read.mockResolvedValue(answer(version + 1)); return answer(version + 1); });
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockResolvedValue(twoPlan);
  await waitFor(() => expect(screen.getByLabelText("Скан этикетки или номер")).toHaveValue(""));   // found: the field waits for the next scan
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("Стенд не по плану");
  await waitFor(() => expect(console_()).toHaveTextContent("порт 1СИ.008СИ.055порт 2СИ.044СИ.008"));
  // one press must never correct with the file of another adapter: the stand first
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Измерить" })).toHaveClass("secondary");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить замену" }));
  await waitFor(() => expect(declared).toHaveBeenCalledTimes(2));
  expect(declared.mock.calls.map((call) => [call[1], call[2], call[3].map((one) => one.instrument_id)])).toEqual([[3, 1, ["a5"]], [4, 2, ["a1"]]]);
});

/** Стенд: СИ.008 на порту 1, СИ.044 на порту 2; план — наоборот. Сервер не примет переход, пока он стоит на другом порту. */
async function swapped(refuse: (call: number) => ApiError | null) {
  const names: Record<string, string> = { a1: "СИ.008", a4: "СИ.044" }, on: Record<1 | 2, string[]> = { 1: ["a1"], 2: ["a4"] };
  let version = 3;
  const now = () => state(on[1].map((id) => link(id, names[id])), on[2].map((id) => link(id, names[id])), { session: session({ version }) });
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now());
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async (_id, seen, port, links) => {
    const no = refuse(declared.mock.calls.length), ids = links.map((one) => one.instrument_id), at = port as 1 | 2;
    if (no) throw no;
    if (seen !== version) throw new ApiError("x", 409, { code: "stale", message: "Сеанс уже изменился" });
    if (ids.some((id) => on[at === 1 ? 2 : 1].includes(id))) throw new ApiError("x", 422, { code: "invalid", message: "Переход стоит на другом порту", problems: [] });
    on[at] = ids; version += 1; return now(); });
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockResolvedValue({ ...plan, adapters: [{ ...plan.adapters![0], instrument_id: "a4", number: "СИ.044" }, { ...plan.adapters![0], end: "B", instrument_id: "a1", number: "СИ.008" }] } as VnaBenchPlan);
  await waitFor(() => expect(screen.getByLabelText("Скан этикетки или номер")).toHaveValue(""));
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(console_()).toHaveTextContent("порт 1СИ.008СИ.044порт 2СИ.044СИ.008"));
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить замену" }));
  return { on, declared, writes: () => declared.mock.calls.map((call) => [call[1], call[2], call[3].map((one) => one.instrument_id)]) };
}

it("two adapters change places: one port is freed first, then both are written; each request carries the version of the answer before it", async () => {
  const { on, writes } = await swapped(() => null);
  await waitFor(() => expect(writes()).toEqual([[3, 2, []], [4, 1, ["a4"]], [5, 2, ["a1"]]]));
  expect(on).toEqual({ 1: ["a4"], 2: ["a1"] });
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
});

it("two adapters change places and the server refuses in the middle: the freed port is empty on the record, the stand says what is left to do, nothing is measured", async () => {
  const { on, writes, declared } = await swapped((call) => call === 2 ? new ApiError("x", 422, { code: "invalid", message: "СИ.044: снят с использования", problems: [] }) : null);
  await waitFor(() => expect(within(console_()).getByRole("alert")).toHaveTextContent("СИ.044: снят с использования"));
  expect(writes()).toEqual([[3, 2, []], [4, 1, ["a4"]]]);   // третья запись не уходит
  expect(on).toEqual({ 1: ["a1"], 2: [] });
  await waitFor(() => expect(console_()).toHaveTextContent("порт 1СИ.008СИ.044порт 2—СИ.008"));   // снять с порта 1, поставить на оба
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить замену" }));   // порт 2 уже пуст — освобождать нечего
  await waitFor(() => expect(declared).toHaveBeenCalledTimes(4));
  expect(writes().slice(2)).toEqual([[4, 1, ["a4"]], [5, 2, ["a1"]]]);
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
});

it("the first refusal stops the pair of requests and stands on the console", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)], [link("a2", "СИ.041", carried)]));
  const declared = vi.spyOn(vnaBenchApi, "stand").mockRejectedValue(new ApiError("x", 422, { code: "invalid", message: "СИ.008: снят с использования", problems: [] }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить стенд" }));
  await waitFor(() => expect(within(console_()).getByRole("alert")).toHaveTextContent("СИ.008: снят с использования"));
  expect(declared).toHaveBeenCalledTimes(1);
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
  await screen.findByRole("button", { name: "Изменить СИ.008" });
  fireEvent.click(await screen.findByRole("button", { name: "Повторить: FRX.990К.КБ2.3" }));
  await waitFor(() => expect(again).toHaveBeenCalledExactlyOnceWith("s1", 3, {}, expect.objectContaining({ chain_token: "shown" })));
});

/* Пока сервер отвечает на запись про изделие А, оператор уже отсканировал Б: поздний ответ не возвращает А на схему. */
const kbB: VnaBenchTarget = { ...kb, position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget;
const scanB = async () => {
  vi.mocked(vnaBenchApi.resolve).mockResolvedValue({ candidates: [kbB] });
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.4" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("FRX.990К.КБ2.4"));
};
const settled = async (planned: ReturnType<typeof vi.spyOn>, before: number) => {
  await waitFor(() => expect(planned.mock.calls.length).toBeGreaterThan(before));
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  expect(document.querySelector(".vb-item")).toHaveTextContent("FRX.990К.КБ2.4");
  expect(planned.mock.calls.at(-1)![1]).toMatchObject({ position: 4 });
};

it("the answer about the stand comes after the next scan: the scanned item stays, its plan is made on the new stand", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)], [link("a2", "СИ.041", carried)]));
  const later: (() => void)[] = [];
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation((_id, version) => new Promise((resolve) => { later.push(() => { const now = state([link("a1", "СИ.008")], [link("a2", "СИ.041")], { session: session({ version: version + 1 }) }); read.mockResolvedValue(now); resolve(now); }); }));
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockResolvedValue({ ...plan, adapters: [plan.adapters![0], { ...plan.adapters![0], end: "B", instrument_id: "a2", number: "СИ.041" }] } as VnaBenchPlan);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить стенд" }));
  await waitFor(() => expect(later).toHaveLength(1)); later[0]();
  await waitFor(() => expect(later).toHaveLength(2));
  await scanB();
  const before = planned.mock.calls.length;
  later[1]();
  await settled(planned as never, before);
  expect(declared).toHaveBeenCalledTimes(2);
});

it("a refused «Измерить» answers after the next scan: the scanned item stays and gets no foreign reason", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  let refuse = () => {};
  vi.spyOn(vnaBenchApi, "measure").mockImplementation(() => new Promise((_resolve, reject) => { refuse = () => reject(new ApiError("x", 409, { code: "chain_changed", message: changedText })); }));
  render(<VnaBench canEdit />);
  const planned = await choose();
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await scanB();
  const before = planned.mock.calls.length;
  refuse();
  await settled(planned as never, before);
  expect(screen.queryByText(changedText)).not.toBeInTheDocument();
});

it("after a failed step «Повторить» is the only main key: the keys of the stand are secondary", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)], [], { session: session({ state: "recovery_required", command: null, can_retry: true, failure: { text: "Команда не дошла.", detail: null, go_on: true } } as never) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Подтвердить стенд" })).toHaveClass("secondary");
  expect(Array.from(document.querySelectorAll(".vna-bench button.primary")).map((button) => button.textContent)).toEqual([expect.stringMatching(/^Повторить/)]);
  expect(screen.getByRole("alert")).toHaveTextContent("сменить переход на стенде — «Повторить» тогда пропадёт");
});

it("the window of a place waits for a scan at once; an adapter whose side the mating does not decide can be turned", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", { text: "N вилка – TNC розетка", status: { ...good, faces: undefined } })], [], { session: session({ cables: [{ port: 1, cable: { number: "СИ.100", text: "SMA вилка – N вилка" }, adapter: { number: "СИ.006", text: "3,5 мм розетка – 3,5 мм вилка" } }] } as never) }));
  render(<VnaBench canEdit />);
  const window_ = await openLink("СИ.008");
  await waitFor(() => expect(within(window_).getByLabelText("Скан или номер перехода")).toHaveFocus());
  expect(within(window_).getByRole("button", { name: "Развернуть" })).toBeEnabled();
  vi.unstubAllGlobals();
});

/* «Повторить» снимает потерянное, а на кабелях — то, что на схеме (22.12.2026). */
const lost = (target: VnaBenchTarget, name: string) => session({ state: "recovery_required", command: null, can_retry: true, failure: { text: "Замер не выполнен. Нажмите «Повторить».", detail: null, go_on: true, name, target, through: "через СИ.061 (порт 1)", chain_token: null, capture: null, check_id: null } } as never);
const mainKeys = () => Array.from(document.querySelectorAll(".vna-bench button.primary")).map((button) => button.textContent);

it("the sweep of A is lost and B is scanned: «Повторить: A» goes off and is no longer the main key, the lamp names A; A again — it repeats A with A's token", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: lost(kb, "FRX.990К.КБ2.3") }));
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state([link("a1", "СИ.008")]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => ({ ...plan, chain_token: `t${(target as { position: number }).position}` }) as VnaBenchPlan);
  render(<VnaBench canEdit />);
  // opened anew on the failed step: the lost piece is on the scheme
  const key = await screen.findByRole("button", { name: "Повторить: FRX.990К.КБ2.3" });
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("FRX.990К.КБ2.3"));
  await lamp("Последний шаг не выполнен");
  expect(mainKeys()).toEqual(["Повторить: FRX.990К.КБ2.3"]);
  expect(document.querySelector(".vna-failure")).toHaveTextContent("Потерян замер FRX.990К.КБ2.3 через СИ.061 (порт 1).");
  await scanB();
  await lamp("Потерян замер FRX.990К.КБ2.3");
  expect(key).toBeDisabled();
  expect(key).toHaveClass("secondary");
  expect(document.querySelector(".vna-failure")).toHaveTextContent("На экране выбрано другое, а «Повторить» снимет FRX.990К.КБ2.3 через СИ.061 (порт 1). Измерьте выбранное — или подключите FRX.990К.КБ2.3 и выберите его снова.");
  await waitFor(() => expect(mainKeys()).toEqual(["Измерить"]));
  fireEvent.click(key);
  expect(retry).not.toHaveBeenCalled();
  vi.mocked(vnaBenchApi.resolve).mockResolvedValue({ candidates: [kb] });
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(key).toBeEnabled());
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0]).toEqual(["s1", 3, { target: kb, chain_token: "t3" }, null]);
});

it("the pair A+B is lost and A+C is chosen: another partner is another measurement; the server's 409 is printed as it is", async () => {
  const si = { kind: "instrument", instrument_id: "i1", number: "СИ.050", name: "Переход", serial_number: null, left: null, right: null, pair_with: "i2", pair_number: "СИ.051" } as unknown as VnaBenchTarget;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: lost(si, "СИ.050 + СИ.051") }));
  const mate = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: "SMA вилка – TNC розетка", reversed: false });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [], pair_series: "TNC", pair_choices: [mate("i2", "СИ.051"), mate("i3", "СИ.052")] } as unknown as VnaBenchPlan);
  const said = "«Повторить» относится к СИ.050 + СИ.051, а на экране выбрано другое — выберите потерянное или измерьте выбранное";
  const retry = vi.spyOn(vnaBenchApi, "retry").mockRejectedValue(new ApiError(said, 409, { code: "other_target", message: said }));
  render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Повторить: СИ.050 + СИ.051" });
  await waitFor(() => expect(key).toBeEnabled());
  const choosePair = async (from: string, number: string) => {
    fireEvent.click(await screen.findByRole("button", { name: `Изменить пару ${from}` }));
    fireEvent.click(await screen.findByRole("button", { name: `Взять в пару ${number}` }));
  };
  await choosePair("СИ.051", "СИ.052");
  await lamp("Потерян замер СИ.050 + СИ.051");
  expect(key).toBeDisabled();
  await choosePair("СИ.052", "СИ.051");
  await waitFor(() => expect(key).toBeEnabled());
  expect(key).toHaveClass("primary");
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0][2]).toMatchObject({ target: { instrument_id: "i1", pair_with: "i2" } });
  expect(await screen.findByText(said)).toBeInTheDocument();
});

it("an older server does not name the lost step: the last unfinished piece of the session is meant, the request is as before; a step of the calibration has no piece", async () => {
  const old = (steps: string) => ({ ...session({ state: "recovery_required", command: null, can_retry: true, failure: { text: "Замер не выполнен.", detail: null, go_on: true }, steps: [{ key: "calibration", status: steps, result_text: null, refusal: null, finished_at: null }],
    items: [{ id: "i1", version: 1, target: kb, plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null, recorded_at: null, recorded_to: null }] } as never) });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: old("passed") }));
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state([link("a1", "СИ.008")]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kbB] }); vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const { unmount } = render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Повторить: FRX.990К.КБ2.3" });
  await scanB();
  expect(key).toBeDisabled();
  unmount();
  const second = render(<VnaBench canEdit />);
  const again = await screen.findByRole("button", { name: "Повторить: FRX.990К.КБ2.3" });
  await waitFor(() => expect(again).toBeEnabled());
  fireEvent.click(again);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0][2]).toEqual({});
  read.mockResolvedValue(state([link("a1", "СИ.008")], [], { session: old("failed") }));
  second.unmount();
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить" })).toBeEnabled());
});

it("back to the lost СИ by a scan: its adapters come back with it and go with «Повторить»; other adapters on the scheme — the key is off", async () => {
  const si = { kind: "instrument", instrument_id: "i1", number: "СИ.050", name: "Переход", serial_number: null } as unknown as VnaBenchTarget;
  const whole = { ...si, left: [{ instrument_id: "a1", reversed: true }], right: null } as VnaBenchTarget;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: lost(whole, "СИ.050") }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [], chain_token: "t" } as VnaBenchPlan);
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Повторить: СИ.050" });
  await scanB();
  expect(key).toBeDisabled();
  vi.mocked(vnaBenchApi.resolve).mockResolvedValue({ candidates: [si] });   // a bare scan result: no adapters in it
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(key).toBeEnabled());
  expect(planned.mock.calls.at(-1)![1]).toEqual(whole);
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0][2]).toEqual({ target: whole, chain_token: "t" });
});

it("a lost check is repeated with no item on the scheme; an item chosen after it — the key is off until the item is taken away", async () => {
  const failed = session({ state: "recovery_required", command: null, can_retry: true, failure: { text: "Проверка не выполнена.", detail: null, go_on: true, name: "еженедельная проверка", target: null, capture: null, check_id: "c1" } } as never);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: failed }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kbB] }); vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Повторить: еженедельная проверка" });
  expect(key).toBeEnabled();
  await scanB();
  expect(key).toBeDisabled();
  expect(document.querySelector(".vna-failure")).toHaveTextContent("«Повторить» снимет фазу проверки: еженедельная проверка. Измерьте выбранное — или уберите изделие со схемы.");
  fireEvent.click(screen.getByRole("button", { name: "Убрать изделие" }));
  await waitFor(() => expect(key).toBeEnabled());
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  expect(retry.mock.calls[0][2]).toEqual({ check_id: "c1" });
});

/* СИ в паре: сервер переходы паре не подбирает, а в списке замеров сеанса их нет — окно берёт те, что стоят. */
const pairItem = (over: object = {}) => ({ id: "i1", version: 1, target: { kind: "instrument", instrument_id: "x1", number: "СИ.050", name: "Переход", serial_number: null, pair_with: "x2", pair_number: "СИ.051" }, plan, connections_total: 1, connections: [], trace: [],
  verdict: { code: "pass", worst_vswr: 1.05, worst_mhz: 100, norm_vswr: 1.15, uncertainty: 0.02, reason: "", final: true }, refusal: null, recorded_at: "2026-12-21T10:00:00+01:00", recorded_to: null, ...over });
const ff = { text: "3,5 мм розетка – 3,5 мм розетка", status: { ...good, faces: undefined } } as Partial<VnaStandLink>;

it("a pair after a reload of the page is planned through the adapters that stand, and «Перемерить» sends them", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)], { session: session({ items: [pairItem()] } as never) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [{ ...plan.adapters![0], end: "B", instrument_id: "a7", number: "СИ.077" }] } as VnaBenchPlan);
  const measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  await waitFor(() => expect(planned).toHaveBeenCalled());
  expect(await screen.findByText("✓ Поправка на оснастку СИ.077 учтена")).toBeInTheDocument();
  const through = { pair_with: "x2", left: null, right: [{ instrument_id: "a7", reversed: false }] };
  expect(planned.mock.calls.every((call) => JSON.stringify((call[1] as { right?: unknown }).right) === JSON.stringify(through.right))).toBe(true);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());   // план прочитан
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  fireEvent.change(await screen.findByLabelText("Причина повторного измерения"), { target: { value: "проверка" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить заново" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  expect(measure.mock.calls[0][2]).toMatchObject(through);
});

it("a new session: the pair on the scheme is planned through what stands in it now", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)], { session: session({ items: [pairItem()] } as never) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(vnaBenchApi, "close").mockImplementation(() => vnaBenchApi.state());
  render(<VnaBench canEdit />);
  await waitFor(() => expect(planned).toHaveBeenCalled());
  read.mockResolvedValue(state([link("a8", "СИ.078", ff)], [], { session: session({ id: "s2" }) }));
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс", hidden: true }));   // the answer: another session is open already
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s2", expect.objectContaining({ left: [{ instrument_id: "a8", reversed: false }], right: null })));
});

it("a КБ already on record on a stand that is not as planned: one main key, the reason form waits for the stand", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a4", "СИ.044")]));
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ task: { id: "t1", number: "ПЗ-1", name: "Кабель", quantity: 3, project: "990К.", item: "КБ2" }, etk: null, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], ends: [] }, control: { mode: "all", every: null }, required: { total: 3, measured: 1 },
    serials: [{ position: 3, serial_id: "x", serial_number: "x", factory_number: "FRX.990К.КБ2.3", status: "", attempts: 1, in_sample: true, latest: { id: "m", verdict: "pass", max_vswr: 1.2 } }] } as never);
  const measure = vi.spyOn(vnaBenchApi, "measure");
  render(<VnaBench canEdit />);
  await choose();
  await lamp("Стенд не по плану");
  fireEvent.change(await screen.findByLabelText("Причина повторного измерения"), { target: { value: "проверка" } });
  expect(screen.getByRole("button", { name: "Измерить заново" })).toBeDisabled();
  expect(Array.from(document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary")).filter((button) => !button.disabled).map((button) => button.textContent)).toEqual(["Подтвердить замену"]);
  fireEvent.submit(screen.getByRole("form", { name: "Повторное измерение" }));
  expect(measure).not.toHaveBeenCalled();
});

it("«Перемерить» when the stand has changed since: the stand first, the old verdict gives way", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a4", "СИ.044")], [], { session: session({ items: [{ ...pairItem(), target: kb }] } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await lamp("Годен");
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());   // план прочитан
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  await lamp("Стенд не по плану");
  expect(screen.getByRole("button", { name: "Подтвердить замену" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Измерить заново" })).toBeDisabled();
});

it("adapters from the last session wait for «Подтвердить»: until then «Измерить» is off", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", carried)]));
  render(<VnaBench canEdit />);
  await choose();
  await lamp("Проверьте стенд");
  await waitFor(() => expect(screen.getByRole("button", { name: "Подтвердить стенд" })).toBeEnabled());
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("a lost view step under a result: only «Повторить» is the main key", async () => {
  const view = { state: "recovery_required", command: null, can_retry: true, failure: { text: "Экран не переключился.", detail: null, go_on: true, name: null, target: null, capture: null, check_id: null } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ ...view, items: [{ ...pairItem(), target: kb }] } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Перемерить" })).toBeInTheDocument();
  await lamp("Годен");
  expect(mainKeys()).toEqual(["Повторить"]);
});

it("a step that may not be left behind (`go_on: false`): with another item «Измерить» is off and says what to do first", async () => {
  const failed = lost(kb, "FRX.990К.КБ2.3");
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: { ...failed, failure: { ...failed.failure!, go_on: false } } }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kbB] }); vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Повторить: FRX.990К.КБ2.3" });
  await scanB();
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeDisabled();
  expect(document.querySelector(".vb-read")).toHaveTextContent("Сначала вернитесь к FRX.990К.КБ2.3 и нажмите «Повторить»");
});

it("an adapter the plan refuses: the console links to the registry of instruments", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockResolvedValue({ ...plan, refusal: { code: "invalid", message: "СИ.008: файл снятия устарел" } } as VnaBenchPlan);
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("Замер невозможен");
  expect(within(console_()).getByRole("link", { name: "реестр СИ" })).toHaveAttribute("href", "?section=references&tab=ob_measuring");
});

/* Своя сборка с цепочкой от руки: без поправки меряют только через тот переход, который цепочка сама так назвала. */
const own = { kind: "adhoc", connector_a: "SMA-C174P", connector_b: "SMA-C316F", cable: "RG-174", length_mm: 1000, name: "Сборка", chain1: ["a1"], chain2: [] } as unknown as VnaBenchTarget;
const ownPlan = (port1: object[]) => ({ ...plan, adapters: port1.map((one) => ({ ...plan.adapters![0], ...one })),
  chain: { manual: true, warnings: [], ports: [1, 2].map((port) => ({ port, side: port === 1 ? "left" : "right", end: port === 1 ? "A" : "B", manual: true, plane: "СИ.006", item: "сторона", add_options: [], adapters: [] })) } }) as unknown as VnaBenchPlan;
const openOwn = async (answer: VnaBenchPlan) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008", { status: { ...good, has_file: false, file_text: "нет файла снятия" } })]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own] });
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] } as never);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(answer);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "сборка" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
};

it("a chain that says «без поправки» for the adapter that stands: it is measured, the scheme and the lamp say so", async () => {
  await openOwn(ownPlan([{ corrected: false }]));
  await lamp("Без поправки на СИ.008");
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  expect(await scheme()).toHaveTextContent("без поправки");
  expect((await scheme()).querySelectorAll(".bad")).toHaveLength(0);   // no file is the very reason, not a fault
  expect(console_()).toHaveTextContent("Замер пойдёт без поправки на переход СИ.008: его отражение войдёт в результат.");
  expect(document.querySelector(".vna-adapters .vna-chip")).toHaveTextContent("Поправка: СИ.008 — без поправки");
  expect(document.querySelector(".vna-adapters .vna-chip")).toHaveAttribute("data-tone", "warn");
  expect(screen.queryByText(/✓ Поправка/)).not.toBeInTheDocument();
});

it("a chain that does not mention the adapter that stands: it is taken off first, «Измерить» is off", async () => {
  await openOwn(ownPlan([]));
  await lamp("Стенд не по плану");
  expect(screen.getByRole("button", { name: "Подтвердить снятие" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("«без поправки» for an adapter that was not standing yet: after «Подтвердить установку» the chain is still the hand-made one", async () => {
  let now = state([]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own] });
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] } as never);
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => (target as { chain1?: string[] }).chain1 ? ownPlan([{ corrected: false }])
    : { ...ownPlan([]), refusal: { code: "adapter_uncharacterized", message: "Сначала померьте переход СИ.008" } } as VnaBenchPlan);
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => (now = state([link("a1", "СИ.008")], [], { session: session({ version: 4 }) })));
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "сборка" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить установку" }));
  await waitFor(() => expect(declared).toHaveBeenCalledTimes(1));
  await lamp("Без поправки на СИ.008");
  expect(planned.mock.calls.at(-1)![1]).toMatchObject({ chain1: ["a1"], chain2: [] });
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
});

const bare = { kind: "instrument", instrument_id: "x1", number: "СИ.050", name: "Переход", serial_number: null, pair_with: "x2", pair_number: "СИ.051" } as unknown as VnaBenchTarget;
it("a pair scanned on a stand put on for another item: planned through what stands, but first «Подтвердить стенд» — nothing is written", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [bare] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan), declared = vi.spyOn(vnaBenchApi, "stand");
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("Стенд с прошлого изделия");
  expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ pair_with: "x2", left: null, right: [{ instrument_id: "a7", reversed: false }] }));
  expect(console_()).toHaveTextContent("стоит с прошлого изделияпорт 2СИ.077");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled();
  expect(declared).not.toHaveBeenCalled();
});

it.each([["before", "2026-12-21T09:00:00+01:00", "Годен"], ["after", "2026-12-21T11:00:00+01:00", "Стенд с прошлого изделия"]])("a pair on load: an adapter put on %s its measurement", async (_when, at, text) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", { ...ff, set_at: at })], { session: session({ items: [pairItem()] } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await lamp("Годен");
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());   // план прочитан
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  await lamp(text);
});

it("a plan that could not be read: the lamp and the reason, the key reads it again", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")]));
  render(<VnaBench canEdit />);
  const planned = await choose();
  await lamp("Готов к замеру");
  planned.mockRejectedValueOnce(new ApiError("Сервер не ответил", 503));
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("План не прочитан");
  expect(console_()).toHaveTextContent("Сервер не ответил");
  expect(mainKeys()).toEqual(["Повторить чтение плана"]);
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Повторить чтение плана" }));
  await lamp("Готов к замеру");
  expect(screen.queryByRole("button", { name: "Повторить чтение плана" })).not.toBeInTheDocument();
});

it("a lost view step, then «Перемерить»: «Повторить» stays the only main key", async () => {
  const view = { state: "recovery_required", command: null, can_retry: true, failure: { text: "Экран не переключился.", detail: null, go_on: true, name: null, target: null, capture: null, check_id: null } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ ...view, items: [{ ...pairItem(), target: kb }] } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  expect(await screen.findByRole("button", { name: "Измерить заново" })).toHaveClass("secondary");
  expect(mainKeys()).toEqual(["Повторить"]);
});

/* Что стоит, для пары подтверждает только сам оператор: отказ, чужая правка и запись одного порта за него не говорят. */
const scanBare = async () => {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [bare] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("Стенд с прошлого изделия");
};

it("the stand was changed in another tab and the write is refused: the foreign stand is read again and is still to be confirmed", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await scanBare();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  const theirs = state([], [link("a9", "СИ.099", ff)], { session: session({ version: 9 }) });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { read.mockResolvedValue(theirs); throw new ApiError("Стенд изменился", 409, { code: "stale", message: "Стенд изменился" }); });
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Снять СИ.077" }));
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ right: [{ instrument_id: "a9", reversed: false }] })));
  await new Promise((resolve) => setTimeout(resolve, 50));   // the plan of the foreign stand is on the screen
  await lamp("Стенд с прошлого изделия");
  expect(console_()).toHaveTextContent("порт 2СИ.099");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("one port written for the pair: the adapter of the other port is still foreign", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a6", "СИ.066", ff)], [link("a7", "СИ.077", ff)]));
  await scanBare();
  const after = state([link("a6", "СИ.066", ff)], [], { session: session({ version: 4 }) });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { read.mockResolvedValue(after); return after; });
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Снять СИ.077" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  await waitFor(() => expect(console_()).not.toHaveTextContent("СИ.077"));
  await lamp("Стенд с прошлого изделия");
  expect(console_()).toHaveTextContent("порт 1СИ.066");
});

it("turned by somebody else since: the pair asks again", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await scanBare();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  read.mockResolvedValue(state([], [link("a7", "СИ.077", { ...ff, reversed: true })], { session: session({ version: 5 }) }));
  vi.spyOn(vnaBenchApi, "measure").mockRejectedValue(new ApiError("x", 409, { code: "chain_changed", message: changedText }));
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await lamp("Стенд с прошлого изделия");
});

it("the second port is refused: «без поправки» of the hand-made chain is kept", async () => {
  const both = { ...own, chain2: ["a2"] } as VnaBenchTarget;
  let now = state([]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [both] });
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] } as never);
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(ownPlan([{ corrected: false }, { end: "B", instrument_id: "a2", number: "СИ.041", corrected: false }]));
  vi.spyOn(vnaBenchApi, "stand").mockImplementationOnce(async () => (now = state([link("a1", "СИ.008")], [], { session: session({ version: 4 }) }))).mockRejectedValueOnce(new ApiError("x", 422, { code: "invalid", message: "СИ.041: снят с использования", problems: [] }));
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "сборка" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить установку" }));
  await waitFor(() => expect(console_()).toHaveTextContent("СИ.041: снят с использования"));
  expect(planned.mock.calls.at(-1)![1]).toMatchObject({ chain1: ["a1"], chain2: ["a2"] });
});

/* Итог на лампе, а перемерить нельзя: почему и чем это исправить — здесь же. */
const failedItem = (target: VnaBenchTarget) => ({ ...pairItem(), target, verdict: { ...pairItem().verdict, code: "fail" } });
it("«Не годен» and the plan could not be read: the reason is under the verdict, the main key reads the plan again", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ items: [failedItem(kb)] } as never) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new ApiError("Сервер не ответил", 503));
  render(<VnaBench canEdit />);
  await lamp("Не годен");
  await waitFor(() => expect(console_()).toHaveTextContent("Перемерить пока нельзя. План замера не прочитан: Сервер не ответил"));
  expect(mainKeys()).toEqual(["Повторить чтение плана"]);
  planned.mockResolvedValue(plan);
  fireEvent.click(screen.getByRole("button", { name: "Повторить чтение плана" }));
  await waitFor(() => expect(mainKeys()).toEqual(["Перемерить"]));
  expect(console_()).not.toHaveTextContent("Перемерить пока нельзя");
});

it("«Не годен» and the plan is refused: what is missing and the key that puts it on; nothing helps — «Следующее…» leads", async () => {
  const si = { kind: "instrument", instrument_id: "x1", number: "СИ.050", name: "Переход", serial_number: null } as unknown as VnaBenchTarget;
  const lacks = "Сторона 2 изделия (3,5 мм вилка) не стыкуется с портом 2";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ items: [failedItem(si)] } as never) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [], refusal: { code: "no_adapter", message: lacks }, stand: { can_build: false, reason: lacks,
    ports: [{ port: 1, fits: true, reason: "", adapters: [] }, { port: 2, fits: false, reason: lacks, adapters: [{ instrument_id: "a9", number: "СИ.099", name: "", text: "", measured: true, reversed: false }] }] } } as unknown as VnaBenchPlan);
  const { unmount } = render(<VnaBench canEdit />);
  await lamp("Не годен");
  await waitFor(() => expect(console_()).toHaveTextContent(`Перемерить пока нельзя. ${lacks}`));
  expect(mainKeys()).toEqual(["Поставить переход на порт 2"]);
  unmount();
  planned.mockResolvedValue({ ...plan, refusal: { code: "invalid", message: "Файл снятия устарел" } } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(console_()).toHaveTextContent("Перемерить пока нельзя. Файл снятия устарел"));
  expect(mainKeys()).toEqual(["Следующее СИ — сканируйте"]);
  expect(screen.getByRole("button", { name: "Перемерить" })).toBeDisabled();
});

it("the pieces of the КБ could not be read: the banner reads them again", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ items: [failedItem(kb)] } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const read = vi.spyOn(productionApi, "vswrTask").mockRejectedValue(new ApiError("нет связи", 503));
  render(<VnaBench canEdit />);
  const banner = await waitFor(() => { const found = document.querySelector<HTMLElement>(".vb-tape .error-banner"); if (!found) throw new Error("no banner"); return found; });
  const before = read.mock.calls.length;
  fireEvent.click(within(banner).getByRole("button", { name: "Повторить загрузку" }));
  await waitFor(() => expect(read.mock.calls.length).toBe(before + 1));
});

it("not calibrated and the plan could not be read: the lamp is about the calibration, the console says both", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...state([link("a1", "СИ.008")], [], { session: session({ steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] } as never) }), calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } });
  render(<VnaBench canEdit />);
  const planned = await choose();
  planned.mockRejectedValue(new ApiError("Сервер не ответил", 503));
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(console_()).toHaveTextContent("План замера не прочитан: Сервер не ответил"));
  await lamp("Нужна калибровка");
  expect(mainKeys()).toEqual(["Откалибровать АКМ"]);
  expect(screen.getByRole("button", { name: "Повторить чтение плана" })).toHaveClass("secondary");
});

const alone = { kind: "instrument", instrument_id: "x1", number: "СИ.050", name: "Переход", serial_number: null } as unknown as VnaBenchTarget;
const pairPlan = { ...plan, adapters: [], pair_series: "TNC", pair_choices: [{ instrument_id: "x2", number: "СИ.051", name: "Переход", text: "SMA вилка – TNC розетка", reversed: false }] } as unknown as VnaBenchPlan;
const takePair = async () => {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [alone] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(pairPlan);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать парный переход на схеме" }));
};

it("a pair chosen over a stand left by another item: «Взять в пару» confirms no port", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await takePair();
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару СИ.051" }));
  await lamp("Стенд с прошлого изделия");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
});

it("an adapter put on for this very СИ before its pair was chosen is his own: nothing to confirm", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  const after = state([], [link("a8", "СИ.078", ff)], { session: session({ version: 4 }) });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { read.mockResolvedValue(after); return after; });
  await takePair();
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Закрыть" }));
  const place = await openLink("СИ.077");
  vi.mocked(vnaBenchApi.resolve).mockResolvedValue({ candidates: [{ ...alone, instrument_id: "a8", number: "СИ.078" } as VnaBenchTarget] });
  fireEvent.change(within(place).getByLabelText("Скан или номер перехода"), { target: { value: "СИ.078" } });
  fireEvent.submit(place.querySelector("form")!);
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать парный переход на схеме" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару СИ.051" }));
  await lamp("Готов к замеру");
});

it("another pair scanned while a port is being written: the written port is not counted for it", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await scanBare();
  let answer = () => {};
  const after = state([link("a6", "СИ.066", ff)], [], { session: session({ version: 4 }) });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(() => new Promise((resolve) => { answer = () => { read.mockResolvedValue(after); resolve(after); }; }));
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Снять СИ.077" }));   // the pair А: port 2
  vi.mocked(vnaBenchApi.resolve).mockResolvedValue({ candidates: [{ ...bare, instrument_id: "y1", number: "СИ.060", pair_with: "y2", pair_number: "СИ.061" } as unknown as VnaBenchTarget] });
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "СИ.060" } });
  fireEvent.submit(screen.getByLabelText("Скан этикетки или номер").closest("form")!);
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("СИ.060"));
  const other = state([], [link("a7", "СИ.077", ff)], { session: session({ version: 4 }) });   // what А wrote is what stands
  answer = ((send) => () => send())(answer); read.mockResolvedValue(other);
  answer();
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ instrument_id: "y1", left: [{ instrument_id: "a6", reversed: false }] })));
  await lamp("Стенд с прошлого изделия");
  expect(console_()).toHaveTextContent("порт 1СИ.066");
});

it("«Не годен» while the VNA is off: the console says when it can be measured again, the next item stays open", async () => {
  const off = state([link("a1", "СИ.008")], [], { session: session({ items: [failedItem(alone)] } as never) });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...off, device: { ...off.device, vna_online: false } });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await lamp("Не годен");
  await waitFor(() => expect(console_()).toHaveTextContent("ВАЦ не на связи — перемерить можно, когда связь вернётся."));
  expect(screen.getByRole("button", { name: "Перемерить" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Следующее СИ — сканируйте" })).toBeEnabled();
  expect(mainKeys()).toEqual(["Следующее СИ — сканируйте"]);
});

it("the re-measure form is open, a view step is lost and the plan could not be read: the reason is on the console", async () => {
  const view = { state: "recovery_required", command: null, can_retry: true, failure: { text: "Экран не переключился.", detail: null, go_on: true, name: null, target: null, capture: null, check_id: null } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([link("a1", "СИ.008")], [], { session: session({ ...view, items: [failedItem(alone)] } as never) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [{ ...plan.adapters![0] }] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  await screen.findByRole("button", { name: "Измерить заново" });
  planned.mockRejectedValue(new ApiError("Сервер не ответил", 503));
  const top = screen.getByLabelText(/^Верхняя частота/);
  fireEvent.change(top, { target: { value: "5" } }); fireEvent.blur(top);   // the plan is read again
  await waitFor(() => expect(console_()).toHaveTextContent("План замера не прочитан: Сервер не ответил"));
  expect(mainKeys()).toEqual(["Повторить"]);
});

/* Окно открыли через часы после замера: калибровки уже нет. Лампа — о том, что сейчас, прошлый итог — строкой. */
const expired = (over: object = {}, items: object[] = [{ ...failedItem(alone), verdict: { ...failedItem(alone).verdict, worst_vswr: 1.538 }, recorded_to: "карточка СИ.050", connections: [{ no: 1, status: "passed", max_vswr: 1.538, max_mhz: 1, measured_at: "2026-12-21T10:35:00+01:00" }] }]) => {
  const now = state([], [], { session: session({ steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-12-21T07:00:00+01:00" }], items } as never) });
  return { ...now, calibration: { valid: false, calibrated_at: "2026-12-21T07:00:00+01:00", valid_until: "2026-12-21T11:00:00+01:00", reason: "Истекли 4 часа", temperatures: null }, device: { ...now.device, acm: { model: "ACM2520", serial: "1" }, ...over } } as unknown as VnaBenchState;
};

it("the calibration is over: the lamp says what is true now, the last result is a line under it", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(expired());
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await lamp("Калибровка истекла");
  expect(document.querySelector(".vb-read output")).toBeNull();   // no big number
  const past = screen.getByRole("region", { name: "Последний результат" });
  expect(past).toHaveTextContent(/Последний результат 21\.12.*\d\d:35/);   // not today: with the date
  expect(past).toHaveTextContent("· СИ.050 · Не годен 1,538");
  expect(past).toHaveTextContent("карточка СИ.050");
  expect(mainKeys()).toEqual(["Откалибровать заново"]);
});

it.each([
  ["the link first", { vna_online: false, acm: null }, "Прибор не подключён к ПК: включите ВАЦ"], ["the АКМ is never blamed: its poll is old", { acm: null }, "Отметьте, что разъёмы почищены"], ["then the tick", {}, "Отметьте, что разъёмы почищены"],
])("one line above «Откалибровать» says what holds it: %s", async (_case, over, text) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(expired(over));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  const line = await waitFor(() => { const found = document.querySelector(".vb-keys .vb-why"); if (!found) throw new Error("no line"); return found; });
  expect(line).toHaveTextContent(text);
  expect(document.querySelectorAll(".vb-why")).toHaveLength(1);
  if (text.startsWith("Отметьте")) {
    fireEvent.click(document.querySelector(".vb-clean input")!);
    await waitFor(() => expect(document.querySelector(".vb-why")).toBeNull());
    expect(screen.getByRole("button", { name: "Откалибровать заново" })).toBeEnabled();
  }
});

it("what a СИ is measured through is said by numbers, a missing pair — in words", async () => {
  const { fixtureSummary } = await import("./VnaBench");
  const number = (id: string) => ({ a: "СИ.014", b: "СИ.015", p: "СИ.074" })[id] ?? "";
  const si = (extra: object) => ({ ...alone, ...extra }) as unknown as Parameters<typeof fixtureSummary>[0], one = (id: string) => [{ instrument_id: id, reversed: false }];
  expect([fixtureSummary(si({}), number, false), fixtureSummary(si({ left: one("a"), right: one("b") }), number, false), fixtureSummary(si({ left: one("?") }), number, false)]).toEqual(["напрямую", "через СИ.014, СИ.015", "переходов в цепочке: 1"]);
  expect([fixtureSummary(si({}), number, true), fixtureSummary(si({ left: one("a"), pair_with: "p" }), number, true), fixtureSummary(si({ pair_with: "?", pair_number: "СИ.099" }), number, true)]).toEqual(["парный переход: не выбран", "через СИ.014 · парный переход: СИ.074", "напрямую · парный переход: СИ.099"]);
});

/* Как сервер отвечает сразу после «Открыть сеанс»: АКМ ещё никто не опрашивал — `acm: null`. */
it("just opened, the АКМ is connected and nobody has polled it: the tick is the only thing asked, the АКМ is a neutral reminder", async () => {
  const cold = expired({ acm: null }, []);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...cold, calibration: { ...cold.calibration, calibrated_at: null, valid_until: null, reason: null }, session: { ...cold.session!, steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] } } as unknown as VnaBenchState);
  render(<VnaBench canEdit />);
  await lamp("Нужна калибровка");
  expect(document.querySelector(".vb-why")).toHaveTextContent("Отметьте, что разъёмы почищены");
  expect(document.querySelector(".vb-front")).not.toHaveTextContent("АКМ не на связи");
  expect(console_()).toHaveTextContent("Проверьте, что АКМ подключён по USB");
  fireEvent.click(document.querySelector(".vb-clean input")!);
  await waitFor(() => expect(document.querySelector(".vb-why")).toBeNull());
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toBeEnabled();
});

const COLD = { steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] };
it.each([["only the stop is left", { can_retry: false }, "Сначала прервите сеанс — кнопка вверху окна"], ["the opening step must be repeated", { can_retry: true }, "Сначала нажмите «Повторить» — кнопка вверху окна"]])("not calibrated, %s: that is said, not the tick or the АКМ", async (_case, over, text) => {
  const now = expired({ acm: null }, []);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...now, session: { ...now.session!, ...COLD, state: "recovery_required", failure: { text: "Не вышло.", detail: null, go_on: false }, ...over } } as unknown as VnaBenchState);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(document.querySelector(".vb-front")).toHaveTextContent(text));
  expect(document.querySelector(".vb-front")!.textContent!.split(text)).toHaveLength(2);   // once
  expect(document.querySelector(".vb-clean")).toBeNull();
  expect(document.querySelector(".vb-front")).not.toHaveTextContent("разъёмы почищены");
});

it("the link is down: one statement, next to the key", async () => {
  const now = expired({ agent_online: false });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await lamp("Нет связи с ВАЦ");
  const said = "Агент на ПК прибора не отвечает";
  await waitFor(() => expect(document.querySelector(".vb-why")).toHaveTextContent(said));
  expect(document.querySelector(".vb-front")!.textContent!.split(said)).toHaveLength(2);
  expect(document.querySelector(".vb-front")).not.toHaveTextContent("Сейчас мешает");
});

it("the re-measure form is open when the calibration runs out: it gives way to the calibration and comes back with the typed reason", async () => {
  const items = [{ ...failedItem(alone), connections: [{ no: 1, status: "passed", max_vswr: 1.5, max_mhz: 1, measured_at: "2026-12-21T10:35:00+01:00" }] }];
  const valid = state([], [], { session: session({ items } as never) }), over = expired({}, items);
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(valid);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  fireEvent.change(await screen.findByLabelText("Причина повторного измерения"), { target: { value: "затяжка" } });
  read.mockResolvedValue(over);
  vi.spyOn(vnaBenchApi, "measure").mockRejectedValueOnce(new ApiError("x", 409, { code: "chain_changed", message: changedText }));   // any answer that re-reads the state
  fireEvent.click(screen.getByRole("button", { name: "Измерить заново" }));
  await lamp("Калибровка истекла");
  expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Откалибровать заново" })).toBeInTheDocument();
  read.mockResolvedValue({ ...valid, calibration: { ...valid.calibration, calibrated_at: "2026-12-21T11:30:00+01:00", valid_until: "2026-12-21T15:30:00+01:00" } });
  vi.spyOn(vnaBenchApi, "runStep").mockImplementation(() => vnaBenchApi.state());
  fireEvent.click(document.querySelector(".vb-clean input")!);
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать заново" }));
  expect(await screen.findByLabelText("Причина повторного измерения")).toHaveValue("затяжка");
});

it("calibrated again in the same session: the result of before stays a line, the next item leads", async () => {
  const items = [{ ...failedItem(alone), verdict: { ...failedItem(alone).verdict, code: "pass" }, connections: [{ no: 1, status: "passed", max_vswr: 1.05, max_mhz: 1, measured_at: "2026-12-21T07:35:00+01:00" }] }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [], { session: session({ items } as never) }));   // calibrated at 10:00
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await lamp("Готов к замеру");
  expect(document.querySelector(".vb-read output")).toBeNull();
  expect(screen.getByRole("region", { name: "Последний результат" })).toHaveTextContent("Годен 1,05");
  expect(mainKeys()).toEqual(["Следующее СИ — сканируйте"]);
});

it("the calibration is over while a result waits for the decision: no tick and nothing «мешает» above «Принять»", async () => {
  const waiting = { ...failedItem(alone), verdict: { ...failedItem(alone).verdict, code: "border", final: false, decision_needed: true } };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(expired({}, [waiting])); vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Принять" })).toBeEnabled();
  expect(document.querySelector(".vb-clean")).toBeNull();
  expect(document.querySelector(".vb-why")).toBeNull();
});

/* Два запроса в пути: запись порта для пары А и поиск пары Б — в обоих порядках ответа Б меряется через то, что стоит теперь. */
it("the write for А answers first, the search of Б second: Б takes the new stand, not that of the render before", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await scanBare();
  let written = () => {}, found = () => {};
  const after = state([], [link("a7", "СИ.077", { ...ff, reversed: true })], { session: session({ version: 4 }) });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(() => new Promise((resolve) => { written = () => { read.mockResolvedValue(after); resolve(after); }; }));
  const second = { ...bare, instrument_id: "y1", number: "СИ.060", pair_with: "y2", pair_number: "СИ.061" } as unknown as VnaBenchTarget;
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Развернуть" }));
  vi.mocked(vnaBenchApi.resolve).mockImplementation(() => new Promise((resolve) => { found = () => resolve({ candidates: [second] }); }));
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "СИ.060" } });
  fireEvent.submit(screen.getByLabelText("Скан этикетки или номер").closest("form")!);
  await waitFor(() => expect(vnaBenchApi.resolve).toHaveBeenLastCalledWith("СИ.060"));
  written(); found();   // in one breath: no render between them
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ instrument_id: "y1", right: [{ instrument_id: "a7", reversed: true }] })));
  await lamp("Стенд с прошлого изделия");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  expect(vi.mocked(vnaBenchApi.plan).mock.calls.filter((call) => (call[1] as { instrument_id: string }).instrument_id === "y1").map((call) => (call[1] as { right?: { reversed: boolean }[] }).right?.[0].reversed)).not.toContain(false);
});

it("the same adapter turned in another tab: the pair is planned again by the new side before it may be measured", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [link("a7", "СИ.077", ff)]));
  await scanBare();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  read.mockResolvedValue(state([], [link("a7", "СИ.077", { ...ff, reversed: true })], { session: session({ version: 5 }) }));
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
  vi.spyOn(vnaBenchApi, "measure").mockRejectedValue(new ApiError("Сеанс изменился", 409, { code: "conflict", message: "Сеанс изменился" }));
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));   // the refusal re-reads the state
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ right: [{ instrument_id: "a7", reversed: true }] })));
  await lamp("Стенд с прошлого изделия");
});

/* Одиночное СИ: сторону стоящего перехода называет стенд, план без сторон сервер составляет по нему заново. */
const even = (reversed: boolean) => link("a7", "СИ.077", { ...ff, status: { ...good, faces: ["3,5 мм розетка", "3,5 мм розетка"] }, reversed } as Partial<VnaStandLink>);
const byStand = (now: () => VnaBenchState) => vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => {
  const said = (target as { right?: unknown }).right !== undefined, right = (now().stand!.links![1].links).map((one) => ({ instrument_id: one.instrument_id, reversed: one.reversed as boolean }));
  return { ...plan, adapters: [], ...(said ? {} : { fixture_suggestion: { left: [], right, choices: { left: [], right: [] } } }) } as unknown as VnaBenchPlan;
});
const scanAlone = async () => {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [alone] });
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await lamp("Готов к замеру");
};
const right = (reversed: boolean) => expect.objectContaining({ instrument_id: "x1", right: [{ instrument_id: "a7", reversed }] });

it("a СИ: «Развернуть» was written but the answer was lost — the next reading of the stand plans it again by the new side", async () => {
  let now = state([], [even(false)]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const planned = byStand(() => now), measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => now);
  render(<VnaBench canEdit />);
  await scanAlone();
  expect(planned).toHaveBeenLastCalledWith("s1", right(false));
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { now = state([], [even(true)], { session: session({ version: 4 }) }); throw new TypeError("Failed to fetch"); });
  fireEvent.click(within(await openLink("СИ.077")).getByRole("button", { name: "Развернуть" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", right(true)), { timeout: 4000 });
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledWith("s1", 4, right(true), expect.anything()));
});

it("a СИ: the adapter turned in another tab — «Измерить» never sends the old side", async () => {
  let now = state([], [even(false)]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const planned = byStand(() => now), measure = vi.spyOn(vnaBenchApi, "measure");
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await scanAlone();
    now = state([], [even(true)], { session: session({ version: 5 }) });
    await vi.advanceTimersByTimeAsync(40000);   // a poll brings it
    await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", right(true)));
  } finally { vi.useRealTimers(); }
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  measure.mockImplementation(async () => now);
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  expect(measure.mock.calls[0][2]).toEqual(right(true));
});

it("a pair on the scheme, its adapter turned and ANOTHER measurement lost in another tab at once: the pair is planned again too", async () => {
  let now = state([], [even(false)]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await scanBare();
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
    await lamp("Готов к замеру");
    const failed = lost(kb, "FRX.990К.КБ2.3");
    now = state([], [even(true)], { session: { ...failed, version: 9 } });
    await vi.advanceTimersByTimeAsync(40000);
    await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ pair_with: "x2", right: [{ instrument_id: "a7", reversed: true }] })));
  } finally { vi.useRealTimers(); }
});

it("«Откалибровать заново» is running: the timer, not the verdict of the calibration before", async () => {
  const items = [{ ...failedItem(alone), verdict: { ...failedItem(alone).verdict, code: "pass" }, connections: [{ no: 1, status: "passed", max_vswr: 1.05, max_mhz: 1, measured_at: "2026-12-21T10:35:00+01:00" }] }], over = expired({}, items);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...over, session: { ...over.session!, state: "running", steps: [{ key: "calibration", status: "running", result_text: null, refusal: null, finished_at: null }], command: { label: "калибровка", state: "running", since: new Date().toISOString() } } } as unknown as VnaBenchState);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(document.querySelector(".vb-read")).toHaveTextContent(/секунд|Калибровка АКМ/));
  expect(document.querySelector(".vb-lamp")).not.toHaveTextContent("Годен");
  expect(document.querySelector(".vb-read output")).toBeNull();
});

it("another partner is another measurement: the reason typed for the first pair does not go over to it", async () => {
  const items = [{ ...failedItem(bare), connections: [] }];
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [], { session: session({ items } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...pairPlan, pair_choices: [...pairPlan.pair_choices!, { ...pairPlan.pair_choices![0], instrument_id: "x3", number: "СИ.052" }] } as unknown as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  fireEvent.change(await screen.findByLabelText("Причина повторного измерения"), { target: { value: "затяжка" } });
  fireEvent.click(await screen.findByRole("button", { name: "Изменить пару СИ.051" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару СИ.052" }));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument());
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeInTheDocument();
});

it("the session was opened while the number was being searched: the plan is read in it, the lamp does not hang on «Считаю план…»", async () => {
  let now = { ...state([]), session: null, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } } as unknown as VnaBenchState, found = () => {};
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  vi.spyOn(vnaBenchApi, "resolve").mockImplementation(() => new Promise((resolve) => { found = () => resolve({ candidates: [alone] }); }));
  vi.spyOn(vnaBenchApi, "startSession").mockImplementation(async () => (now = state([])));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть сеанс/ }));
  await lamp("Стенд готов");
  found();
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", expect.objectContaining({ instrument_id: "x1" })));
  await lamp("Готов к замеру");
});

/* Стенд и чужая команда приходят одним ответом: окно занято, но прежнюю сторону всё равно не берёт. */
const busyWith = { state: "running", command: { label: "развёртка", state: "running", since: "2026-12-21T10:00:00+01:00" } };
const never = async (planned: ReturnType<typeof byStand>, measure: ReturnType<typeof vi.spyOn>, session_: string) => {
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith(session_, right(true)));
  await waitFor(() => expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  expect(measure.mock.calls[0][2]).toEqual(right(true));
};

it("a new session of another tab comes already turned and busy: the СИ is planned by the new side, not by the one it was named with", async () => {
  let now = state([], [even(false)]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const planned = byStand(() => now), measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => now), preview = vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await scanAlone();
    expect(planned).toHaveBeenLastCalledWith("s1", right(false));
    preview.mockClear();
    now = state([], [even(true)], { session: session({ id: "s2", version: 7, ...busyWith } as never) });
    await vi.advanceTimersByTimeAsync(40000);
    await waitFor(() => expect(planned.mock.calls.some((call) => call[0] === "s2")).toBe(true));
    now = state([], [even(true)], { session: session({ id: "s2", version: 8 }) });
    await vi.advanceTimersByTimeAsync(40000);
  } finally { vi.useRealTimers(); }
  expect(planned.mock.calls.filter((call) => call[0] === "s2").every((call) => JSON.stringify((call[1] as { right?: unknown }).right ?? null) !== JSON.stringify([{ instrument_id: "a7", reversed: false }]))).toBe(true);
  await never(planned, measure as never, "s2");
  expect(preview.mock.calls.every((call) => (call[2] as { right?: { reversed: boolean }[] }).right?.[0].reversed === true)).toBe(true);
});

it.each([["the first plan", false], ["the plan with the sides named", true]])("%s was on its way when the turn and a foreign command came: its answer is not taken, the plan is read again at once", async (_name, held) => {
  let now = state([], [even(false)]);
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => now);
  const answers: (() => void)[] = [];
  const suggestion = (reversed: boolean) => ({ ...plan, adapters: [], fixture_suggestion: { left: [], right: [{ instrument_id: "a7", reversed }], choices: { left: [], right: [] } } }) as unknown as VnaBenchPlan;
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation((_id, target) => { const side = now.stand!.links![1].links[0].reversed as boolean, said = (target as { right?: unknown }).right !== undefined;
    return new Promise((resolve) => { const send = () => resolve(said ? { ...plan, adapters: [] } as VnaBenchPlan : suggestion(side)); if (answers.length || said !== held) send(); else answers.push(send); }); });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [alone] });
    fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "СИ.050" } });
    fireEvent.click(screen.getByRole("button", { name: "Найти" }));
    await waitFor(() => expect(answers).toHaveLength(1));
    now = state([], [even(true)], { session: session({ version: 6, ...busyWith } as never) });
    await vi.advanceTimersByTimeAsync(40000);
    await waitFor(() => expect(document.body).toHaveTextContent("Прибор занят"));   // the turn is on the screen before the answer
    answers[0]();   // the answer about the old side
    await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", right(true)));
    now = state([], [even(true)], { session: session({ version: 7 }) });
    await vi.advanceTimersByTimeAsync(40000);
  } finally { vi.useRealTimers(); }
  expect(planned.mock.calls.filter((call) => JSON.stringify((call[1] as { right?: unknown }).right) === JSON.stringify([{ instrument_id: "a7", reversed: false }]))).toHaveLength(held ? 1 : 0);
  await never(planned as never, measure as never, "s1");
});

it("before a session: an АКМ nobody has polled is «не опрошен», not «не подключён»", async () => {
  const cold = expired({ acm: null }, []);
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...cold, session: null } as unknown as VnaBenchState);
  render(<VnaBench canEdit />);
  const facts = await screen.findByRole("region", { name: "Для калибровки" });
  expect(facts).toHaveTextContent("АКМне опрошен");
});

it("the reason typed for a re-measurement does not go over to a new session", async () => {
  const items = [{ ...failedItem(alone), connections: [] }];
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state([], [], { session: session({ items } as never) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, adapters: [] } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  fireEvent.change(await screen.findByLabelText("Причина повторного измерения"), { target: { value: "затяжка" } });
  const next = state([], [], { session: session({ id: "s2", items } as never) });
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => { read.mockResolvedValue(next); return next; });
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument());
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  expect(await screen.findByLabelText("Причина повторного измерения")).toHaveValue("");
});
