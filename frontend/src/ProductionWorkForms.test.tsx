// Сдача работы монтажником (lane OP-1): окно «Сдать работу» открывается только нажатием «Сдать…» этой сессии, форма
// старта не открывается сама, отказ — внутри окна, штуки только целые, скрытые поля брака не уходят на сервер.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProductionPage } from "./ProductionPage";
import { hasUnsaved } from "./EditSection";
import { boxesText, continueAfter, goodPrefill, handInCheck, handInLimits, inputNeeds } from "./ProductionWorkForms";
import type { Principal, ProductionOperation, ProductionTask } from "./api";
import type { CuttingGroup } from "./cuttingGroups";

const fitter: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
};

const operation: ProductionOperation = {
  id: "71000000-0000-0000-0000-000000000002", position: 2, code: "OP-02", stage: "Опрессовка терминалов",
  description: "", seconds_per_unit: "60", setup_seconds: "120", norm_seconds: 2520,
  operator_ids: [fitter.user.id], planned_start: "2026-09-22T09:00:00+03:00", planned_finish: "2026-09-22T09:42:00+03:00",
  assigned_by: "Мастер", first: false, final: false, required_quantity: "40", remaining: "40",
  fact: { good: "0", defect: "0", processed: "0" },
  readiness: { state: "ready", text: "можно начинать", boxes: [{ id: "74000000-0000-0000-0000-000000000001", number: "000001-8", quantity: "37", operation_position: 1, stage: "Резка" }] },
};

const task: ProductionTask = {
  id: "70000000-0000-0000-0000-000000000001", number: "ПЗ-0001", version: 2, created_at: "2026-09-22T09:00:00+03:00",
  project: "614К.1", item: "614К.1.КБ1", name: "Жгут", quantity: 40, fulfillment_request_id: null, deadline: "2026-10-01",
  status: "Запущено", launched_by: "Мастер", planned_start: "2026-09-22T09:00:00+03:00", planned_finish: "2026-09-22T09:42:00+03:00",
  assigned: 1, operations: [operation],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

type Call = { path: string; body: Record<string, unknown> | null };

/** Цех на фейковом сервере: «Начать работу» открывает новую сессию, «Сдать» и «Отменить начало» её закрывают. */
function shop({ mine = task, limit = null as string | null, inShift = false, post = (() => null) as (path: string, body: Call["body"]) => Response | null } = {}) {
  const calls: Call[] = [];
  let current: Record<string, unknown> | null = null;
  let started = 0;
  // `limit` меняется по ходу теста: напарник взял часть из коробки, пока окно было открыто.
  const state = { end: () => { current = null; }, limit };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") {
      const body = init.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null;
      calls.push({ path, body });
      const custom = post(path, body);
      if (custom) return custom;
      if (path.endsWith("/work/start")) {
        started += 1;
        current = { id: `76000000-0000-0000-0000-00000000000${started}`, task_id: mine.id, operation_id: mine.operations[0].id,
          operator_id: fitter.user.id, status: "В работе", started_at: new Date().toISOString(), pause_started_at: null, pause_seconds: 0 };
        return json({ session: current });
      }
      const session = current;
      current = null;
      if (path.endsWith("/cancel")) return json({ session });
      if (path.endsWith("/submit")) return json({ session, output_id: "o", defect: null, box: {
        id: "74000000-0000-0000-0000-000000000009", number: "000009-1", code: "614К.1·КБ1·22.09·ОП01·1", version: 1,
        task_id: mine.id, operation_id: mine.operations[0].id, item: "КБ1", operation_position: mine.operations[0].position,
        quantity: String(body?.good_quantity ?? ""), status: "Сдана", closed_at: "2026-09-22T10:00:00+03:00",
      } });
    }
    if (path === "/api/production/my") return json({ tasks: [mine] });
    if (path === "/api/production/my/execution") return json({ session: current ? { ...current, input_limit: state.limit, in_shift: inShift } : null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  return { calls, state };
}

// Одна готовая коробка: «Начать» начинает работу одним нажатием (редизайн 10.12), без окна выбора коробок.
async function startWork() {
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  return screen.findByRole("button", { name: "Сдать…" });
}

async function openHandIn() {
  fireEvent.click(await startWork());
  return screen.findByRole("dialog", { name: "Сдать работу" });
}

/** Числа окна идут через `formatQty` (неразрывный пробел перед «шт»): сравниваем текст с обычными пробелами. */
const flat = (text: string) => text.replace(/\s/g, " ");

const posted = (calls: Call[], tail: string) => calls.filter((call) => call.path.endsWith(tail));

it("после «Отменить начало» новое «Начать работу» не открывает «Сдать работу» и форма старта закрыта", async () => {
  const { calls } = shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  // Отмена — подтверждением в самом окне, не системным окном браузера.
  const confirm = vi.spyOn(window, "confirm");
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить начало…" }));
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Да, отменить начало" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument());
  // Карточка в покое: «Начать», без раскрытой формы «Перед началом…».
  expect(await screen.findByRole("button", { name: "Начать" })).toBeInTheDocument();
  expect(screen.queryByText("Перед началом отметьте коробки, из которых берёте детали")).not.toBeInTheDocument();

  await startWork();
  expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать работу" })).not.toBeInTheDocument();
  expect(posted(calls, "/submit")).toEqual([]);
  expect(posted(calls, "/work/start")).toHaveLength(2);
});

it("«Нет» в подтверждении отмены возвращает к сдаче без запроса", async () => {
  const { calls } = shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить начало…" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Нет, вернуться" }));
  expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeInTheDocument();
  expect(posted(calls, "/cancel")).toEqual([]);
});

it("после сдачи форма старта не открывается сама", async () => {
  shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "30" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Подпишите коробку" })).getByRole("button", { name: "Готово" }));
  expect(await screen.findByRole("button", { name: "Начать" })).toBeInTheDocument();
  expect(screen.queryByText("Перед началом отметьте коробки, из которых берёте детали")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать работу" })).not.toBeInTheDocument();
});

// Сессию закончили в другом месте (мастер отменил, другой планшет сдал): сервер отвечает 409, страница перечитывается,
// окно закрывается, причина видна на странице — и следующее начало не открывает окно сдачи само.
it.each([
  ["Сдать", "/submit"],
  ["Отменить начало", "/cancel"],
])("409 на «%s» закрывает окно, а следующее начало не открывает его снова", async (_button, tail) => {
  let refused = false;
  const { calls, state } = shop({ post: (path) => {
    if (refused || !path.endsWith(tail)) return null;
    refused = true;
    state.end();
    return json({ detail: "Работу уже отменил мастер — обновите страницу" }, 409);
  } });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  if (tail === "/submit") {
    fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  } else {
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить начало…" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Да, отменить начало" }));
  }
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument());
  expect(screen.getByRole("alert")).toHaveTextContent("Работу уже отменил мастер");

  await startWork();
  expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument();
  expect(posted(calls, "/work/start")).toHaveLength(2);
});

