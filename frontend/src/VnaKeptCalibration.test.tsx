import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { sessionLosses } from "./QcVnaPanel";
import { VnaBench } from "./VnaBench";
import { keptLine, notContinuedLine } from "./VnaKeptCalibration";
import { formatServerClock } from "./serverTime";
import { vnaBenchApi, type VnaBenchCalibration, type VnaBenchSession, type VnaBenchState } from "./vnaBenchApi";

/* Калибровка живёт весь свой срок (владелец, 22.12.2026: «так надо чтобы калибровка сохранялась, а не затиралась»). Формы — ответ
   сервера `_calibration` с `kept`, `continued`, `not_continued`; без них (выключено, старый сервер) экран прежний. */

const FROM = "2026-12-22T09:33:30+01:00", TILL = "2026-12-22T13:33:30+01:00";
const VALID: VnaBenchCalibration = { valid: true, calibrated_at: FROM, valid_until: TILL, reason: null, temperatures: null };
const NONE: VnaBenchCalibration = { valid: false, calibrated_at: null, valid_until: null, reason: "Нет действующей калибровки — выполните калибровку АКМ", temperatures: null };
const KEPT = { calibrated_at: FROM, valid_until: TILL };
const CONTINUED: VnaBenchCalibration = { ...VALID, kept: KEPT, continued: { session_id: "s0", operator: "Петров И. С." } };
const STOP = "Прервать сеанс и вернуть прибор в состояние до сеанса";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => { vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] }); });

const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 5, status: "open", state: "ready", owned: true, can_recover: true, error: null, failure: null, can_retry: false,
  started_at: "2026-12-22T10:20:00+01:00", operator: "Контролёр", command: null, items: [], checks: [],
  steps: [{ key: "calibration", status: "passed", result_text: "продолжена из прошлого сеанса", refusal: null, finished_at: null }], ...extra,
});
const state = (calibration: VnaBenchCalibration, extra: Partial<VnaBenchSession> = {}): VnaBenchState => ({
  device: { pc_name: "ОТК", agent_online: true, agent_version: "2.17.0", instrument_number: "СИ.002", instrument_id: "si-002", model: "Planar S50180",
    serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration, due: [], session: session(extra),
});
const show = (value: VnaBenchState) => { vi.spyOn(vnaBenchApi, "state").mockResolvedValue(value); render(<VnaBench canEdit />); };
const action = () => screen.getByRole("region", { name: "Действие" });

it("a continued calibration: ready at once, where it comes from, when to calibrate anew — and no question", async () => {
  show(state(CONTINUED));
  const note = await screen.findByRole("note");
  expect(note).toHaveTextContent("Калибровка продолжена из прошлого сеанса (Петров И. С.) — АКМ подключать не нужно.");
  expect(note).toHaveTextContent("Снимали кабель или переход порта — калибруйте заново.");
  expect(within(note).getByRole("button", { name: "Откалибровать заново" })).toHaveClass("secondary");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByText("Стенд готов — сканируйте изделие или выберите, что меряем")).toBeInTheDocument();
});

it("«Откалибровать заново» asks for the ACM as any calibration does; the old one stays until it is pressed", async () => {
  const run = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(state({ ...VALID, kept: KEPT }));
  show(state(CONTINUED));
  fireEvent.click(await screen.findByRole("button", { name: "Откалибровать заново" }));
  expect(screen.queryByRole("note")).not.toBeInTheDocument();
  expect(action()).toHaveTextContent(`Калибровка ${formatServerClock(FROM)} действует до ${formatServerClock(TILL)} — новая её заменит.`);
  expect(screen.getByText(/^Новая калибровка АКМ/)).toBeInTheDocument();
  expect(screen.queryByText(/недействительна|Нужна калибровка/)).not.toBeInTheDocument();
  expect(within(action()).getByRole("button", { name: "Откалибровать АКМ" })).toBeDisabled();
  fireEvent.click(within(action()).getByRole("button", { name: "Оставить прежнюю" }));   // передумал — ничего не ушло
  expect(await screen.findByRole("note")).toBeInTheDocument();
  expect(run).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать заново" }));
  const cleaned = () => screen.getByLabelText("Разъёмы осмотрены и почищены");
  fireEvent.click(cleaned());
  expect(cleaned()).toBeChecked();
  fireEvent.click(within(action()).getByRole("button", { name: "Оставить прежнюю" }));
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать заново" }));
  expect(cleaned()).not.toBeChecked();   // на каждую калибровку — своя
  expect(screen.queryByText(/Вид на ВАЦ/)).not.toBeInTheDocument();
  fireEvent.click(cleaned());
  fireEvent.click(within(action()).getByRole("button", { name: "Откалибровать АКМ" }));
  await waitFor(() => expect(run).toHaveBeenCalledExactlyOnceWith("s1", 5, "calibration"));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Оставить прежнюю" })).not.toBeInTheDocument());
  expect(screen.queryByRole("note")).not.toBeInTheDocument();   // теперь калибровка своя
});

