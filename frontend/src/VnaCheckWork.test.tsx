import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MonthlyCheck, canLeave, connectHint, leaveWords } from "./VnaCheckWork";
import { vnaBenchApi, type VnaBenchCheck, type VnaBenchCheckPhase, type VnaBenchDue, type VnaBenchSession, type VnaBenchState } from "./vnaBenchApi";
import { checkPieces, piecesOut, workingCheck } from "./vnaBenchWorkflow";

/* Формы — как отвечает `/state` (`vna_bench_checks._check_view`): на обоих портах вилка, все меры — розетки. */

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const PIECES: [string, string, string][] = [["open_p1", "ХХ розетка", "6650F27-KF"], ["short_p1", "КЗ розетка", "6650F27-DF"], ["load_p1", "СН розетка", "6650F27-LF"],
  ["open_p2", "ХХ розетка", "6650F27-KF"], ["short_p2", "КЗ розетка", "6650F27-DF"], ["load_p2", "СН розетка", "6650F27-LF"], ["thru", "Перемычка розетка – розетка", "MA6666B-11"]];
type Series = (number | null)[];
/** Все подключения: сколько допуска заняло каждое; `null` — ещё не снято. `again` — повтор ставится сразу после первой серии. */
function phases(done: Record<string, Series>, again: Record<string, Series> = {}): VnaBenchCheckPhase[] {
  const series = (key: string, piece: string, mark: string, shares: Series, repeated: boolean): VnaBenchCheckPhase[] => shares.map((share, index) => ({
    key, label: `${piece}, ${mark}, ${key === "thru" ? "между портами" : `порт ${key.at(-1)}`}${repeated ? " — повтор" : ""}`, piece, mark, torque: "0,9 Н·м", again: repeated,
    status: share === null ? "pending" : share > 1 ? "failed" : "passed", connection_no: index + 1, connections_total: 3, result_text: share === null ? null : "Δ отражения …",
    share, worst: share === null ? null : { share: Math.max(...shares.slice(0, index + 1).map(Number)), text: share > 1 ? "Δ отражения 0,524 > 0,4 дБ" : "Δ отражения 0,168 ≤ 0,4 дБ" } }));
  return PIECES.flatMap(([key, piece, mark]) => [...series(key, piece, mark, done[key] ?? [null, null, null], false),
    ...(again[key] ? series(key, piece, mark, again[key], true) : [])]);
}
const GOOD: Series = [0.39, 0.33, 0.42], BAD: Series = [1.23, 1.27, 1.31];
const every = (out: Record<string, Series> = {}) => ({ ...Object.fromEntries(PIECES.map(([key]) => [key, GOOD])), ...out });
const check = (extra: Partial<VnaBenchCheck> = {}): VnaBenchCheck => ({ id: "c1", version: 7, kind: "monthly", status: "pending", phases: phases({}), result_text: null, refusal: null,
  started_at: "2026-12-23T10:00:00+01:00", finished_at: null, can_repeat: null, repeated: null, ...extra });
const failed = (extra: Partial<VnaBenchCheck> = {}) => check({ status: "failed", finished_at: "2026-12-23T10:20:00+01:00", ...extra });
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 7, status: "open", state: "ready", owned: true, started_at: "", operator: "ОТК", steps: [], command: null,
  items: [], checks: [], ...extra }) as VnaBenchSession;
const calibration = { valid: true, calibrated_at: null, valid_until: null, reason: null, temperatures: null };
const stops: VnaBenchDue = { kind: "monthly", due_at: null, last_at: "2026-12-23T10:20:00+01:00", status: "failed" };
const repeatOf = (measure: string, label: string, places = [measure]) => ({ measure, places, label });

function show(one: VnaBenchCheck, extra: Partial<Parameters<typeof MonthlyCheck>[0]> = {}) {
  const startAnew = vi.fn();
  const act = vi.fn(async (_key: string, operation: () => Promise<VnaBenchState>) => { await operation(); return true; });
  render(<MonthlyCheck check={one} session={session()} calibration={calibration} canEdit busy={false} act={act} startAnew={startAnew} {...extra} />);
  return { startAnew, act };
}
const row = (name: RegExp) => screen.getByRole("rowheader", { name }).closest("tr")!;
const cells = (name: RegExp) => within(row(name)).getAllByRole("cell").map((cell) => cell.textContent);

