import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ProductionOperator, ProductionSkill } from "./api";
import { CalendarForm, SkillsForm, cellSummary, coefficientError, hoursError, operationLabel, overlappingAbsences, shiftNetHours, shortName } from "./ProductionCalendarSkills";

const VOLKOV = "10000000-0000-0000-0000-00000000000a";
const SMIRNOVA = "10000000-0000-0000-0000-00000000000b";
const operators: ProductionOperator[] = [
  { id: VOLKOV, name: "Волков Дмитрий", site: "ЦАР" },
  { id: SMIRNOVA, name: "Смирнова Елена", site: "ЦАР" },
];
const codes = [
  { code: "INS_WRAP", name: "Намотка ленты" },
  { code: "INS_TUT", name: "Надеть ТТК" },
  { code: "CUT_WIRE_auto", name: "CUT_WIRE_auto | Резка" },
];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

/** Сервер компетенций: GET отдаёт текущие строки, PUT /skills пишет их (или отвечает `refuse`). */
function skillsServer(initial: ProductionSkill[], refuse?: { status: number; detail: string }) {
  let rows = [...initial];
  const puts: Array<{ operators: Array<{ operator_id: string; expected: unknown[]; skills: Array<Omit<ProductionSkill, "operator_id">> }> }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/skills" && init?.method === "PUT") {
      const body = JSON.parse(String(init.body));
      puts.push(body);
      if (refuse) return json({ detail: refuse.detail }, refuse.status);
      for (const change of body.operators) {
        rows = [...rows.filter((row) => row.operator_id !== change.operator_id),
          ...change.skills.map((skill: Omit<ProductionSkill, "operator_id">) => ({ ...skill, operator_id: change.operator_id }))];
      }
      return new Response(null, { status: 204 });
    }
    if (path === "/api/production/skills") return json({ skills: rows, operation_codes: codes });
    throw new Error(`Unexpected request: ${path}`);
  });
  return { puts, rows: () => rows };
}

it("reads «1,2» and «1.2» as 1,2 and refuses garbage", () => {
  expect(coefficientError("1,2")).toBe("");
  expect(coefficientError("1.2")).toBe("");
  expect(coefficientError("1,")).toBe("");
  expect(coefficientError("abc")).toBe("не число");
  expect(coefficientError("0")).toBe("больше 0, до 100");
  expect(coefficientError("120")).toBe("больше 0, до 100");
  expect(hoursError("7,5")).toBe("");
  expect(hoursError("7.5")).toBe("");
  expect(hoursError("75")).toBe("Больше 0 и не больше 24 ч");
  expect(hoursError("abc")).toBe("Введите число часов, например 7,5");
  expect(hoursError("7,555")).toBe("Не больше двух знаков после запятой");
  // Знаки считаются по строке: в float 8,3 × 100 ≠ 830, и такие часы раньше отказывались.
  for (const typed of ["8,3", "4,1", "1,1", "2,2", "9,2", "2,25", "2,250", "24"]) expect(hoursError(typed)).toBe("");
  expect(hoursError("2,255")).toBe("Не больше двух знаков после запятой");
  for (const typed of ["1,001", "1,003", "1,000001"]) expect(coefficientError(typed)).toBe("");
  expect(coefficientError("1,0000001")).toBe("много знаков");
  expect(cellSummary({ allowed: true, stars: 4, coefficient: "1.200000" })).toBe("4★ · коэфф. 1,2");
  expect(cellSummary({ allowed: false, stars: 0, coefficient: "1" })).toBe("не допущен · коэфф. 1");
  expect(cellSummary(undefined)).toBe("не задано");
  expect(operationLabel("CUT_WIRE_auto | Резка", "CUT_WIRE_auto")).toBe("Резка");
  expect(operationLabel("", "CUT")).toBe("CUT");
  expect(shortName("Волков Дмитрий")).toBe("Волков Д.");
});

it("saves edits of two operators with one button (walk 08.12: only the selected operator was saved)", async () => {
  const server = skillsServer([]);
  render(<SkillsForm operators={operators} close={() => undefined} />);

  // Операции — строки, люди — колонки; код операции не заменяет название.
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Операция", "Волков Д.", "Смирнова Е."]);
  expect(within(table).getByRole("rowheader", { name: "Резка" })).toHaveAttribute("title", "CUT_WIRE_auto");

  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Надеть ТТК — Смирнова Елена"), { target: { value: "0" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить 2 изменения" }));

  await waitFor(() => expect(server.puts).toHaveLength(1));
  expect(server.puts[0].operators).toEqual([
    { operator_id: VOLKOV, expected: [], skills: [{ operation_code: "INS_WRAP", allowed: true, stars: 2, coefficient: "1" }] },
    { operator_id: SMIRNOVA, expected: [], skills: [{ operation_code: "INS_TUT", allowed: true, stars: 0, coefficient: "1" }] },
  ]);
  expect(await screen.findByText("Сохранено: 2 изменения у 2 монтажников.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
});

