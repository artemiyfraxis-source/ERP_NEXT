import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ProductionAbsence, ProductionOperator, ProductionShift, ProductionTask, ShopWorkload } from "./api";
import { LoadLegend, PeopleLoadGrid, absenceLabel, dayPart, loadLevel, loadThresholdsText, peopleLoad, shiftCapacity } from "./PeopleLoad";
import { BERLIN, NEW_YORK, YEKATERINBURG, inBrowserZone } from "./test/browserZone";
import { formatServerClock } from "./serverTime";

const shift: ProductionShift = { weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:00", breaks: [], effective_hours: "7" };
const busy = { id: "o1", name: "Иванов Иван", site: "ЦАР" } as unknown as ProductionOperator;
const idle = { id: "o2", name: "Петров Пётр", site: "ЦАР" } as unknown as ProductionOperator;
const share = { operator_id: "o1", quantity: 10, planned_start: "2026-10-05T16:08:00", planned_finish: "2026-10-06T15:57:00", started_at: null, finished_at: null };
const task = {
  id: "t1", number: "ПЗ-1", project: "713К", item: "КБ1", status: "Запущено", handed_to: "", deadline: null,
  operations: [{ id: "op1", position: 1, stage: "Опрессовка", description: "", state: "не начата", operator_ids: ["o1"], shares: [share], planned_start: share.planned_start, planned_finish: share.planned_finish }],
} as unknown as ProductionTask;

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date("2026-10-05T10:00:00+02:00")); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const renderGrid = (absences: ProductionAbsence[] = []) => render(<PeopleLoadGrid operators={[busy, idle]} tasks={[task]} absences={absences} holidays={[]} shift={shift} week={0} onWeekChange={() => {}} />);

it("свободная рабочая ячейка пустая, «0/7» только в подсказке", () => {
  renderGrid();
  fireEvent.click(screen.getByLabelText(/Только занятые/));
  const cell = screen.getByTitle("Петров Пётр, 05.10: 0 из 7 ч");
  expect(cell.textContent).toBe("");
});

it("отсутствие подписано полным словом", () => {
  expect(absenceLabel("Отпуск")).toBe("отпуск");
  expect(absenceLabel("Больничный")).toBe("больн.");
  renderGrid([{ operator_id: "o2", from_date: "2026-10-05", to_date: "2026-10-05", kind: "Отпуск" }]);
  fireEvent.click(screen.getByLabelText(/Только занятые/));
  expect(screen.getByTitle("Петров Пётр, 05.10: Отпуск").textContent).toBe("отпуск");
});

it("панель дня показывает часть операции в этот день и всё окно отдельной строкой", () => {
  renderGrid();
  fireEvent.click(screen.getByLabelText("Загрузка Иванов Иван 05.10"));
  const line = Array.from(screen.getByRole("dialog").querySelectorAll("tbody tr:not(.pl-day-part) td")).map((item) => item.textContent);
  expect(line).toContain("16:08–17:00");
  expect(line).toContain("05.10 16:08 – 06.10 15:57");
});

it("dayPart режет окно сменой дня", () => {
  const item = { start: new Date("2026-10-05T16:08:00+02:00").getTime(), finish: new Date("2026-10-06T15:57:00+02:00").getTime() } as Parameters<typeof dayPart>[0];
  const second = dayPart(item, "2026-10-06", shift);
  expect(formatServerClock(second.start)).toBe("09:00");
  expect(second.resumed).toBe("пн");
  expect(second.continues).toBe("");
});

it("цвет загрузки — по доле реальной смены: частично < 85 %, занята 85–105 %, перегруз > 105 % (ПП-9)", () => {
  expect(loadLevel(0, 8)).toBe("free");
  expect(loadLevel(5.6, 8)).toBe("low");
  expect(loadLevel(6.7, 8)).toBe("low");
  expect(loadLevel(6.8, 8)).toBe("full");
  expect(loadLevel(8.4, 8)).toBe("full");
  expect(loadLevel(8.5, 8)).toBe("over");
  expect(loadLevel(5.6, 7)).toBe("low");
  expect(loadLevel(6, 7)).toBe("full");
  expect(shiftCapacity({ effective_hours: "8" })).toBe(8);
  expect(shiftCapacity({ effective_hours: "" })).toBe(7);
  expect(shiftCapacity(undefined)).toBe(7);
});