it("says what goes where now, by the mark on the piece, and one key measures it", () => {
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue({} as VnaBenchState);
  show(check({ phases: phases({ open_p1: GOOD, short_p1: [0.28, null, null] }) }));
  const now = screen.getByRole("region", { name: "Что подключить" });
  expect(within(now).getByText("Шаг 5 из 21")).toBeInTheDocument();
  expect(within(now).getByRole("heading", { name: "КЗ розетка на порт 1" })).toBeInTheDocument();
  expect(now).toHaveTextContent("6650F27-DF, подключение 2 из 3");
  expect(now).toHaveTextContent("Отключите меру, поверните на 120° и подключите снова. Ключ: 0,9 Н·м.");
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  expect(next).toHaveBeenCalledWith("s1", "c1", 7);
  expect(screen.queryByRole("button", { name: /Повторить меру/ })).toBeNull();
});

it("says that the limits are preliminary as long as the server does", () => {
  show(check({ limits_note: "Пределы предварительные — до сверки на стенде" }));
  expect(screen.getByText("Доля допуска по подключениям, не больше 1. Пределы предварительные — до сверки на стенде")).toBeInTheDocument();
  cleanup();
  show(check({ limits_note: "" }));   // сверили: оговорки больше нет; прежний сервер её не присылает
  expect(screen.getByText("Доля допуска по подключениям, не больше 1")).toBeInTheDocument();
  cleanup();
  show(check());
  expect(screen.getByText("Доля допуска по подключениям, не больше 1")).toBeInTheDocument();
});

it("lists the check by piece: the share of the tolerance of each connection, the worst with its limit, then the steps to come", () => {
  show(check({ phases: phases({ open_p1: GOOD, short_p1: BAD, load_p1: [0.36, null, null] }) }));
  expect(screen.getAllByRole("rowheader")).toHaveLength(7);
  expect(cells(/^ХХ розетка 6650F27-KF, порт 1$/)).toEqual(["порт 1", "0,39", "0,33", "0,42", "Δ отражения 0,168 ≤ 0,4 дБ", "в допуске"]);
  expect(cells(/^КЗ розетка 6650F27-DF, порт 1$/)).toEqual(["порт 1", "1,23", "1,27", "1,31", "Δ отражения 0,524 > 0,4 дБ", "вне допуска"]);
  expect(within(row(/^КЗ розетка 6650F27-DF, порт 1$/)).getByText("1,31")).toHaveClass("tone-danger");
  expect(cells(/^СН розетка 6650F27-LF, порт 1$/)).toEqual(["порт 1", "0,36", "8", "9", "Δ отражения 0,168 ≤ 0,4 дБ", ""]);   // ещё не вердикт
  expect(within(row(/^СН розетка 6650F27-LF, порт 1$/)).getByText("8").closest("td")).toHaveAttribute("aria-current", "step");
  expect(cells(/^Перемычка/)).toEqual(["между портами", "19", "20", "21", "", ""]);
});

it("one bad connection puts the piece out, and only that connection is red: the third one carries the verdict of all three", () => {
  const series = phases({ open_p1: [1.23, 0.36, 0.4] }).map((phase) => phase.key === "open_p1" && phase.connection_no === 3 ? { ...phase, status: "failed" as const } : phase);
  show(check({ phases: series }));
  expect(cells(/^ХХ розетка 6650F27-KF, порт 1$/).slice(1)).toEqual(["1,23", "0,36", "0,40", "Δ отражения 0,168 ≤ 0,4 дБ", "вне допуска"]);
  const red = ["1,23", "0,36", "0,40"].map((text) => within(row(/^ХХ розетка 6650F27-KF, порт 1$/)).getByText(text).className);
  expect(red).toEqual(["tone-danger", "", ""]);
});

