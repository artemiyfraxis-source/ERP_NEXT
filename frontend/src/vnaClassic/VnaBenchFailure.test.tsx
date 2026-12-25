import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { VnaBench } from "./VnaBench";
import { productionApi } from "../api";
import { formatServerClock } from "../serverTime";
import { fixtureChain, vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* 22.12.2026: экран следующего СИ не дошёл до ВАЦ дважды, оператор нажал «Восстановить» рядом с «Повторить» — и калибровка
   09:33 стёрлась. Здесь — как это выглядит теперь: формы — ответ сервера `_state` (`failure`, `can_retry`). */

const STOP = "Прервать сеанс и вернуть прибор в состояние до сеанса";
const UNSENT = { text: "Команда не дошла до ВАЦ — ПК не получил ответ ERP. Прибор не тронут, калибровка действует. Нажмите «Повторить».",
  detail: "The operation has timed out.", go_on: true };
const FROM = "2026-12-22T09:33:30+01:00", TILL = "2026-12-22T13:33:30+01:00";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => { vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] }); });

const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 41, status: "open", state: "recovery_required", owned: true, can_recover: true, error: UNSENT.text, failure: UNSENT, can_retry: true,
  started_at: "2026-12-22T09:32:43+01:00", operator: "Контролёр", command: null, items: [], checks: [],
  steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: FROM }], ...extra,
});
const state = (extra: Partial<VnaBenchSession> | null = {}, valid = true): VnaBenchState => ({
  device: { pc_name: "ОТК", agent_online: true, agent_version: "2.16.0", instrument_number: "СИ.002", instrument_id: "si-002", model: "Planar S50180",
    serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: valid ? { valid: true, calibrated_at: FROM, valid_until: TILL, reason: null, temperatures: null }
    : { valid: false, calibrated_at: null, valid_until: null, reason: "Нет действующей калибровки", temperatures: null },
  due: [], session: extra === null ? null : session(extra),
});
const show = (value: VnaBenchState) => { vi.spyOn(vnaBenchApi, "state").mockResolvedValue(value); render(<VnaBench canEdit />); };

it("a command that never reached the VNA: what happened in Russian, the raw text one level down, «Повторить» alone", async () => {
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ state: "ready", failure: null, error: null, can_retry: false }));
  show(state());
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Команда не дошла до ВАЦ");
  expect(within(alert).getByText("The operation has timed out.").closest("details")).not.toHaveAttribute("open");
  // Главная кнопка одна: остановки рядом с ней нет — она в меню «···».
  expect(within(alert).getAllByRole("button").map((button) => button.textContent)).toEqual(["Повторить"]);
  expect(alert).toHaveTextContent("Можно и просто продолжить");
  expect(screen.getByText("Последний шаг не выполнен").closest(".vnac-strip")).toHaveAttribute("data-tone", "warn");
  expect(screen.queryByText(/Восстановить/)).not.toBeInTheDocument();
  expect(within(screen.getByRole("group", { name: "Ещё" })).getByRole("button", { name: STOP })).toBeInTheDocument();
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(retry).toHaveBeenCalledWith("s1", 41, {}));   // шаг без изделия — сверять нечего
  await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
});

/* Проверка #1587: шаг помнит своё изделие, а развёртка снимает то, что на кабелях. «Повторить» после выбора другого
   записало бы кривую СИ.009 как замер СИ.035. */
const si = (number: string, extra: Partial<Extract<VnaBenchTarget, { kind: "instrument" }>> = {}): VnaBenchTarget => ({
  kind: "instrument", instrument_id: number, number, name: "Переход коаксиальный", serial_number: null, left: null, right: null, ...extra });
const lost = (target: VnaBenchTarget, name: string, through = "напрямую") =>
  state({ failure: { ...UNSENT, name, target, through, chain_token: null, capture: null, check_id: null } });
async function choose(found: VnaBenchTarget) {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [found] });
  const scan = await screen.findByLabelText("Скан этикетки или номер");
  fireEvent.change(scan, { target: { value: found.kind === "instrument" ? found.number : "" } });
  fireEvent.submit(scan.closest("form")!);
}

