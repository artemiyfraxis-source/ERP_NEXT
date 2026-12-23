import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { fixtureChain, vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaStandLink } from "./vnaBenchApi";

/* Переход развернули в другой вкладке, а эта страница того не видела (#1624): сервер отказывает `stand_side_differs` и ничего не пишет.
   Прочитать состояние мало — план и сторона в запросе остались бы прежними, и каждое следующее нажатие получило бы тот же отказ.
   Сервер здесь — как настоящий: сверяет сторону из запроса и отметку плана со стендом. Данные выдуманные. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
afterEach(() => vi.restoreAllMocks());

const FACES = "3,5 мм розетка – 3,5 мм розетка";
const good = { faces: FACES.split(" – "), frequency_ok: true, frequency_text: "", resource_left: 212, resource_text: "", control_overdue: false, control_text: "", has_file: true, file_problem: "", file_text: "" };
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" } as VnaBenchTarget;
const si = { kind: "instrument", instrument_id: "x1", number: "СИ.050", name: "Переход", serial_number: null } as VnaBenchTarget;
const pair = { ...si, pair_with: "x2", pair_number: "СИ.051" } as VnaBenchTarget;
const said = (port: 1 | 2, stands: boolean, page: boolean) => `Переход СИ.077 на стенде стоит стороной ${side(port, stands)} к порту ${port}, а на странице — стороной ${side(port, page)}`;
const side = (port: 1 | 2, reversed: boolean) => (reversed ? 3 - port : port);
const refusal = (text: string) => ({ code: "stand_side_differs", message: `${text}: обновите страницу` });
const SHOWN = ". Проверьте, как стоит переход, и повторите";

/** Стенд с одним переходом СИ.077 на порту `port`; `turned` — развернули в другой вкладке (версия сеанса растёт). */
function bench(port: 1 | 2, extra: Partial<VnaBenchSession> = {}) {
  const now = { reversed: false as boolean | null, version: 3, session: extra, plan: {} as Partial<VnaBenchPlan>, link: {} as Partial<VnaStandLink> };
  const end = port === 1 ? "A" : "B", key = port === 1 ? "left" as const : "right" as const;
  const view = () => ({ reversed: now.reversed, side_to_port: now.reversed === null ? null : side(port, now.reversed), turnable: true });
  const state = (): VnaBenchState => ({
    device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "СИ.900", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null },
    calibration: { valid: true, calibrated_at: "2026-12-21T10:00:00+01:00", valid_until: "2026-12-21T14:00:00+01:00", reason: null, temperatures: null }, due: [],
    session: { id: "s1", version: now.version, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+01:00", operator: "Контролёр",
      steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [], ...now.session },
    stand: { source: "session", ports: [], stored: true, links: [1, 2].map((one) => ({ port: one, unused: null, links: one !== port ? [] : [{ instrument_id: "a7", number: "СИ.077", name: "Переход ADP1A", text: FACES,
      article: "ADP1A-35F-35F", serial_number: "TST-7", grn: "FRX.26.900077", source: "picked", set_at: null, confirmed: true, carried_over: false, status: good, f_max_ghz: 26.5, resource_used: 1,
      resource_limit: 500, control_due: null, problem: null, ...view(), ...now.link }] })) },
  }) as unknown as VnaBenchState;
  const named = (target: VnaBenchTarget) => target.kind === "instrument" ? fixtureChain(target[key])[0]?.reversed ?? null : null;
  /** Отказ плана сервер раскладывает по причинам и называет переход и порт каждой. */
  const explained = (one: { code: string; message: string }) => ({ ...one, problems: [{ code: one.code, port, instrument_id: "a7", text: one.message }] });
  const token = () => `[a7:${now.reversed}].слова`;
  const differs = (target: VnaBenchTarget | null, mark?: string | null) => {
    const page = target ? named(target) : null, planned = mark ? mark.startsWith("[a7:true]") : null;
    for (const one of [page, planned]) if (one !== null && now.reversed !== null && one !== now.reversed) return said(port, now.reversed, one);
    return "";
  };
  const check = (target: VnaBenchTarget | null, mark?: string | null) => { const text = differs(target, mark); if (text) throw new ApiError(text, 409, refusal(text)); };
  const plan = async (_id: string, target: VnaBenchTarget): Promise<VnaBenchPlan> => {
    const wrong = target.kind === "instrument" ? differs(target) : "";
    const chain = target.kind !== "instrument" || named(target) !== null || fixtureChain(target[key]).length ? [{ end, instrument_id: "a7", number: "СИ.077", name: "", characterized: !wrong,
      text: target.kind === "assembly" ? "a7.s2p" : FACES, reversed: now.reversed ?? false, side_to_port: side(port, now.reversed ?? false), turnable: true }] : [];   // план сторону говорит всегда, стенд — только названную
    return { screen_name: "Экран", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.01, connection_hint: "",
      refusal: wrong ? explained(refusal(wrong)) : null, chain_token: wrong ? null : token(), adapters: chain, adapter_choices: { port1: [], port2: [] },
      ...(target.kind === "instrument" && !target.pair_with && target.left === undefined && target.right === undefined ? { fixture_suggestion: { left: [], right: [], choices: { left: [], right: [] }, [key]: [{ instrument_id: "a7", reversed: now.reversed }] } } : {}),
      ...now.plan } as unknown as VnaBenchPlan;
  };
  const spies = {
    state: vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => state()),
    plan: vi.spyOn(vnaBenchApi, "plan").mockImplementation(plan),
    preview: vi.spyOn(vnaBenchApi, "preview").mockImplementation(async (_id, _version, target) => { check(target); return state(); }),
    measure: vi.spyOn(vnaBenchApi, "measure").mockImplementation(async (_id, _version, target, shown) => { check(target, shown?.chain_token); return state(); }),
    retry: vi.spyOn(vnaBenchApi, "retry").mockImplementation(async (_id, _version, chosen) => { check(chosen?.target ?? null, chosen?.chain_token); return state(); }),
  };
  const turned = (reversed = !now.reversed) => { now.reversed = reversed; now.version += 1;
    // Запись стенда закрывает потерянный шаг (`repository.leave`): сеанс снова готов, повторять нечего.
    now.session = { ...now.session, state: "ready", can_retry: false, failure: null };
  };
  return { now, spies, turned, state, key, explained };
}
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => new Promise(() => {}));
});
const key = (name: string) => screen.getByRole("button", { name });
async function choose(target: VnaBenchTarget) {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "изделие" } });
  fireEvent.click(key("Найти"));
}
const pressReady = async () => {
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  fireEvent.click(key("Измерить"));
};
const page = () => document.querySelector(".vna-bench") as HTMLElement;

