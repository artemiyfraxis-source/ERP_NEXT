import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WeeklyCheck, adapterHint } from "./VnaCheckWork";
import { deviationText, isOver } from "./VnaDeviations";
import { vnaBenchApi, type VnaBenchCheck, type VnaBenchCheckPhase, type VnaBenchDue, type VnaBenchSession, type VnaBenchState, type VnaWeeklyValues } from "./vnaBenchApi";
import { workingCheck } from "./vnaBenchWorkflow";
import type { VnaBenchControl, VnaReferenceCurve, VnaWaitingCurve } from "./vnaControlApi";

/* Формы — как отвечают `/state` (`vna_bench_checks._check_view`) и `/vna-bench/control` (`vna_control_api`). */

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const NONE: VnaWeeklyValues = { vswr_dev: null, vswr_limit: null, s21_dev_db: null, s21_limit_db: null };
const NEAR: VnaWeeklyValues = { vswr_dev: 0.0018, vswr_limit: 0.0156, s21_dev_db: 0.012, s21_limit_db: 0.1 };
const FAR: VnaWeeklyValues = { vswr_dev: 0.0261, vswr_limit: 0.0156, s21_dev_db: 0.012, s21_limit_db: 0.1 };
const LOSSY: VnaWeeklyValues = { ...NEAR, s21_dev_db: 0.148 };   // вышла одна передача
type Made = VnaWeeklyValues | "running" | null;
const out = (made: Made) => made !== null && made !== "running" && isOver(made);
const phase = (made: Made, no: number | null): VnaBenchCheckPhase => ({ key: "si009", label: "Контрольный переход ВО.004", torque: "0,56 Н·м", connection_no: no, connections_total: no && 3,
  result_text: null, status: made === null ? "pending" : made === "running" ? "running" : out(made) ? "failed" : "passed", ...(made === null || made === "running" ? NONE : made) });
const weekly = (extra: Partial<VnaBenchCheck>): VnaBenchCheck => ({ id: "w1", version: 5, kind: "weekly", status: "pending", result_text: null, refusal: null, started_at: "2026-12-23T12:00:00+01:00",
  finished_at: null, phases: [], number: "ВО.004", approved: null, limits_note: "Пределы предварительные — до сверки на стенде", ...extra });
const ended = (made: Made): Partial<VnaBenchCheck> => ({ status: out(made) ? "failed" : "passed", finished_at: "2026-12-23T12:06:00+01:00" });
const compare = (made: Made = null, extra: Partial<VnaBenchCheck> = {}) => weekly({ mode: "compare", phases: [phase(made, null)], ...(made && made !== "running" && ended(made)), ...extra });
const curveRun = (made: Made[], extra: Partial<VnaBenchCheck> = {}) => weekly({ kind: "reference", mode: "reference", phases: [0, 1, 2].map((index) => phase(made[index] ?? null, index + 1)),
  ...(made.some(out) ? ended(FAR) : made.length === 3 && !made.includes("running") && { ...ended(NEAR), approved: false }), ...extra });

const CURVE: VnaReferenceCurve = { ...NEAR, id: "k1", approved_at: "2026-12-16T14:00:00+01:00", approved_by: "Орлов", reason: "первая", measured_at: "2026-12-16T12:00:00+01:00", measured_by: "Петрова",
  ports: ["3,5 мм вилка, штырь (ВО.007)", "3,5 мм вилка, штырь (ВО.008)"], file: { id: "f1", name: "Эталонная кривая ВАЦ.s2p" } };
const WAITING: VnaWaitingCurve = { series: "w1", measured_at: "2026-12-23T12:06:00+01:00", measured_by: "Петрова", second: NEAR, third: NEAR, change: null, problem: "" };
const control = (extra: Partial<VnaBenchControl> = {}): VnaBenchControl => ({ instrument_id: "v1", applicable: true, limits_note: "Пределы предварительные — до сверки на стенде", curve: CURVE, waiting: null,
  adapter: { appointment: "a1", version: 1, id: "i4", number: "ВО.004", name: "Переход", serial_number: "N0A104", appointed_at: "2026-12-16T10:00:00+01:00", appointed_by: "Орлов", reason: "лучший", problems: [] },
  appoint: null, approve: null, history: [], compare_problem: "", reference_problem: "", ...extra });
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 7, status: "open", state: "ready", owned: true, started_at: "", operator: "ОТК", steps: [], command: null,
  items: [], checks: [], ...extra }) as VnaBenchSession;