it("«Повторить» names what it measures and tells the server what is on the screen", async () => {
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ state: "ready", failure: null, error: null, can_retry: false }));
  const pair = si("СИ.050", { pair_with: "СИ.051", pair_number: "СИ.051" });
  vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  show(lost(pair, "СИ.050 + СИ.051"));   // страницу открыли заново — на экране потерянное
  const key = await screen.findByRole("button", { name: "Повторить: СИ.050 + СИ.051" });
  expect(key).toHaveClass("primary");
  await waitFor(() => expect(key).toBeEnabled());
  fireEvent.click(key);
  await waitFor(() => expect(retry).toHaveBeenCalledExactlyOnceWith("s1", 41, { target: pair }));
});

it("another object chosen: «Повторить» is no longer the main key, cannot be pressed and the strip says why", async () => {
  const retry = vi.spyOn(vnaBenchApi, "retry");
  vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  show(lost(si("СИ.035"), "СИ.035"));
  expect(await screen.findByRole("button", { name: "Повторить: СИ.035" })).toHaveClass("primary");
  await choose(si("СИ.009"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeDisabled());
  const alert = screen.getByRole("button", { name: "Повторить: СИ.035" }).closest<HTMLElement>("[role=alert]")!;
  expect(within(alert).getByRole("button")).toHaveClass("secondary");
  expect(alert).toHaveTextContent("На экране выбрано другое, а «Повторить» снимет СИ.035. Измерьте выбранное — или подключите СИ.035 и выберите его снова.");
  expect(alert).not.toHaveTextContent("Можно и просто продолжить");
  fireEvent.click(within(alert).getByRole("button"));
  expect(retry).not.toHaveBeenCalled();
  await choose(si("СИ.035"));   // вернулись — кнопка снова главная
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeEnabled());
  expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toHaveClass("primary");
});

/* Проверка #1610: развёртку повтора правят файлами переходов потерянного шага — на экране и на портах должны стоять они. */
it("scanned again after another object, the lost one comes back with its adapters: «Повторить» is the main key again", async () => {
  const plan = vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  const through = si("СИ.035", { left: [{ instrument_id: "СИ.061", reversed: false }], right: null });
  show(lost(through, "СИ.035", "через СИ.061 (порт 1)"));
  await screen.findByRole("button", { name: "Повторить: СИ.035" });
  await choose(si("СИ.009"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeDisabled());
  await choose({ kind: "instrument", instrument_id: "СИ.035", number: "СИ.035", name: "Переход коаксиальный", serial_number: null });   // скан знает только номер
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeEnabled());
  expect(plan).toHaveBeenLastCalledWith("s1", through);
});

const PLAN: VnaBenchPlan = {
  screen_name: "ОТК — переход", band_mhz: [10, 18000], points: 1601, ifbw_hz: 1000, power_dbm: 0,
  traces: [{ label: "КСВН S11", scale: "1…1,1" }, { label: "Модуль S21", scale: "−0,5…0 дБ" }],
  norm_vswr: 1.06, norm_source: "ADP1A, изготовитель", uncertainty: 0.012,
  connection_hint: "Цепочка «напрямую»: сторона 1 — к порту 1 ВАЦ, сторона 2 — к порту 2", refusal: null,
};
/** План с переходами, которые выбраны на экране: токен называет их, как у сервера. */
const planned = () => vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, target) =>
  ({ ...PLAN, chain_token: `${target.kind === "instrument" ? (fixtureChain(target.left)[0]?.instrument_id ?? "напрямую") : ""}.слова` }));
const X = { instrument_id: "СИ.061", reversed: false };
const bare: VnaBenchTarget = { kind: "instrument", instrument_id: "СИ.035", number: "СИ.035", name: "Переход коаксиальный", serial_number: null };

