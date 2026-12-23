import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ProductionOperation, ProductionTask } from "./api";
import { MachineLoadGrid, MachineWarning, machineLevel, machineName, wallTime } from "./MachineLoad";
import type { MachineLoad, MachineLoadDay } from "./machineLoadApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string; body: unknown };

function serve(answer: (call: Call) => Response) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call = { path: String(input), method: (init?.method ?? "GET").toUpperCase(), body: init?.body ? JSON.parse(String(init.body)) : null };
    calls.push(call);
    return answer(call);
  });
  return calls;
}

afterEach(() => vi.restoreAllMocks());

const DAYS = ["2026-10-19", "2026-10-20", "2026-10-21"];
const day = (value: string, busy: number, capacity = 2 * 7 * 3600, extra: Partial<MachineLoadDay> = {}): MachineLoadDay => ({
  day: value, busy_seconds: busy, capacity_seconds: capacity, percent: capacity ? Math.round((busy * 100) / capacity) : null,
  peak: busy ? 1 : 0, over: false, ...extra,
});

const LOAD: MachineLoad = {
  date_from: DAYS[0], date_to: DAYS[2],
  machines: [{
    machine: "ОБ.027", label: "ОБ.027 Пресс", units: 2, known: true,
    days: [day(DAYS[0], 12_600), day(DAYS[1], 0), day(DAYS[2], 30_000, 2 * 7 * 3600, { peak: 3, over: true })],
    items: [{
      task_id: "t1", task_number: "ПЗ-0012", project: "708К", item: "КБ1", operation_id: "o1", position: 2, stage: "ПФ 2",
      etk_position: 3, etk_stage: "Опрессовка терминалов", operator_names: ["Анна"], start: "2026-10-19T09:00:00+02:00", finish: "2026-10-19T12:30:00+02:00",
    }],
  }, {
    machine: "ОБ.098", label: "ОБ.098 Автомат резки", units: 1, known: false,
    days: [day(DAYS[0], 0, 7 * 3600), day(DAYS[1], 0, 7 * 3600), day(DAYS[2], 0, 7 * 3600)], items: [],
  }],
  warnings: ["Станок ОБ.098 не найден в БД.ОБ — считаю, что он один"],
};

it("shows machines by day in percent of all units, overload, the day's work and the reference warning", async () => {
  const calls = serve(() => json(LOAD));
  render(<MachineLoadGrid holidays={[]} days={DAYS} />);

  const press = (await screen.findByText("ОБ.027 Пресс")).closest("tr")!;
  expect(calls[0].path).toBe("/api/production/machine-load?date_from=2026-10-19&date_to=2026-10-21");
  expect(within(press).getByText("2 ед. · 11,8 ч за 1 нед.")).toBeInTheDocument();
  const monday = within(press).getByRole("button", { name: "Загрузка ОБ.027 19.10" });
  expect(monday).toHaveTextContent("25 %");
  expect(monday.closest("td")).toHaveClass("mb-cell", "low");
  expect(monday).toHaveAttribute("title", "ОБ.027 Пресс, 19.10: занято 3,5 из 14 ч (25 %)");
  const wednesday = within(press).getByRole("button", { name: "Загрузка ОБ.027 21.10" });
  expect(wednesday.closest("td")).toHaveClass("over");
  expect(wednesday.getAttribute("title")).toContain("одновременно 3 из 2 ед.");

  expect(screen.queryByText("ОБ.098 Автомат резки")).toBeNull();
  expect(within(press).getByTitle("ОБ.027 Пресс, 20.10: занято 0 из 14 ч (0 %)").closest("td")).toHaveClass("free");
  expect(screen.getByRole("note")).toHaveTextContent("Станок ОБ.098 не найден в БД.ОБ — считаю, что он один");

  fireEvent.click(monday);
  const detail = screen.getByRole("dialog", { name: "Что на станке: ОБ.027, 19.10" });
  // P11: окно с таблицей — каждое поле своей колонкой.
  expect(Array.from(within(detail).getAllByRole("row")[1].querySelectorAll("td")).map((item) => item.textContent)).toEqual([
    "ПЗ-0012", "708К", "КБ1", "этап 2 «ПФ 2» · оп. ЭТК 3 «Опрессовка терминалов»", "19.10 09:00–12:30", "Анна"]);
});

