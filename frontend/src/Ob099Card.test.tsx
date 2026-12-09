import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { MachineQueueRow } from "./machineQueueApi";
import type { MachineRow, Ob099MachineCard, UnitSetup } from "./machinesApi";
import { MachinesPage } from "./MachinesPage";
import { Ob099CardView, pressStatus } from "./Ob099Card";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const PRESS: MachineRow = {
  key: "machine:u99", kind: "machine", equipment_id: "u99", inventory: "ОБ.099.1",
  name: "Пресс сервоприводный для опрессовки контактов", pc: "ПК-ПРЕСС-1", ip: "192.0.2.10",
  service: "Агент ERP · станок", version: "1.0.0", link: { code: "ok", text: "На связи", tone: "ok" },
  last_seen: "2026-11-19T10:00:00+03:00", device: "ПЛК пресса", state: { text: "Работа", tone: "ok" }, card: true, others: "",
  article: "BZW-SF4040T", site: "ЦАР", operations: ["Опрессовка терминалов"], family: "Опрессовка", controlled: true,
};

function card(overrides: Partial<Ob099MachineCard> = {}, live: Partial<NonNullable<Ob099MachineCard["live"]>> = {}): Ob099MachineCard {
  return {
    kind: "ob099_fins", equipment_id: "u99", inventory: "ОБ.099.1", name: PRESS.name, pc: PRESS.pc, ip: PRESS.ip,
    service: PRESS.service, service_version: "FINS/UDP", bridge_version: "1.0.3",
    link: { code: "ok", text: "На связи", tone: "ok" }, reported_at: "2026-11-19T10:00:00+03:00", age_seconds: 2, error: "",
    live: {
      state: { text: "Готов", tone: "ok" },
      alarms: [{ code: "W83.06", text: "Ресурс ножа отсечки отходов исчерпан", tone: "danger" }],
      job: { product: "61117-4", wire: "A", terminal: "61117-4", applicator: "A-12", equipment_no: "ТЕСТ-0001" },
      crimp: { height_mm: 2.5, tolerance_mm: 0.05, height_min_mm: 0.5, height_max_mm: 4, cfm_on: false, work_mode: true },
      counters: { total_set: 1400, batch_set: 700, total_done: 156, batch_done: 156 },
      tools: [
        { name: "Нож обжима", life: 99999, used: 3406, left: 96593, used_pct: 3.4, tone: "ok" },
        { name: "Нож отсечки отходов", life: 99999, used: 99999, left: 0, used_pct: 100, tone: "danger" },
      ],
      ...live,
    },
    today: {
      day: "2026-11-19", total: 52, ok: 44, ng: 8, ng_pct: 15.4,
      ng_reasons: [{ text: "Отклонение кривой усилия (CFM)", count: 8 }],
      last: { at: "2026-11-19T09:58:12+03:00", result: "NG", peak: 611, terminal: "61117-4", applicator: "A-12" },
      alarms: [{ text: "Брак обжима (CFM)", count: 8, last_at: "2026-11-19T09:58:13+03:00" }],
    },
    ...overrides,
  };
}

const SETUP: UnitSetup = {
  unit_id: "u99", inventory: "ОБ.099.1", name: PRESS.name, model: "BZW-SF4040T", requires_setup: { code: "full", label: "полная" },
  reason: "", parameters: [
    { key: "applicator", label: "Аппликатор", unit: "", source: "оснастка", source_field: "", register: "" },
    { key: "crimp_height_mm", label: "Высота обжима жилы", unit: "мм", source: "контакт", source_field: "", register: "" },
  ],
  configuration: null, references: [], open_tasks: [], online: true,
  history: [{ at: "2026-11-18T15:00:00+03:00", by: "Иван", operation: "", reason: "смена аппликатора", values: { crimp_height_mm: "1.15" } }],
};