it("the adapters set on the scheme stay when the number is scanned again; the lost ones come back only by their own button", async () => {
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as unknown as Awaited<ReturnType<typeof productionApi.instruments>>);
  const plan = planned();
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ state: "ready", failure: null, error: null, can_retry: false }));
  const failed = lost(si("СИ.035", { left: [X] }), "СИ.035", "через СИ.061 (порт 1)");
  failed.session!.failure!.chain_token = "СИ.061.слова";
  show(failed);
  expect(await screen.findByRole("button", { name: "Повторить: СИ.035" })).toHaveClass("primary");
  fireEvent.click(await screen.findByRole("button", { name: "Убрать оснастку 1 слева", hidden: true }));   // на порту теперь «напрямую»
  const key = () => screen.getByRole("button", { name: "Повторить: СИ.035" });
  await waitFor(() => expect(key()).toBeDisabled());
  await waitFor(() => expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: null })));
  const asked = plan.mock.calls.length;
  await choose(bare);
  await waitFor(() => expect(plan.mock.calls.length).toBeGreaterThan(asked));
  // Молча вернуть СИ.061 нельзя: развёртку «напрямую» поправили бы его файлом — и «Повторить», и «Измерить».
  expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: null, right: null }));
  expect(key()).toBeDisabled();
  expect(key().closest("[role=alert]")).toHaveTextContent("«Повторить» снимет СИ.035 через СИ.061 (порт 1). Измерьте заново — или верните прежние переходы.");
  fireEvent.click(screen.getByRole("button", { name: "Вернуть переходы потерянного шага" }));
  await waitFor(() => expect(key()).toBeEnabled());
  expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: [X] }));
  expect(screen.queryByRole("button", { name: "Вернуть переходы потерянного шага" })).not.toBeInTheDocument();
  fireEvent.click(key());
  await waitFor(() => expect(retry).toHaveBeenCalledExactlyOnceWith("s1", 41, {
    target: expect.objectContaining({ instrument_id: "СИ.035", left: [X] }), chain_token: "СИ.061.слова" }));
});

it("adapters put on before the loss are forgotten: the sweep went through those of the plan, and they are on the ports", async () => {
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as unknown as Awaited<ReturnType<typeof productionApi.instruments>>);
  const named = (target: VnaBenchTarget) => target.kind === "instrument" && (target.left !== undefined || target.right !== undefined);
  const plan = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_session, target) => ({ ...PLAN,
    chain_token: `${target.kind === "instrument" ? (fixtureChain(target.left)[0]?.instrument_id ?? "напрямую") : ""}.слова`,
    ...(named(target) ? {} : { fixture_suggestion: { left: [X], right: [], choices: { left: [], right: [] } } }) }));
  const failed = lost(si("СИ.035", { left: [X] }), "СИ.035", "через СИ.061 (порт 1)");
  failed.session!.failure!.chain_token = "СИ.061.слова";
  let now = state({ state: "ready", failure: null, error: null, can_retry: false });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => (now = failed));
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now);   // вид ставит страница: потерянный шаг он не трогает
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  render(<VnaBench canEdit />);
  await choose(bare);
  await waitFor(() => expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: [X] })));   // план поставил сам
  fireEvent.click(await screen.findByRole("button", { name: "Убрать оснастку 1 слева", hidden: true }));       // человек снял
  await waitFor(() => expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: null })));
  await choose(bare);                                                                                           // и отсканировал снова: замера ещё не было
  await waitFor(() => expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: [X] })));
  const start = await screen.findByRole("button", { name: "Измерить" });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await waitFor(() => expect(measure).toHaveBeenCalled());
  const key = await screen.findByRole("button", { name: "Повторить: СИ.035" });
  const asked = plan.mock.calls.length;
  await choose(bare);
  await waitFor(() => expect(plan.mock.calls.length).toBeGreaterThan(asked));
  expect(plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ left: [X] }));
  await waitFor(() => expect(key).toBeEnabled());
  expect(screen.queryByRole("button", { name: "Вернуть переходы потерянного шага" })).not.toBeInTheDocument();
});

/* Проверка #1623: сервер узнаёт, что на кабелях теперь другое, из экрана выбранного (`/preview`), — потерянное после этого считается
   снятым. Прибор был занят или план отказан — запрос всё равно уходит, когда прибор освободится. */