it("says when no machine is busy and shows a failure honestly", async () => {
  serve(() => json({ ...LOAD, machines: [], warnings: [] }));
  const { unmount } = render(<MachineLoadGrid holidays={[]} days={DAYS} />);
  expect(await screen.findByText("За 19.10–21.10 станки не заняты.")).toBeInTheDocument();
  unmount();
  vi.restoreAllMocks();

  serve(() => json({ detail: "Нет доступа" }, 403));
  render(<MachineLoadGrid holidays={[]} days={DAYS} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа");
});

it("pages by week and shows the period when the screen does not give the days", async () => {
  const calls = serve((call) => {
    const query = new URL(call.path, "http://erp").searchParams;
    return json({ date_from: query.get("date_from"), date_to: query.get("date_to"), machines: [], warnings: [] });
  });
  const onWeekChange = vi.fn();
  render(<MachineLoadGrid holidays={[]} week={0} onWeekChange={onWeekChange} />);
  await screen.findByText(/станки не заняты/);
  expect(calls[0].path).toMatch(/date_from=\d{4}-\d{2}-\d{2}&date_to=\d{4}-\d{2}-\d{2}$/);
  expect(screen.getByTitle(/Период загрузки станков/)).toHaveTextContent("2 нед.");
  fireEvent.click(screen.getByRole("button", { name: "неделя →" }));
  expect(onWeekChange).toHaveBeenCalledWith(1);
});

it("names a machine by its kind, the model goes to the second line", () => {
  expect(machineName({ machine: "ОБ.005", label: "ОБ.005 SR-W01 | Машина крутки" })).toEqual({ title: "ОБ.005 Машина крутки", model: "SR-W01" });
  expect(machineName({ machine: "ОБ.027", label: "ОБ.027 Пресс" })).toEqual({ title: "ОБ.027 Пресс", model: "" });
});

it("shows only busy machines and site counts, then removes a machine and its detail when refresh makes it idle", async () => {
  let idle = false;
  serve(() => json({ ...LOAD, sites: [
    { site: "ЦАР", machines: [idle ? { ...LOAD.machines[0], days: DAYS.map((value) => day(value, 0)) } : LOAD.machines[0], LOAD.machines[1]] },
    { site: "ЖУК", machines: [LOAD.machines[1]] },
    { site: "", machines: [] },
  ] }));
  const { rerender } = render(<MachineLoadGrid holidays={[]} days={DAYS} refreshKey="1" />);
  const tsar = await screen.findByRole("region", { name: "Станки · ЦАР" });
  expect(within(tsar).getByText("ОБ.027 Пресс")).toBeInTheDocument();
  expect(tsar.querySelector(".mb-count")).toHaveTextContent("1");
  expect(screen.queryByRole("region", { name: "Станки · ЖУК" })).toBeNull();
  expect(screen.queryByText("ОБ.098 Автомат резки")).toBeNull();
  fireEvent.click(within(tsar).getByRole("button", { name: "Загрузка ОБ.027 19.10" }));
  expect(screen.getByRole("dialog", { name: "Что на станке: ОБ.027, 19.10" })).toBeInTheDocument();
  idle = true;
  rerender(<MachineLoadGrid holidays={[]} days={DAYS} refreshKey="2" />);
  expect(await screen.findByText("За 19.10–21.10 станки не заняты.")).toBeInTheDocument();
  expect(screen.queryByRole("region")).toBeNull();
  expect(screen.queryByRole("dialog", { name: "Что на станке: ОБ.027, 19.10" })).toBeNull();
  expect(screen.queryByText(/ещё не внесены/)).toBeNull();
  expect(screen.queryByText("свободен")).toBeNull();
});

it.each([false, true])("shows an honest empty period for idle machines (sites: %s)", async (sites) => {
  serve(() => json({ ...LOAD, machines: [LOAD.machines[1]], ...(sites ? { sites: [
    { site: "ЦАР", machines: [LOAD.machines[1]] }, { site: "ЖУК", machines: [] },
  ] } : {}) }));
  render(<MachineLoadGrid holidays={[]} days={DAYS} />);
  expect(await screen.findByText("За 19.10–21.10 станки не заняты.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByRole("region")).toBeNull();
  expect(screen.queryByText(/ещё не внесены/)).toBeNull();
});

it("keeps site selection: an idle selected site is empty even when another site is busy", async () => {
  serve(() => json({ ...LOAD, sites: [
    { site: "ЦАР", machines: LOAD.machines }, { site: "ЖУК", machines: [LOAD.machines[1]] },
  ] }));
  const { rerender } = render(<MachineLoadGrid holidays={[]} days={DAYS} site="ЦАР" />);
  expect(await screen.findByRole("region", { name: "Станки · ЦАР" })).toHaveTextContent("ОБ.027 Пресс");
  expect(screen.queryByText("ОБ.098 Автомат резки")).toBeNull();
  rerender(<MachineLoadGrid holidays={[]} days={DAYS} site="ЖУК" />);
  expect(screen.getByText("За 19.10–21.10 станки не заняты.")).toBeInTheDocument();
  expect(screen.queryByRole("region")).toBeNull();
});

it("uses positive seconds on displayed days, including rounded zero percent and unknown machines", async () => {
  serve(() => json({ ...LOAD, machines: [
    { ...LOAD.machines[0], days: [day("2026-10-18", 3600), ...DAYS.map((value) => day(value, 0))] },
    { ...LOAD.machines[1], days: [day(DAYS[0], 1)] },
  ] }));
  render(<MachineLoadGrid holidays={[]} days={DAYS} />);
  expect(await screen.findByText("ОБ.098 Автомат резки")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Загрузка ОБ.098 19.10" })).toHaveTextContent("< 1 %");
  expect(screen.queryByText("ОБ.027 Пресс")).toBeNull();
});

it("shows unknown local capacity as hours without claiming overload or a percentage", async () => {
  serve(() => json({ ...LOAD, sites: [
    { site: "ЦАР", machines: [{ ...LOAD.machines[0], units: 0, known: false, days: [day(DAYS[0], 3600, 0)] }] },
    { site: "ЖУК", machines: [] }, { site: "", machines: [{ ...LOAD.machines[1], days: [day(DAYS[0], 1)] }] },
  ] }));
  render(<MachineLoadGrid holidays={[]} days={DAYS} />);
  const tsar = await screen.findByRole("region", { name: "Станки · ЦАР" });
  expect(within(tsar).getByText(/Количество станков не указано/)).toBeInTheDocument();
  const cell = within(tsar).getByRole("button", { name: "Загрузка ОБ.027 19.10" });
  expect(cell).toHaveTextContent("1 ч");
  expect(cell).not.toHaveTextContent("%");
  expect(cell.closest("td")).not.toHaveClass("over");
  expect(cell.closest("td")).not.toHaveClass("low", "full");
  fireEvent.click(cell);
  expect(screen.getByRole("dialog", { name: "Что на станке: ОБ.027, 19.10" })).toHaveTextContent("1 ч · Количество станков не указано");
  expect(screen.getByRole("region", { name: "Станки · Площадка не указана" })).toHaveTextContent("ОБ.098 Автомат резки");
});

it("levels: off day, free, part, full and overload", () => {
  expect(machineLevel(day(DAYS[0], 0, 0))).toBe("off");
  expect(machineLevel(day(DAYS[0], 0))).toBe("free");
  expect(machineLevel(day(DAYS[0], 0.5 * 50_400))).toBe("low");
  expect(machineLevel(day(DAYS[0], 0.95 * 50_400))).toBe("full");
  expect(machineLevel(day(DAYS[0], 100, 50_400, { over: true }))).toBe("over");
  expect(machineLevel(day(DAYS[0], 600, 0))).toBe("over");  // работа в нерабочий день
});

it("warns that the machine is busy in the chosen window without blocking anything", async () => {
  const text = "ОБ.027 занят 19.10 09:00–12:30: ПЗ-0012 · КБ1, этап 2 «ПФ 2» 19.10 09:00–12:30 (Анна)";
  const calls = serve(() => json({ conflicts: [{ machine: "ОБ.027", label: "ОБ.027 Пресс", units: 1, start: "", finish: "", text, busy: [] }] }));
  const start = new Date("2026-10-19T09:00:00+02:00").getTime();
  const finish = new Date("2026-10-19T11:30:00+02:00").getTime();
  render(<MachineWarning taskId="t2" operationId="o2" operatorId="u2" quantity={40} start={start} finish={finish} />);

  expect(await screen.findByRole("status")).toHaveTextContent(text);
  expect(calls[0]).toEqual({
    path: "/api/production/machine-load/check", method: "POST",
    body: { task_id: "t2", operation_id: "o2", operator_id: "u2", quantity: 40, start: "2026-10-19T09:00:00+02:00", finish: "2026-10-19T11:30:00+02:00" },
  });
});

it("shows the server's 422 sentence as it is", async () => {
  serve(() => json({ detail: "Обновите страницу" }, 422));
  const start = new Date("2026-10-19T09:00:00+02:00").getTime();
  render(<MachineWarning taskId="t2" operationId="o2" operatorId={null} quantity={null} start={start} finish={start + 3_600_000} />);
  expect((await screen.findByRole("status")).textContent).toBe("Обновите страницу");
});

it("stays silent when the machine is free, the window is empty or the check fails", async () => {
  const calls = serve(() => json({ conflicts: [] }));
  const start = new Date("2026-10-19T09:00:00+02:00").getTime();
  const { rerender } = render(<MachineWarning taskId="t2" operationId="o2" operatorId={null} quantity={null} start={start} finish={start + 3_600_000} />);
  await vi.waitFor(() => expect(calls).toHaveLength(1));
  expect(screen.queryByRole("status")).toBeNull();

  rerender(<MachineWarning taskId="t2" operationId="o2" operatorId={null} quantity={null} start={null} finish={null} />);
  expect(calls).toHaveLength(1);

  vi.restoreAllMocks();
  const failed = serve(() => json({ detail: "Ошибка" }, 500));
  rerender(<MachineWarning taskId="t2" operationId="o2" operatorId={null} quantity={null} start={start} finish={start + 7_200_000} />);
  await vi.waitFor(() => expect(failed).toHaveLength(1));
  expect(screen.queryByRole("status")).toBeNull();
  expect(wallTime(start)).toBe("2026-10-19T09:00:00+02:00");
});