it.each([["1,2", "1.2"], ["1.2", "1.2"], ["1,", "1"]])("takes the coefficient «%s» as %s", async (typed, sent) => {
  const server = skillsServer([{ operator_id: VOLKOV, operation_code: "INS_WRAP", allowed: true, stars: 3, coefficient: "1.500000" }]);
  render(<SkillsForm operators={operators} close={() => undefined} />);
  await screen.findByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Коэффициент" }));
  const field = screen.getByLabelText("Коэффициент: Намотка ленты — Волков Дмитрий");
  expect(field).toHaveValue("1,5");
  // Без допуска коэффициента нет — «—», не поле.
  expect(screen.queryByLabelText("Коэффициент: Надеть ТТК — Волков Дмитрий")).toBeNull();
  fireEvent.change(field, { target: { value: typed } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить 1 изменение" }));

  await waitFor(() => expect(server.puts).toHaveLength(1));
  expect(server.puts[0].operators[0]).toEqual({
    operator_id: VOLKOV,
    expected: [{ operation_code: "INS_WRAP", allowed: true, stars: 3, coefficient: "1.500000" }],
    skills: [{ operation_code: "INS_WRAP", allowed: true, stars: 3, coefficient: sent }],
  });
});

it("shows a stored coefficient with a comma and refuses «abc» under the field", async () => {
  const server = skillsServer([{ operator_id: VOLKOV, operation_code: "INS_WRAP", allowed: true, stars: 3, coefficient: "1.200000" }]);
  render(<SkillsForm operators={operators} close={() => undefined} />);
  await screen.findByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Коэффициент" }));
  const field = screen.getByLabelText("Коэффициент: Намотка ленты — Волков Дмитрий");
  expect(field).toHaveValue("1,2");

  fireEvent.change(field, { target: { value: "abc" } });
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(within(field.closest("td")!).getByText("не число")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Не сохранено: исправьте 1 поле коэффициента");
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  expect(server.puts).toHaveLength(0);
});

it("asks before closing with unsaved edits, and closes at once without them", async () => {
  skillsServer([]);
  const close = vi.fn();
  render(<SkillsForm operators={operators} close={close} />);
  await screen.findByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  expect(close).toHaveBeenCalledTimes(1);

  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий"), { target: { value: "no" } });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  const ask = screen.getByRole("dialog", { name: "Несохранённые изменения компетенций" });
  expect(ask).toHaveTextContent("Не сохранено 1 изменение: Волков Дмитрий");
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
  expect(close).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий")).toHaveValue("no");
});

it("shows the server's refusal next to the button and keeps the edits when another computer changed the matrix", async () => {
  const server = skillsServer([], { status: 409, detail: "Компетенции изменены на другом компьютере: Смирнова Елена. Ваши правки не записаны — загрузите таблицу заново." });
  render(<SkillsForm operators={operators} close={() => undefined} />);
  await screen.findByRole("table");
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Смирнова Елена"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить 1 изменение" }));

  const footer = (await screen.findByRole("alert")).closest("footer")!;
  expect(footer).toHaveTextContent("изменены на другом компьютере: Смирнова Елена");
  expect(within(footer).getByRole("button", { name: "Сохранить 1 изменение" })).toBeDisabled();
  expect(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Смирнова Елена")).toHaveValue("4");
  expect(server.rows()).toEqual([]);
  expect(within(footer).getByRole("button", { name: "Загрузить заново, отменив 1 правку" })).toBeEnabled();
});

it("moves between cells with arrow keys, clears with Delete and shows both values in the cell tooltip", async () => {
  skillsServer([{ operator_id: VOLKOV, operation_code: "INS_TUT", allowed: true, stars: 4, coefficient: "1.200000" }]);
  render(<SkillsForm operators={operators} close={() => undefined} />);
  await screen.findByRole("table");
  const first = screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий");
  first.focus();
  fireEvent.keyDown(first, { key: "ArrowRight" });
  expect(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Смирнова Елена")).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
  expect(screen.getByLabelText("Допуск и звёзды: Надеть ТТК — Смирнова Елена")).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
  const volkov = screen.getByLabelText("Допуск и звёзды: Надеть ТТК — Волков Дмитрий");
  expect(volkov).toHaveFocus();
  expect(volkov.closest("td")).toHaveAttribute("title", "Волков Дмитрий: 4★ · коэфф. 1,2");
  fireEvent.keyDown(volkov, { key: "Delete" });
  expect(volkov).toHaveValue("");
  expect(screen.getByRole("button", { name: "Сохранить 1 изменение" })).toBeEnabled();

  // В коэффициенте стрелка вниз перескакивает клетки без допуска.
  fireEvent.keyDown(volkov, { key: "Delete" });
  fireEvent.change(volkov, { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Резка — Волков Дмитрий"), { target: { value: "1" } });
  fireEvent.click(screen.getByRole("button", { name: "Коэффициент" }));
  const top = screen.getByLabelText("Коэффициент: Намотка ленты — Волков Дмитрий");
  top.focus();
  fireEvent.keyDown(top, { key: "ArrowDown" });
  expect(screen.getByLabelText("Коэффициент: Надеть ТТК — Волков Дмитрий")).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: "Enter" });
  expect(screen.getByLabelText("Коэффициент: Резка — Волков Дмитрий")).toHaveFocus();
  // Справа от Волкова в этих строках у Смирновой допуска нет — стрелка вправо остаётся на месте.
  fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
  expect(screen.getByLabelText("Коэффициент: Резка — Волков Дмитрий")).toHaveFocus();
});

/** Сервер календаря: `versions` — что отдаёт каждый следующий GET (последний повторяется); `refuse` — ответ на PUT. */
function calendarServer(versions: unknown[], refuse?: { status: number; detail: string }) {
  let reads = 0;
  const puts: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      puts.push(JSON.parse(String(init.body)));
      return refuse ? json({ detail: refuse.detail }, refuse.status) : new Response(null, { status: 204 });
    }
    if (path === "/api/production/calendar") return json(versions[Math.min(reads++, versions.length - 1)]);
    throw new Error(`Unexpected request: ${path}`);
  });
  return puts;
}