it("легенда — примеры из реальной смены и пороги словами", () => {
  const { container } = render(<LoadLegend capacity={8} />);
  const cells = Array.from(container.querySelectorAll(".mb-cell")).map((item) => item.textContent);
  expect(cells.slice(1, 4)).toEqual(["4/8", "8/8", "10/8"]);
  expect(container.firstElementChild?.getAttribute("title")).toBe(loadThresholdsText(8));
  expect(loadThresholdsText(8)).toBe("Смена 8 ч. Частично — меньше 6,8 ч (85 % смены); смена занята — 6,8–8,4 ч (85–105 %); перегруз — больше 8,4 ч");
});

it("затянувшаяся взятая доля — загрузка от «сейчас» на остаток, план истёк (владелец, 22.10)", () => {
  vi.setSystemTime(new Date("2026-10-07T09:00:00+02:00"));
  // Взял 05.10, план кончился 06.10 15:57, не сдал: 10 × 360 с = 1 ч чистых → 07.10 9:00–10:09 (1 ч из 7).
  const taken = { ...share, started_at: "2026-10-05T16:08:00", output: "0" };
  const late = {
    ...task, quantity: 10,
    operations: [{ ...task.operations[0], seconds_per_unit: "360", required_quantity: "10", fact: { good: "0", defect: "0", processed: "0" }, shares: [taken] }],
  } as unknown as ProductionTask;
  const [row] = peopleLoad([busy], [late], ["2026-10-07"], shift, { now: Date.now(), holidays: [], absences: [] });
  expect(row.items[0].overrun).toBe(true);
  expect(row.hoursByDay["2026-10-07"]).toBeCloseTo(1, 1);
  // Без «сейчас» — только истёкший план: день пуст.
  expect(peopleLoad([busy], [late], ["2026-10-07"], shift)[0].hoursByDay["2026-10-07"]).toBeUndefined();

  render(<PeopleLoadGrid operators={[busy]} tasks={[late]} absences={[]} holidays={[]} shift={shift} week={0} onWeekChange={() => {}} />);
  expect(screen.getByTitle("Иванов Иван, 07.10: 1 из 7 ч")).toBeTruthy();
  fireEvent.click(screen.getByLabelText("Загрузка Иванов Иван 07.10"));
  expect(screen.getByRole("dialog").textContent).toContain("09:00–10:09");
  expect(screen.getByRole("dialog").textContent).toContain("затянулась");
});

it("5,6 ч из 8-часовой смены — «частично», а не «смена занята»", () => {
  const long: ProductionShift = { ...shift, finish: "18:00", effective_hours: "8" };
  render(<PeopleLoadGrid operators={[busy]} tasks={[task]} absences={[]} holidays={[]} shift={long} week={0} onWeekChange={() => {}} />);
  const cell = screen.getByLabelText("Загрузка Иванов Иван 06.10").closest("td")!;
  expect(cell.textContent).toMatch(/\/8$/);
  expect(cell.className).toContain("low");
  expect(screen.getByText("8/8").className).toContain("full");
});

it.each([["Берлин", BERLIN], ["Нью-Йорк", NEW_YORK], ["Екатеринбург", YEKATERINBURG]])("граница дня и смена — по часам цеха в любом поясе браузера (%s)", (_, zone) => {
  inBrowserZone(zone, () => {
    const late = { ...task, deadline: "2026-10-05" } as ProductionTask;
    const [person] = peopleLoad([busy], [late], ["2026-10-05", "2026-10-06"], shift);
    const [item] = person.items;
    expect(item.start).toBe(Date.parse("2026-10-05T16:08:00+02:00"));
    // Смена 09:00–17:00 цеха: вторая часть окна начинается в 09:00 цеха, а не в 09:00 по часам браузера.
    const second = dayPart(item, "2026-10-06", shift);
    expect(second.start).toBe(Date.parse("2026-10-06T09:00:00+02:00"));
    expect(second.finish).toBe(Date.parse("2026-10-06T15:57:00+02:00"));
    // ДЛ 05.10 — до полуночи цеха; окно до 06.10 — позже дедлайна.
    expect(item.late).toBe(true);
  });
});

it("inBrowserZone — только синхронный run: асинхронный получил бы настоящий Date уже после первого await", () => {
  // @ts-expect-error — промис как результат run запрещён и типом.
  expect(() => inBrowserZone(BERLIN, async () => 1)).toThrow("run должен быть синхронным");
  expect(new Date("2026-10-05T09:00:00+02:00").getTime()).toBe(Date.parse("2026-10-05T09:00:00+02:00"));
});

