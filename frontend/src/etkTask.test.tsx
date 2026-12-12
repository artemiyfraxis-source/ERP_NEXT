import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProductionPage } from "./ProductionPage";
import type { Principal, ProductionOperation, ProductionTask } from "./api";
import { resetOpenDowntimes } from "./downtimeApi";

/* Задание и стол монтажника читают операцию «У станка» (TC-D9); «Полный по СТО» — прежняя карточка. Действия работы
   (начать, сдать…) те же в обоих видах: их ведёт окно ЭТК (ProductionQueue), а не лист. */

const fitter: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
};

const operation: ProductionOperation = {
  id: "71000000-0000-0000-0000-000000000001", position: 2, code: "OP-02", stage: "Разделка", description: "Подготовить кабель",
  seconds_per_unit: "60", setup_seconds: "120", norm_seconds: 720, operator_ids: [fitter.user.id],
  planned_start: "2026-09-22T09:00:00+03:00", planned_finish: "2026-09-22T09:12:00+03:00", assigned_by: "Мастер", first: false,
  readiness: { state: "ready", text: "можно начинать", boxes: [{ id: "74000000-0000-0000-0000-000000000011", number: "000011-1", quantity: "6", operation_position: 1, stage: "Разделка" }] },
} as unknown as ProductionOperation;

const task: ProductionTask = {
  id: "70000000-0000-0000-0000-000000000001", number: "ПЗ-0001", version: 2, created_at: "2026-09-22T09:00:00+03:00",
  project: "591K.3", item: "591K.3.КБ1", name: "Жгут", quantity: 10, fulfillment_request_id: null, deadline: "2026-10-01",
  status: "Запущено", launched_by: "Мастер", planned_start: "2026-09-22T09:00:00+03:00", planned_finish: "2026-09-22T09:12:00+03:00",
  assigned: 1, operations: [operation],
} as unknown as ProductionTask;

function etk(operations: Array<Record<string, unknown>>, status = "Выдана") {
  return {
    id: "80000000-0000-0000-0000-000000000002", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут",
    source_calculation: "", deadline: null, status, revision: 1, manual_operation_keys: [],
    created_at: "2026-09-20T09:00:00+03:00", updated_at: "2026-09-20T09:00:00+03:00", issued_at: "2026-09-20T09:00:00+03:00",
    document: { operations },
  };
}

const full = { position: 2, code: "OP-02", title: "Опрессовка терминалов", card: {
  name: "Опрессовка терминалов", safety: "Работать в очках",
  steps: [{ number: "1", kind: "Операция", text: "Обжать терминал" }, { number: "2", kind: "Контроль", text: "Потянуть за провод", tolerance: "не менее 5 Н" }],
  defects: "Недосыл: терминал не дошёл",
} };

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

let started: unknown[] = [];
let sent: string[] = [];
function serve(operations: Array<Record<string, unknown>>, focus: Record<string, unknown> = { position: 2, code: "OP-02" }) {
  started = []; sent = [];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method && init.method !== "GET") sent.push(`${init.method} ${path}`);
    if (path.endsWith("/work/start") && init?.method === "POST") { started.push(JSON.parse(String(init.body ?? "{}"))); return json({ session: {} }); }
    if (path.endsWith("/etk")) return json({ card: etk(operations), focus });
    if (path.includes("/api/techcards/projects/")) return json({ items: [] });
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

async function openEtk() {
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  return screen.findByRole("dialog", { name: "ЭТК: Разделка" });
}

beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.restoreAllMocks(); resetOpenDowntimes(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

it("монтажник у стола читает операцию «У станка»: лист операции есть, оглавления полной карточки нет", async () => {
  serve([full]);
  const dialog = await openEtk();
  expect(await within(dialog).findByRole("article", { name: /Операция 2/ })).toBeInTheDocument();
  expect(within(dialog).queryByRole("navigation", { name: "Содержание операции" })).toBeNull();
  expect(within(dialog).queryByRole("region", { name: "Ход операции" })).toBeNull();
  // Один переключатель «У станка» ↔ «Полный по СТО», выбран «У станка».
  expect(within(dialog).getByRole("radio", { name: "У станка" })).toBeChecked();
  expect(within(dialog).getByRole("radio", { name: "Полный по СТО" })).not.toBeChecked();
});

it("«Полный по СТО» возвращает прежнюю карточку с оглавлением, выбор помнится для сотрудника", async () => {
  serve([full]);
  const dialog = await openEtk();
  await within(dialog).findByRole("article", { name: /Операция 2/ });
  fireEvent.click(within(dialog).getByRole("radio", { name: "Полный по СТО" }));
  expect(await within(dialog).findByRole("region", { name: "Ход операции" })).toBeInTheDocument();
  expect(within(dialog).queryByRole("article", { name: /Операция 2/ })).toBeNull();
  expect(await within(dialog).findByRole("navigation", { name: "Содержание операции" })).toBeInTheDocument();
  expect(window.localStorage.getItem(`etk-sheet-mode:${fitter.user.id}`)).toBe("full");
  fireEvent.click(within(dialog).getByRole("radio", { name: "У станка" }));
  expect(await within(dialog).findByRole("article", { name: /Операция 2/ })).toBeInTheDocument();
  await waitFor(() => expect(within(dialog).queryByRole("navigation", { name: "Содержание операции" })).toBeNull());
});

it("«Начать» в окне ЭТК шлёт один и тот же запрос в обоих видах операции", async () => {
  const bodies: unknown[][] = [];
  for (const mode of ["station", "full"]) {
    window.localStorage.clear();
    if (mode === "full") window.localStorage.setItem(`etk-sheet-mode:${fitter.user.id}`, "full");
    serve([full]);
    const first = render(<ProductionPage principal={fitter} mine />);
    fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
    const dialog = await screen.findByRole("dialog", { name: "ЭТК: Разделка" });
    await waitFor(() => expect(within(dialog).queryByText("Загрузка…")).toBeNull());
    const foot = dialog.querySelector(".win-foot") as HTMLElement;
    expect(foot).toHaveTextContent("можно начинать");
    expect(within(foot).getByRole("button", { name: "Простой…" })).toBeInTheDocument();
    fireEvent.click(within(foot).getByRole("button", { name: "Начать" }));
    await waitFor(() => expect(started).toHaveLength(1));
    // Работа началась, а окно с инструкцией осталось открытым — читать дальше.
    expect(screen.getByRole("dialog", { name: "ЭТК: Разделка" })).toBeInTheDocument();
    bodies.push([...started]);
    first.unmount();
    vi.restoreAllMocks();
  }
  expect(bodies[0]).toEqual(bodies[1]);
});

it("у монтажника без права на техкарты нет «Править операцию» ни «У станка», ни в полном тексте", async () => {
  serve([full]);
  const dialog = await openEtk();
  await within(dialog).findByRole("article", { name: /Операция 2/ });
  expect(within(dialog).queryByRole("button", { name: /Править операцию/ })).toBeNull();
  fireEvent.click(within(dialog).getByRole("radio", { name: "Полный по СТО" }));
  await within(dialog).findByRole("region", { name: "Ход операции" });
  expect(within(dialog).queryByRole("button", { name: /Править операцию/ })).toBeNull();
  expect(within(dialog).queryByRole("button", { name: /Загрузить эскиз|Заменить эскиз/ })).toBeNull();
});

it("операция без карты и маршрута открывается «У станка» без ошибки", async () => {
  serve([{ position: 2, code: "OP-02", title: "Опрессовка терминалов" }]);
  const dialog = await openEtk();
  const sheet = await within(dialog).findByRole("article", { name: /Операция 2/ });
  expect(within(sheet).getByText("Карточка операции отсутствует в библиотеке.")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
});

/* Окно ЭТК у стола на планшете (≤ 1100 px) и телефоне (≤ 700 px), макеты 04/05: одна шапка, режим и печать — в «⋯», вкладки операций. */
function width(px: number) {
  window.matchMedia = ((query: string) => {
    const max = Number(/max-width:\s*(\d+)px/.exec(query)?.[1] ?? 0);
    return { matches: max > 0 && px <= max, media: query, addEventListener: () => undefined, removeEventListener: () => undefined } as unknown as MediaQueryList;
  }) as typeof window.matchMedia;
}
afterEach(() => { delete (window as { matchMedia?: unknown }).matchMedia; });

it("телефон: нет строки листа с переключателем и печатью, всё в «⋯» шапки; «Простой…» там же, «Начать» один в нижней строке", async () => {
  width(390);
  serve([full]);
  const dialog = await openEtk();
  await within(dialog).findByRole("article", { name: /Операция 2/ });
  expect(dialog.querySelector(".etk-top")).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Печать / PDF" })).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Печать листа" })).toBeNull();
  const foot = dialog.querySelector(".win-foot") as HTMLElement;
  expect(within(foot).queryByRole("button", { name: "Простой…" })).toBeNull();
  expect(within(foot).getByRole("button", { name: "Начать" })).toBeInTheDocument();
  fireEvent.click(await within(dialog).findByRole("button", { name: "Режим, печать и другое" }));
  expect(within(dialog).getByRole("radio", { name: "У станка" })).toBeChecked();
  for (const name of ["Печать листа операции", "Печать комплекта (PDF)", "Простой…"]) expect(within(dialog).getByRole("button", { name })).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("radio", { name: "Полный по СТО" }));
  expect(await within(dialog).findByRole("region", { name: "Ход операции" })).toBeInTheDocument();
});

