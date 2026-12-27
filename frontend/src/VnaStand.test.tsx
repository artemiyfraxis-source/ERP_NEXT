import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { VnaStand } from "./VnaStand";
import { RecentMeasures, VnaCheckNotice, checkNotice } from "./VnaConsole";
import { VnaPlot, plotScale } from "./VnaPlot";
import { buildStandChain } from "./vnaStandModel";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaHistoryRow } from "./vnaBenchApi";

afterEach(() => vi.restoreAllMocks());

/* Данные выдуманные: номера, зав. №, ГРН — не настоящие. */
const part = (number: string, text: string, extra = {}) => ({ number, name: "", text, article: "ART-1", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}`, ...extra });
const cable = "SMA вилка – N вилка", adapter = "3,5 мм вилка – 3,5 мм розетка";
const session = { id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "", operator: "", steps: [], command: null, items: [], checks: [],
  cables: [{ port: 1, cable: part("СИ.100", cable), adapter: part("СИ.106", adapter) }, { port: 2, cable: part("СИ.101", cable, { grn: "" }), adapter: part("СИ.107", adapter) }] } as unknown as VnaBenchSession;
const state = (extra: Partial<VnaBenchState> = {}) => ({ calibration: { valid: true, calibrated_at: null, valid_until: null, reason: null }, due: [], session, ...extra }) as unknown as VnaBenchState;
const own: VnaBenchTarget = { kind: "adhoc", connector_a: "SMA-1", connector_b: "SMA-2", cable: "RG", length_mm: 100, name: "Сборка" };
const planned = (end: string, id: string, number: string, text = "3,5 мм розетка – 3,5 мм розетка") => ({ end, instrument_id: id, number, name: "", text, characterized: true });
const chain = (plan: unknown, extra: Partial<Parameters<typeof buildStandChain>[0]> = {}) => buildStandChain({ state: state(), session, target: own, itemTitle: "С-17 · Сборка", plan: plan as VnaBenchPlan, fixtures: null, suggested: null, ...extra });
/** Концы деталей слева направо. */
const ends = () => Array.from(document.querySelectorAll(".ends")).map((node) => Array.from(node.querySelectorAll("span")).map((one) => one.textContent).join("|"));

it("draws the path once: port, cable, permanent adapter, plane, adapters, item — and back; every end faces its mate", () => {
  render(<VnaStand chain={chain({ adapters: [planned("A", "a1", "СИ.008"), planned("A", "a2", "СИ.012", "SMA вилка – SMA розетка"), planned("B", "b1", "СИ.009")] })} />);
  const text = Array.from(document.querySelectorAll(".drawing text")).map((node) => node.textContent);
  for (const number of ["СИ.100", "СИ.106", "СИ.008", "СИ.012", "СИ.009", "СИ.107", "СИ.101"]) expect(text.filter((one) => one === number)).toHaveLength(1);
  expect(ends()).toContain("Nвилка|SMAвилка");              // cable of port 1: N to the VNA
  expect(ends()).toContain("3,5 ммрозетка|3,5 ммвилка");    // its permanent adapter: the free вилка is the plane
  expect(ends()).toContain("SMAвилка|SMAрозетка");          // the second adapter takes the first one's розетка
  expect(ends()).toContain("3,5 ммвилка|3,5 ммрозетка");    // port 2 is the mirror
  expect(document.querySelectorAll(".plane")).toHaveLength(2);
  expect(document.querySelectorAll(".drawing .brass").length).toBeGreaterThan(0);   // SMA is brass, 3,5 мм and N are steel
  expect(screen.getByRole("heading", { name: "С-17 · Сборка" })).toBeInTheDocument();
});

it("before the calibration the АКМ stands between the ports, the planes are only marked, no adapter of the item", () => {
  render(<VnaStand chain={chain(null, { state: state({ calibration: { valid: false } as never }), target: null })} acm="ACM-1" />);
  const scheme = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(scheme).toHaveTextContent("АКМ");
  expect(scheme).toHaveTextContent("ACM-1, к обоим портам");
  expect(document.querySelectorAll(".plane[data-soft]")).toHaveLength(2);
  expect(scheme).not.toHaveTextContent("внутри калибровки");
  expect(document.querySelectorAll(".lab:not(.soft)")).toHaveLength(3);   // no resource and control rows without adapters
});

it("an empty ГРН is a flaw to fix; without any data the two ports are still drawn", () => {
  const { unmount } = render(<VnaStand chain={chain(null, { target: null })} />);
  expect(screen.getAllByText("не задан")).toHaveLength(1);
  unmount();
  render(<VnaStand chain={buildStandChain({ state: undefined, session: null, target: null, itemTitle: "", plan: null, fixtures: null, suggested: null })} />);
  expect(Array.from(document.querySelectorAll(".drawing .vna text")).map((node) => node.textContent)).toEqual(["порт", "1", "порт", "2"]);
  expect(document.querySelector(".zone")).toBeNull();
});

it("one port: port 2 is said to be free and offers no adapter", () => {
  const link = { source: "session", ports: [], stored: true, mode: "one_port", links: [{ port: 1, links: [] }, { port: 2, links: [] }] } as never;
  render(<VnaStand chain={chain({ adapters: [] }, { state: state({ stand: link }) })} editable />);
  expect(screen.getByText("порт 2 свободен")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Поставить переход на порт 1" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Поставить переход на порт 2" })).not.toBeInTheDocument();
});

const row = (extra: Partial<VnaHistoryRow>): VnaHistoryRow => ({ id: "r1", measured_at: "2026-12-21T14:12:00+01:00", factory_number: "FRX.1.КБ2.2", serial_number: "x", product: "КБ2",
  item: "i", project: "p", task_number: "ПЗ-1", position: 2, attempt: 1, verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820, norm_vswr_max: 1.35, operator: "О", ...extra });

it("«Предыдущие замеры» lists the journal rows with the verdict, and says so when the journal is empty or unreachable", async () => {
  const history = vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [row({}), row({ id: "r2", factory_number: null, serial_number: "FRX.9", verdict: "fail", max_vswr: 1.6 })], truncated: false });
  const { rerender } = render(<RecentMeasures refresh="a" />);
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();
  expect(screen.getByText("Годен")).toBeInTheDocument();
  expect(screen.getByText("Не годен")).toBeInTheDocument();
  expect(screen.getByText("1,190")).toBeInTheDocument();
  expect(screen.getAllByText("≤ 1,35")).toHaveLength(2);   // норма — рядом с вердиктом
  history.mockResolvedValue({ rows: [], truncated: false });
  rerender(<RecentMeasures refresh="b" />);
  expect(await screen.findByText(/Других замеров на этом приборе пока нет/)).toBeInTheDocument();
  history.mockRejectedValue(new Error("boom"));
  rerender(<RecentMeasures refresh="c" />);
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("boom"));
  expect(history).toHaveBeenCalledTimes(3);
});

it("an incomplete sweep is neither red nor «Не годен» in «Предыдущие замеры»", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [row({ verdict: "fail", max_vswr: 1.21, ...{ incomplete: true } })], truncated: false });
  const { container } = render(<RecentMeasures refresh="a" />);
  expect(await screen.findByText("Неполный замер")).toHaveClass("tone-warn");
  expect(container.querySelector(".tone-danger")).toBeNull();
  expect(screen.queryByText("Не годен")).toBeNull();
});

it("leaves out of the journal the pieces listed above it", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [row({}), row({ id: "r2", factory_number: "FRX.2" })], truncated: false });
  render(<RecentMeasures refresh="a" without={new Set(["FRX.2"])} />);
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();
  expect(screen.queryByText("FRX.2")).not.toBeInTheDocument();
});

it("an overdue check says which, since when, the last one and whether it stops the measurements", () => {
  const due = { kind: "weekly" as const, due_at: "2026-12-20T22:00:00+01:00", last_at: "2026-12-14T08:00:00+01:00", status: "overdue" as const };
  expect(checkNotice(due)).toEqual({ head: "Еженедельная проверка ВАЦ просрочена с 20.12", rest: "последняя 14.12, замеры не остановлены", failed: false });
  // Сервер шлёт UTC: четверть первого ночи 21-го в цехе — это ещё 20-е по UTC.
  expect(checkNotice({ ...due, due_at: "2026-12-20T23:15:00Z" })?.head).toBe("Еженедельная проверка ВАЦ просрочена с 21.12");
  expect(checkNotice({ ...due, last_at: null })?.rest).toBe("раньше не выполнялась, замеры не остановлены");
  expect(checkNotice({ ...due, kind: "monthly", status: "failed" })).toEqual({ head: "Ежемесячная проверка ВАЦ не пройдена", rest: "замеры остановлены, пока её не пройдут или не аннулируют", failed: true });
  expect(checkNotice({ ...due, status: "ok" })).toBeNull();
  const never = { ...due, status: "due" as const, due_at: null, last_at: null };
  expect(checkNotice(never)).toEqual({ head: "Еженедельная проверка ВАЦ ещё не выполнялась", rest: "замеры не остановлены", failed: false });
  expect(checkNotice({ ...never, annulled: true })).toEqual({ head: "Еженедельная проверка ВАЦ аннулирована", rest: "нужна новая, замеры не остановлены", failed: false });
});

it("next to a check that has stopped the measurements no other line says they are not stopped", () => {
  const due = [{ kind: "weekly" as const, due_at: "2026-12-20T22:00:00+01:00", last_at: "2026-12-14T08:00:00+01:00", status: "overdue" as const },
    { kind: "monthly" as const, due_at: null, last_at: "2026-12-22T08:00:00+01:00", status: "failed" as const }];
  const { container, rerender } = render(<VnaCheckNotice state={{ due } as VnaBenchState} />);
  const lines = () => [...container.querySelectorAll("p")].map((line) => line.textContent);
  expect(lines()).toEqual(["Ежемесячная проверка ВАЦ не пройдена замеры остановлены, пока её не пройдут или не аннулируют", "Еженедельная проверка ВАЦ просрочена с 20.12 последняя 14.12"]);
  expect(container.querySelector(".vb-notice")).toHaveAttribute("data-tone", "danger");
  rerender(<VnaCheckNotice state={{ due: [{ ...due[0], due_at: null, last_at: null, status: "due" }, due[1]] } as VnaBenchState} />);
  expect(lines()[1]).toBe("Еженедельная проверка ВАЦ ещё не выполнялась");
  rerender(<VnaCheckNotice state={{ due: [due[0]] } as VnaBenchState} />);
  expect(lines()).toEqual(["Еженедельная проверка ВАЦ просрочена с 20.12 последняя 14.12, замеры не остановлены"]);
});

it("while a check holds the stand one line names it and where it is, with no key of its own; the due ones come back after it", () => {
  const due = [{ kind: "weekly" as const, due_at: null, last_at: null, status: "due" as const }, { kind: "monthly" as const, due_at: null, last_at: "2026-12-22T08:00:00+01:00", status: "failed" as const }];
  const steps = (made: number, all: number) => Array.from({ length: all }, (_, no) => ({ status: no < made ? "passed" : "pending" }));
  const at = (check: object | null, status = "open", led = false) => <VnaCheckNotice onChecks={() => undefined} led={led} state={{ due, session: { status, checks: check ? [{ finished_at: null, ...check }] : [] } } as unknown as VnaBenchState} />;
  const { container, rerender } = render(at({ kind: "reference", holds: "Идёт съёмка эталонной кривой: сначала закончите её", phases: steps(1, 3) }));
  const said = () => container.querySelector(".vb-notice")!, keys = () => container.querySelectorAll("button").length;
  expect(said()).toHaveTextContent(/^Проверка ВАЦ начата: эталонная кривая, подключение 2 из 3 — изделия не измеряются$/);
  expect([keys(), container.querySelectorAll("p").length]).toEqual([0, 1]);
  rerender(at({ kind: "monthly", status: "refused", holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", phases: steps(4, 21) }));
  expect(said()).toHaveTextContent(/^Проверка ВАЦ начата: ежемесячная, шаг 5 из 21 — изделия не измеряются$/);
  rerender(at({ kind: "monthly", holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", phases: [] }));   // карточку стенда изменили посреди проверки
  expect(said()).toHaveTextContent(/^Проверка ВАЦ начата: ежемесячная — изделия не измеряются$/);
  rerender(at({ kind: "weekly", holds: "Идёт…", phases: steps(0, 1) }));
  expect(said()).toHaveTextContent(/^Проверка ВАЦ начата: еженедельная, подключение 1 из 1 — изделия не измеряются$/);
  // Ничего не начато, прежний сервер или сеанс закрыт — сроки и клавиша на месте; к открытой проверке ведёт главная клавиша — второй нет.
  for (const back of [at(null), at({ kind: "monthly", status: "pending", phases: steps(4, 21) }), at({ kind: "monthly", holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", phases: [] }, "closed")]) {
    rerender(back);
    expect(said()).toHaveTextContent("Еженедельная проверка ВАЦ ещё не выполнялась");
    expect([keys(), said().getAttribute("data-tone")]).toEqual([1, "danger"]);
  }
  rerender(at(null, "open", true));
  expect([keys(), said().textContent!.includes("ещё не выполнялась"), said().textContent!.includes("в открытом сеансе")]).toEqual([0, true, false]);
});

it("the chart has a scale with numbers, the norm, the tolerance and the worst point; earlier pieces are named", () => {
  const trace = [{ mhz: 1, vswr: 1.02 }, { mhz: 4870, vswr: 1.21 }, { mhz: 6000, vswr: 1.1 }];
  const { rerender } = render(<VnaPlot title="КСВН" band={[1, 6000]} norm={1.35} uncertainty={0.02} curve={trace} earlier={[{ label: "КБ2.1", trace }]} worst={{ vswr: 1.21, mhz: 4870 }} empty="" />);
  const chart = screen.getByRole("region", { name: "График КСВН" });
  for (const text of ["норма 1,35", "брак", "1,21 на 4 870 МГц", "6 000", "полоса нормы, МГц", "КБ2.1, измерено раньше", "допуск на погрешность"]) expect(chart).toHaveTextContent(text);
  rerender(<VnaPlot title="КСВН" band={[1, 6000]} norm={null} uncertainty={null} curve={[]} earlier={[]} worst={null} empty="ещё не измерено" />);
  expect(chart).toHaveTextContent("ещё не измерено");
  expect(chart).not.toHaveTextContent("норма");
  expect(plotScale(1.35, 0.02, [1.21]).top).toBeGreaterThan(1.37);
  expect(plotScale(1.35, 0.02, [2.4]).top).toBeGreaterThan(2.4);   // a failed sweep is not cut off
  expect(plotScale(null, 0, []).top).toBeGreaterThan(1);
});