const shift = { weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30", breaks: [["13:00", "13:30"]], effective_hours: "7.00" };

it("takes «7,5» hours of net time and refuses «75» under the field", async () => {
  const puts = calendarServer([{ holidays: [], absences: [], shift }]);
  const close = vi.fn();
  render(<CalendarForm operators={operators} close={close} />);
  const hours = await screen.findByLabelText("Чистое время, ч");
  await waitFor(() => expect(hours).toHaveValue("7"));

  fireEvent.change(hours, { target: { value: "75" } });
  expect(screen.getByText("Больше 0 и не больше 24 ч")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сохранить календарь" })).toBeDisabled();

  fireEvent.change(hours, { target: { value: "7,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect((puts[0] as { shift: { effective_hours: string } }).shift.effective_hours).toBe("7.5");
  // Сверка на сервере: вместе с записью уходит то, что окно видело при открытии.
  expect((puts[0] as { expected: unknown }).expected).toEqual({ holidays: [], absences: [], shift });
  await waitFor(() => expect(close).toHaveBeenCalled());
});

it("warns about overlapping absences of one person before saving", async () => {
  calendarServer([{ holidays: [], absences: [{ id: "a1", operator_id: VOLKOV, from_date: "2026-12-14", to_date: "2026-12-20", kind: "Отпуск" }], shift }]);
  render(<CalendarForm operators={operators} close={() => undefined} />);
  const offDays = await screen.findByRole("region", { name: "Нерабочие дни и отсутствия" });
  await waitFor(() => expect(within(offDays).getAllByRole("row")).toHaveLength(2));
  expect(screen.queryByText(/Отсутствия пересекаются/)).toBeNull();

  fireEvent.change(within(offDays).getByLabelText("Вид"), { target: { value: "Больничный" } });
  fireEvent.change(within(offDays).getByLabelText("С"), { target: { value: "2026-12-16" } });
  fireEvent.click(within(offDays).getByRole("button", { name: "Добавить отсутствие" }));
  expect(screen.getByText(/Отсутствия пересекаются/)).toHaveTextContent("Волков Дмитрий: отпуск 14.12.2026–20.12.2026 и больничный 16.12.2026");
  expect(overlappingAbsences([
    { operator_id: VOLKOV, from_date: "2026-12-01", to_date: "2026-12-02", kind: "Отгул" },
    { operator_id: SMIRNOVA, from_date: "2026-12-01", to_date: "2026-12-02", kind: "Отгул" },
    { operator_id: VOLKOV, from_date: "2026-12-03", to_date: "2026-12-03", kind: "Отгул" },
  ])).toEqual([]);
});

it("shows the server's refusal next to the button and keeps what was typed when another computer changed the calendar", async () => {
  const puts = calendarServer([
    { holidays: [], absences: [], shift },
    { holidays: ["2026-12-31"], absences: [], shift },
  ], { status: 409, detail: "Календарь изменён на другом компьютере — ваши правки не записаны. Загрузите календарь заново." });
  const close = vi.fn();
  render(<CalendarForm operators={operators} close={close} />);
  fireEvent.change(await screen.findByLabelText("Нерабочий день"), { target: { value: "2027-01-02" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить календарь" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Добавить праздник" }));
  fireEvent.change(screen.getByLabelText("Чистое время, ч"), { target: { value: "7,8" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));

  const footer = (await screen.findByRole("alert")).closest("footer")!;
  expect(footer).toHaveTextContent("Календарь изменён на другом компьютере");
  expect(puts).toHaveLength(1);
  expect(close).not.toHaveBeenCalled();
  // Набранное не пропало, повторно сохранить нельзя — только загрузить заново.
  expect(screen.getByRole("button", { name: "Удалить нерабочий день 02.01.2027" })).toBeInTheDocument();
  expect(screen.getByLabelText("Чистое время, ч")).toHaveValue("7,8");
  expect(within(footer).getByRole("button", { name: "Сохранить календарь" })).toBeDisabled();
  fireEvent.click(within(footer).getByRole("button", { name: "Загрузить заново, отменив свои правки" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Удалить нерабочий день 31.12.2026" })).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: "Удалить нерабочий день 02.01.2027" })).toBeNull();
});

it("refuses net time above the shift without breaks, client side, with the limit in the text (PROD-22)", async () => {
  const puts = calendarServer([{ holidays: [], absences: [], shift: { ...shift, start: "09:00", finish: "18:00", breaks: [["13:00", "14:00"]] } }]);
  render(<CalendarForm operators={operators} close={() => undefined} />);
  const hours = await screen.findByLabelText("Чистое время, ч");
  await waitFor(() => expect(hours).toHaveValue("7"));

  fireEvent.change(hours, { target: { value: "9" } });
  expect(screen.getByText("Чистое время не может быть больше смены без перерывов (8 ч)")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сохранить календарь" })).toBeDisabled();

  fireEvent.change(hours, { target: { value: "8" } });
  expect(screen.queryByText(/больше смены без перерывов/)).toBeNull();
  // Перерыв удлинили — прежние 8 ч стали больше смены.
  fireEvent.change(screen.getByLabelText("Перерыв до"), { target: { value: "15:00" } });
  expect(screen.getByText("Чистое время не может быть больше смены без перерывов (7 ч)")).toBeInTheDocument();
  expect(puts).toHaveLength(0);
  expect(shiftNetHours({ start: "09:00", finish: "18:00", breaks: [["13:00", "14:00"], ["13:30", "14:30"]] })).toBe(7.5);
  expect(hoursError("8", 7.5)).toBe("Чистое время не может быть больше смены без перерывов (7,5 ч)");
});

it("says why «Добавить отсутствие» is off when «по» is earlier than «с» (PROD-23)", async () => {
  calendarServer([{ holidays: [], absences: [], shift }]);
  render(<CalendarForm operators={operators} close={() => undefined} />);
  const offDays = await screen.findByRole("region", { name: "Нерабочие дни и отсутствия" });
  fireEvent.change(within(offDays).getByLabelText("С"), { target: { value: "2026-12-30" } });
  const to = within(offDays).getByLabelText("По");
  fireEvent.change(to, { target: { value: "2026-12-20" } });

  expect(within(offDays).getByText("Дата «по» раньше даты «с»")).toBeInTheDocument();
  expect(within(offDays).getByRole("button", { name: "Добавить отсутствие" })).toBeDisabled();
  fireEvent.change(to, { target: { value: "2026-12-31" } });
  expect(within(offDays).queryByText("Дата «по» раньше даты «с»")).toBeNull();
  expect(within(offDays).getByRole("button", { name: "Добавить отсутствие" })).toBeEnabled();
});

it("closes the window after «Сохранить» from the close question (PROD-24)", async () => {
  const server = skillsServer([]);
  const close = vi.fn();
  render(<SkillsForm operators={operators} close={close} />);
  await screen.findByRole("table");
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Намотка ленты — Волков Дмитрий"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  const ask = screen.getByRole("dialog", { name: "Несохранённые изменения компетенций" });
  fireEvent.click(within(ask).getByRole("button", { name: "Сохранить 1 изменение" }));

  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
  expect(server.puts).toHaveLength(1);
});

it("does not offer a save after a failed load and says the list did not load", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Сервер недоступен" }, 500));
  render(<SkillsForm operators={operators} close={() => undefined} />);

  expect(await screen.findByText(/Список компетенций не загрузился/)).toBeInTheDocument();
  expect(screen.queryByText(/Нет выданных техкарт/)).toBeNull();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();

  const server = skillsServer([]);
  fireEvent.click(screen.getByRole("button", { name: "Загрузить ещё раз" }));
  await screen.findByRole("table");
  expect(screen.queryByText(/Список компетенций не загрузился/)).toBeNull();
  expect(server.puts).toHaveLength(0);
});