it("телефон: «Начать» шлёт тот же запрос, что и на широком окне", async () => {
  const bodies: unknown[] = [];
  for (const px of [1400, 390]) {
    if (px === 1400) delete (window as { matchMedia?: unknown }).matchMedia; else width(px);
    serve([full]);
    const first = render(<ProductionPage principal={fitter} mine />);
    fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
    const dialog = await screen.findByRole("dialog", { name: "ЭТК: Разделка" });
    await waitFor(() => expect(within(dialog).queryByText("Загрузка…")).toBeNull());
    fireEvent.click(within(dialog.querySelector(".win-foot") as HTMLElement).getByRole("button", { name: "Начать" }));
    await waitFor(() => expect(started).toHaveLength(1));
    bodies.push(started[0]);
    first.unmount();
    vi.restoreAllMocks();
  }
  expect(bodies[0]).toEqual(bodies[1]);
});

it("планшет: переключатель режима рядом с «⋯» в шапке, «Простой…» остаётся в нижней строке", async () => {
  width(1024);
  serve([full]);
  const dialog = await openEtk();
  await within(dialog).findByRole("article", { name: /Операция 2/ });
  expect(dialog.querySelector(".etk-top")).toBeNull();
  const head = dialog.querySelector(".manual-stock-head") as HTMLElement;
  expect(within(head).getByRole("radio", { name: "Полный по СТО" })).toBeInTheDocument();
  expect(within(dialog.querySelector(".win-foot") as HTMLElement).getByRole("button", { name: "Простой…" })).toBeInTheDocument();
  fireEvent.click(within(head).getByRole("button", { name: "Режим, печать и другое" }));
  expect(within(dialog).getByRole("button", { name: "Печать комплекта (PDF)" })).toBeInTheDocument();
});

it("планшет: операции ПФ задания — вкладками; вкладка выбирает операцию, у задания из одной операции вкладок нет", async () => {
  width(1024);
  const second = { position: 3, code: "OP-03", title: "Метка", card: { name: "Метка", steps: [{ number: "1", kind: "Операция", text: "Надеть метку" }] } };
  serve([full, second], { position: 2, positions: [1, 2], code: "OP-02" });
  const dialog = await openEtk();
  const tabs = await within(dialog).findByRole("tablist", { name: "Операции задания" });
  const buttons = within(tabs).getAllByRole("tab");
  expect(buttons.map((item) => item.textContent)).toEqual([expect.stringMatching(/^2 · /), expect.stringMatching(/^3 · /)]);
  expect(buttons[0]).toHaveAttribute("aria-selected", "true");
  fireEvent.click(buttons[1]);
  expect(await within(dialog).findByRole("article", { name: /Операция 3/ })).toBeInTheDocument();
  expect(within(tabs).getAllByRole("tab")[1]).toHaveAttribute("aria-selected", "true");
});

it("планшет: у задания из одной операции вкладок операций нет", async () => {
  width(1024);
  serve([full]);
  const dialog = await openEtk();
  await within(dialog).findByRole("article", { name: /Операция 2/ });
  expect(within(dialog).queryByRole("tablist", { name: "Операции задания" })).toBeNull();
});