it("another object chosen while the sweep is running: once it is lost, the server learns what is on the cables", async () => {
  planned();
  const command = { label: "развёртка", state: "running" as const, since: FROM };
  let now = state({ state: "acquiring_dut", version: 40, failure: null, error: null, can_retry: false, command });
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const preview = vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await choose(si("СИ.009"));
    await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ instrument_id: "СИ.009" })));
    expect(preview).not.toHaveBeenCalled();   // прибор занят
    now = lost(si("СИ.035"), "СИ.035");
    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(preview).toHaveBeenCalledExactlyOnceWith("s1", 41, expect.objectContaining({ instrument_id: "СИ.009" })));
    await vi.advanceTimersByTimeAsync(3000);
  } finally { vi.useRealTimers(); }
  expect(preview).toHaveBeenCalledTimes(1);   // по разу на прочитанный план
});

it("the session has moved on while the plan was being read: the screen goes out under its present version", async () => {
  // Под версией, при которой план спросили (так было и после «заменить ▾»), сервер ответил бы 409, и экран остался бы прежним.
  let now = state({ state: "acquiring_dut", version: 40, failure: null, error: null, can_retry: false, command: { label: "экран", state: "running", since: FROM } });
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
  const preview = vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now);
  let answer: (value: VnaBenchPlan) => void = () => {};
  const plan = vi.spyOn(vnaBenchApi, "plan").mockImplementation(() => new Promise((done) => { answer = done; }));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await choose(si("СИ.009"));
    await waitFor(() => expect(plan).toHaveBeenCalledTimes(1));
    now = state({ state: "ready", version: 42, failure: null, error: null, can_retry: false });
    await vi.advanceTimersByTimeAsync(3000);
    answer({ ...PLAN, chain_token: "СИ.009.слова" });
    await waitFor(() => expect(preview).toHaveBeenCalledExactlyOnceWith("s1", 42, expect.objectContaining({ instrument_id: "СИ.009" })));
  } finally { vi.useRealTimers(); }
});

it("another object whose plan is refused is on the cables all the same", async () => {
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...PLAN, refusal: { code: "no_norm", message: "Нормы КСВН нет" } });
  const failed = lost(si("СИ.035"), "СИ.035");
  const preview = vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => failed);
  show(failed);
  await choose(si("СИ.009"));
  await waitFor(() => expect(preview).toHaveBeenLastCalledWith("s1", 41, expect.objectContaining({ instrument_id: "СИ.009" })));
});

it("the page opened while the sweep was running: once it is lost, the item stands with the adapters of the step", async () => {
  planned();
  const item: VnaBenchSession["items"][number] = { id: "r1", version: 1, target: bare, plan: PLAN, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null,
    recorded_at: null, recorded_to: null, label_instrument_id: null };
  const running = state({ state: "acquiring_dut", version: 40, failure: null, error: null, can_retry: false, items: [item],
    command: { label: "развёртка", state: "running", since: FROM } });
  const failed = lost(si("СИ.035", { left: [X] }), "СИ.035", "через СИ.061 (порт 1)");
  failed.session!.failure!.chain_token = "СИ.061.слова";
  failed.session!.items = [item];   // список замеров переходов не называет
  vi.spyOn(vnaBenchApi, "state").mockResolvedValueOnce(running).mockResolvedValue(failed);
  const preview = vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(failed);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await waitFor(() => expect(vnaBenchApi.state).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(preview).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeEnabled());
  } finally { vi.useRealTimers(); }
  expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toHaveClass("primary");
  // Экран без переходов сказал бы серверу, что изделие с кабелей сняли, — и то же подключение посчиталось бы дважды.
  for (const [, , target] of preview.mock.calls) expect(target).toMatchObject({ instrument_id: "СИ.035", left: [X] });
});

it("while the plan is being read the key waits: a second tap on «Вернуть переходы…» must not fall on it", async () => {
  const plan = vi.spyOn(vnaBenchApi, "plan").mockReturnValue(new Promise(() => {}));
  show(lost(si("СИ.035", { left: [X] }), "СИ.035", "через СИ.061 (порт 1)"));
  await waitFor(() => expect(plan).toHaveBeenCalled());
  const key = screen.getByRole("button", { name: "Повторить: СИ.035" });
  expect(key).toBeDisabled();
  expect(key).toHaveClass("primary");   // своё, просто ещё рано
  expect(key.closest("[role=alert]")).not.toHaveTextContent("На экране другие");
});