const calibration = { valid: true, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
const due = (status: VnaBenchDue["status"], annulled = false): VnaBenchDue => ({ kind: "weekly", due_at: null, last_at: "2026-12-23T12:06:00+01:00", status, annulled });
const UNPROVEN = "Эталонную кривую снять нельзя: после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27";

function show(check: VnaBenchCheck, extra: Partial<Parameters<typeof WeeklyCheck>[0]> = {}) {
  cleanup();
  const start = vi.fn(), act = vi.fn(async (_key: string, operation: () => Promise<VnaBenchState>) => { await operation(); return true; });
  render(<WeeklyCheck check={check} session={session()} calibration={calibration} due={due("ok")} control={control()} fresh vna="СИ.002" canEdit busy={false} act={act} start={start} {...extra} />);
  return { start };
}
const block = (name: string) => screen.getByRole("region", { name });
const rows = () => within(screen.getByRole("table", { name: "Ход проверки" })).getAllByRole("row").slice(1).map((row) => [...row.children].map((cell) => cell.textContent?.replaceAll("\u00a0", " ")));
const keys = () => screen.queryAllByRole("button").map((button) => `${button.textContent}${button.className.includes("primary") ? "!" : ""}${(button as HTMLButtonElement).disabled ? " -" : ""}`);

it("the weekly check: which adapter, which side to which port, one key, and what it will be compared with", () => {
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue({} as VnaBenchState);
  show(compare());
  const now = block("Что подключить");
  expect(within(now).getByRole("heading", { name: "Контрольный переход ВО.004 между портами 1 и 2" })).toBeInTheDocument();
  expect(now).toHaveTextContent("Освободите оба порта и соедините их переходом, стороной с точкой к порту 1. Кабели не двигайте; корпус держите, крутите только гайку. Ключ: 0,56 Н·м.");
  expect(rows()).toEqual([["Переход с эталонной кривой от 16.12.2026", "", "", ""]]);
  expect(screen.getByText("Наибольшее отличие по полосе и предел в той же точке. Пределы предварительные — до сверки на стенде")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  expect(next).toHaveBeenCalledWith("s1", "w1", 5);
});

it("an adapter that is a link of the stand too is said so with every weekly check (14.7.2), and only then", () => {
  const said = "Переход ВО.004 служит и переходом стенда — применение совмещённое (СТО 14.7.2)";
  show(compare(null, { shared: true }));
  expect(screen.getByText(said)).toBeInTheDocument();
  show(compare(FAR, { shared: true }), { due: due("failed") });
  expect(screen.getByText(said)).toBeInTheDocument();
  for (const one of [compare(null, { shared: false }), compare(), curveRun([], { shared: true })]) {
    show(one);
    expect(screen.queryByText(/служит и переходом/)).toBeNull();
  }
});

it("a new curve: three connections, turned before the second and the third, each against what came before", () => {
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue({} as VnaBenchState);
  show(curveRun([NEAR, NEAR], { limits_note: "" }));
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  expect(next).toHaveBeenCalledWith("s1", "w1", 5, "reference");   // без этого сервер откажет: окно могло не попросить повернуть
  const now = block("Что подключить");
  expect(now).toHaveTextContent("Новая эталонная кривая, подключение 3 из 3");
  expect(now).toHaveTextContent("Отсоедините переход от обоих портов, поверните на 120° и подключите снова, стороной с точкой к порту 1. Ключ: 0,56 Н·м.");
  expect(rows()).toEqual([["Подключение 1", "0,0018 ≤ 0,0156", "0,012 ≤ 0,100", "снято"], ["Подключение 2 с первым", "0,0018 ≤ 0,0156", "0,012 ≤ 0,100", "в пределах"],
    ["Подключение 3 со средним первых двух", "", "", ""]]);
  expect(screen.getByRole("row", { name: /^Подключение 3/ })).toHaveAttribute("aria-current", "step");
  expect(screen.getByText("Наибольшее отличие по полосе и предел в той же точке")).toBeInTheDocument();   // оговорку сняли после сверки
  show(curveRun([{ ...NONE }]));
  expect(rows()[0]).toEqual(["Подключение 1", "", "", "снято"]);   // сравнивать не с чем
});

it("a curve that has begun may be begun again from where it is, once there is something to give up", () => {
  const { start } = show(curveRun([NEAR]));
  expect(keys()).toEqual(["Измерить!", "Начать заново…"]);
  fireEvent.click(screen.getByRole("button", { name: "Начать заново…" }));
  expect(start).toHaveBeenCalledWith("reference");
  show(curveRun([]));   // только начата: заново — то же самое
  expect(keys()).toEqual(["Измерить!"]);
  show(compare());
  expect(keys()).toEqual(["Измерить!"]);
  show(curveRun([NEAR]), { control: control({ reference_problem: "Эталонную кривую снять нельзя: ежемесячная проверка просрочена" }) });
  expect(keys()).toEqual(["Измерить!", "Начать заново… -"]);
  expect(screen.getByText("Эталонную кривую снять нельзя: ежемесячная проверка просрочена.")).toBeInTheDocument();
  show(curveRun([NEAR]), { canEdit: false });
  expect(keys()).toEqual([]);
});

it("while the screen is being set the adapter may already go on; during the sweep it may not be touched", () => {
  const busy = session({ command: { label: "Экран проверки", state: "running", since: "" } });
  show(compare(null, { status: "running" }), { session: busy });
  expect(screen.getByRole("status")).toHaveTextContent("Освободите оба порта");
  expect(keys()).toEqual(["Выполняется…! -"]);
  show(compare("running", { status: "running" }), { session: busy });
  expect(screen.getByRole("status")).toHaveTextContent("Идёт развёртка — не трогайте переход и кабели.");
});

it("a failed weekly check says what to do in order, and only with the measures passed after it offers a new curve", () => {
  const { start } = show(compare(FAR), { due: due("failed"), control: control({ reference_problem: UNPROVEN }) });
  const result = block("Итог проверки");
  expect(within(result).getByRole("heading", { name: "Проверка не пройдена" })).toBeInTheDocument();
  expect(result).toHaveTextContent("Замеры этим ВАЦ остановлены.");
  expect(result).toHaveTextContent("Почистите разъёмы перехода и стенда, проверьте кабели и затяжку, откалибруйте АКМ заново и повторите проверку. Не пройдёт и она — проведите ежемесячную, мерами 6650F27.");
  expect(result).toHaveTextContent("Неверна сама проверка — её аннулирует суперадминистратор: карточка ВАЦ → «Журнал проверок ВАЦ».");
  expect(rows()).toEqual([["Переход с эталонной кривой от 16.12.2026", "0,0261 > 0,0156", "0,012 ≤ 0,100", "больше предела"]]);
  expect(screen.getByRole("cell", { name: /^0,0261 >\s0,0156$/ })).toHaveClass("tone-danger");
  expect(screen.getByRole("cell", { name: /^0,012 ≤\s0,100$/ })).not.toHaveClass("tone-danger");
  expect(keys()).toEqual(["Провести проверку заново!"]);
  fireEvent.click(screen.getByRole("button", { name: "Провести проверку заново" }));
  expect(start).toHaveBeenLastCalledWith(undefined);

  const measured = show(compare(FAR), { due: due("failed") });   // меры 6650F27 после неё пройдены: сервер разрешает новую кривую
  expect(block("Итог проверки")).toHaveTextContent("Меры 6650F27 в норме — значит, изменился сам переход. Снимите новую эталонную кривую: замеры пойдут, когда её утвердит суперадминистратор.");
  expect(screen.queryByText(/Почистите|аннулирует/)).toBeNull();
  expect(keys()).toEqual(["Снять новую кривую!", "Провести проверку заново"]);
  fireEvent.click(screen.getByRole("button", { name: "Снять новую кривую" }));
  expect(measured.start).toHaveBeenLastCalledWith("reference");

  show(compare(FAR), { due: due("due", true) });   // аннулировали в карточке, пока окно открыто
  expect(block("Итог проверки")).toHaveTextContent("Результат аннулирован: замеры разрешены, но проверку нужно провести заново.");
  expect(screen.queryByText(/остановлены|Почистите|изменился/)).toBeNull();
  expect(keys()).toEqual(["Провести проверку заново!"]);
});

it("what was read of the adapter before the check says nothing of it: no new curve until the server has answered after it", () => {
  show(compare(FAR), { due: due("failed"), fresh: false });   // «можно снять» — ответ до непройденной проверки
  expect(block("Итог проверки")).toHaveTextContent("Почистите разъёмы перехода и стенда");
  expect(screen.queryByText(/изменился сам переход/)).toBeNull();
  expect(keys()).toEqual(["Провести проверку заново!"]);
});

it("the transmission alone out of its limit fails a check and a connection of a curve, and only it is red", () => {
  show(compare(LOSSY), { due: due("failed"), control: control({ reference_problem: UNPROVEN }) });
  expect(block("Итог проверки")).toHaveTextContent("Проверка не пройдена");
  expect(rows()).toEqual([["Переход с эталонной кривой от 16.12.2026", "0,0018 ≤ 0,0156", "0,148 > 0,100", "больше предела"]]);
  expect(screen.getByRole("cell", { name: /^0,148 >\s0,100$/ })).toHaveClass("tone-danger");
  expect(screen.getByRole("cell", { name: /^0,0018 ≤\s0,0156$/ })).not.toHaveClass("tone-danger");
  for (const made of [[NEAR, LOSSY], [NEAR, NEAR, LOSSY]]) {
    show(curveRun(made));
    expect(block("Итог проверки")).toHaveTextContent(`Подключение ${made.length} отличается от`);
    expect(rows()[made.length - 1].slice(2)).toEqual(["0,148 > 0,100", "больше предела"]);
  }
});

it("an adapter that seems to stand the other way round is turned first: not cleaning, not the measures, not a new curve", () => {
  const { start } = show(compare(FAR, { phases: [{ ...phase(FAR, null), reversed: true }] }), { due: due("failed") });
  expect(block("Итог проверки")).toHaveTextContent("Замеры этим ВАЦ остановлены.Похоже, переход стоит не той стороной, что при съёмке кривой. Переверните его — сторона с точкой к порту 1 — и проведите проверку заново.");
  expect(screen.queryByText(/Почистите|Меры 6650F27|аннулирует/)).toBeNull();
  expect(keys()).toEqual(["Провести проверку заново!"]);
  fireEvent.click(screen.getByRole("button", { name: "Провести проверку заново" }));
  expect(start).toHaveBeenLastCalledWith(undefined);
  show(compare(FAR, { phases: [{ ...phase(FAR, null), reversed: true }] }), { due: due("due", true) });
  expect(block("Итог проверки")).toHaveTextContent("Результат аннулирован");
  expect(screen.queryByText(/не той стороной/)).toBeNull();
  const run = curveRun([NEAR, FAR]);
  show({ ...run, phases: run.phases.map((one, index) => ({ ...one, reversed: index === 1 })) });
  expect(block("Итог проверки")).toHaveTextContent("Похоже, одно из подключений — другой стороной: сторона с точкой всегда к порту 1. Снимите кривую заново.");
  expect(screen.queryByText(/Почистите/)).toBeNull();
  expect(keys()).toEqual(["Снять заново!"]);
});

it("connections that disagree leave the old curve in force and are taken again", () => {
  const { start } = show(curveRun([NEAR, FAR]), { control: control() });
  const result = block("Итог проверки");
  expect(result).toHaveTextContent("Новая кривая не снята");
  expect(result).toHaveTextContent("Подключение 2 отличается от первого больше погрешности ВАЦ. Прежняя кривая действует.");
  expect(rows().map((row) => row[3])).toEqual(["снято", "больше предела", ""]);
  fireEvent.click(screen.getByRole("button", { name: "Снять заново" }));
  expect(start).toHaveBeenCalledWith("reference");
  show(curveRun([NEAR, NEAR, FAR]), { control: control({ curve: null, reference_problem: "ежемесячная проверка просрочена" }) });
  expect(block("Итог проверки")).toHaveTextContent("Подключение 3 отличается от среднего первых двух больше погрешности ВАЦ.");
  expect(screen.queryByText(/Прежняя кривая/)).toBeNull();
  expect(keys()).toEqual(["Снять заново! -"]);
  expect(screen.getByText("ежемесячная проверка просрочена.")).toHaveClass("tone-warn");
});

it("a measured curve waits: who approves it and where, and what holds until then", () => {
  show(curveRun([NEAR, NEAR, NEAR]), { control: control({ waiting: WAITING }) });
  const result = block("Итог проверки");
  expect(within(result).getByRole("heading", { name: "Кривая снята — ждёт утверждения" })).toBeInTheDocument();
  expect(result).toHaveTextContent("Утверждает суперадминистратор: карточка ВАЦ СИ.002, «Контрольный переход». До этого проверяют по прежней кривой.");
  expect(result).not.toHaveTextContent("Замеры пойдут");
  expect(within(result).getByRole("link", { name: "Открыть карточку ВАЦ" })).toHaveAttribute("href", `?section=references&tab=ob_measuring&si=${encodeURIComponent("СИ.002")}`);
  expect(keys()).toEqual([]);
  show(curveRun([NEAR, NEAR, NEAR]), { due: due("failed"), control: control({ curve: null, waiting: { ...WAITING, problem: "ежемесячная проверка ВАЦ мерами 6650F27 просрочена" } }) });
  expect(block("Итог проверки")).toHaveTextContent("До этого еженедельной проверки нет. Замеры пойдут после утверждения.");
  expect(screen.getByText("Утвердить сейчас нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена.")).toHaveClass("tone-warn");
  show(curveRun([NEAR, NEAR, NEAR]), { control: null });   // ещё не прочитано, есть ли прежняя кривая
  expect(block("Итог проверки")).toHaveTextContent("«Контрольный переход».");
  expect(screen.queryByText(/До этого/)).toBeNull();
  show(curveRun([NEAR, NEAR, NEAR]), { control: control({ waiting: { ...WAITING, series: "другая", problem: "просрочена" } }) });
  expect(screen.queryByText(/Утвердить сейчас нельзя/)).toBeNull();   // это о другой съёмке
});

it("a closed key says why: no calibration, an interruption, another step the instrument did not do", () => {
  const invalid = { calibration: { ...calibration, valid: false } };
  show(compare(), invalid);
  expect(screen.getByText("Калибровка недействительна. Закройте это окно и откалибруйте АКМ.")).toBeInTheDocument();
  expect(keys()).toEqual(["Измерить! -"]);
  show(curveRun([NEAR]), invalid);
  expect(screen.getByText("Калибровка недействительна. Закройте это окно и откалибруйте АКМ — кривую снимают заново, с первого подключения.")).toBeInTheDocument();
  show(compare(FAR), { ...invalid, due: due("failed") });
  expect(keys()).toEqual(["Снять новую кривую! -", "Провести проверку заново -"]);
  show(curveRun([NEAR], { status: "refused", refusal: { code: "stopped", message: "Прервано" } }));
  expect(block("Что подключить")).toHaveTextContent("Проверку прервали — её можно продолжить с этого шага.");
  expect(keys()).toEqual(["Измерить!", "Начать заново…"]);
  show(curveRun([NEAR], { status: "refused", refusal: { code: "refused", message: "Замер не снят: ВАЦ не выполнил шаг" } }));
  expect(screen.getByRole("alert")).toHaveTextContent("Замер не снят: ВАЦ не выполнил шаг");
  show(compare(FAR), { due: due("failed"), canEdit: false });
  expect(keys()).toEqual([]);
});

it("without the answer about the control adapter the window still works", () => {
  show(compare(FAR), { due: due("failed"), control: null });
  expect(block("Итог проверки")).toHaveTextContent("Почистите разъёмы перехода и стенда");
  expect(rows()[0][0]).toBe("Переход с эталонной кривой");
  expect(keys()).toEqual(["Провести проверку заново!"]);
});

it("the check to work with: a failed weekly one until the journal knows a passed one, a curve until it is approved", () => {
  const of = (checks: VnaBenchCheck[], due?: VnaBenchDue) => workingCheck(session({ checks }), due)?.id ?? null;
  const monthly = (status: VnaBenchCheck["status"]) => weekly({ id: "m1", kind: "monthly", status, finished_at: status === "refused" ? null : "x" });
  const failed = compare(FAR), waits = curveRun([NEAR, NEAR, NEAR], { id: "c1" });
  expect(of([failed], due("failed"))).toBe("w1");
  expect(of([failed])).toBe("w1");
  expect(of([failed], due("ok"))).toBeNull();
  expect(of([compare(NEAR)], due("ok"))).toBeNull();
  expect(of([failed, compare(NEAR, { id: "w2" })], due("failed"))).toBeNull();   // решает последняя такая
  expect(of([failed, monthly("passed")], due("failed"))).toBe("w1");   // после мер — новая кривая
  expect(of([failed, monthly("failed")], due("failed"))).toBe("m1");
  expect(of([monthly("refused"), failed], due("failed"))).toBe("w1");
  expect(of([waits])).toBe("c1");
  expect(of([waits, compare(NEAR)], due("ok"))).toBe("c1");
  expect(of([{ ...waits, approved: null }])).toBeNull();   // переход с тех пор сменили: ждать нечего
  expect(of([{ ...waits, approved: true }])).toBeNull();
  expect(of([curveRun([NEAR, FAR], { id: "c1" })])).toBe("c1");
  expect(of([curveRun([NEAR, FAR], { id: "c1" }), compare(NEAR)], due("ok"))).toBeNull();   // к съёмке не вернулись
  const left = { status: "refused" as const, refusal: { code: "stopped", message: "" } };
  expect(of([curveRun([NEAR], { id: "c1", ...left })])).toBe("c1");   // одно подключение уже снято
  expect(of([curveRun([], { id: "c1", ...left })])).toBeNull();
  expect(of([compare(null, left)])).toBeNull();
  expect(of([failed, curveRun(["running"], { id: "c1", status: "running" })], due("failed"))).toBe("c1");
});

it("a deviation next to its limit shows the digits that tell them apart", () => {
  expect(deviationText(0.0018, 0.0156, 4)).toBe("0,0018 ≤\u00a00,0156");
  expect(deviationText(0.1, 0.1, 3)).toBe("0,100 ≤\u00a00,100");
  expect(deviationText(0.1004, 0.1, 3)).toBe("0,10040 >\u00a00,10000");
  expect(deviationText(0.12, 0.1, 3)).toBe("0,120 >\u00a00,100");
  expect([deviationText(null, 0.1, 3), deviationText(undefined, undefined, 3)]).toEqual(["", ""]);
  expect(adapterHint({ ...phase(null, 1), torque: "порт 1 — 0,56 Н·м, порт 2 — 0,9 Н·м" })).toMatch(/Ключ:\u00a0порт 1 — 0,56\u00a0Н·м, порт 2 — 0,9\u00a0Н·м\.$/);
  expect(adapterHint({ ...phase(null, 1), torque: undefined })).toMatch(/крутите только гайку\.$/);
});
