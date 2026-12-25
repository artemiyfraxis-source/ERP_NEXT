import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchState, type VnaBenchTarget, type VnaPlanBefore, type VnaPortCables, type VnaPortCablesInput } from "./vnaBenchApi";

/* «Поменять кабели местами» (владелец 25.12.2026): что стоит на портах, со слов человека. Сервер — модель `/port-cables`: пара карточек по
   портам, версия, отказ при открытом сеансе. Данные выдуманные. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
const card = (number: string) => ({ instrument_id: number, number, name: "", text: /91[23]/.test(number) ? "3,5 мм вилка – 3,5 мм розетка" : "SMA вилка – N вилка", article: "", serial_number: `TST-${number.slice(-3)}`, grn: "" });
let stated: VnaPortCables, session: object | null;
const state = (): VnaBenchState => ({ device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null }, due: [], session,
  calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null },
  stand: { source: session ? "session" : "card", port_adapter_problem: null, ...(session ? {} : { port_cables: stated }), ports: [0, 1].map((index) => ({ port: index + 1, cables: [stated.cables[index]], permanent: stated.adapters ? [stated.adapters[index]] : [],
    port_adapter: stated.adapters && { ...stated.adapters[index], with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: null } })) } }) as unknown as VnaBenchState;
const SESSION = { id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-25T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [], cables: [] };
const si = { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null } as VnaBenchTarget;
let write: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  session = null;
  stated = { version: 0, stated_at: null, stated_by: null, problem: null, cables: [card("ВО.918"), card("ВО.919")], adapters: [card("ВО.912"), card("ВО.913")] };
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => state());
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as never);
  write = vi.spyOn(vnaBenchApi, "portCables").mockImplementation(async (input: VnaPortCablesInput) => {
    stated = { version: input.version + 1, stated_at: "2026-12-25T10:40:00+01:00", stated_by: "Петров И. С.", problem: null, choose: false, cables: input.cables.map(card), adapters: input.adapters && input.adapters.map(card) };
    return state(); });
});
afterEach(() => { vi.restoreAllMocks(); });
const note = () => document.querySelector(".vb-scheme .choice-note");
const onPorts = () => Array.from(document.querySelectorAll(".vb-scheme .c")).map((cell) => cell.textContent).filter((text) => /^TST/.test(text ?? ""));
const open = async (name = "Поменять кабели местами…") => { fireEvent.click(await screen.findByRole("button", { name })); return screen.findByRole("dialog", { name: "Кабели на портах ВАЦ" }); };
const rows = (window_: HTMLElement) => within(window_).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent));

it("nobody has said anything: the scheme says it goes by numbers; the window names all four cards, the adapters move with their cables", async () => {
  render(<VnaBench canEdit />);
  await waitFor(() => expect(note()).toHaveTextContent("Порты взяты по номерам кабелей"));
  const window_ = await open();
  expect(rows(window_)).toEqual([["1", "Кабель", "ВО.918, зав. № TST-918", "ВО.919, зав. № TST-919"], ["1", "Постоянный переход", "ВО.912, зав. № TST-912", "ВО.913, зав. № TST-913"],
    ["2", "Кабель", "ВО.919, зав. № TST-919", "ВО.918, зав. № TST-918"], ["2", "Постоянный переход", "ВО.913, зав. № TST-913", "ВО.912, зав. № TST-912"]]);
  expect(within(window_).getByRole("radio", { name: "переехали вместе с кабелями" })).toBeChecked();
  expect(window_).toHaveTextContent("Следующие замеры запишутся с этой расстановкой, прежние записи останутся как есть.");
  fireEvent.click(within(window_).getByRole("button", { name: "Поменять: ВО.919 на порту 1, ВО.918 на порту 2" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(write).toHaveBeenCalledExactlyOnceWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: ["ВО.913", "ВО.912"] });
  await waitFor(() => expect(note()).toHaveTextContent("Кабели указал Петров И. С., 25.12"));
  expect(onPorts()).toEqual(["TST-919", "TST-913", "TST-918", "TST-912"]);
  expect(document.querySelector(".vb-scheme svg")!.textContent).toMatch(/порт1порт2ВО\.919ВО\.913ВО\.918ВО\.912/);
});

it("the adapters stayed on their ports: only the cables change places", async () => {
  render(<VnaBench canEdit />);
  const window_ = await open();
  fireEvent.click(within(window_).getByRole("radio", { name: "остались на своих портах" }));
  expect(rows(window_).map((row) => row[3].slice(0, 6))).toEqual(["ВО.919", "ВО.912", "ВО.918", "ВО.913"]);
  fireEvent.click(within(window_).getByRole("button", { name: /^Поменять:/ }));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: ["ВО.912", "ВО.913"] }));
});

it("a VNA without permanent adapters: only the cables are asked about", async () => {
  stated.adapters = null;
  render(<VnaBench canEdit />);
  const window_ = await open();
  expect(within(window_).queryByRole("radio")).not.toBeInTheDocument();
  fireEvent.click(within(window_).getByRole("button", { name: /^Поменять:/ }));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: null }));
});

const REFUSED = "Закройте сеанс: кабели на портах меняют между сеансами";
const refusing = (code: string, message: string, then: () => void) => async () => { then(); throw new ApiError("x", 409, { code, message }); };
const line = () => document.querySelector(".vb-stand > .error-banner") ?? screen.queryAllByRole("alert").find((one) => one.closest(".vb-stand"));

it("a session has been opened meanwhile: the reason stands on the scheme, and the window does not come back when the session is closed", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
  write.mockImplementationOnce(refusing("session_open", REFUSED, () => { session = SESSION; }));
  const view = render(<VnaBench canEdit />);
  const window_ = await open(), key = within(window_).getByRole("button", { name: /^Поменять:/ });
  fireEvent.click(key); fireEvent.click(key);
  await screen.findByText("Нужна калибровка");   // стенд перечитан: сеанс и правда открыт
  expect(write).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(line()).toHaveTextContent(REFUSED);
  await vi.advanceTimersByTimeAsync(15_000);
  expect(line()).toHaveTextContent(REFUSED);   // стоит, пока сеанс открыт
  session = null;
  await vi.advanceTimersByTimeAsync(15_000);
  await screen.findByText("Сеанс не открыт");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await waitFor(() => expect(line() ?? null).toBeNull());
  expect(view.container.querySelector(".vb-scheme")).not.toBeNull();
  } finally { vi.useRealTimers(); }
});

it("another person opens a session while the window is open: it closes and does not come back by itself", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await open();
    session = SESSION;
    await vi.advanceTimersByTimeAsync(15_000);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    session = null;
    await vi.advanceTimersByTimeAsync(15_000);
    await screen.findByText("Сеанс не открыт");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  } finally { vi.useRealTimers(); }
});

it("no answer from the server: the window stays with what was chosen, and the same press may be repeated", async () => {
  write.mockRejectedValueOnce(new ApiError("Нет связи с сервером", 0));
  render(<VnaBench canEdit />);
  const window_ = await open();
  fireEvent.click(within(window_).getByRole("radio", { name: "остались на своих портах" }));
  fireEvent.click(within(window_).getByRole("button", { name: /^Поменять:/ }));
  expect(await within(window_).findByRole("alert")).toBeInTheDocument();
  fireEvent.click(within(window_).getByRole("button", { name: /^Поменять:/ }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(write).toHaveBeenLastCalledWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: ["ВО.912", "ВО.913"] });
});

const byAnother = () => { stated = { ...stated, version: 1, stated_by: "Иванов А. А.", stated_at: "2026-12-25T10:41:00+01:00", cables: [card("ВО.919"), card("ВО.918")], adapters: [card("ВО.913"), card("ВО.912")] }; };

it("another person has said the same while the window was open: a poll does not turn the window, and the press does not turn his ports back", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    write.mockImplementationOnce(refusing("cables_changed", "Расстановку уже изменил Иванов А. А. в 10:41 — проверьте схему", () => {}));
    render(<VnaBench canEdit />);
    const window_ = await open(), shown = rows(window_);
    byAnother();
    await vi.advanceTimersByTimeAsync(15_000);
    await waitFor(() => expect(note()).toHaveTextContent("Кабели указал Иванов А. А."));   // схема уже его
    expect(rows(window_)).toEqual(shown);
    fireEvent.click(within(window_).getByRole("button", { name: "Поменять: ВО.919 на порту 1, ВО.918 на порту 2" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(write).toHaveBeenCalledExactlyOnceWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: ["ВО.913", "ВО.912"] });
    expect(line()).toHaveTextContent("Расстановку уже изменил Иванов А. А. в 10:41 — проверьте схему");
    expect(onPorts()).toEqual(["TST-919", "TST-913", "TST-918", "TST-912"]);
    await open();   // открыли заново — уже от его расстановки, и слова об отказе ушли
    expect(line() ?? null).toBeNull();
  } finally { vi.useRealTimers(); }
});

const group = (window_: HTMLElement, name: string) => within(within(window_).getByRole("group", { name }));

it("the adapter of port 1 is worn and a new one has come: the window asks and offers every card that may be there", async () => {
  stated = { ...stated, version: 2, stated_by: "Петров И. С.", problem: "На порту 1 записан ВО.913, он больше не используется, — укажите заново, что стоит на портах", choose: true,
    adapters: [null, card("ВО.912")], eligible: { cables: [card("ВО.918"), card("ВО.919")], adapters: [card("ВО.912"), card("ВО.946")] } };
  render(<VnaBench canEdit />);
  await waitFor(() => expect(note()).toHaveTextContent("На порту 1 записан ВО.913, он больше не используется"));
  const window_ = await open("Указать кабели…"), first = group(window_, "Порт 1: постоянный переход"), second = group(window_, "Порт 2: постоянный переход");
  expect(first.getAllByRole("radio").map((one) => (one as HTMLInputElement).checked)).toEqual([false, false]);   // неизвестно — не угадываем
  expect(second.getByRole("radio", { name: /ВО\.912/ })).toBeChecked();
  expect(group(window_, "Порт 1: кабель").getByRole("radio", { name: "ВО.918, зав. № TST-918" })).toBeChecked();
  expect(within(window_).getByRole("button", { name: "Выберите, что на каждом порту" })).toBeDisabled();
  fireEvent.click(first.getByRole("radio", { name: "ВО.946, зав. № TST-946" }));
  fireEvent.click(within(window_).getByRole("button", { name: "Записать: ВО.918 на порту 1, ВО.919 на порту 2" }));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ version: 2, cables: ["ВО.918", "ВО.919"], adapters: ["ВО.946", "ВО.912"] }));
});

it("three cards for two ports: a card taken for one port leaves the other; what is already said is not written again", async () => {
  stated = { ...stated, version: 2, stated_by: "Петров И. С.", choose: true, eligible: { cables: [card("ВО.918"), card("ВО.919")], adapters: [card("ВО.912"), card("ВО.913"), card("ВО.946")] } };
  render(<VnaBench canEdit />);
  const window_ = await open("Указать кабели…"), one = group(window_, "Порт 1: постоянный переход"), two = group(window_, "Порт 2: постоянный переход");
  expect(within(window_).getByRole("button", { name: /^Записать:/ })).toBeDisabled();
  fireEvent.click(one.getByRole("radio", { name: /ВО\.913/ }));   // стоял на порту 2 — порты поменялись
  expect(two.getByRole("radio", { name: /ВО\.912/ })).toBeChecked();
  fireEvent.click(two.getByRole("radio", { name: /ВО\.946/ }));
  expect(one.getByRole("radio", { name: /ВО\.913/ })).toBeChecked();
  fireEvent.click(group(window_, "Порт 1: кабель").getByRole("radio", { name: /ВО\.919/ }));
  fireEvent.click(within(window_).getByRole("button", { name: "Записать: ВО.919 на порту 1, ВО.918 на порту 2" }));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ version: 2, cables: ["ВО.919", "ВО.918"], adapters: ["ВО.913", "ВО.946"] }));
});

it("one permanent adapter left in use: only the cables are asked about, and the window says where its port is chosen", async () => {
  stated = { ...stated, adapters: null, eligible: { cables: [card("ВО.918"), card("ВО.919")], adapters: [card("ВО.912")] } };
  render(<VnaBench canEdit />);
  const window_ = await open();
  expect(window_).toHaveTextContent("Постоянный переход в работе один — ВО.912.");
  fireEvent.click(within(window_).getByRole("button", { name: /^Поменять:/ }));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ version: 0, cables: ["ВО.919", "ВО.918"], adapters: null }));
});

it("a session is opened with the version of the ports on the screen; changed meanwhile — the server's words, and the scheme is read again", async () => {
  const opened = vi.spyOn(vnaBenchApi, "startSession").mockImplementationOnce(refusing("cables_changed", "Расстановку кабелей изменили — проверьте схему", byAnother));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  await screen.findByText("Расстановку кабелей изменили — проверьте схему");
  await waitFor(() => expect(onPorts()).toEqual(["TST-919", "TST-913", "TST-918", "TST-912"]));
  expect(opened).toHaveBeenCalledExactlyOnceWith({ cables_version: 0 });
  opened.mockImplementation(async () => { session = SESSION; return state(); });
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(opened).toHaveBeenLastCalledWith({ cables_version: 1 }));
});

it("a viewer sees where the order comes from and has no key; in an open session and with an old server there is neither", async () => {
  const { unmount } = render(<VnaBench canEdit={false} />);
  await waitFor(() => expect(note()).toHaveTextContent("Порты взяты по номерам кабелей"));
  expect(screen.queryByRole("button", { name: /кабели/i })).not.toBeInTheDocument();
  unmount();
  session = SESSION;
  const opened = render(<VnaBench canEdit />);
  await screen.findByText("Нужна калибровка");
  expect(screen.queryByRole("button", { name: /Поменять кабели/ })).not.toBeInTheDocument();
  opened.unmount();
  session = null;
  vi.mocked(vnaBenchApi.state).mockImplementation(async () => { const { port_cables: _none, ...stand } = state().stand!; return { ...state(), stand } as VnaBenchState; });
  render(<VnaBench canEdit />);
  await screen.findByText("Сеанс не открыт");
  expect(note()).toBeNull();
});

it.each(["one's own", "another person's"])("an item is on the scheme: after %s statement its plan is asked for the new ports; what was chosen for it is reset, and the scheme says so", async (whose) => {
  if (whose !== "one's own") vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
  const FF = "3,5 мм розетка – 3,5 мм розетка", choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: FF, article: "", serial_number: "", grn: "", reversed: false, measured: true });
  const offer = { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [choice("a4", "ВО.914"), choice("a6", "ВО.946")], right: [] } };
  const before = vi.spyOn(vnaBenchApi, "planBefore").mockImplementation(async (_opens, target) => { const id = (target as { left?: { instrument_id: string }[] }).left?.[0]?.instrument_id;
    return { screen_name: "", band_mhz: [1, 18000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.1, norm_source: "", uncertainty: null, connection_hint: "", refusal: null, target_refusal: null, fixture_suggestion: offer,
      adapters: id ? [{ ...choice(id, id === "a6" ? "ВО.946" : "ВО.914"), end: "A", characterized: true, corrected: true, side_to_port: 1 }] : [] } as unknown as VnaPlanBefore; });
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "ВО.950" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  fireEvent.click(await screen.findByRole("button", { name: "Другой вместо ВО.914" }));
  fireEvent.click(await screen.findByRole("button", { name: "Поставить ВО.946" }));
  await screen.findByRole("button", { name: "Другой вместо ВО.946" });
  const asked = before.mock.calls.length;
  if (whose === "one's own") fireEvent.click(within(await open()).getByRole("button", { name: /^Поменять:/ }));
  else { byAnother(); await vi.advanceTimersByTimeAsync(15_000); }
  await screen.findByText("Выбор сброшен: ВО.946 на порту 1 — кабели на портах другие, переходы подобраны заново");
  await screen.findByRole("button", { name: "Другой вместо ВО.914" });
  expect(before.mock.calls.length).toBeGreaterThan(asked);
  } finally { vi.useRealTimers(); }
});