it("работа за сотрудника: раскрытая форма старта не переходит к другому монтажнику того же этапа", async () => {
  const anna = "10000000-0000-0000-0000-00000000000a", boris = "10000000-0000-0000-0000-00000000000b";
  // Две готовые коробки одного этапа: «Начать» открывает окно выбора (одна — начала бы сразу).
  const boxes = [...(operation.readiness?.boxes ?? []), { id: "74000000-0000-0000-0000-000000000002", number: "000002-8", quantity: "10", operation_position: 1, stage: "Резка" }];
  const crew = { ...task, operations: [{ ...operation, operator_ids: [anna, boris], readiness: { state: "ready" as const, text: "можно начинать", boxes } }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/production/my/execution")) return json({ session: null, boxes: [] });
    if (path.startsWith("/api/production/my")) return json({ tasks: path.includes("operator_id") ? [crew] : [], can_act: true });
    if (path === "/api/production/operators") return json({ viewer_site: "ЦАР", operators: [{ id: anna, name: "Анна", site: "ЦАР" }, { id: boris, name: "Борис", site: "ЦАР" }] });
    if (path.includes("/inputs")) return json({ boxes: [], materials: [] });
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const master: Principal = { ...fitter, roles: ["foreman"], permissions: { production: "edit", myops: "edit" } };
  render(<ProductionPage principal={master} mine />);
  fireEvent.change(await screen.findByRole("combobox", { name: "Сотрудник" }), { target: { value: anna } });
  expect(await screen.findByText("Работаете за сотрудника Анна")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  expect(await screen.findByRole("button", { name: "Начать работу" })).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "Сотрудник" }), { target: { value: boris } });
  expect(await screen.findByText("Работаете за сотрудника Борис")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Начать" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать работу" })).not.toBeInTheDocument();
});

it("поле «Годные» пустое, лимиты видны до «Сдать», «Вписать» подставляет их одним касанием", async () => {
  shop({ limit: "37" });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  const good = within(dialog).getByLabelText("Годные изделия");
  expect(good).toHaveValue("");
  expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeDisabled();
  expect(dialog).toHaveTextContent("Во взятых коробках 37 шт");
  expect(dialog).toHaveTextContent("по этапу осталось 40 шт");
  fireEvent.click(within(dialog).getByRole("button", { name: "Вписать 37 шт" }));
  expect(good).toHaveValue("37");
  expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeEnabled();
});

it.each([
  ["12,5", "0", "Годные — целое число штук"],
  ["-3", "0", "Годные — целое число штук"],
  ["5", "-1", "Брак — целое число штук"],
  ["5", "0,5", "Брак — целое число штук"],
  ["0", "0", "Годные и брак вместе должны быть больше 0"],
  ["41", "0", "Больше, чем в задании: по этапу можно сдать ещё 40 шт"],
  ["35", "6", "Больше, чем в задании: по этапу можно сдать ещё 40 шт"],
  ["1000001", "0", "Не больше 1 000 000 шт за одну сдачу"],
  ["5", "2 000 000", "Не больше 1 000 000 шт за одну сдачу"],
])("годные %s и брак %s отклоняются в окне до запроса", async (good, defect, text) => {
  const { calls } = shop({ limit: "37" });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: good } });
  fireEvent.change(within(dialog).getByLabelText("Брак"), { target: { value: defect } });
  const submit = within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ });
  expect(submit).toBeDisabled();
  expect(within(dialog).getByRole("alert")).toHaveTextContent(text);
  fireEvent.click(submit);
  expect(posted(calls, "/submit")).toEqual([]);
});

it("сверх задания — отказ; больше остатка этапа или своей доли — только предупреждение", async () => {
  expect(handInCheck("41", "0", { run: 40 }).block).toBe("Больше, чем в задании: по этапу можно сдать ещё 40 шт");
  const reach = handInCheck("39", "0", { run: 40, left: 37 });
  expect(reach.block).toBe("");
  expect(reach.warn).toBe("Больше, чем осталось по этапу: 37 шт");
  const share = handInCheck("12", "0", { run: 40, share: 10 });
  expect(share.block).toBe("");
  expect(share.warn).toBe("Больше вашей доли: вам осталось 10 шт");
  expect(flat(handInCheck("40", "0", { run: 40, limit: 37 }).confirm)).toMatch(/^Во взятых коробках 37 шт, а вы сдаёте 40/);
  expect(flat(handInCheck("40", "0", { run: 40, limit: 37, assembly: true }).block)).toBe("Во взятых коробках хватает на 37 шт, а вы сдаёте 40 (годные + брак)");
  expect(handInCheck("1 000", "0", {}).block).toBe("");
  expect(handInCheck("", "0", {}).block).toBe("Введите годные");
  expect(handInCheck("1 000 000", "0", {}).block).toBe("");
  expect(handInCheck("1e21", "0", {}).block).toBe("Годные — целое число штук, 0 или больше");
});

it("409 при живой сессии: окно остаётся, причина — внутри окна", async () => {
  shop({ post: (path) => path.endsWith("/submit") ? json({ detail: "Конкурентное изменение, обновите данные" }, 409) : null });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Конкурентное изменение, обновите данные");
  await waitFor(() => expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeEnabled());
  expect(screen.getByRole("dialog", { name: "Сдать работу" })).toBe(dialog);
});

it("пока спрашиваем «Отменить начало?», старый отказ по числам скрыт", async () => {
  shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "12,5" } });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Годные — целое число штук");
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить начало…" }));
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Нет, вернуться" }));
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Годные — целое число штук");
});