const ROW: MachineQueueRow = {
  key: "t1:o1:4", task_id: "t1", operation_id: "o1", task_number: "РЗ-0035", project: "663К.2", item: "КБ4.1", pf: "ПФ", etk_position: 4,
  step: "Опрессовка", planned: "700", done: "186", left: "514", etk: [], warnings: [], job: null, planned_start: "2026-12-08T08:00:00+03:00",
  crimp: [{ terminal: "39-00-0039", wire: "ПуГВ", section: "0,5", applicator: "A-0039", crimp_height: "2,50 ± 0,05", pull_force: null }],
};
const ROW2: MachineQueueRow = { ...ROW, key: "t2:o2:3", task_id: "t2", operation_id: "o2", task_number: "РЗ-0031", project: "708К.4", item: "КБ2", etk_position: 3,
  planned: "240", done: "0", left: "240", crimp: [{ terminal: "0-0350218-2", wire: "МГТФ", section: "0,35", applicator: "A-0218", crimp_height: null, pull_force: null }] };
const ETK = { card: { document: { operations: [{ position: 4, code: "PRS", fields: { crimpEnds: [
  { ends: ["A"], art: "39-00-0039", wire: "ПуГВ", section: "0,5", applicator: "A-0039", crimpHeight: "2,50 ± 0,05" }] } }] } }, focus: { position: 4, positions: [4], code: "PRS" } };

/** Ответы сервера карточки пресса: наладка, журнал работ, очередь пресса, ЭТК; всё прочее — список оборудования. */
function serve(setup: UnitSetup = SETUP, press = card(), rows: MachineQueueRow[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = decodeURIComponent(String(input));
    if (url.includes("/setup-model/")) return json(setup);
    if (url.includes("machine-queue")) return json({ equipment_id: "u99", inventory: "ОБ.099.1", version: "v1", rows });
    if (url.endsWith("/etk")) return json(ETK);
    if (url.endsWith("/u99")) return json(press);
    if (url.includes("manual-jobs")) return json({ date_from: "2026-11-13", date_to: "2026-11-19", rows: [], can_edit: false });
    return json({ now: "2026-11-19T10:00:02+03:00", rows: [PRESS] });
  });
}