it("«Только занятые» включено по умолчанию, свободных не показывает (PP-19)", () => {
  renderGrid();
  expect(screen.queryByText("Петров Пётр")).toBeNull();
  expect(screen.getByText("Иванов Иван")).toBeTruthy();
});

const noShares = (extra: object = {}) => ({ ...task, operations: [
  { ...task.operations[0], operator_ids: [], shares: [], planned_start: null, planned_finish: null },
  { ...task.operations[0], id: "op2", operator_ids: [], shares: [], planned_start: null, planned_finish: null, ...extra },
] }) as unknown as ProductionTask;
const grid = (tasks: ProductionTask[], absences: ProductionAbsence[] = []) =>
  render(<PeopleLoadGrid operators={[busy, idle]} tasks={tasks} absences={absences} holidays={[]} shift={shift} week={0} onWeekChange={() => {}} />);

it("никто не назначен — одна строка; операции без плана названы отдельно от операций периода (PP-19)", () => {
  grid([noShares({ planned_start: "2026-10-07T09:00:00", planned_finish: "2026-10-07T12:00:00" })]);
  expect(screen.getByText(/никто не назначен — 1 операция без исполнителя в этом периоде, 1 операция без исполнителя ещё не запланированы/)).toBeTruthy();
  expect(screen.queryByText("Петров Пётр")).toBeNull();
  expect(screen.getByRole("button", { name: /Ресурсном планировании/ })).toBeTruthy();
});

it("операция без исполнителя вне периода в период не считается", () => {
  grid([noShares({ planned_start: "2027-03-01T09:00:00", planned_finish: "2027-03-01T12:00:00" })]);
  expect(screen.getByText(/никто не назначен — 1 операция без исполнителя ещё не запланированы\./)).toBeTruthy();
});

it("отпуск в периоде оставляет сетку: «Только занятые» не прячет отсутствующего, строка «никто» не заменяет сетку", () => {
  grid([noShares()], [{ operator_id: "o2", from_date: "2026-10-05", to_date: "2026-10-09", kind: "Отпуск" }]);
  expect(screen.queryByText(/никто не назначен/)).toBeNull();
  expect(screen.getByText("Петров Пётр")).toBeTruthy();
  expect(screen.getByTitle("Петров Пётр, 05.10: Отпуск").textContent).toBe("отпуск");
});

it("окно дня: открытая работа первой, выполненная — отдельной частью ниже (критика 22.12, P11)", () => {
  const op = task.operations[0];
  const two = { ...task, operations: [
    { ...op, id: "done", position: 1, stage: "Резка", state: "выполнена", shares: [{ ...share, finished_at: "2026-10-05T17:00:00" }] },
    { ...op, id: "open", position: 2, stage: "Обжим", state: "не начата" },
  ] } as unknown as ProductionTask;
  grid([two]);
  fireEvent.click(screen.getByLabelText("Загрузка Иванов Иван 05.10"));
  const lines = Array.from(screen.getByRole("dialog").querySelectorAll("tbody tr"));
  expect(lines.map((line) => line.classList.contains("pl-day-part") ? line.textContent : line.querySelector(".pl-day-op")!.textContent!.slice(0, 8))).toEqual([
    "Открытая работа · 1", "2. Обжим", "Выполнено · 1", "1. Резка"]);
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("участок показывает только своих людей; сотрудник без площадки — на первой, как в расчёте мощности", () => {
  const workload = { sites: ["ЦАР", "ЖУК"], unassigned: "не распределено", weeks: [] } as unknown as ShopWorkload;
  const show = (site: string) => {
    const mounted = render(<PeopleLoadGrid operators={[{ ...busy, site: "" }, { ...idle, site: "ЖУК" }]} tasks={[task]} absences={[]} holidays={[]} shift={shift} week={0} onWeekChange={() => {}} site={site} workload={workload} />);
    fireEvent.click(screen.getByLabelText("Только занятые"));
    const names = Array.from(mounted.container.querySelectorAll("tbody th b")).map((item) => item.textContent);
    mounted.unmount();
    return names;
  };
  expect(show("ЦАР")).toEqual(["Иванов Иван"]);
  // На ЖУК никто не назначен — строк нет, сказано словами.
  expect(show("ЖУК")).toEqual([]);
});