it("отказ сервера (422) показан внутри окна, а не на странице за ним", async () => {
  shop({ post: (path) => path.endsWith("/submit") ? json({ detail: "Больше, чем в задании: уже сдано 38 из 40, осталось 2." }, 422) : null });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Больше, чем в задании: уже сдано 38 из 40, осталось 2.");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.getByRole("dialog", { name: "Сдать работу" })).toBeInTheDocument();
  // Исправил число — старый отказ уходит.
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "2" } });
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
});

it("скрытые поля брака не отправляются, когда брак вернули в 0", async () => {
  const { calls } = shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Брак"), { target: { value: "1" } });
  // Типовых дефектов ЭТК нет (не прочиталась) — остаётся «Другое…» со своим полем характера.
  fireEvent.click(await within(dialog).findByRole("radio", { name: "Другое…" }));
  fireEvent.change(within(dialog).getByLabelText("Характер брака"), { target: { value: "x".repeat(300) } });
  expect(within(dialog).getByLabelText("Характер брака")).toHaveAttribute("maxlength", "255");
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "Перепутаны контакты" } });
  fireEvent.change(within(dialog).getByLabelText("Брак"), { target: { value: "0" } });
  expect(within(dialog).queryByLabelText("Характер брака")).not.toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
  // 5 из 40, вне смены (сервер не сказал in_shift): «Продолжаю эту работу» само не включается — работа заканчивается.
  expect(posted(calls, "/submit")[0].body).toEqual({ good_quantity: "5", defect_quantity: "0", defect_character: "", defect_description: "" });
});

it("«Продолжаю эту работу»: в смену включено само, пока в коробке остаются штуки; снятая галочка заканчивает работу", async () => {
  const { calls } = shop({ limit: "37", inShift: true });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "20" } });
  expect(within(dialog).getByRole("checkbox", { name: /Продолжаю эту работу — в коробке останется 17 шт/ })).toBeChecked();
  fireEvent.click(within(dialog).getByRole("checkbox", { name: /Продолжаю эту работу/ }));
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
  expect(posted(calls, "/submit")[0].body).not.toHaveProperty("continue_work");
});

it("«Продолжаю эту работу»: галочка есть, пока в коробке остаются штуки, и вне смены сама не включена; отмеченная — работа продолжается", async () => {
  const { calls } = shop({ limit: "37", inShift: false });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "20" } });
  const keep = within(dialog).getByRole("checkbox", { name: /Продолжаю эту работу — в коробке останется 17 шт/ });
  expect(keep).not.toBeChecked();
  // Всё из коробки — продолжать нечего, галочки нет.
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "37" } });
  expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "20" } });
  fireEvent.click(within(dialog).getByRole("checkbox", { name: /Продолжаю эту работу/ }));
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
  expect(posted(calls, "/submit")[0].body).toMatchObject({ good_quantity: "20", continue_work: true });
});

it("после последнего этапа этикетка говорит, что коробку несут в ОТК", async () => {
  shop({ mine: { ...task, operations: [{ ...operation, final: true }] } });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "30" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));
  const label = await screen.findByRole("dialog", { name: "Подпишите коробку" });
  expect(label).toHaveTextContent("Последний этап: отнесите коробку в ОТК.");
});

it("исправление возвращённой коробки — в окне с «Отмена», отказ сервера внутри окна", async () => {
  const returned = {
    id: "74000000-0000-0000-0000-000000000002", number: "000002-6", code: "614К.1·КБ1·22.09·ОП01·2", version: 4,
    task_id: task.id, operation_id: operation.id, item: "КБ1", operation_position: 2, operator_id: fitter.user.id,
    quantity: "30", consumed: "0", reserved: "0", rejected: "0", available: "30", status: "Возвращена",
    created_at: "2026-09-22T09:00:00+03:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  };
  const requests: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned] });
    if (path === `/api/production/boxes/${returned.id}/outputs`) return json({ outputs: [{
      id: "75000000-0000-0000-0000-000000000001", good_quantity: "30", defect_quantity: "0", finished_at: "2026-09-22T10:00:00+03:00", correction_of_id: null,
    }] });
    if (init?.method === "POST") {
      requests.push({ path, body: JSON.parse(String(init.body)) });
      return json({ detail: "Во входных коробках 30 шт, а сдаёте 31 (годные + брак)." }, 422);
    }
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
  const dialog = await screen.findByRole("dialog", { name: "Исправить коробку" });
  const good = within(dialog).getByLabelText("Годные в коробке 000002-6");
  await waitFor(() => expect(good).toHaveValue("30"));
  fireEvent.change(good, { target: { value: "28,5" } });
  expect(within(dialog).getByRole("button", { name: "Исправить" })).toBeDisabled();
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Годные — целое число штук");
  fireEvent.change(good, { target: { value: "31" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на 31 шт" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Во входных коробках 30 шт, а сдаёте 31");
  // Отказ без кода `over_inputs` (обычный текст) — галочки подтверждения нет, даже если слова похожи.
  expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
  expect(requests).toHaveLength(1);
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog", { name: "Исправить коробку" })).not.toBeInTheDocument();
});