it("a server that does not name the adapters leaves no hole in the sentence", async () => {
  vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  const failed = lost(si("СИ.035", { left: [X] }), "СИ.035");
  delete failed.session!.failure!.through;
  const planned = { screen_name: "ОТК — переход", band_mhz: [1, 18000], points: 2001, chain_token: "стало.СИ.062", traces: [], refusal: null, fixtures: [], warnings: [] };
  failed.session!.failure!.chain_token = "было.СИ.061";
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(planned as unknown as Awaited<ReturnType<typeof vnaBenchApi.plan>>);
  show(failed);
  const alert = (await screen.findByRole("button", { name: "Повторить: СИ.035" })).closest("[role=alert]");
  await waitFor(() => expect(alert).toHaveTextContent("а «Повторить» снимет СИ.035. Измерьте заново."));
  expect(screen.getByRole("button", { name: "Повторить: СИ.035" })).toBeDisabled();
  expect(alert).not.toHaveTextContent("undefined");
  // Сменил не человек на схеме, а план: возвращать нечего.
  expect(screen.queryByRole("button", { name: "Вернуть переходы потерянного шага" })).not.toBeInTheDocument();
});

it("the same item through other adapters: the plan on the screen is not the lost one — the key steps back and names them", async () => {
  const lostState = lost(si("СИ.035", { left: [{ instrument_id: "СИ.061", reversed: false }] }), "СИ.035", "через СИ.061 (порт 1)");
  lostState.session!.failure!.chain_token = "было.СИ.061";
  const planned = { screen_name: "ОТК — переход", band_mhz: [1, 18000], points: 2001, chain_token: "стало.СИ.062", traces: [], refusal: null, fixtures: [], warnings: [] };
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(planned as unknown as Awaited<ReturnType<typeof vnaBenchApi.plan>>);
  show(lostState);
  const key = await screen.findByRole("button", { name: "Повторить: СИ.035" });
  await waitFor(() => expect(key.closest("[role=alert]")).toHaveTextContent(
    "На экране другие переходы или их файлы, а «Повторить» снимет СИ.035 через СИ.061 (порт 1). Измерьте заново."));
  expect(key).toBeDisabled();
});

it.each([["may be on the cables", { text: "Снимите ВО.009 с кабелей", press: "p1" }, "Начните проверку заново."],   // замеру сервер откажет
  ["is off the cables", null, "Измерьте выбранное — или начните проверку заново."]])(
"a lost phase of a check whose piece %s: «Повторить» is the main key only while nothing else is chosen", async (_, on_cables, advice) => {
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ state: "ready", failure: null, error: null, can_retry: false }));
  vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  const check = { id: "k1", version: 41, kind: "weekly" as const, status: "refused" as const, phases: [], on_cables, result_text: null, refusal: null, started_at: FROM, finished_at: null };
  const failed = state({ checks: [check], failure: { ...UNSENT, name: "контрольная мера СИ.009", target: null, through: null, chain_token: null, capture: null, check_id: "k1" } });
  show(failed);
  const key = await screen.findByRole("button", { name: "Повторить: контрольная мера СИ.009" });
  expect(key).toHaveClass("primary");
  expect(key.closest("[role=alert]")).toHaveTextContent("Можно и просто продолжить: начать проверку заново. Не помогает — «···», «Прервать сеанс».");   // сквозь начатую не меряют
  await choose(si("СИ.035"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Повторить: контрольная мера СИ.009" })).toBeDisabled());
  expect(screen.getByRole("button", { name: "Повторить: контрольная мера СИ.009" }).closest("[role=alert]")).toHaveTextContent(
    `«Повторить» снимет фазу проверки: контрольная мера СИ.009. ${advice}`);
  expect(retry).not.toHaveBeenCalled();
});