it.each([["КБ", kb, 1], ["КБ", kb, 2], ["СИ", si, 1], ["СИ", si, 2]] as const)("%s, turned behind the page (port %3$s): the press is refused, the plan is read again, the reason stays, and only the next press measures", async (_name, target, port) => {
  const { spies, turned, key: end } = bench(port);
  render(<VnaBench canEdit />);
  await choose(target);
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  turned();
  const read = spies.plan.mock.calls.length;
  fireEvent.click(key("Измерить"));
  await waitFor(() => expect(spies.plan.mock.calls.length).toBeGreaterThan(read));
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  expect(page()).toHaveTextContent(`${said(port, true, false)}${SHOWN}`);
  expect(page()).not.toHaveTextContent("обновите страницу");
  expect(spies.measure).toHaveBeenCalledTimes(1);   // сам замер не начинается
  fireEvent.click(key("Измерить"));
  await waitFor(() => expect(spies.measure).toHaveBeenCalledTimes(2));
  await expect(spies.measure.mock.results[1].value).resolves.toBeTruthy();
  expect(spies.measure.mock.calls[1][3]).toMatchObject({ chain_token: "[a7:true].слова" });
  if (target.kind === "instrument") expect(spies.measure.mock.calls[1][2]).toMatchObject({ [end]: [{ instrument_id: "a7", reversed: true }] });
  else expect(spies.measure.mock.calls[1][2]).toMatchObject({ kind: "assembly", serial: "FRX.990К.КБ2.3" });
});

it.each([1, 2] as const)("a pair, turned behind the page on port %s: its side in the request is corrected by the stand", async (port) => {
  const { spies, turned, key: end } = bench(port);
  render(<VnaBench canEdit />);
  await choose(pair);
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить стенд" }));
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  turned();
  fireEvent.click(key("Измерить"));
  await waitFor(() => expect(spies.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ pair_with: "x2", [end]: [{ instrument_id: "a7", reversed: true }] })));
  await waitFor(() => expect(page()).toHaveTextContent("Подтвердить стенд"));   // развернул не он — за пару отвечает сначала человек
  expect(spies.measure).toHaveBeenCalledTimes(1);
});