it("окно «Исправить коробку» — по стандарту: × в шапке, «−/+» у чисел, «Отмена» слева от главной кнопки с числом", async () => {
  const returned = {
    id: "74000000-0000-0000-0000-000000000003", number: "000003-4", code: "614К.1·КБ1·22.09·ОП01·3", version: 2,
    task_id: task.id, operation_id: operation.id, item: "КБ1", operation_position: 2, operator_id: fitter.user.id,
    quantity: "30", consumed: "0", reserved: "0", rejected: "0", available: "30", status: "Возвращена",
    created_at: "2026-09-22T09:00:00+03:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned] });
    if (path === `/api/production/boxes/${returned.id}/outputs`) return json({ outputs: [{ id: "75000000-0000-0000-0000-000000000009", good_quantity: "30", defect_quantity: "0", finished_at: "2026-09-22T10:00:00+03:00", correction_of_id: null }] });
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
  const dialog = await screen.findByRole("dialog", { name: "Исправить коробку" });
  const good = within(dialog).getByLabelText("Годные в коробке 000003-4");
  await waitFor(() => expect(good).toHaveValue("30"));
  fireEvent.click(within(dialog).getByRole("button", { name: "Годные, шт: меньше на 1" }));
  expect(good).toHaveValue("29");
  expect(within(dialog).getByRole("button", { name: "Исправить на 29 шт" })).toBeEnabled();
  const buttons = Array.from(dialog.querySelectorAll(".win-foot button")).map((item) => item.textContent);
  expect(buttons).toEqual(["Отмена", "Исправить на 29 шт"]);
  // Изменённое число: × спрашивает, а не теряет молча.
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(within(dialog).getByRole("group", { name: "Закрыть без исправления" })).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть без исправления" }));
  expect(screen.queryByRole("dialog", { name: "Исправить коробку" })).not.toBeInTheDocument();
});

it("409 на «Исправить»: окно остаётся с причиной, числа — свежие, повтор идёт с новой версией коробки", async () => {
  let version = 4;
  let outputsRead = 0;
  const returned = () => ({
    id: "74000000-0000-0000-0000-000000000002", number: "000002-6", code: "614К.1·КБ1·22.09·ОП01·2", version,
    task_id: task.id, operation_id: operation.id, item: "КБ1", operation_position: 2, operator_id: fitter.user.id,
    quantity: "30", consumed: "0", reserved: "0", rejected: "0", available: "30", status: "Возвращена",
    created_at: "2026-09-22T09:00:00+03:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  });
  const posts: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned()] });
    if (path.endsWith("/outputs")) {
      outputsRead += 1;
      return json({ outputs: [{ id: "75000000-0000-0000-0000-000000000001", good_quantity: version === 4 ? "30" : "29", defect_quantity: "0",
        finished_at: "2026-09-22T10:00:00+03:00", correction_of_id: null }] });
    }
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      if (posts.length === 1) { version = 5; return json({ detail: "Коробку изменили, пока вы правили — обновите данные" }, 409); }
      return json({ box: { ...returned(), status: "Сдана" } });
    }
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
  const dialog = await screen.findByRole("dialog", { name: "Исправить коробку" });
  const good = within(dialog).getByLabelText("Годные в коробке 000002-6");
  await waitFor(() => expect(good).toHaveValue("30"));
  fireEvent.change(good, { target: { value: "28" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на 28 шт" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Коробку изменили, пока вы правили");
  await waitFor(() => expect(outputsRead).toBe(2));
  await waitFor(() => expect(good).toHaveValue("29"));
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Коробку изменили, пока вы правили");
  fireEvent.change(good, { target: { value: "28" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на 28 шт" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].body?.version).toBe(5);
});

// Макет «Сдать работу» (редизайн 10.12): −/+ у чисел, сверка одной строкой, брак плиткой из «Типовых дефектов» ЭТК,
// строка действий «Отменить начало…» · «Отмена» · «Сдать N шт», Esc с введённым числом спрашивает.
it("«−» / «+» меняют числа, главная кнопка называет штуки и стоит справа после «Отмена»", async () => {
  shop({ limit: "37" });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.click(within(dialog).getByRole("button", { name: "Годные, шт: больше на 1" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Годные, шт: больше на 1" }));
  expect(within(dialog).getByLabelText("Годные изделия")).toHaveValue("2");
  fireEvent.click(within(dialog).getByRole("button", { name: "Годные, шт: меньше на 1" }));
  expect(within(dialog).getByLabelText("Годные изделия")).toHaveValue("1");
  expect(within(dialog).getByRole("button", { name: "Брак, шт: меньше на 1" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "15" } });
  expect(dialog).toHaveTextContent("Сдаёте 15 из 37 шт");
  const foot = dialog.querySelector(".win-foot") as HTMLElement;
  expect(within(foot).getAllByRole("button").map((button) => button.textContent)).toEqual(["Отменить начало…", "Отмена", "Сдать 15 шт"]);
});

it("брак выбирают плиткой из «Типовых дефектов» ЭТК операции, описание — строкой", async () => {
  const { calls } = shop({ post: () => null });
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input).endsWith("/etk")
    ? json({ card: { document: { operations: [{ position: 2, card: { steps: [], defects: "Недосыл: терминал не дошёл до упора; Повреждение изоляции: надрез" } }] } }, focus: { position: 2, code: "OP-02" } })
    : base(input, init));
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Брак, шт: больше на 1" }));
  fireEvent.click(await within(dialog).findByRole("radio", { name: "Недосыл" }));
  expect(within(dialog).queryByLabelText("Характер брака")).not.toBeInTheDocument();
  // Типовой брак из ЭТК: описание по желанию, сдать можно и без него.
  expect(within(dialog).getByRole("button", { name: "Сдать 6 шт" })).toBeEnabled();
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "контакт 7" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 6 шт" }));
  await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
  expect(posted(calls, "/submit")[0].body).toMatchObject({ good_quantity: "5", defect_quantity: "1", defect_character: "Недосыл", defect_description: "контакт 7" });
});

it("типовой брак без описания уходит с пустым описанием; «Другое…» без описания не сдать", async () => {
  const { calls } = shop({ post: () => null });
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input).endsWith("/etk")
    ? json({ card: { document: { operations: [{ position: 2, card: { steps: [], defects: "Недосыл: терминал не дошёл до упора" } }] } }, focus: { position: 2, code: "OP-02" } })
    : base(input, init));
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Брак, шт: больше на 1" }));
  fireEvent.click(await within(dialog).findByRole("radio", { name: "Другое…" }));
  fireEvent.change(within(dialog).getByLabelText("Характер брака"), { target: { value: "Грязь" } });
  expect(within(dialog).getByRole("button", { name: /^Сдать/ })).toBeDisabled();
  fireEvent.click(within(dialog).getByRole("radio", { name: "Недосыл" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 6 шт" }));
  await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
  expect(posted(calls, "/submit")[0].body).toMatchObject({ defect_character: "Недосыл", defect_description: "" });
});

it("Esc с введённым числом спрашивает «Закрыть без сдачи?», без числа — закрывает сразу", async () => {
  shop();
  render(<ProductionPage principal={fitter} mine />);
  let dialog = await openHandIn();
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument());
  fireEvent.click(await screen.findByRole("button", { name: "Сдать…" }));
  dialog = await screen.findByRole("dialog", { name: "Сдать работу" });
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "3" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(within(dialog).getByRole("group", { name: "Закрыть без сдачи" })).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуться к сдаче" }));
  expect(within(dialog).getByLabelText("Годные изделия")).toHaveValue("3");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть без сдачи" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument());
});

it("введённое число в окне сдачи — несохранённая правка для оболочки; без числа и после закрытия — нет", async () => {
  shop();
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  expect(hasUnsaved()).toBe(false);
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "3" } });
  expect(hasUnsaved()).toBe(true);
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть без сдачи" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сдать работу" })).not.toBeInTheDocument());
  expect(hasUnsaved()).toBe(false);
});