it("a lost sweep of an item, and the control adapter may be on the cables: here too it comes off first, and «Повторить» waits for the word", async () => {
  const check = { id: "k1", version: 41, kind: "weekly" as const, status: "passed" as const, phases: [], result_text: null, refusal: null, on_cables: { text: "Снимите ВО.004 с кабелей", press: "p7" }, started_at: FROM, finished_at: "x" };
  vi.spyOn(vnaBenchApi, "plan").mockRejectedValue(new Error("план здесь не важен"));
  const before = lost(si("СИ.035"), "СИ.035"), after = lost(si("СИ.035"), "СИ.035");
  before.session!.checks = [check]; after.session!.checks = [{ ...check, on_cables: null }];
  const said = vi.spyOn(vnaBenchApi, "pieceRemoved").mockImplementation(async () => { vi.spyOn(vnaBenchApi, "state").mockResolvedValue(after); return after; });
  show(before);
  const key = await screen.findByRole("button", { name: "Снято — к изделиям" }), repeat = () => screen.getByRole("button", { name: "Повторить: СИ.035" });
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  for (let turn = 0; turn < 3; turn += 1) await act(async () => {});   // план ответил: дальше клавишу держит только слово о кабелях
  expect([key.className.split(" ")[0], repeat().className, (repeat() as HTMLButtonElement).disabled]).toEqual(["primary", "secondary", true]);
  expect(repeat().closest("[role=alert]")).toHaveTextContent("Снимите ВО.004 с кабелей и подтвердите, потом подключите СИ.035 напрямую и нажмите «Повторить».");
  expect(repeat().closest("[role=alert]")).not.toHaveTextContent("Можно и просто продолжить");
  expect(document.querySelector(".vnac-strip-text")).toHaveTextContent("Кабели заняты");
  fireEvent.click(key);
  await waitFor(() => expect(said).toHaveBeenCalledExactlyOnceWith("s1", 41, "p7"));
  await waitFor(() => expect(repeat()).toHaveClass("primary"));
  expect(screen.queryByRole("button", { name: "Снято — к изделиям" })).toBeNull();
});

it("the phase of a check is repeated with the check the screen is in", async () => {
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ state: "ready", failure: null, error: null, can_retry: false }));
  const check = { id: "k1", version: 41, kind: "weekly" as const, status: "refused" as const, phases: [], result_text: null, refusal: null, started_at: FROM, finished_at: null };
  show(state({ checks: [check], failure: { ...UNSENT, name: "контрольная мера СИ.009", target: null, through: null, chain_token: null, capture: null, check_id: "k1" } }));
  fireEvent.click(await screen.findByRole("button", { name: "Повторить: контрольная мера СИ.009" }));
  await waitFor(() => expect(retry).toHaveBeenCalledExactlyOnceWith("s1", 41, { check_id: "k1" }));
});

it("a lost connection of a new reference curve is repeated in the new window: the key is closed and says where", async () => {
  const retry = vi.spyOn(vnaBenchApi, "retry");
  const check = { id: "k1", version: 41, kind: "weekly" as const, mode: "reference" as const, status: "refused" as const, phases: [], result_text: null, refusal: null, started_at: FROM, finished_at: null };
  show(state({ checks: [check], failure: { ...UNSENT, name: "контрольный переход ВО.004", target: null, through: null, chain_token: null, capture: null, check_id: "k1", mode: "reference" } }));
  const key = await screen.findByRole("button", { name: "Повторить: контрольный переход ВО.004" });
  expect(key).toBeDisabled();
  expect(key.closest("[role=alert]")).toHaveTextContent("Кривую снимают в новом окне — повторите там.");
  expect(key.closest("[role=alert]")).not.toHaveTextContent("выбрано другое");
  fireEvent.click(key);
  expect(retry).not.toHaveBeenCalled();
});

it("stopping a calibrated session names the calibration that will be erased; «Не прерывать» sends nothing", async () => {
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state(null));
  show(state());
  fireEvent.click(await screen.findByRole("button", { name: STOP }));
  const window_ = await screen.findByRole("dialog", { name: "Прервать сеанс?" });
  expect(window_).toHaveTextContent(`Калибровка ${formatServerClock(FROM)} (действует до ${formatServerClock(TILL)}) будет стёрта`);
  expect(window_).toHaveTextContent("прибор вернётся к настройкам, которые были до сеанса");
  fireEvent.click(within(window_).getByRole("button", { name: "Не прерывать" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(abort).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: STOP }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledExactlyOnceWith("s1", 41, true));   // подтверждение уходит серверу
});