it.each([[si, 1], [si, 2], [pair, 1], [pair, 2]] as const)("/plan refuses the side of the request: it is taken from the answer, the stand is read, the plan is asked once more (%#)", async (target, port) => {
  const { spies, turned, key: end } = bench(port);
  render(<VnaBench canEdit />);
  await waitFor(() => expect(spies.state).toHaveBeenCalled());
  await screen.findByLabelText("Скан этикетки или номер");
  if (target === pair) turned();   // страница открыта по прежнему стенду: сторону пары называет он
  else spies.plan.mockImplementationOnce(async (id, asked) => { const answer = await spies.plan.getMockImplementation()!(id, asked); turned(); return answer; });   // повернули между подбором и планом
  await choose(target);
  await waitFor(() => expect(spies.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ [end]: [{ instrument_id: "a7", reversed: true }] })));
  await waitFor(() => expect(page()).toHaveTextContent(`${said(port, true, false)}${SHOWN}`));
  await waitFor(() => expect(page()).toHaveTextContent(target === pair ? "Подтвердить стенд" : "Готов к замеру"));
  expect(spies.plan.mock.calls.length).toBeLessThan(6);
  const asked = spies.plan.mock.calls.length;
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(spies.plan).toHaveBeenCalledTimes(asked);   // не по кругу
  expect(spies.measure).not.toHaveBeenCalled();
});

it.each([1, 2] as const)("/preview refuses the side (port %s): the plan is read again and the screen goes out by the new side", async (port) => {
  const { spies, turned, key: end } = bench(port);
  render(<VnaBench canEdit />);
  spies.preview.mockImplementationOnce(async () => { turned(); const text = said(port, true, false); throw new ApiError(text, 409, refusal(text)); });
  await choose(si);
  await waitFor(() => expect(spies.preview).toHaveBeenCalledTimes(2));
  expect(spies.preview.mock.calls[0][2]).toMatchObject({ [end]: [{ instrument_id: "a7", reversed: false }] });
  expect(spies.preview.mock.calls[1][2]).toMatchObject({ [end]: [{ instrument_id: "a7", reversed: true }] });
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  expect(page()).toHaveTextContent(`${said(port, true, false)}${SHOWN}`);
});

it("/preview refuses again on the same stand: the reason is said, the plan is not read in a circle", async () => {
  const { spies } = bench(1);
  spies.preview.mockImplementation(async () => { const text = said(1, true, false); throw new ApiError(text, 409, refusal(text)); });
  render(<VnaBench canEdit />);
  await choose(si);
  await waitFor(() => expect(spies.preview).toHaveBeenCalledTimes(2));
  await new Promise((resolve) => setTimeout(resolve, 80));
  expect(spies.preview).toHaveBeenCalledTimes(2);
  expect(page()).toHaveTextContent(said(1, true, false));
});

const lost = (target: VnaBenchTarget, chain_token: string | null = null): Partial<VnaBenchSession> => ({ state: "recovery_required", can_retry: true,
  failure: { text: "Замер не выполнен. Нажмите «Повторить».", detail: null, go_on: true, name: "изделие А", target, through: "через СИ.077", chain_token } as unknown as VnaBenchSession["failure"] });

/** Потерянное изделие, каким его называет сервер: у СИ — со стороной перехода, у КБ переходы говорит только отметка цепочки. */
const lostThrough = (target: VnaBenchTarget, port: 1 | 2, reversed: boolean) => lost(target.kind === "instrument"
  ? { ...target, left: null, right: null, [port === 1 ? "left" : "right"]: [{ instrument_id: "a7", reversed }] } as VnaBenchTarget : target, `[a7:${reversed}].слова`);
const LOST = [["КБ", kb, 1], ["КБ", kb, 2], ["СИ", si, 1], ["СИ", si, 2]] as const;

it.each(LOST)("/retry of a %s refused for the side (port %3$s): the turn has closed the lost step — «Повторить» is gone, the plan is new, «Измерить» waits for the operator", async (_name, target, port) => {
  const { spies, turned, key: end } = bench(port, lostThrough(target, port, false));
  render(<VnaBench canEdit />);
  await waitFor(() => expect(key("Повторить: изделие А")).toBeEnabled());
  turned();
  fireEvent.click(key("Повторить: изделие А"));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Повторить: изделие А" })).not.toBeInTheDocument());
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  expect(page()).toHaveTextContent(`${said(port, true, false)}${SHOWN}`);
  expect(spies.retry).toHaveBeenCalledTimes(1);
  expect(spies.measure).not.toHaveBeenCalled();
  fireEvent.click(key("Измерить"));
  await waitFor(() => expect(spies.measure).toHaveBeenCalledTimes(1));
  expect(spies.measure.mock.calls[0][3]).toMatchObject({ chain_token: "[a7:true].слова" });
  if (target.kind === "instrument") expect(spies.measure.mock.calls[0][2]).toMatchObject({ [end]: [{ instrument_id: "a7", reversed: true }] });
});