afterEach(() => { vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

it("puts the press state, link time and next step in one strip, counters and blade wear in one line", async () => {
  serve();
  render(<Ob099CardView card={card()} header={{ title: "ОБ.099.1", close: () => undefined }} />);
  const strip = screen.getByRole("status", { name: "Состояние пресса" });
  expect(within(strip).getByText("Готов")).toBeTruthy();
  expect(strip.textContent).toMatch(/на связи \d\d:\d\d/);
  expect(screen.getByRole("list", { name: "Предупреждения пресса" }).textContent).toContain("Ресурс ножа отсечки отходов исчерпан");
  const line = screen.getByLabelText("Счётчики и ресурс");
  expect(within(line).getByText("156 из 700")).toBeTruthy();
  expect(within(line).getByText("156 из 1 400")).toBeTruthy();  // «Всего» with the press total set
  expect(within(line).getByText("100,0 %").className).toContain("tone-danger");
  expect(within(line).getByText("3,4 %")).toBeTruthy();
  expect(within(line).getByText("выключен — брак не будет замечен").className).toContain("tone-warn");
  expect(within(line).getByText("52 обжимов · брак 8 (15,4 %)").className).toContain("tone-danger");
  // Not running: no «Последний». The header holds only «Закрыть»; the day's journal moved into the folds.
  expect(within(line).queryByText("Последний")).toBeNull();
  const head = screen.getByRole("heading", { name: "ОБ.099.1" }).parentElement!;
  expect(within(head).getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть"]);
  expect(await screen.findByRole("table", { name: "Параметры пресса" })).toBeTruthy();
});

it("names the state, alarm and running work in words with the next step", () => {
  expect(pressStatus(card({}, { state: { text: "Авария", tone: "danger" },
    alarms: [{ code: "W80.03", text: "Брак обжима (CFM)", tone: "danger" }] }))).toMatchObject(
    { title: "Авария: Брак обжима (CFM)", tone: "danger", hint: "Устраните причину и сбросьте аварию на пульте пресса" });
  expect(pressStatus(card({}, { state: { text: "Работа", tone: "ok" } }))).toMatchObject(
    { title: "Обжимает 156 из 700", tone: "neutral", hint: "Наладку меняйте после остановки" });
  expect(pressStatus(card({}, { state: { text: "Работа", tone: "ok" } })).link).toMatch(/^на связи \d\d:\d\d$/);
  expect(pressStatus(card({}, { state: { text: "Нужен сброс", tone: "warn" } }))).toMatchObject({ tone: "warn", hint: "Сбросьте пресс на его пульте" });
  expect(pressStatus(card(), "Сверьте пресс с ЭТК")).toMatchObject({ title: "Готов", hint: "Сверьте пресс с ЭТК" });
  // What is wrong goes into the title, what to do — to the right.
  expect(pressStatus(card(), { note: "высота жилы не по ЭТК", hint: "Выставьте 2,50 мм на пульте" }))
    .toMatchObject({ title: "Готов · высота жилы не по ЭТК", tone: "warn", hint: "Выставьте 2,50 мм на пульте" });
  expect(pressStatus(card())).toMatchObject({ hint: "Пресс готов — можно обжимать" });
  expect(pressStatus(card({ live: null }))).toMatchObject({ title: "ПК пресса на связи, пресс ещё не ответил", tone: "warn" });
  const gone = pressStatus(card({ link: { code: "stale", text: "Нет связи с ПК станка", tone: "danger" }, age_seconds: 75 }));
  expect(gone).toMatchObject({ title: "Нет связи с прессом", tone: "danger", hint: "Включите ПК пресса — карточка обновится сама" });
  expect(gone.link).toMatch(/^ПК пресса не отвечает с \d\d\.\d\d \d\d:\d\d, 1 мин назад$/);
  // The PC answers, the press does not: operator words and what to check, never the agent's line (it stays in «Подключение»).
  const mute = pressStatus(card({ link: { code: "no_plc", text: "ПЛК не отвечает", tone: "danger" }, error: "FINS: socket closed", age_seconds: 4 }));
  expect(mute).toMatchObject({ title: "Пресс не отвечает", tone: "danger",
    hint: "Проверьте, что пресс включён и кабель связи с ПК подключён — карточка обновится сама" });
  expect(mute.link).toMatch(/^ПК пресса на связи, сигнал \d\d\.\d\d \d\d:\d\d, 4 с назад · ниже серым — последние значения$/);
  expect(JSON.stringify(mute)).not.toMatch(/FINS|ПЛК/);
});

it("greys the last press values once when the PC is gone and keeps no alarm list from stale words", async () => {
  serve();
  const { container } = render(<Ob099CardView canWrite card={card({ link: { code: "stale", text: "Нет связи с ПК станка", tone: "danger" }, age_seconds: 75 })} />);
  expect(screen.getByText("Нет связи с прессом")).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Предупреждения пресса" })).toBeNull();
  expect(container.querySelector(".ob099-counters.old")).not.toBeNull();
  expect(screen.getByText(/^значения на \d\d\.\d\d \d\d:\d\d$/)).toBeTruthy();
  const table = await screen.findByRole("table", { name: "Параметры пресса" });
  expect(within(table).getByRole("columnheader", { name: /^На прессе · \d\d\.\d\d \d\d:\d\d$/ })).toBeTruthy();
  // Stale words never fill «Настроено»: empty, with the order to type it from the press panel.
  expect((within(table).getByLabelText("Высота обжима жилы, настроено") as HTMLInputElement).value).toBe("");
  expect(within(table).getAllByText("введите с пульта").length).toBeGreaterThan(0);
  expect(await screen.findByText("Нет связи — введите «Настроено» с пульта пресса")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Записать наладку" })).toBeDisabled();
});

it("has no «На прессе» column when the press never answered", async () => {
  serve();
  render(<Ob099CardView card={card({ live: null })} />);
  const table = await screen.findByRole("table", { name: "Параметры пресса" });
  expect(within(table).queryByRole("columnheader", { name: /На прессе/ })).toBeNull();
  expect(screen.getByText("ПК пресса на связи, пресс ещё не ответил")).toBeTruthy();
});

it("keeps the day's crimps, NG reasons, alarms, setup journal, work journal and connection in folds, the connection last", async () => {
  serve();
  const { container } = render(<Ob099CardView card={card({ error_raw: "mbd: bus refused" })} header={{ title: "ОБ.099.1", close: () => undefined }} />);
  await screen.findByRole("table", { name: "Параметры пресса" });
  const folds = [...container.querySelectorAll<HTMLDetailsElement>(".ob099-folds > details")];
  expect(folds.map((fold) => fold.open)).toEqual([false, false, false, false]);
  expect(folds.map((fold) => fold.querySelector("summary")!.firstChild!.textContent))
    .toEqual(["Обжимы и аварии", "Журнал наладки", "Журнал работ", "Подключение"]);
  const summary = (index: number) => folds[index].querySelector("summary")!.textContent;
  expect(summary(0)).toMatch(/^Обжимы и аварии · за 19\.11 · 52 обжимов, брак 8, аварий 8$/);
  expect(summary(3)).toBe("Подключение · ПК ПК-ПРЕСС-1, 192.0.2.10, агент 1.0.3 · есть ошибка агента");
  await waitFor(() => expect(summary(1)).toMatch(/^Журнал наладки · последняя \d\d\.11 \d\d:\d\d, Иван$/));
  fireEvent.click(folds[0].querySelector("summary")!);
  const crimps = within(folds[0]).getByRole("region", { name: "Обжимы за 19.11" });
  expect(within(crimps).getByText("8 · 15,4 %").className).toContain("tone-danger");
  expect(within(crimps).getByText(/^\d\d\.11 \d\d:58 · брак · пик 611$/)).toBeTruthy();
  expect(within(within(folds[0]).getByRole("region", { name: "Причины брака за 19.11" })).getByText("Отклонение кривой усилия (CFM)")).toBeTruthy();
  expect(within(within(folds[0]).getByRole("region", { name: "Аварии за 19.11" })).getByText(/^8 · последняя \d\d\.11 \d\d:58$/)).toBeTruthy();
  fireEvent.click(folds[1].querySelector("summary")!);
  expect(within(folds[1]).getByRole("region", { name: "Журнал наладки" }).textContent).toContain("без задания: смена аппликатора");
  expect(within(folds[1]).getByRole("region", { name: "Журнал наладки" }).textContent).toContain("Высота обжима жилы 1,15");
  fireEvent.click(folds[3].querySelector("summary")!);
  expect(within(within(folds[3]).getByRole("region", { name: "Подключение" })).getByText("ТЕСТ-0001")).toBeTruthy();
  expect(folds[3].textContent).toContain("mbd: bus refused");
});

it("opens the press card from «Оборудование» with «Закрыть» only in the header", async () => {
  const fetch = serve();
  render(<MachinesPage canWrite />);
  fireEvent.click(within(await screen.findByRole("region", { name: "Опрессовка" })).getByText("ОБ.099.1"));
  const dialog = await screen.findByRole("dialog", { name: /ОБ\.099\.1/ });
  await within(dialog).findByRole("table", { name: "Параметры пресса" });
  const head = within(dialog).getByRole("heading", { level: 2 }).parentElement!;
  expect(within(head).getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть"]);
  expect(within(dialog).queryByText(/Ручная работа|Наладка · ждёт/)).toBeNull();
  await waitFor(() => expect(fetch.mock.calls.some(([input]) => decodeURIComponent(String(input)).includes("/setup-model/ОБ.099.1"))).toBe(true));
  await waitFor(() => expect(fetch.mock.calls.some(([input]) => decodeURIComponent(String(input)).includes("machine-queue?equipment_id=u99"))).toBe(true));
});

const TASK = { id: "s1", version: 1, status: "Назначена", operation: "РЗ-0035 · Опрессовка · ЭТК 4", planned_start: "2026-12-08T08:00:00+03:00",
  planned_finish: null, mine: true, can_confirm: true, source: { task_id: "t1", operation_id: "o1", etk_position: 4 } };

it("lists the press queue with plan date, terminal, wire, applicator, done count, the press counter on the chosen row and the swap warning", async () => {
  const press = card({}, { job: { product: "039-05", wire: "A", terminal: "39-00-0039", applicator: "A-0039", equipment_no: "ТЕСТ-0001" } });
  serve({ ...SETUP, open_tasks: [TASK] }, press, [ROW, ROW2]);
  render(<Ob099CardView card={press} canWrite />);
  const queue = await screen.findByRole("radiogroup", { name: "Что обжимаем" });
  const first = await within(queue).findByRole("radio", { name: /РЗ-0035 · 663К\.2 · КБ4\.1/ });
  expect((first as HTMLInputElement).checked).toBe(true);
  const label = first.closest("label")!;
  expect(label.textContent).toContain("план 08.12");
  expect(label.textContent).toContain("клемма 39-00-0039 · провод ПуГВ 0,5 мм² · аппликатор A-0039 · ЭТК 4");
  expect(within(label).getByText("186 из 700")).toBeTruthy();
  // The press counter says «по счётчику пресса» only on the chosen row whose plan equals the batch set on the press.
  expect(label.textContent).toContain("по счётчику пресса 156 из 700");
  const other = within(queue).getByRole("radio", { name: /РЗ-0031/ }).closest("label")!;
  expect(other.textContent).not.toContain("по счётчику пресса");
  expect(other.textContent).toContain("другой аппликатор — смена");
  expect(other.textContent).toContain("0 из 240");
  expect(within(queue).getByRole("radio", { name: /Без задания/ })).toBeTruthy();
  // The bottom bar names the task and counts only the comparable rows (terminal, applicator, core height).
  const bar = screen.getByLabelText("Команда наладки");
  expect(bar.textContent).toContain("По заданию РЗ-0035 · КБ4.1");
  expect(within(bar).getByRole("button", { name: "Подтвердить наладку" })).toBeTruthy();
});

it("a queue row without a setup task is the instruction mode with the reason filled from the row", async () => {
  const press = card({}, { job: { product: "039-05", wire: "A", terminal: "39-00-0039", applicator: "A-0039", equipment_no: "ТЕСТ-0001" },
    crimp: { height_mm: 2.5, tolerance_mm: 0.05, height_min_mm: 0.5, height_max_mm: 6, cfm_on: true, work_mode: true } });
  const fetch = serve({ ...SETUP, open_tasks: [], parameters: [SETUP.parameters[1]] }, press, [ROW]);
  render(<Ob099CardView card={press} canWrite />);
  const radio = (await screen.findByRole("radio", { name: /РЗ-0035/ })) as HTMLInputElement;
  expect(radio.checked).toBe(false);  // nothing chosen by anyone → «Без задания», never a queue row by itself
  expect((screen.getByRole("radio", { name: /Без задания/ }) as HTMLInputElement).checked).toBe(true);
  fireEvent.click(radio);
  expect(radio.checked).toBe(true);
  expect((screen.getByRole("textbox", { name: "Причина" }) as HTMLInputElement).value).toBe("по заданию РЗ-0035 · операция ЭТК 4");
  const button = await screen.findByRole("button", { name: "Записать наладку" });
  await waitFor(() => expect(button).not.toBeDisabled());
  fireEvent.click(button);
  await screen.findByText(/^Записано в ERP \d\d:\d\d$/);
  const post = fetch.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(String(post[1]!.body))).toMatchObject({ task_id: null, reason: "по заданию РЗ-0035 · операция ЭТК 4", contact: "39-00-0039" });
});

it("while the press crimps the fields are locked, the setup is shown as confirmed and the last crimp is on the counters line", async () => {
  const press = card({}, { state: { text: "Работа", tone: "ok" } });
  serve({ ...SETUP, open_tasks: [TASK], configuration: { values: { crimp_height_mm: "2.50", applicator: "A-0039" }, wire: "", contact: "39-00-0039",
    set_by: "Иван", set_at: "2026-11-19T09:20:00+03:00", version: 3 }, history: [{ at: "2026-11-19T09:20:00+03:00", by: "Иван", operation: "РЗ-0035", reason: "", values: {} }] },
  press, [ROW]);
  render(<Ob099CardView card={{ ...press, today: { ...press.today, last: { at: "2026-11-19T09:58:12+03:00", result: "OK", peak: 1846, terminal: "39-00-0039", applicator: "A-0039" } } }} canWrite />);
  expect(screen.getByRole("status", { name: "Состояние пресса" }).textContent).toContain("Обжимает 156 из 700");
  const line = screen.getByLabelText("Счётчики и ресурс");
  expect(within(line).getByText("Последний")).toBeTruthy();
  expect(within(line).getByText("09:58:12")).toBeTruthy();
  expect(within(line).getByText("годный · пик 1 846")).toBeTruthy();
  const bar = await screen.findByLabelText("Команда наладки");
  await waitFor(() => expect(bar.textContent).toMatch(/Наладка подтверждена \d\d:\d\d · по ЭТК/));
  expect(within(bar).getByRole("button", { name: "Изменить наладку" })).toBeDisabled();
  expect(within(bar).queryByRole("button", { name: "Подтвердить наладку" })).toBeNull();
  const input = screen.getByLabelText("Высота обжима жилы, настроено") as HTMLInputElement;
  expect(input.disabled).toBe(true);
  expect(input.value).toBe("2,50");
});

it("incoming instruction context offers the ETK operation as the source, never a load or start command", async () => {
  serve();
  render(<Ob099CardView card={card()} incoming={{ taskId: "t1", operationId: "o1", loadRequested: true, action: {
    etk_position: 3, equipment_id: "u99", inventory_number: "ОБ.099.1", display_name: "Опрессовка", model: null, card_kind: "ob099",
    connectivity: { state: "ok", fresh: true, last_seen: null }, open_permitted: true, load_permitted: false, can_open: true, can_load: false,
    source: null, blocker: "Загрузка задания на пресс не поддерживается" } }} />);
  expect((await screen.findByRole("radio", { name: /Операция ЭТК 3 · из инструкции/ }) as HTMLInputElement).checked).toBe(true);
  expect(screen.queryByRole("button", { name: /Загрузить|Пуск|Записать в пресс/ })).not.toBeInTheDocument();
});

it("the setup journal marks an «как есть» entry with its reason and each deviation", async () => {
  serve({ ...SETUP, history: [{ at: "2026-11-19T09:20:00+03:00", by: "Иван", operation: "РЗ-0035", reason: "", values: { crimp_height_mm: "2.58" },
    as_is: true, as_is_reason: "проба на образцах", deviations: [{ parameter: "Высота обжима жилы", required: "2,50 ± 0,05 мм (из ЭТК · допуск 2,45–2,55)",
      on_machine: "2,58 мм", recorded: "2,58" }] }] });
  const { container } = render(<Ob099CardView card={card()} />);
  await screen.findByRole("table", { name: "Параметры пресса" });
  const fold = [...container.querySelectorAll<HTMLDetailsElement>(".ob099-folds > details")][1];
  fireEvent.click(fold.querySelector("summary")!);
  expect(within(fold).getByText(/^как есть: проба на образцах · Высота обжима жилы: нужно 2,50 ± 0,05 мм \(из ЭТК · допуск 2,45–2,55\), на прессе 2,58 мм, записано 2,58$/)
    .className).toContain("tone-warn");
});

it("the setup journal shows a difference from an ETK nominal without tolerance plainly, not as «как есть»", async () => {
  serve({ ...SETUP, history: [{ at: "2026-11-19T09:20:00+03:00", by: "Иван", operation: "РЗ-0035", reason: "", values: { crimp_height_mm: "2.58" },
    as_is: false, as_is_reason: "", deviations: [{ parameter: "Высота обжима жилы", required: "2,50 мм (из ЭТК · допуск не задан, отличие +0,08 мм)",
      on_machine: "", recorded: "2,58" }] }] });
  const { container } = render(<Ob099CardView card={card()} />);
  await screen.findByRole("table", { name: "Параметры пресса" });
  const fold = [...container.querySelectorAll<HTMLDetailsElement>(".ob099-folds > details")][1];
  fireEvent.click(fold.querySelector("summary")!);
  expect(within(fold).getByText("отличие от ЭТК: Высота обжима жилы 2,58 — 2,50 мм (из ЭТК · допуск не задан, отличие +0,08 мм)").className)
    .toContain("machine-muted");
  expect(within(fold).queryByText(/как есть/)).toBeNull();
});

it("the setup journal says a setup by task was not checked against the ETK when the server could not read it", async () => {
  serve({ ...SETUP, history: [{ at: "2026-11-19T09:20:00+03:00", by: "Иван", operation: "РЗ-0035", reason: "", values: { crimp_height_mm: "2.58" },
    as_is: false, as_is_reason: "", deviations: [], not_checked: "ЭТК не прочитана: нет выданной ЭТК (карта в черновике или без закреплённой ревизии)" }] });
  const { container } = render(<Ob099CardView card={card()} />);
  await screen.findByRole("table", { name: "Параметры пресса" });
  const fold = [...container.querySelectorAll<HTMLDetailsElement>(".ob099-folds > details")][1];
  fireEvent.click(fold.querySelector("summary")!);
  expect(within(fold).getByText(/^не сверено с ЭТК — ЭТК не прочитана: нет выданной ЭТК/).className).toContain("tone-warn");
});