it("a piece out in the middle of the check is repeated with a reason, now or at the end; the key «Измерить» waits for the answer", () => {
  const repeat = vi.spyOn(vnaBenchApi, "repeatMeasure").mockResolvedValue({} as VnaBenchState);
  show(check({ phases: phases({ open_p1: GOOD, short_p1: BAD }), can_repeat: repeatOf("short_p1", "КЗ розетка, 6650F27-DF, порт 1") }));
  expect(screen.getByText(/^Вне допуска:/)).toHaveTextContent("Вне допуска: КЗ розетка, 6650F27-DF, порт 1.");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Повторить меру…" }));
  const form = screen.getByRole("form", { name: "Повтор меры" });
  expect(screen.queryByRole("button", { name: "Измерить" })).toBeNull();
  expect(within(form).getByRole("button", { name: "Повторить меру" })).toBeDisabled();
  expect(within(form).getAllByRole("button").map((button) => button.textContent)).toEqual(["Затяжка", "Загрязнение", "Не та мера", "Повторить меру", "Отмена"]);
  fireEvent.click(within(form).getByRole("button", { name: "Отмена" }));
  expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Повторить меру…" }));
  fireEvent.click(screen.getByRole("button", { name: "Не та мера" }));
  fireEvent.click(screen.getByRole("button", { name: "Повторить меру" }));
  expect(repeat).toHaveBeenCalledWith("s1", "c1", 7, "short_p1", "Подключена не та мера");
});

it("a failed check names the piece, says that the VNA is stopped and offers the repeat first", () => {
  const label = "СН розетка, 6650F27-LF, порты 1 и 2";
  const { startAnew } = show(failed({ phases: phases(every({ load_p1: BAD, load_p2: BAD })), can_repeat: repeatOf("load_p1", label, ["load_p1", "load_p2"]) }), { due: stops });
  const result = screen.getByRole("region", { name: "Итог проверки" });
  expect(result).toHaveTextContent(`Вне допуска: ${label}.`);   // одна мера на двух портах — одна
  expect(within(result).getByText("Замеры этим ВАЦ остановлены.")).toBeInTheDocument();
  expect(result).toHaveTextContent("Повторите её: три подключения на каждом порту вместо всей проверки. Один раз за проверку.");
  expect(within(result).getAllByRole("button").map((button) => `${button.textContent} ${button.className}`)).toEqual([
    "Повторить меру… primary vna-big", "Провести проверку заново secondary vna-big"]);
  fireEvent.click(within(result).getByRole("button", { name: "Провести проверку заново" }));
  expect(startAnew).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/аннулирует/)).toBeNull();
});

it("where nothing may be repeated it says why, what to do and who can annul the check", () => {
  show(failed({ phases: phases(every({ open_p1: BAD, thru: BAD })) }), { due: stops });
  const result = screen.getByRole("region", { name: "Итог проверки" });
  expect(result).toHaveTextContent("Вне допуска: ХХ розетка, 6650F27-KF, порт 1; Перемычка розетка – розетка, MA6666B-11, между портами.");
  expect(result).toHaveTextContent("Повторить можно только одну меру. Почистите разъёмы, проверьте кабели и проведите проверку заново.");
  expect(result).toHaveTextContent("Неверна сама проверка — её аннулирует суперадминистратор: карточка ВАЦ → «Журнал проверок ВАЦ».");
  expect(within(result).getAllByRole("button").map((button) => button.className)).toEqual(["primary vna-big"]);
  cleanup();
  show(failed({ phases: phases(every({ thru: BAD }), { thru: BAD }), repeated: { ...repeatOf("thru", "Перемычка"), reason: "грязь", by: "ОТК", at: "" } }), { due: stops });
  expect(screen.getByRole("region", { name: "Итог проверки" })).toHaveTextContent("Меру уже повторяли. Почистите разъёмы");
  cleanup();
  show(failed({ phases: phases(every({ thru: BAD })) }), { due: { ...stops, status: "due", last_at: null, annulled: true } });   // аннулировали в карточке, пока окно открыто
  expect(screen.getByRole("region", { name: "Итог проверки" })).toHaveTextContent("Результат аннулирован: замеры разрешены, но проверку нужно провести заново.");
  expect(screen.queryByText(/остановлены|Почистите/)).toBeNull();
  cleanup();
  const again = { can_repeat: repeatOf("thru", "Перемычка") }, annulledDue = { ...stops, status: "due" as const, annulled: true };
  show(failed({ phases: phases(every({ thru: BAD })), ...again }), { due: annulledDue });
  expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["Провести проверку заново"]);
  cleanup();
  show(check({ phases: phases({ open_p1: BAD }), ...again }), { due: annulledDue });   // аннулирована прошлая: в этой повтор есть
  expect(screen.getByRole("button", { name: "Повторить меру…" })).toBeEnabled();
});