it.each(LOST)("/retry of a %s (port %3$s): the other tab turned it, measured and lost the sweep too — the lost step stands the new way, and «Повторить» repeats that one", async (_name, target, port) => {
  const { now, spies, turned, key: end } = bench(port, lostThrough(target, port, false));
  render(<VnaBench canEdit />);
  await waitFor(() => expect(key("Повторить: изделие А")).toBeEnabled());
  turned();
  now.session = lostThrough(target, port, true);
  fireEvent.click(key("Повторить: изделие А"));
  await waitFor(() => expect(page()).toHaveTextContent(`${said(port, true, false)}${SHOWN}`));
  await waitFor(() => expect(key("Повторить: изделие А")).toBeEnabled());
  expect(spies.retry).toHaveBeenCalledTimes(1);
  fireEvent.click(key("Повторить: изделие А"));
  await waitFor(() => expect(spies.retry).toHaveBeenCalledTimes(2));
  await expect(spies.retry.mock.results[1].value).resolves.toBeTruthy();
  expect(spies.retry.mock.calls[1][2]).toMatchObject({ chain_token: "[a7:true].слова", target: target.kind === "instrument" ? { [end]: [{ instrument_id: "a7", reversed: true }] } : { serial: "FRX.990К.КБ2.3" } });
});

it("`not_mating` on «Измерить»: another adapter was put on the port in another tab — the plan of the КБ is read again and says it itself", async () => {
  const { now, spies, explained } = bench(1), text = "СИ.077 на стенде стоит стороной 1 (SMA розетка) к порту 1 — обычный SMA на прецизионный разъём не ставят";
  render(<VnaBench canEdit />);
  await choose(kb);
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  const read = spies.plan.mock.calls.length;
  now.plan = { refusal: explained({ code: "not_mating", message: text }), chain_token: null };
  spies.measure.mockRejectedValueOnce(new ApiError(text, 409, { code: "not_mating", message: text }));
  fireEvent.click(key("Измерить"));
  await waitFor(() => expect(spies.plan).toHaveBeenCalledTimes(read + 1));
  await waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent("Замер невозможен"));
  expect(key("Измерить")).toBeDisabled();
  expect(spies.measure).toHaveBeenCalledTimes(1);
});

it("«Вернуть автоподбор» here, the sweep through a hand chain is lost in another tab: the screen of the automatic one does not go out — the lost connection stays the one on the cables", async () => {
  const own = { kind: "adhoc", connector_a: "SMA-1", connector_b: "SMA-2", cable: "RG-174", length_mm: 1000, name: "Сборка", chain1: ["a7"], chain2: [] } as unknown as VnaBenchTarget;
  const { now, spies } = bench(1), auto = { ...own } as { chain1?: unknown; chain2?: unknown };
  delete auto.chain1; delete auto.chain2;
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [] } as never);
  const answer = spies.plan.getMockImplementation()!;
  spies.plan.mockImplementation(async (id, target) => ({ ...await answer(id, target), chain: { manual: target.kind === "adhoc" && target.chain1 != null, warnings: [], ports: [1, 2].map((port) => ({ port, side: port === 1 ? "left" : "right",
    end: port === 1 ? "A" : "B", manual: false, plane: "СИ.006", item: "сторона", add_options: [], adapters: [] })) } }) as unknown as VnaBenchPlan);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await choose(own);
    await waitFor(() => expect(spies.preview).toHaveBeenCalled());
    const back = await screen.findByRole("button", { name: "Вернуть автоподбор" });
    await waitFor(() => expect(back).toBeEnabled());
    spies.preview.mockClear();
    // Прибор занят другой вкладкой, пока план считается: экран автоподбора откладывается.
    let answered = () => {};
    spies.plan.mockImplementationOnce((id, target) => new Promise((resolve) => { const later = answer(id, target); answered = () => resolve(later); }));
    fireEvent.click(back);
    now.version += 1; now.session = { state: "acquiring_dut", command: { label: "развёртка", state: "running", since: "2026-12-21T12:00:00+01:00" } } as never;
    await vi.advanceTimersByTimeAsync(12000);
    await waitFor(() => expect(page()).toHaveTextContent("Выполняется"));
    answered();
    await vi.advanceTimersByTimeAsync(200);
    expect(spies.preview).not.toHaveBeenCalled();
    now.version += 1; now.session = lost(own, "[a7:false].слова");
    await vi.advanceTimersByTimeAsync(12000);
    await waitFor(() => expect(spies.plan).toHaveBeenLastCalledWith("s1", expect.objectContaining({ chain1: ["a7"] })));   // на схеме снова переходы потерянного
    await waitFor(() => expect(spies.preview).toHaveBeenCalled());
    await waitFor(() => expect(key("Повторить: изделие А")).toBeEnabled());
  } finally { vi.useRealTimers(); }
  expect(spies.preview.mock.calls.filter((call) => (call[2] as { chain1?: unknown }).chain1 == null)).toEqual([]);
});