it("ключ сдачи следует галочке «Продолжаю…»: повтор с другой галочкой — другой ключ", async () => {
  const keys: string[] = [];
  const base = shop({ limit: "37", inShift: true });
  const inner = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (String(input).endsWith("/submit")) {
      keys.push(new Headers(init?.headers).get("Idempotency-Key") ?? "");
      return new Response(JSON.stringify({ detail: "Нет связи" }), { status: 503, headers: { "Content-Type": "application/json" } });
    }
    return inner(input, init);
  });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "20" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 20 шт" }));
  await waitFor(() => expect(keys).toHaveLength(1));
  fireEvent.click(await within(dialog).findByRole("checkbox", { name: /Продолжаю эту работу/ }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 20 шт" }));
  await waitFor(() => expect(keys).toHaveLength(2));
  expect(keys[0]).toMatch(/:submit:continue$/);
  expect(keys[1]).toMatch(/:submit:stop$/);
  expect(base.calls).toBeDefined();
});

it("ошибка числа — под полями, галочка — в строке действий рядом с «Сдать N шт»", async () => {
  shop({ limit: "37", inShift: true });
  render(<ProductionPage principal={fitter} mine />);
  const dialog = await openHandIn();
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "41" } });
  expect(dialog.querySelector(".mw-field-error")).toHaveTextContent("Больше, чем в задании");
  fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "10" } });
  const foot = dialog.querySelector(".win-foot") as HTMLElement;
  expect(within(foot).getByRole("checkbox", { name: /Продолжаю эту работу/ })).toBeChecked();
  expect(within(foot).getByRole("button", { name: "Сдать 10 шт" })).toBeEnabled();
});

it("«Начать» после обрыва связи повторяет тот же ключ: сервер отдаст уже начатую работу", async () => {
  const keys: string[] = [];
  let broken = true;
  shop();
  const inner = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (String(input).endsWith("/work/start")) {
      keys.push(new Headers(init?.headers).get("Idempotency-Key") ?? "");
      if (broken) { broken = false; throw new TypeError("Failed to fetch"); }
    }
    return inner(input, init);
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  await waitFor(() => expect(keys).toHaveLength(1));
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  await screen.findByRole("button", { name: "Сдать…" });
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
});

it("полоса «Сейчас» с браком: сдано годных, брак и «осталось» сходятся с заданием", async () => {
  shop({ mine: { ...task, operations: [{ ...operation, remaining: "28", fact: { good: "10", defect: "2", processed: "12" } }] } });
  render(<ProductionPage principal={fitter} mine />);
  expect(await screen.findByText(/^28\sшт$/, { selector: ".mo-now-big" })).toBeInTheDocument();
  expect(screen.getByText("10 из 40")).toBeInTheDocument();
  expect(screen.getByText("2 шт", { selector: ".mo-now-mid" })).toBeInTheDocument();
});

// «Начать» с несколькими коробками: заранее отмечены коробки лишь на остаток этого монтажника — лишняя отмеченная коробка
// становится входом работы и потом не даёт сдать, если её успел забрать другой.
describe("inputNeeds: какие коробки отмечены заранее", () => {
  const chip = (number: string, quantity: string, position = 1, stage = "Разделка") => ({ number, quantity, stage, position });
  const op = (extra: Partial<ProductionOperation>) => ({ ...task.operations[0], ...extra }) as ProductionOperation;
  const boxes = [chip("1", "20"), chip("2", "20"), chip("3", "20")];

  it("нужно 30 из трёх коробок по 20 — первые две", () => {
    expect(inputNeeds(boxes, op({ remaining: "30" })).ticked).toEqual(["1", "2"]);
  });
  it("нужно 15 — только первая", () => {
    expect(inputNeeds(boxes, op({ remaining: "15" })).ticked).toEqual(["1"]);
  });
  it("без своего остатка берётся остаток этапа", () => {
    expect(inputNeeds(boxes, op({ remaining: undefined, required_quantity: "50", fact: { good: "10", defect: "0", processed: "10" } })).ticked).toEqual(["1", "2"]);
  });
  it("два этапа-входа покрываются каждый отдельно", () => {
    const chips = [chip("1", "20", 1, "Резка"), chip("2", "20", 1, "Резка"), chip("3", "10", 2, "Зачистка"), chip("4", "10", 2, "Зачистка")];
    const result = inputNeeds(chips, op({ remaining: "15", inputs: [
      { operation_id: "a", position: 1, stage: "Резка", per_unit: "1", transfer_batch: null },
      { operation_id: "b", position: 2, stage: "Зачистка", per_unit: "2", transfer_batch: null },
    ] as ProductionOperation["inputs"] }));
    expect(result.ticked).toEqual(["1", "3", "4"]);
    expect(result.needs.map((line) => line.need)).toEqual([15, 30]);
  });
});