it("the stop of a session with a kept calibration loses nothing and says so", async () => {
  const running = { label: "развёртка", state: "running" as const, since: FROM };
  show(state(CONTINUED, { state: "acquiring_dut", command: running }));
  fireEvent.click(await screen.findByRole("button", { name: STOP }));
  const window_ = await screen.findByRole("dialog", { name: "Прервать сеанс?" });
  expect(window_).toHaveTextContent("Сеанс закроется, прибор вернётся к настройкам, которые были до сеанса.");
  expect(window_).toHaveTextContent(`Калибровка ${formatServerClock(FROM)} сохранится до ${formatServerClock(TILL)}.`);
  expect(window_).not.toHaveTextContent("стёрта");
  expect(window_).not.toHaveTextContent("подождите");
});

it("closing the session names what stays; without a kept calibration the question is the old one", async () => {
  const asked = vi.spyOn(window, "confirm").mockReturnValue(false);
  const { unmount } = (() => { vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state(CONTINUED)); return render(<VnaBench canEdit />); })();
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс" }));
  expect(asked).toHaveBeenLastCalledWith(`Закрыть сеанс? Калибровка ${formatServerClock(FROM)} сохранится до ${formatServerClock(TILL)}. Следующий сеанс продолжит её без АКМ.`);
  unmount();
  show(state(VALID));
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс" }));
  expect(asked).toHaveBeenLastCalledWith("Закрыть сеанс? Калибровка и шаги текущего сеанса будут сброшены.");
  expect(screen.queryByRole("note")).not.toBeInTheDocument();
});

it("a calibration that does not fit: the reason in one line beside the button of a new one", async () => {
  show(state({ ...NONE, not_continued: { calibrated_at: FROM, reason: "с тех пор сменили кабель или постоянный переход порта" } },
    { steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] }));
  expect(await screen.findByText("Нужна калибровка АКМ", { exact: false })).toBeInTheDocument();
  expect(action()).toHaveTextContent(`Калибровка ${formatServerClock(FROM)} не продолжена: с тех пор сменили кабель или постоянный переход порта.`);
  expect(within(action()).getByRole("button", { name: "Откалибровать АКМ" })).toBeInTheDocument();
});

it("a session that could not go on asks to clean the connectors anew: the tick of the calibration before is spent", async () => {
  const uncalibrated = { steps: [{ key: "calibration" as const, status: "pending" as const, result_text: null, refusal: null, finished_at: null }] };
  const cleaned = () => screen.getByLabelText("Разъёмы осмотрены и почищены");
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.spyOn(vnaBenchApi, "close").mockResolvedValue({ ...state(NONE), session: null });
  vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state(
    { ...NONE, not_continued: { calibrated_at: FROM, reason: "с тех пор сменили кабель или постоянный переход порта" } }, { id: "s2", ...uncalibrated }));
  show(state(NONE, uncalibrated));
  fireEvent.click(await screen.findByLabelText("Разъёмы осмотрены и почищены"));
  expect(cleaned()).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(action()).toHaveTextContent("не продолжена"));
  expect(cleaned()).not.toBeChecked();
  fireEvent.click(cleaned());   // дальше галочка держится
  expect(cleaned()).toBeChecked();
});

it("a new calibration asked for in one session is not asked for in the next", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.spyOn(vnaBenchApi, "close").mockResolvedValue({ ...state(NONE), session: null });
  vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state(CONTINUED, { id: "s2" }));
  show(state(CONTINUED));
  fireEvent.click(await screen.findByRole("button", { name: "Откалибровать заново" }));
  expect(screen.getByRole("button", { name: "Оставить прежнюю" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  expect(await screen.findByRole("note")).toHaveTextContent("Калибровка продолжена из прошлого сеанса");
  expect(screen.queryByRole("button", { name: "Оставить прежнюю" })).not.toBeInTheDocument();
});

it("the words of the reason fit the sentence", () => {
  const said = (reason: string) => notContinuedLine({ ...NONE, not_continued: { calibrated_at: FROM, reason } });
  expect(said("Температура ВАЦ ушла от калибровочной больше чем на 1 °C")).toMatch(/не продолжена: температура ВАЦ ушла/);
  expect(said("ВАЦ не готов")).toMatch(/не продолжена: ВАЦ не готов\.$/);
  expect(notContinuedLine(NONE)).toBe("");
  expect(keptLine(VALID)).toBe("");
});

it("the ОТК card does not list a kept calibration among what closing loses", () => {
  expect(sessionLosses(state(CONTINUED), session())).toEqual([]);
  expect(sessionLosses(state(VALID), session())).toHaveLength(1);
  expect(sessionLosses(state(CONTINUED), session({ checks: [{ kind: "weekly" }] as never }))).toEqual(["еженедельная проверка ВАЦ"]);
});