it.each([1, 2] as const)("a КБ whose adapter was turned in another tab (port %s): the next reading of the stand plans it again, once", async (port) => {
  const { spies, turned } = bench(port);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await choose(kb);
    await waitFor(() => expect(key("Измерить")).toBeEnabled());
    const read = spies.plan.mock.calls.length;
    turned();
    await vi.advanceTimersByTimeAsync(40000);
    await waitFor(() => expect(spies.plan).toHaveBeenCalledTimes(read + 1));
    await vi.advanceTimersByTimeAsync(40000);
    expect(spies.plan).toHaveBeenCalledTimes(read + 1);
  } finally { vi.useRealTimers(); }
  await pressReady();
  await waitFor(() => expect(spies.measure).toHaveBeenCalledTimes(1));
  expect(spies.measure.mock.calls[0][3]).toMatchObject({ chain_token: "[a7:true].слова" });
});

it("the server keeps answering another side than the stand says: one extra reading, then the server decides", async () => {
  const { now, spies } = bench(1);
  now.plan = { adapters: [{ end: "A", instrument_id: "a7", number: "СИ.077", name: "Переход", text: FACES, characterized: true, reversed: true, side_to_port: 2, turnable: true }] };
  render(<VnaBench canEdit />);
  await choose(kb);
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  expect(spies.plan).toHaveBeenCalledTimes(2);
});

it("a КБ whose turned adapter does not go onto the port (`not_mating`): the adapter is red with its reason and can be turned back; no hole to fill is named", async () => {
  const { now, spies, explained } = bench(2);
  const text = "СИ.077 на стенде стоит стороной 1 (SMA розетка) к порту 2 (СИ.101, 3,5 мм вилка) — обычный SMA на прецизионный разъём не ставят: разверните переход и отметьте это на стенде";
  now.reversed = true;
  now.link = { text: "SMA розетка – 3,5 мм розетка", status: { ...good, faces: ["SMA розетка", "3,5 мм розетка"] } as VnaStandLink["status"] };
  now.plan = { refusal: explained({ code: "not_mating", message: text }), chain_token: null };
  const stand = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { now.reversed = false; now.version += 1; now.plan = {}; return vnaBenchApi.state(); });
  render(<VnaBench canEdit />);
  await choose(kb);
  await waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent("Замер невозможен"));
  expect(document.querySelectorAll(".frame[data-fault]")).toHaveLength(1);
  expect(page()).toHaveTextContent("обычный SMA на прецизионный разъём не ставят");
  expect(key("Измерить")).toBeDisabled();
  fireEvent.click(within(await screen.findByRole("group", { name: "Цепочка подключения" })).getByRole("button", { name: "Изменить СИ.077" }));
  // 3,5 мм – SMA одного рода: концы разные, но встаёт любым — слово сервера.
  fireEvent.click(await screen.findByRole("button", { name: "Развернуть" }));
  await waitFor(() => expect(stand).toHaveBeenCalledExactlyOnceWith("s1", 3, 2, [{ instrument_id: "a7", reversed: false, source: "picked" }]));
  await waitFor(() => expect(key("Измерить")).toBeEnabled());
  expect(spies.measure).not.toHaveBeenCalled();
});

it("a side nobody has said is not sent back: the stand is confirmed without it, and the server says it cannot be turned", async () => {
  const { now } = bench(1);
  now.reversed = null;
  now.link = { carried_over: true, confirmed: false, source: "carried-over", turnable: false };
  const stand = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { now.link = {}; return vnaBenchApi.state(); });
  render(<VnaBench canEdit />);
  fireEvent.click(within(await screen.findByRole("group", { name: "Цепочка подключения" })).getByRole("button", { name: "Изменить СИ.077" }));
  expect(screen.queryByRole("button", { name: "Развернуть" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Подтвердить СИ.077" }));
  await waitFor(() => expect(stand).toHaveBeenCalledExactlyOnceWith("s1", 3, 1, [{ instrument_id: "a7", source: "carried-over" }]));
});