// Обход 17.12 (lane OP-QUEUE): один остаток везде, честное «сдано вами», сдача сверх коробки, «Выполнено» и «Дальше».
describe("обход 17.12: «Задания» оператора", () => {
  const loss = "3 шт ушли в брак на этапе 1 — решает мастер";
  const share = (extra: Partial<NonNullable<ProductionOperation["my_share"]>> = {}) => ({
    operator_id: fitter.user.id, quantity: null, planned_start: operation.planned_start, planned_finish: operation.planned_finish,
    started_at: null, finished_at: null, ...extra,
  });

  const labelGroup = () => ({
    id: "group-2", number: "РЗ-0002", version: 1, recipe_version: 1, recipe_key: "r", kind: "labels", project: "614К.1", site: "ЦАР",
    state: "open", membership_frozen: false, planned_start: "2026-09-23T09:00:00+03:00", planned_finish: "2026-09-23T10:00:00+03:00", norm_seconds: 3600,
    rows: [{ id: "m-1", task_id: "t-9", operation_id: "o-9", task_version: 1, task_number: "ПЗ-0009", project: "614К.1", item: "КБ9", name: "Кабель", position: 1,
      assembly_quantity: 10, blank_quantity: "10", operation_quantity: "10", cables_per_assembly: 1, cut_length_mm: null, labels: [],
      good: "0", defects: "0", membership_state: "active", state: "assigned", operator_ids: [fitter.user.id],
      planned_start: "2026-09-23T09:00:00+03:00", planned_finish: "2026-09-23T10:00:00+03:00", norm_seconds: 3600, boxes: [], etk_url: "" }],
  }) as unknown as CuttingGroup;

  it("MYOPS-01: полоса и окно сдачи показывают один остаток сервера (37), «из 97» и строку о браке выше", async () => {
    const lossy: ProductionOperation = { ...operation, required_quantity: "100", reachable_quantity: "97", lost: "3", remaining: "37",
      fact: { good: "60", defect: "0", processed: "60" }, readiness: { ...operation.readiness!, losses: loss } };
    shop({ mine: { ...task, quantity: 100, operations: [lossy] }, limit: "37" });
    render(<ProductionPage principal={fitter} mine />);
    expect(await screen.findByText(/^37\sшт$/, { selector: ".mo-now-big" })).toBeInTheDocument();
    expect(screen.getByText("60 из 97")).toBeInTheDocument();
    expect(screen.getByText(loss, { selector: ".mo-now-loss" })).toBeInTheDocument();
    const dialog = await openHandIn();
    expect(dialog).toHaveTextContent("по этапу осталось 37 шт");
    expect(dialog).not.toHaveTextContent("осталось 40");
    expect(within(dialog).getByText(loss)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Вписать 37 шт" })).toBeInTheDocument();
  });

  it("MYOPS-02: «Сдано вами» — число сервера по доле: ничего не сдавший видит «0 из 40»", async () => {
    const shared: ProductionOperation = { ...operation, required_quantity: "100", remaining: "37",
      fact: { good: "60", defect: "0", processed: "60" }, my_share: share({ quantity: 40, output: "0" }) };
    shop({ mine: { ...task, quantity: 100, operations: [shared] } });
    render(<ProductionPage principal={fitter} mine />);
    expect(await screen.findByText("0 из 40")).toBeInTheDocument();
    expect(screen.queryByText("3 из 40")).not.toBeInTheDocument();
  });

  it("MYOPS-05: больше, чем во взятых коробках, — предупреждение с подтверждением, не отказ; число поменяли — подтвердить снова", async () => {
    const { calls } = shop({ limit: "37" });
    render(<ProductionPage principal={fitter} mine />);
    const dialog = await openHandIn();
    fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "40" } });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(dialog).toHaveTextContent("Во взятых коробках 37 шт, а вы сдаёте 40 (годные + брак): 3 шт запишутся без входной коробки");
    expect(dialog).toHaveTextContent("Подтвердите сдачу сверх коробок");
    expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 40 шт" }));
    expect(within(dialog).getByRole("button", { name: "Сдать 40 шт" })).toBeEnabled();
    fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "39" } });
    expect(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 39 шт" })).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 39 шт" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 39 шт" }));
    await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
    expect(posted(calls, "/submit")[0].body).toMatchObject({ good_quantity: "39", defect_quantity: "0", over_inputs: true });
  });

  it("сдача сверх коробки: напарник взял часть — сервер отказал с тем, что в коробке сейчас, окно просит подтвердить снова", async () => {
    let refuse = true;
    const { calls, state } = shop({ limit: "37", post: (path) => {
      if (!path.endsWith("/submit") || !refuse) return null;
      refuse = false;
      state.limit = "30";
      // Разобранный отказ: окно узнаёт его по коду и берёт `available`, текст — только для показа.
      return json({ detail: { code: "over_inputs", available: "30", requested: "40", message: "Напарник взял часть: в коробке 30 шт." } }, 422);
    } });
    render(<ProductionPage principal={fitter} mine />);
    const dialog = await openHandIn();
    fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "40" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 40 шт" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 40 шт" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Напарник взял часть: в коробке 30 шт.");
    // Страница перечиталась: в коробке 30 — прежнее подтверждение не действует.
    await waitFor(() => expect(dialog).toHaveTextContent("Во взятых коробках 30 шт, а вы сдаёте 40"));
    expect(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 40 шт" })).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: /^Сдать( \d+ шт)?$/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Подтверждаю: сдаю 40 шт" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 40 шт" }));
    await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(2));
    expect(posted(calls, "/submit").map((call) => call.body?.over_inputs)).toEqual([true, true]);
  });

  it("во взятых коробках ничего — отказ сразу, без подтверждения; не сданный этап-вход назван в предупреждении", async () => {
    expect(handInCheck("1", "0", { limit: 0, run: 40 })).toMatchObject({ confirm: "",
      block: "Во взятых коробках ничего не осталось — сдать не из чего: отмените начало и возьмите другую коробку" });
    const open = { ...operation, neighbours: { consumers: [], sources: [
      { number: 1, key: null, name: "Резка", state: "in_work" as const, done: "37", required: "40", people: ["Смирнова Е."] }] } };
    const limits = handInLimits({ input_limit: "37" }, open);
    expect(limits.openSource).toBe("этап 1 сдал 37 из 40: ещё 3 шт не сданы");
    expect(flat(handInCheck("40", "0", limits).confirm)).toBe(
      "Во взятых коробках 37 шт, а вы сдаёте 40 (годные + брак): 3 шт запишутся без входной коробки · этап 1 сдал 37 из 40: ещё 3 шт не сданы");
    const closed = { ...open, neighbours: { consumers: [], sources: [{ ...open.neighbours.sources[0], state: "done" as const }] } };
    expect(handInLimits({ input_limit: "37" }, closed).openSource).toBe("");
  });

  it("MYOPS-08: отказ «Начать работу» (неверный код) — внутри окна, не на странице за ним", async () => {
    const two: ProductionOperation = { ...operation, readiness: { state: "ready", text: "можно начинать", boxes: [
      { id: "74000000-0000-0000-0000-000000000001", number: "000001-8", quantity: "20", operation_position: 1, stage: "Резка" },
      { id: "74000000-0000-0000-0000-000000000002", number: "000002-6", quantity: "20", operation_position: 1, stage: "Резка" },
    ] } };
    shop({ mine: { ...task, operations: [two] }, post: (path) => path.endsWith("/work/start") ? json({ detail: "Коробка НЕТ-ТАКОЙ не найдена" }, 422) : null });
    render(<ProductionPage principal={fitter} mine />);
    fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
    const dialog = await screen.findByRole("dialog", { name: "Начать работу" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Начать работу" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Коробка НЕТ-ТАКОЙ не найдена");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("dialog", { name: "Начать работу" })).toBe(dialog);
  });

  it("MYOPS-19: с мышью и клавиатурой окно сдачи открывается с фокусом в «Годные», Enter сдаёт", async () => {
    const original = window.matchMedia;
    window.matchMedia = ((query: string) => ({ matches: query === "(pointer: fine)", media: query, onchange: null,
      addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false })) as typeof window.matchMedia;
    try {
      const { calls } = shop({ limit: "37" });
      render(<ProductionPage principal={fitter} mine />);
      const dialog = await openHandIn();
      const good = within(dialog).getByLabelText("Годные изделия");
      await waitFor(() => expect(good).toHaveFocus());
      fireEvent.change(good, { target: { value: "5" } });
      fireEvent.keyDown(good, { key: "Enter" });
      await waitFor(() => expect(posted(calls, "/submit")).toHaveLength(1));
      expect(posted(calls, "/submit")[0].body).toMatchObject({ good_quantity: "5" });
    } finally {
      window.matchMedia = original;
    }
  });

  it("MYOPS-17/18/16: «Выполнено» — факт сдачи с датой, годные и брак; без нормы — не «план истёк»; ПФ одного начала по порядку", async () => {
    const at = "2026-09-22T09:00:00+03:00";
    const pf = (position: number): ProductionOperation => ({ ...operation, id: `71000000-0000-0000-0000-00000000010${position}`, position,
      stage: `Монтаж ${position}`, planned_start: at, planned_finish: at, norm_seconds: 0, my_share: share({ planned_start: at, planned_finish: at }) });
    const done: ProductionOperation = { ...operation, id: "71000000-0000-0000-0000-000000000009", state: "выполнена", stage: "Опрессовка готовая",
      fact: { good: "37", defect: "2", processed: "39" }, remaining: "0",
      my_share: share({ started_at: "2026-12-17T11:00:00+03:00", finished_at: "2026-12-17T12:10:00+03:00", output: "39" }) };
    const one = (operationItem: ProductionOperation, id: string): ProductionTask => ({ ...task, id, operations: [operationItem] });
    shop({ mine: one(operation, task.id) });
    const tasks = [one(operation, task.id), one(pf(7), "70000000-0000-0000-0000-000000000007"), one(pf(5), "70000000-0000-0000-0000-000000000005"),
      one(pf(6), "70000000-0000-0000-0000-000000000006"), one(done, "70000000-0000-0000-0000-000000000009")];
    const inner = vi.mocked(globalThis.fetch).getMockImplementation() as typeof fetch;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/production/my" ? json({ tasks }) : inner(input, init));
    render(<ProductionPage principal={fitter} mine />);
    const next = await screen.findByRole("table", { name: "Дальше" });
    const names = within(next).getAllByRole("row").map((row) => row.querySelector(".mo-col-op")?.textContent).filter((name) => name?.startsWith("Монтаж"));
    expect(names).toEqual(["Монтаж 5", "Монтаж 6", "Монтаж 7"]);
    for (const row of within(next).getAllByRole("row").filter((item) => item.querySelector(".mo-col-op")?.textContent?.startsWith("Монтаж"))) {
      expect(row).not.toHaveClass("late");
      expect(row).toHaveTextContent("норма не задана");
    }
    fireEvent.click(screen.getByText("Выполнено · 1"));
    const finished = screen.getByRole("table", { name: "Выполнено" });
    const heads = within(finished).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(heads).toEqual(["Сдано", "Операция", "КБ", "Сдано годных, шт", "Брак, шт"]);
    const row = within(finished).getAllByRole("row")[1];
    expect(row.querySelector(".mo-col-time")?.textContent).toMatch(/^17\.12 \d\d:\d\d$/);
    expect(row.querySelector(".mo-col-time")?.textContent).not.toContain("09:00");
    expect([...row.querySelectorAll(".mo-col-qty")].map((cell) => cell.textContent)).toEqual(["37", "2"]);
  });
  it("MYOPS-12: окно группы из «Дальше» — с заголовком и ×, × закрывает", async () => {
    const group = labelGroup();
    shop();
    const inner = vi.mocked(globalThis.fetch).getMockImplementation() as typeof fetch;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/production/my"
      ? json({ tasks: [task], cutting_groups: [group] }) : inner(input, init));
    render(<ProductionPage principal={fitter} mine />);
    const next = await screen.findByRole("table", { name: "Дальше" });
    fireEvent.click(within(next).getByRole("button", { name: /группа РЗ-0002/ }));
    const dialog = await screen.findByRole("dialog", { name: /группа РЗ-0002/ });
    expect(within(dialog).getByRole("heading", { level: 2, name: /группа РЗ-0002/ })).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /группа РЗ-0002/ })).not.toBeInTheDocument());
  });
  it("простой группы, начатый до «Начать», держит в «Сейчас» группу, а не другой ПФ того же задания; простой своей работы — как прежде", async () => {
    const group = labelGroup();
    // Другой ПФ того же задания, что и строка группы (t-9), — без группы стал бы «Сейчас» по task_id простоя.
    const sibling: ProductionTask = { ...task, id: "t-9", number: "ПЗ-0009", operations: [{ ...operation, id: "o-other", stage: "Монтаж ветви" }] };
    const downtime = (operationId: string, taskId: string) => ({ id: `d-${operationId}`, task_id: taskId, operation_id: operationId, operator_id: fitter.user.id,
      operator_name: "Оператор", whole_task: false, reason: "material", reason_name: "Нет материала", comment: "", started_at: "2026-09-22T09:00:00+03:00",
      started_by_name: "Оператор", ended_at: null, ended_by_name: "", open: true, seconds: 60, project: "614К.1", task_number: "ПЗ-0009", item: "КБ9", stage: "" });
    for (const [down, expectGroup] of [[downtime("o-9", "t-9"), true], [downtime("o-other", "t-9"), false]] as const) {
      shop();
      const inner = vi.mocked(globalThis.fetch).getMockImplementation() as typeof fetch;
      vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
        const path = String(input);
        if (path === "/api/production/my") return json({ tasks: [task, sibling], cutting_groups: [group] });
        if (path === "/api/production/downtime/open") return json({ downtimes: [down] });
        return inner(input, init);
      });
      const view = render(<ProductionPage principal={fitter} mine />);
      if (expectGroup) {
        await waitFor(() => expect(view.container.querySelector("section.mo-now.cutting-group")).not.toBeNull());
        expect(view.container.querySelector("section.mo-now:not(.cutting-group)")).toBeNull();
      } else {
        await waitFor(() => expect(view.container.querySelector("section.mo-now.stopped")).not.toBeNull());
        expect(view.container.querySelector("section.mo-now")).toHaveTextContent("Монтаж ветви");
      }
      view.unmount();
      vi.restoreAllMocks();
    }
  });
  it("исправление вверх сверх входной коробки — как сдача: отказ сервера, галочка «Подтверждаю», повтор с подтверждением", async () => {
    const returned = {
      id: "74000000-0000-0000-0000-000000000002", number: "000002-6", code: "614К.1·КБ1·22.09·ОП01·2", version: 4,
      task_id: task.id, operation_id: operation.id, item: "КБ1", operation_position: 2, operator_id: fitter.user.id,
      quantity: "30", consumed: "0", reserved: "0", rejected: "0", available: "30", status: "Возвращена",
      created_at: "2026-09-22T09:00:00+03:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
    };
    const requests: Call[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/production/my") return json({ tasks: [task] });
      if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned] });
      if (path === `/api/production/boxes/${returned.id}/outputs`) return json({ outputs: [{
        id: "75000000-0000-0000-0000-000000000001", good_quantity: "30", defect_quantity: "0", finished_at: "2026-09-22T10:00:00+03:00", correction_of_id: null,
      }] });
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        requests.push({ path, body });
        return body.over_inputs ? json({ box: { ...returned, quantity: "33", status: "Закрыта оператором" }, output: null, defect: null })
          : json({ detail: { code: "over_inputs", available: "1", requested: "3", message: "В коробке входа 1 шт." } }, 422);
      }
      if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
      throw new Error(`Unexpected request: ${path}`);
    });
    render(<ProductionPage principal={fitter} mine />);
    fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
    const dialog = await screen.findByRole("dialog", { name: "Исправить коробку" });
    const good = within(dialog).getByLabelText("Годные в коробке 000002-6");
    await waitFor(() => expect(good).toHaveValue("30"));
    fireEvent.change(good, { target: { value: "33" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на 33 шт" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("В коробке входа 1 шт.");
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Подтверждаю: исправить на 33 шт/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на 33 шт" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests.map((call) => call.body?.over_inputs)).toEqual([undefined, true]);
  });
  it("2–3 входных на одну: окно говорит во входных штуках коробки, вводят целые штуки выхода", () => {
    // per_unit 2, в коробке 7: хватает на 3, на 4-ю не хватает 1 входной.
    const two = handInLimits({ input_limit: "3.5" }, { ...operation, inputs: [{ operation_id: "a", position: 1, per_unit: "2", transfer_batch: null }] });
    expect(flat(boxesText(two.limit as number, two.perUnit))).toBe("7 шт — хватает на 3 шт");
    expect(flat(handInCheck("4", "0", two).confirm)).toBe(
      "Во взятых коробках 7 шт — хватает на 3 шт, а вы сдаёте 4 (годные + брак): на 1 шт не хватает 1 входной — запишутся без входной коробки");
    expect(handInCheck("3", "0", two).confirm).toBe("");
    // per_unit 3, в коробке 10: сервер шлёт 3,3333333333333335 — в окне его нет.
    const three = handInLimits({ input_limit: "3.3333333333333335" }, { ...operation, inputs: [{ operation_id: "a", position: 1, per_unit: "3", transfer_batch: null }] });
    expect(flat(boxesText(three.limit as number, three.perUnit))).toBe("10 шт — хватает на 3 шт");
    const over = flat(handInCheck("4", "0", three).confirm);
    expect(over).toBe("Во взятых коробках 10 шт — хватает на 3 шт, а вы сдаёте 4 (годные + брак): на 1 шт не хватает 2 входных — запишутся без входной коробки");
    expect(over).not.toMatch(/3,33/);
    expect(flat(handInCheck("5", "0", three).confirm)).toContain("на 2 шт не хватает 5 входных");
    expect(goodPrefill("40", "3.3333333333333335")).toBe("3");
    expect(continueAfter("2", "0", three)).toBe(1);
    expect(continueAfter("3", "0", three)).toBeNull();
  });

  it("2–3 входных на одну в окне сдачи: «в коробках 10 шт — хватает на 3 шт», «Вписать 3 шт», без дробей", async () => {
    const three: ProductionOperation = { ...operation, inputs: [{ operation_id: "a", position: 1, per_unit: "3", transfer_batch: null }] };
    shop({ mine: { ...task, operations: [three] }, limit: "3.3333333333333335" });
    render(<ProductionPage principal={fitter} mine />);
    const dialog = await openHandIn();
    expect(dialog).toHaveTextContent("Во взятых коробках 10 шт — хватает на 3 шт");
    expect(within(dialog).getByRole("button", { name: "Вписать 3 шт" })).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Годные изделия"), { target: { value: "4" } });
    expect(dialog).toHaveTextContent("на 1 шт не хватает 2 входных");
    expect(dialog.textContent).not.toMatch(/3,33|3\.33/);
  });

  it("простой группы узнаётся и по самой группе, когда КБ со строкой простоя уже вышла из группы", async () => {
    const group = labelGroup();
    const sibling: ProductionTask = { ...task, id: "t-gone", number: "ПЗ-0010", operations: [{ ...operation, id: "o-gone", stage: "Монтаж ветви" }] };
    const down = { id: "d-g", task_id: "t-gone", operation_id: "o-gone", operator_id: fitter.user.id, operator_name: "Оператор", whole_task: false,
      reason: "material", reason_name: "Нет материала", comment: "", started_at: "2026-09-22T09:00:00+03:00", started_by_name: "Оператор",
      ended_at: null, ended_by_name: "", open: true, seconds: 60, project: "614К.1", task_number: group.number, item: "Группа резки", stage: "Заготовки" };
    shop();
    const inner = vi.mocked(globalThis.fetch).getMockImplementation() as typeof fetch;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/production/my") return json({ tasks: [task, sibling], cutting_groups: [group] });
      if (path === "/api/production/downtime/open") return json({ downtimes: [down] });
      return inner(input, init);
    });
    const view = render(<ProductionPage principal={fitter} mine />);
    await waitFor(() => expect(view.container.querySelector("section.mo-now.cutting-group")).not.toBeNull());
    expect(view.container.querySelector("section.mo-now:not(.cutting-group)")).toBeNull();
  });
});