it("the repeat taken away while its form is open leaves the other keys on the screen", () => {
  const one = check({ phases: phases({ short_p1: BAD, open_p1: GOOD }), can_repeat: repeatOf("short_p1", "КЗ розетка, 6650F27-DF, порт 1") });
  const props = { session: session(), calibration, canEdit: true, busy: false, act: vi.fn(async () => true), startAnew: vi.fn() };
  const view = render(<MonthlyCheck check={one} {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Повторить меру…" }));
  expect(screen.queryByRole("button", { name: "Измерить" })).toBeNull();
  view.rerender(<MonthlyCheck check={one} {...props} calibration={{ ...calibration, valid: false }} />);
  expect(screen.queryByRole("form")).toBeNull();
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("a check opened again by the repeat goes on from it, whatever else was measured meanwhile", () => {
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue({} as VnaBenchState);
  const reopened = check({ status: "refused", refusal: { code: "stopped", message: "Прервано — начат следующий объект или проверка" },
    phases: phases(every({ short_p1: BAD }), { short_p1: [0.61, null, null] }),
    repeated: { ...repeatOf("short_p1", "КЗ розетка, 6650F27-DF, порт 1"), reason: "Загрязнение соединителей", by: "ОТК", at: "" } });
  expect(workingCheck(session({ checks: [reopened, { ...check({ id: "w1", kind: "weekly", status: "passed", phases: [], finished_at: "x" }) }] }))?.id).toBe("c1");
  show(reopened, { due: stops });
  const now = screen.getByRole("region", { name: "Что подключить" });
  expect(now).toHaveTextContent("Повтор меры, шаг 23 из 24");   // по порядку подключений, а не по месту в таблице
  expect(now).toHaveTextContent("Причина повтора: Загрязнение соединителей. Решает повтор.");
  expect(now).toHaveTextContent("Проверку прервали — её можно продолжить с этого шага.");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(cells(/^КЗ розетка — повтор 6650F27-DF, порт 1$/)).toEqual(["порт 1", "0,61", "23", "24", "Δ отражения 0,168 ≤ 0,4 дБ", ""]);
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  expect(next).toHaveBeenCalledWith("s1", "c1", 7);
});

it("the key «Измерить» lets go of the focus and does not repeat while it is held: the next connection needs a new press", () => {
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue({} as VnaBenchState);
  show(check());
  const key = screen.getByRole("button", { name: "Измерить" });
  key.focus();
  expect(fireEvent.keyDown(key, { key: "Enter" })).toBe(true);
  expect(fireEvent.keyDown(key, { key: "Enter", repeat: true })).toBe(false);
  fireEvent.click(key);
  expect(next).toHaveBeenCalledTimes(1);
  expect(key).not.toHaveFocus();
});

it("a check that cannot pass any more says why and may be left for a new one", () => {
  const { startAnew } = show(check({ phases: phases({ open_p1: BAD, short_p1: BAD }) }));
  const now = screen.getByRole("region", { name: "Что подключить" });
  expect(now).toHaveTextContent("Вне допуска: ХХ розетка, 6650F27-KF, порт 1; КЗ розетка, 6650F27-DF, порт 1. Повторить можно только одну меру — эта проверка уже не пройдёт.");
  expect(within(now).getAllByRole("button").map((button) => `${button.textContent} ${button.className}`)).toEqual(["Измерить primary vna-big", "Провести проверку заново secondary vna-big"]);
  fireEvent.click(within(now).getByRole("button", { name: "Провести проверку заново" }));
  expect(startAnew).toHaveBeenCalledTimes(1);
  cleanup();
  // Повтор был один: вышла ли та же мера ещё раз или другая — второго не дадут. Хватает одного подключения.
  const spent = { repeated: { ...repeatOf("open_p1", "ХХ розетка, 6650F27-KF, порт 1"), reason: "грязь", by: "ОТК", at: "" } };
  for (const one of [phases({ open_p1: BAD }, { open_p1: BAD }), phases({ open_p1: BAD, short_p1: [1.2, null, null] }, { open_p1: GOOD })]) {
    show(check({ ...spent, phases: one }));
    expect(screen.getByRole("region", { name: "Что подключить" })).toHaveTextContent("Повтор за проверку один, и он уже был — эта проверка уже не пройдёт.");
    cleanup();
  }
  show(check({ ...spent, phases: phases({ open_p1: BAD }, { open_p1: GOOD }) }));   // повтор решил: проверка идёт
  expect(screen.queryByText(/не пройдёт/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Провести проверку заново" })).toBeNull();
});

it("the only repeat is not offered where it can no longer help: another piece is out by one connection, or this one at the other port", () => {
  const now = () => screen.getByRole("region", { name: "Что подключить" });
  const offered = { can_repeat: repeatOf("open_p1", "ХХ розетка, 6650F27-KF, порт 1") };
  show(check({ phases: phases({ open_p1: BAD, short_p1: [1.2, null, null] }), ...offered }));   // ответ, снятый до второй меры
  expect(now()).toHaveTextContent("Повторить можно только одну меру — эта проверка уже не пройдёт.");
  expect(screen.queryByRole("button", { name: "Повторить меру…" })).toBeNull();
  cleanup();
  const again = "Меру подключили неверно? Снимите все три подключения — после них её можно повторить.";
  show(check({ phases: phases({ ...every(), open_p1: BAD, open_p2: [1.2, null, null], short_p2: [null, null, null], load_p2: [null, null, null], thru: [null, null, null] }) }));
  expect(now()).toHaveTextContent(`Вне допуска: ХХ розетка, 6650F27-KF, порты 1 и 2. ${again}`);
  expect(within(now()).getAllByRole("button").map((button) => button.textContent)).toEqual(["Измерить"]);   // проверка ещё может пройти
  cleanup();
  show(check({ phases: phases({ open_p1: [0.3, 1.2, null] }) }));
  expect(now()).toHaveTextContent(`Вне допуска: ХХ розетка, 6650F27-KF, порт 1. ${again}`);
  cleanup();
  show(check({ phases: phases({ open_p1: [0.3, 1.2, null] }) }), { calibration: { ...calibration, valid: false } });
  expect(now()).not.toHaveTextContent("Снимите все три");   // с новой калибровкой проверка начнётся с первой меры
  cleanup();
  show(check({ status: "running", phases: phases({ open_p1: BAD }) }));   // идёт развёртка следующей: повтор вернётся с её концом
  expect(now()).not.toHaveTextContent("Снимите все три");
});

it("a repeat now does not cover the same piece at the other port: said before the only repeat is spent", () => {
  const now = () => screen.getByRole("region", { name: "Что подключить" });
  const short = { can_repeat: repeatOf("short_p1", "КЗ розетка, 6650F27-DF, порт 1") };
  show(check({ phases: phases({ open_p1: GOOD, short_p1: BAD }), ...short }));
  expect(now()).toHaveTextContent("один раз за проверку. Эту же меру ещё ставят на порт 2: если выйдет за допуск и там, поможет только повтор в конце.");
  cleanup();
  show(check({ phases: phases({ open_p1: GOOD, short_p1: BAD, load_p1: GOOD, open_p2: GOOD, short_p2: GOOD }), ...short }));   // на порту 2 уже в допуске
  expect(now()).not.toHaveTextContent("Эту же меру");
  cleanup();
  const socket = phases({ short_p1: BAD }).map((phase) => phase.key === "short_p2" ? { ...phase, piece: "КЗ вилка", mark: "6650F27-DM" } : phase);   // порт 2 — розетка: там другая мера
  show(check({ phases: socket, ...short }));
  expect(now()).not.toHaveTextContent("Эту же меру");
  cleanup();
  show(check({ phases: phases({ short_p1: BAD, short_p2: BAD }), can_repeat: repeatOf("short_p1", "КЗ розетка, 6650F27-DF, порты 1 и 2", ["short_p1", "short_p2"]) }));   // повтор — сразу на обоих
  expect(now()).not.toHaveTextContent("Эту же меру");
});

it("the first series of a repeated piece is replaced, not out: only what decides is red", () => {
  show(check({ phases: phases(every({ short_p1: BAD, thru: [0.2, 0.3, null] }), { short_p1: GOOD }) }));
  const first = row(/^КЗ розетка 6650F27-DF, порт 1$/);
  expect(cells(/^КЗ розетка 6650F27-DF, порт 1$/).at(-1)).toBe("заменена повтором");
  expect(first.querySelector(".tone-danger")).toBeNull();
  expect(cells(/^КЗ розетка — повтор 6650F27-DF, порт 1$/).at(-1)).toBe("в допуске");
});

it("a new calibration ends the repeat of a failed check, and starts any other check from its first piece: said before it is done", () => {
  const expired = { calibration: { ...calibration, valid: false } };
  const again = phases(every({ thru: BAD }), { thru: [0.4, null, null] }), repeated = { ...repeatOf("thru", "Перемычка"), reason: "грязь", by: "ОТК", at: "" };
  show(check({ journaled: true, phases: again, repeated }), { ...expired, due: stops });
  expect(screen.getByText("Калибровка недействительна. Закройте это окно и откалибруйте АКМ. Повтор на этом закончится: проверка останется непройденной, и её проводят заново.")).toBeInTheDocument();
  cleanup();
  show(check({ journaled: false, phases: phases({ open_p1: BAD }, { open_p1: [0.4, null, null] }), repeated }), expired);
  expect(screen.getByText(/откалибруйте АКМ — проверка начнётся с первой меры\.$/)).toBeInTheDocument();
});

it("a check that cannot pass under this calibration is not called lost once it has run out: the next one starts it from its first piece", () => {
  const lost = check({ phases: phases({ open_p1: BAD, short_p1: BAD }) });
  show(lost, { calibration: { ...calibration, valid: false } });
  expect(screen.getByText(/откалибруйте АКМ — проверка начнётся с первой меры\.$/)).toBeInTheDocument();
  expect(screen.queryByText(/не пройдёт/)).toBeNull();
  expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["Измерить"]);
  cleanup();
  show(lost);
  expect(screen.getByText(/эта проверка уже не пройдёт/)).toBeInTheDocument();
});

it("a repeat that a new calibration has ended stays on the screen as one that does not count", () => {
  const dropped = [{ ...repeatOf("open_p1", "ХХ розетка, 6650F27-KF, порт 1"), reason: "не затянул ключом", by: "ОТК", at: "2026-12-23T10:05:00+01:00", made: 1 }];
  show(check({ dropped }));
  expect(screen.getByRole("region", { name: "Что подключить" })).toHaveTextContent("Повтор не в счёт — калибровку сменили: ХХ розетка, 6650F27-KF, порт 1, снято 1 из 3. Причина была: не затянул ключом.");
  cleanup();
  show(failed({ phases: phases(every({ thru: BAD })), dropped }), { due: stops });
  expect(screen.getByRole("region", { name: "Итог проверки" })).toHaveTextContent("Повтор не в счёт");
});

it("what is lost with an unfinished check: nothing in one just begun or over, the connections made, the repeat of a failed one", () => {
  expect([null, check(), failed({ phases: phases(every({ thru: BAD })) }), check({ kind: "weekly", phases: phases({ open_p1: GOOD }) })].map(canLeave)).toEqual([false, false, false, false]);
  const some = check({ phases: phases({ open_p1: BAD, short_p1: [1.2, null, null] }) });
  expect(canLeave(some)).toBe(true);
  expect(leaveWords(some).replaceAll("\u00a0", " ")).toBe("Всё снятое — 4 подключения из 21 — в новую проверку не войдёт. Вне допуска: ХХ розетка, 6650F27-KF, порт 1; КЗ розетка, 6650F27-DF, порт 1; "
    + "это назовёт журнал новой проверки. Калибровка останется.");
  expect(leaveWords(check({ phases: phases({ open_p1: GOOD }) }))).not.toContain("Вне допуска");
  const opened = (repeat: Series) => check({ journaled: true, phases: phases(every({ thru: BAD }), { thru: repeat }) });
  expect(canLeave(opened([null, null, null]))).toBe(true);   // повторить решили, подключить не успели — и отсюда есть выход
  expect(leaveWords(opened([null, null, null]))).toBe("Повтор меры останется незаконченным. Прежняя проверка — в журнале, она не пройдена. Калибровка останется.");
  expect(leaveWords(opened([0.4, 0.5, null])).replaceAll("\u00a0", " ")).toContain("незаконченным — 2 подключения не в счёт.");
});

it("a new reference curve is left like a check: by what has been taken of it, together with an unfinished monthly check", () => {
  const curve = (made: number, extra: Partial<VnaBenchCheck> = {}) => check({ id: "c2", kind: "reference", mode: "reference", ...extra, phases: [1, 2, 3].map((no) => ({ key: "si009", label: "Контрольный переход ВО.004",
    status: no <= made ? "passed" : "pending", connection_no: no, connections_total: 3, result_text: null })) });
  expect([curve(0), curve(1), curve(2), curve(3, { finished_at: "x" }), undefined].map(canLeave)).toEqual([false, true, true, false, false]);
  const said = (...left: VnaBenchCheck[]) => leaveWords(...left).replaceAll("\u00a0", " ");
  expect(said(curve(2))).toBe("Снятое для эталонной кривой — 2 подключения из 3 — в счёт не пойдёт. Калибровка останется.");
  // Начали, а снять ещё ничего не успели: в счёт идти нечему, но прервётся она всё равно.
  expect(said(curve(0))).toBe("Съёмка эталонной кривой прервётся: в ней ещё ничего не снято. Калибровка останется.");
  expect(said(check({ kind: "weekly", mode: "compare" }), check())).toBe("Еженедельная проверка прервётся: в ней ещё ничего не снято. Ежемесячная проверка прервётся: в ней ещё ничего не снято. Калибровка останется.");
  expect(said(check({ phases: phases({ open_p1: GOOD }) }), curve(1))).toBe("Всё снятое — 3 подключения из 21 — в новую проверку не войдёт. "
    + "Снятое для эталонной кривой — 1 подключение из 3 — в счёт не пойдёт. Калибровка останется.");
});

it("a closed key says why: a sweep, the reading of the kit, no calibration; a step the instrument did not do is pressed again", () => {
  const busy = session({ command: { label: "развёртка", state: "running", since: "" } });
  const running = phases({ open_p1: [0.39, null, null] });
  running[1] = { ...running[1], status: "running" };
  show(check({ status: "running", phases: running }), { session: busy });
  expect(screen.getByRole("status")).toHaveTextContent("Идёт развёртка — не трогайте меру и кабели.");
  expect(screen.getByRole("button", { name: "Выполняется…" })).toBeDisabled();
  cleanup();
  show(check({ status: "running" }), { session: busy });
  expect(screen.getByRole("status")).toHaveTextContent("Читаем описания мер из прибора…");
  cleanup();
  show(check(), { calibration: { ...calibration, valid: false } });
  expect(screen.getByText("Калибровка недействительна. Закройте это окно и откалибруйте АКМ — проверка начнётся с первой меры.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  cleanup();
  show(failed({ phases: phases(every({ thru: BAD })), can_repeat: repeatOf("thru", "Перемычка") }), { calibration: { ...calibration, valid: false }, due: stops });
  expect(screen.getByText("Калибровка недействительна. Закройте это окно и откалибруйте АКМ.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Повторить меру/ })).toBeNull();   // после новой калибровки повторять нечего
  expect(screen.getByRole("button", { name: "Провести проверку заново" })).toBeDisabled();
  cleanup();
  show(check({ status: "refused", refusal: { code: "refused", message: "Замер не снят: ВАЦ не выполнил шаг" } }));
  expect(screen.getByRole("alert")).toHaveTextContent("Замер не снят: ВАЦ не выполнил шаг");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled();
  cleanup();
  show(check({ can_repeat: repeatOf("open_p1", "ХХ") }), { canEdit: false });
  expect(screen.queryByRole("button")).toBeNull();
});

it("without pieces: a card or a kit that leaves a doubt is said, otherwise the kit is still being read", () => {
  show(check({ status: "refused", phases: [], refusal: { code: "kit_choice", message: "Порт 2: у ВО.091 разъём N" } }));
  expect(screen.getByRole("alert")).toHaveTextContent("Порт 2: у ВО.091 разъём N");
  cleanup();
  show(check({ status: "running", phases: [] }));
  expect(screen.getByRole("status")).toHaveTextContent("Читаем описания мер из прибора…");
  expect(screen.queryByText("Проверка остановлена")).toBeNull();
});

it("a connection made before the shares were stored keeps its own words", () => {
  const old = phases({ open_p1: GOOD, short_p1: BAD }).map((phase) => ({ ...phase, share: null, worst: null }));
  show(check({ phases: old }));
  expect(cells(/^КЗ розетка 6650F27-DF, порт 1$/)).toEqual(["порт 1", "вне", "вне", "вне", "Δ отражения …", "вне допуска"]);
});

it("the words of a connection: free the port first, then turn the same piece", () => {
  const phase = (key: string, no: number) => phases({}).find((one) => one.key === key && one.connection_no === no)!;
  expect(connectHint(phase("open_p2", 1))).toBe("Освободите порт и наверните меру: корпус держите, крутите только гайку. Ключ:\u00a00,9\u00a0Н·м.");
  expect(connectHint(phase("thru", 1))).toMatch(/^Освободите оба порта и соедините их перемычкой: /);
  expect(connectHint({ ...phase("thru", 3), torque: undefined })).toBe("Отключите меру, поверните на 120° и подключите снова.");
});

it("groups the connections by piece; the repeat of a piece decides whether it is out", () => {
  const pieces = checkPieces(phases(every({ short_p1: BAD }), { short_p1: GOOD }));
  expect(pieces.map((piece) => `${piece.key}${piece.again ? "+" : ""}`)).toEqual(["open_p1", "short_p1", "short_p1+", "load_p1", "open_p2", "short_p2", "load_p2", "thru"]);
  expect(piecesOut(pieces)).toEqual([]);
  expect(piecesOut(checkPieces(phases({ open_p1: [0.3, 1.2, null] })))).toEqual(["ХХ розетка, 6650F27-KF, порт 1"]);   // хватает одного подключения
});

it("the check to work with: the one that goes on, else the last monthly one until it passes", () => {
  const of = (...checks: VnaBenchCheck[]) => workingCheck(session({ checks }))?.id ?? null;
  const weekly = check({ id: "w", kind: "weekly", phases: [] });
  expect(workingCheck(null)).toBeNull();
  expect([of(), of(check({ id: "a", status: "passed", finished_at: "x" })), of(failed({ id: "a" })), of(failed({ id: "a" }), weekly), of(failed({ id: "a" }), check({ id: "b", status: "passed", finished_at: "x" }))])
    .toEqual([null, null, "a", "w", null]);
  expect(of({ ...weekly, status: "failed", finished_at: "x" })).toBeNull();   // повтора у еженедельной нет
});

it("the check that holds the stand comes first: before a curve that waits for the approval and before one that was only opened", () => {
  const of = (...checks: VnaBenchCheck[]) => workingCheck(session({ checks }))?.id ?? null;
  const held = (extra: Partial<VnaBenchCheck> = {}) => check({ id: "m", status: "refused", refusal: { code: "stopped", message: "" }, holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", ...extra });
  const curve = (extra: Partial<VnaBenchCheck> = {}) => check({ id: "c", kind: "reference", mode: "reference", phases: [], ...extra });
  const measured = curve({ status: "passed", finished_at: "x", approved: false });
  expect([of(measured), of(check({ id: "m", status: "refused" }), measured)]).toEqual(["c", "c"]);
  expect([of(held(), measured), of(held(), curve()), of(held({ phases: [] }), curve()), of(held(), check({ id: "w", kind: "weekly", mode: "compare", status: "failed", finished_at: "x" }))])
    .toEqual(["m", "m", "m", "m"]);
  expect(of(check({ id: "w", kind: "weekly", mode: "compare", status: "refused", holds: "Идёт…" }))).toBe("w");   // единственное подключение потеряно: её и продолжают
});