it("stopping a slow command says that waiting keeps the calibration", async () => {
  const command = { label: "экран ERP на приборе", state: "running" as const, since: FROM };
  show(state({ state: "acquiring_dut", failure: null, can_retry: false, error: null, command }));
  fireEvent.click(await screen.findByRole("button", { name: "Прервать" }));
  const window_ = await screen.findByRole("dialog", { name: "Прервать сеанс?" });
  expect(window_).toHaveTextContent("Остановится «экран ERP на приборе» — результат не сохранится.");
  expect(window_).toHaveTextContent("Если прибор просто долго отвечает — подождите");
});

it("only the stop is left: it is the button of the banner, with what it does as its name", async () => {
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state(null));
  show(state({ can_retry: false, can_release_unrestored: true, failure: { text: `Шаг «возврат настроек оператора» не выполнен: копия потеряна.`, detail: null } }, false));
  const alert = await screen.findByRole("alert");
  expect(within(alert).getAllByRole("button").map((button) => button.textContent)).toEqual([STOP, "Закрыть без восстановления"]);
  expect(within(alert).getByRole("button", { name: STOP })).toHaveClass("danger");   // опасное действие — красное, как в меню
  expect(screen.getByText("Сеанс остановлен — его нужно прервать").closest(".vnac-strip")).toHaveAttribute("data-tone", "danger");
  expect(alert).not.toHaveTextContent("Подробности");
  // Большая кнопка ниже не зовёт к тому, в чём сервер откажет.
  expect(screen.getByRole("region", { name: "Действие" })).toHaveTextContent("Сначала прервите сеанс — кнопка вверху окна");
  for (const button of within(screen.getByRole("region", { name: "Действие" })).getAllByRole("button")) expect(button).toBeDisabled();
  fireEvent.click(within(alert).getByRole("button", { name: STOP }));
  const window_ = await screen.findByRole("dialog", { name: "Прервать сеанс?" });
  expect(window_).not.toHaveTextContent("Калибровка");
  fireEvent.click(within(window_).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", 41, false));
});

it("while the session opens or closes the step can only be repeated: nothing is said about going on", async () => {
  show(state({ failure: { ...UNSENT, go_on: false } }, false));
  const alert = await screen.findByRole("alert");
  expect(within(alert).getByRole("button", { name: "Повторить" })).toBeEnabled();
  expect(alert).not.toHaveTextContent("Можно и просто продолжить");
});

it("an item swept on the plain screen says why S2VNA shows no norm lines", async () => {
  const note = "ВАЦ не принял экран изделия — замер снят на простом экране без линий нормы; на результат ERP это не влияет";
  show(state({ state: "ready", can_retry: false, failure: null, error: null, screen_note: note }));
  expect(await screen.findByText(note)).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("a recalibration refused before it began: the reason stays on the screen, the session works on", async () => {
  show(state({ state: "ready", can_retry: false, failure: { text: "Шаг «подготовка калибровки» не выполнен: АКМ не подключён к USB ПК ВАЦ — подключите АКМ. Прежняя калибровка действует.", detail: null } }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("АКМ не подключён к USB");
  expect(within(alert).queryByRole("button")).not.toBeInTheDocument();
});

it("someone who may not run the session sees what happened and no buttons", async () => {
  show(state({ owned: false, can_recover: false }));
  const alert = await screen.findByText(/Команда не дошла до ВАЦ/);
  expect(alert).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Повторить" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: STOP })).not.toBeInTheDocument();
});

it("an answer of the server before 22.12.2026 is still shown, and its abort gets no field it would refuse", async () => {
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state(null));
  const old = session({ error: "ВАЦ: The operation has timed out." });
  delete old.failure;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue({ ...state(), session: old });
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("alert")).toHaveTextContent("ВАЦ не выполнил шаг. Нажмите «Повторить»");
  expect(screen.getByText("ВАЦ: The operation has timed out.").closest("details")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: STOP }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", 41, false));
});
