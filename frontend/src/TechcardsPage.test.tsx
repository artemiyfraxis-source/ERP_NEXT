import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { afterEach, expect, it, vi } from "vitest";
import { TechcardsPage } from "./TechcardsPage";
import type { Principal, ProjectTechcard } from "./api";
import { deadlineText, type TechcardRow } from "./techcardsListApi";
import { capturePrintFrames } from "./testPrintFrames";
import { etkSheetFullMode } from "./test/etkFullMode";

// Эти тесты проверяют карточку операции «Полного по СТО»; «У станка» — EtkOperationStation.test.tsx.
etkSheetFullMode();

const engineer: Principal = {
  user: {
    id: "30000000-0000-0000-0000-000000000001",
    email: "engineer@example.test",
    name: "Инженер",
    department: "Производство",
  },
  roles: ["tech_lead"],
  access_level: "tech_lead",
  permissions: { techcards: "edit", erptctpl: "edit", tcgen: "edit" },
};

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000001",
  version: 1,
  project: "P-100",
  item_index: "01",
  product_name: "Жгут",
  source_calculation: "Расчёт 7",
  deadline: "2026-10-01",
  status: "Черновик",
  revision: 0,
  document: null,
  manual_operation_keys: [],
  created_at: "2026-09-23T10:00:00+02:00",
  updated_at: "2026-09-23T10:00:00+02:00",
  issued_at: null,
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

/** ЭТК открыта ссылкой `?card=` (строка списка пишет её же): окно поверх списка. */
function openLinked(target: ProjectTechcard) {
  window.history.replaceState({}, "", `/?section=techcards&card=${target.id}`);
}

/** Строка списка — сводка без документа, как её отдаёт сервер. */
function summary(target: ProjectTechcard, extra: Partial<TechcardRow> = {}): TechcardRow {
  return {
    id: target.id, version: target.version, project: target.project, item_index: target.item_index, product_name: target.product_name,
    deadline: target.deadline, status: target.status, revision: target.revision, has_document: target.document !== null, operations: 0,
    pf_pending: false, review_note: null, updated_at: target.updated_at, issued_at: target.issued_at, ...extra,
  };
}

const rowNames = () => within(screen.getByRole("table")).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").slice(0, 2).map((cell) => cell.textContent).join(" "));

it("opens the linked techcard in a window over the list; «Карточка проекта» goes back to the project", async () => {
  openLinked(card);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [summary(card), summary({ ...card, id: "other", project: "P-200" })] });
    if (path === `/api/techcards/projects/${card.id}`) return json(card);
    if (path.endsWith("/revisions")) return json({ items: [] });
    return json({});
  });

  render(<TechcardsPage principal={engineer} view="projects" />);
  const dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  expect(within(dialog).getByRole("heading", { name: "Лист ТК" })).toBeInTheDocument();
  expect(within(dialog).getByText("P-100 · 01")).toBeInTheDocument();
  expect(await screen.findByText("P-200")).toBeInTheDocument(); // список остаётся под окном
  fireEvent.click(within(dialog).getByRole("button", { name: "Карточка проекта P-100" }));
  expect(window.location.search).toBe("?section=projects&project=P-100");
});

it("TC-PAGE: a row opens its ETK in a window read by id; × closes it and the address forgets the card", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path === "/api/techcards/projects") return json({ items: [summary(card), summary({ ...card, id: "other", project: "P-200" })] });
    if (path === `/api/techcards/projects/${card.id}`) return json(card);
    if (path.endsWith("/revisions")) return json({ items: [] });
    return json({});
  });
  window.history.replaceState({}, "", "/?section=techcards");

  render(<TechcardsPage principal={engineer} view="projects" />);
  fireEvent.click(await screen.findByText("P-100"));
  const dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  expect(window.location.search).toBe(`?section=techcards&card=${card.id}`);
  expect(paths).toContain(`/api/techcards/projects/${card.id}`);
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(window.location.search).toBe("?section=techcards");
  expect(screen.getByText("P-200")).toBeInTheDocument();
  // Страница список не перечитывает; второе чтение — генератор пустой карты ищет то же изделие в других проектах (#1378).
  await waitFor(() => expect(paths.filter((path) => path === "/api/techcards/projects")).toHaveLength(2));
});

it("TC-17: an unknown ?card says «не найдена» and opens no other card", async () => {
  window.history.replaceState({}, "", "/?section=techcards&card=00000000-0000-0000-0000-000000000000");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [summary(card)] });
    if (path.startsWith("/api/techcards/projects/")) return json({ detail: "Карточка проекта не найдена" }, 404);
    return json({});
  });

  render(<TechcardsPage principal={engineer} view="projects" />);
  expect(await screen.findByText(/Техкарта по ссылке не найдена/)).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(window.location.search).toBe("?section=techcards");
});

it("TC-02/TC-18: ?project= shows only its cards and opens none; «Все проекты» clears the address too", async () => {
  window.history.replaceState({}, "", "/?section=techcards&project=999К.9");
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path === "/api/techcards/projects") return json({ items: [summary(card), summary({ ...card, id: "other", project: "P-200" })] });
    return json({});
  });

  render(<TechcardsPage principal={engineer} view="projects" />);
  expect(await screen.findByText("Карточек проекта 999К.9 нет.")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(paths).toEqual(["/api/techcards/projects"]);
  fireEvent.click(screen.getByRole("button", { name: "Все проекты" }));
  expect(await screen.findByText("P-200")).toBeInTheDocument();
  expect(window.location.search).toBe("?section=techcards");
});

it("TC-13/TC-12: КБ in natural order; the «ПФ не настроены» chip counts the rows that carry the marker, drafts too", async () => {
  const row = (item: string, extra: Partial<TechcardRow> = {}) => summary({ ...card, id: `id-${item}`, project: "708К.", item_index: item }, extra);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [
      row("КБ10", { status: "Выдана", pf_pending: true, has_document: true }), row("КБ2", { pf_pending: true, has_document: true }), row("КБ1"),
      summary({ ...card, id: "p33", project: "33МФ.2", item_index: "КБ1" }),
    ] });
    return json({});
  });

  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("33МФ.2");
  expect(rowNames()).toEqual(["33МФ.2 КБ1", "708К. КБ1", "708К. КБ2", "708К. КБ10"]);
  expect(screen.getAllByText("не настроены").filter((node) => node.closest("td"))).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: /ПФ не настроены · 2/ }));
  expect(rowNames()).toEqual(["708К. КБ2", "708К. КБ10"]);
});

it("a failed list says so with «Повторить» instead of «Техкарт пока нет», and «Повторить» loads it", async () => {
  let calls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") { calls += 1; return calls === 1 ? json({ detail: "Сбой" }, 500) : json({ items: [summary(card)] }); }
    return json({});
  });

  render(<TechcardsPage principal={engineer} view="projects" />);
  const retry = await screen.findByRole("button", { name: "Повторить" });
  expect(screen.queryByText(/Техкарт пока нет/)).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByText("P-100")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
});

it("shows the operation library and opens a structured template", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [] });
    if (path.split("?")[0] === "/api/techcards/templates") return json({
      items: [{ id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 }],
    });
    if (path === "/api/techcards/templates/cut") return json({
      id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1,
      document: { safety: "Работать в очках", defects: "Неверная длина", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "±2 мм" }], tooling: [] }, raw_rows: [],
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<TechcardsPage principal={engineer} />);
  fireEvent.click(await screen.findByText("CUT_WIRE_auto"));
  expect(await screen.findByText("Отрезать провод")).toBeInTheDocument();
  expect(screen.queryByText(/Снимок SUPPLYMAP/)).toBeNull(); // БД-4: служебной строки нет
});

it("shows connector housing pin layout on an installation operation", async () => {
  const withHousing: ProjectTechcard = { ...card, document: {
    operations: [{
      position: 1, code: "INS_terminal_2.50", type: "insTerm", connector: "XHP-4",
      card: { name: "Монтаж", steps: [{ number: "1", kind: "Операция", text: "Вставить контакты" }] },
      fields: { wires: [{ art: "красный", pins: [1] }] },
      housing: { title: "JST XH", art: "XHP-4", rows: 1, cols: 4, n: 4, color: "#efe6cf", conf: "medium", grid: [[1, 2, 3, 4]], round: null },
    }], warnings: [],
  } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [withHousing] });
    if (path === `/api/techcards/projects/${withHousing.id}`) return json(withHousing);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [] });
    if (path.endsWith("/revisions")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(withHousing);
  render(<TechcardsPage principal={engineer} />);
  // «Полный по СТО»: рисунок — в блоке «Эскиз» (пятый по СТО, erp-screens §6), тот же блок, что у «У станка», рядом своя картинка.
  await screen.findByText("Загрузить картинку эскиза");
  const sketch = [...document.querySelectorAll(".etk-full-top")].find((node) => node.querySelector("svg")) as HTMLElement;
  // Торец серии с номерами контактов и легенда «конт. — провод» — SVG, одна и та же разметка на экране и в печати.
  expect(sketch.querySelector("svg")?.textContent).toContain("красный");
  expect(sketch.querySelector("svg")?.textContent).toContain("→ 1");
  expect(sketch.textContent).toContain("со стороны монтажа");
  expect(document.body.textContent).toContain("Загрузить картинку эскиза");
});

it("NAV-1: «Шаблоны техкарт» shows only the operation library", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
    ] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<TechcardsPage principal={engineer} view="templates" />);

  expect(await screen.findByText("CUT_WIRE_auto")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Шаблоны техкарт", level: 1 })).toBeInTheDocument();
  expect(screen.queryByText("Новая карточка изделия")).not.toBeInTheDocument();
  expect(paths).toEqual(["/api/techcards/templates"]);
});

const issuedEtk: ProjectTechcard = { ...card, version: 4, status: "Выдана", revision: 1, document: {
  kit: { project: "P-100", index: "01", name: "Жгут" },
  operations: [
    {
      position: 1, code: "CUT_WIRE_auto", side: "", connector: "1", type: "cutWire",
      card: { name: "Резка", safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nОчки", defects: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "" }],
        tooling: [{ section: "Оборудование", number: "1", name: "Автомат резки", inventory_number: "ОБ.001", program: "5", parameters: "", norm: "", unit: "" }] },
      times: { operation_seconds: "3,5", setup_seconds: "180" },
      result: [{ name: "Провод", norm: "1", unit: "Шт." }], time: [{ name: "Провод", norm: "0,5" }],
    },
    {
      position: 2, code: "PRS_TERMINAL_auto", side: "A", connector: "XS1", type: "prsTerm",
      card: { name: "Опрессовка", steps: [{ number: "1", kind: "Контроль", text: "Проверить высоту обжима", tolerance: "1,2 мм" }], tooling: [] },
    },
  ],
  warnings: [],
} };

it("walks the ETK route with ← → like SUPPLYMAP renderEtk_", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [issuedEtk] });
    if (path === `/api/techcards/projects/${issuedEtk.id}`) return json(issuedEtk);
    if (path.endsWith("/revisions")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(issuedEtk);
  render(<TechcardsPage principal={engineer} view="projects" />);
  expect(await screen.findByText("Отрезать провод")).toBeInTheDocument();
  expect(screen.getByText(/операция 1 из 2/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "← Назад" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Далее: Опрессовка терминалов →" }));
  expect(await screen.findByText("Проверить высоту обжима")).toBeInTheDocument();
  expect(screen.queryByText("Отрезать провод")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Далее: — →" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "← Назад" }));
  expect(await screen.findByText("Отрезать провод")).toBeInTheDocument();
});

it("edits an issued ETK operation from the UI and shows the new revision (portalEtkSaveOp)", async () => {
  let sent: { path: string; body: { version: number; operation: Record<string, unknown> } } | null = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [issuedEtk] });
    if (path === `/api/techcards/projects/${issuedEtk.id}`) return json(issuedEtk);
    if (path.endsWith("/revisions")) return json({ items: [] });
    if (path.includes("/operations/") && init?.method === "PUT") {
      sent = { path, body: JSON.parse(String(init.body)) };
      const document = issuedEtk.document as { operations: Array<Record<string, unknown>> };
      return json({ ...issuedEtk, version: 5, revision: 2, document: { ...document, operations: [
        { ...sent.body.operation, edited: { at: "29.09.2026 10:00", by: "Инженер" } }, document.operations[1],
      ] } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(issuedEtk);
  render(<TechcardsPage principal={engineer} view="projects" />);
  fireEvent.click(await screen.findByRole("button", { name: /Править/ }));
  // правка — на месте листа ЭТК в том же окне, не окном поверх окна
  expect(screen.getByRole("region", { name: /^Правка операции 1/ })).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: /^Правка операции/ })).toBeNull();
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  fireEvent.click(screen.getByRole("button", { name: "＋ Контроль" }));
  fireEvent.change(screen.getByLabelText("Шаг 2"), { target: { value: "Измерить длину" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить ревизию 2" }));

  expect(await screen.findByText("Операция сохранена · ревизия 2")).toBeInTheDocument();
  expect(sent!.path).toBe(`/api/techcards/projects/${card.id}/operations/${encodeURIComponent("CUT_WIRE_auto::1::")}`);
  expect(sent!.body.version).toBe(4);
  const sentCard = sent!.body.operation.card as { safety: string; steps: Array<{ kind: string; text: string }>; tooling: Array<{ inventory_number: string }> };
  expect(sentCard.steps).toEqual([
    { kind: "Операция", text: "Отрезать провод по КД", tolerance: "" },
    { kind: "Контроль", text: "Измерить длину", tolerance: "" },
  ]);
  expect(sentCard.safety).toBe("Очки");
  expect(sentCard.tooling[0].inventory_number).toBe("ОБ.001");
  // Отметка прежнего сервера текстом (UTC+3): 10:00 там — 09:00 цеха летом.
  expect(await screen.findByText(/правлена 29.09.2026 09:00 · Инженер/)).toBeInTheDocument();
});

it("shows the operation field chips and the sketch on the ETK screen (renderEtk_ chips / etkDraw*)", async () => {
  const withFields: ProjectTechcard = { ...issuedEtk, document: { ...issuedEtk.document, operations: [{
    position: 1, code: "PRS_TERMINAL_auto", side: "A", connector: "XS1", type: "prsTerm",
    card: { name: "Опрессовка", steps: [{ number: "1", kind: "Операция", text: "Обжать контакт" }], tooling: [] },
    fields: { applicator: "AP-22", crimpHeight: "0,85", pullForce: "40" },
    times: { operation_seconds: "3,5", setup_seconds: "180" },
  }] } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [withFields] });
    if (path === `/api/techcards/projects/${withFields.id}`) return json(withFields);
    if (path.endsWith("/revisions")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(withFields);
  render(<TechcardsPage principal={engineer} view="projects" />);
  const chips = await screen.findByLabelText("Параметры операции");
  expect(chips).toHaveTextContent("АппликаторAP-22");
  expect(chips).toHaveTextContent("Высота обжима0,85 мм");
  expect(chips).toHaveTextContent("Отрыв≥ 40 Н");
  expect(chips).toHaveTextContent("Время3,5 с на шт. · подгот. 3 мин");
  expect(screen.getByText("Эскиз")).toBeInTheDocument();
  expect(screen.getByText("Высота обжима по жиле: 0,85 мм")).toBeInTheDocument();
});

it("lays an ETK operation out in production order with the soldering mode and pictured defects", async () => {
  const soldering: ProjectTechcard = { ...issuedEtk, document: { ...issuedEtk.document, operations: [{
    position: 1, code: "SDR_XT60", side: "A", connector: "XS1", type: "sdr", result_label: "Полуфабрикат",
    card: { name: "Пайка", safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nЗащитные очки при пайке.",
      defects: "1. Дефекты паяного соединения:\nНедолив припоя: Чашечка заполнена менее чем на 75%.\n«Холодная» пайка: Матовая поверхность.",
      steps: [{ number: "1", kind: "Операция", text: "Паяльник ≥80 Вт / станция с массивным жалом; t° 350–380 °C", tolerance: "(+/-) 10 °C" }],
      tooling: [
        { section: "Расходники", number: "1", name: "Припой Sn63Pb37" },
        { section: "Оборудование", number: "1", name: "T21(R) | Станция паяльная" },
        { section: "Инструмент", number: "1", name: "Микроскоп" },
      ] },
    components: [{ art: "XT60-M", name: "Разъём XT60", norm: "1", unit: "шт" }],
    semis: [{ name: "Провод зачищенный", norm: "2", unit: "шт" }],
    result: [{ name: "Провод с XT60", norm: "1", unit: "шт" }],
    time: [{ name: "Пайка", norm: "1,5", unit: "мин" }],
  }] } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [soldering] });
    if (path === `/api/techcards/projects/${soldering.id}`) return json(soldering);
    if (path.endsWith("/revisions")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(soldering);
  render(<TechcardsPage principal={engineer} view="projects" />);
  const solder = await screen.findByLabelText("Режим пайки");
  expect(solder).toHaveTextContent(/Жало паяльника.*Массивное/);
  expect(solder).toHaveTextContent("Температура жала350–380 °C (±10 °C)");
  const headings = screen.getAllByRole("heading", { level: 4 }).map((item) => item.textContent);
  // «Эскиз» есть у каждой операции для технолога: туда загружают свою картинку.
  expect(headings).toEqual(["1Вход", "2Оснастка", "3Ход операции — полный текст по СТО1\u00a0шаг", "4Типовые дефекты2", "5Эскиз", "6Результат"]);
  const sections = [...document.querySelectorAll(".etk-op .tr-sec-h")].map((item) => item.textContent);
  expect(sections.slice(0, 3)).toEqual(["Инструмент", "Оборудование", "Расходники"]);
  expect(screen.getByText("Недолив припоя")).toBeInTheDocument();
  expect(document.querySelectorAll(".etk-def-pic > svg")).toHaveLength(2);
  expect(screen.getByText("Требование безопасности")).toBeInTheDocument();
  const result = screen.getByRole("region", { name: "Результат" });
  expect(within(result).getByText("Провод с XT60")).toBeInTheDocument();
  expect(within(result).getByText(/^1\sшт$/)).toBeInTheDocument();
  // Время — отдельной цифрой, без повтора наименования полуфабриката.
  const time = screen.getByLabelText("Расчётное время");
  expect(time).toHaveTextContent("Расчётное время1 мин 30 с");
  expect(time).not.toHaveTextContent("Провод с XT60");
});

it("shows per-wire times beside their rows and no «— Шт.» for a missing norm", async () => {
  const cutting: ProjectTechcard = { ...issuedEtk, document: { ...issuedEtk.document, kit: { part_quantity: "100" }, operations: [{
    position: 1, code: "CUT_WIRE+1crimp", side: "A", connector: "обжим", type: "cutWireCrimp", result_label: "Полуфабрикат",
    title: "CUT_WIRE+1crimp | Автомат резка + опрессовка", card: null,
    semis: [{ name: "Сростки", norm: "", unit: "Шт." }],
    result: [{ name: "ПВ3 250мм, обжатый терминал T1", norm: "200", unit: "Шт." }, { name: "ПВ3 300мм, обжатый терминал T1", norm: "100", unit: "Шт." }],
    time: [{ name: "ПВ3 250мм, обжатый терминал T1", norm: "100,5" }, { name: "ПВ3 300мм, обжатый терминал T1", norm: "69,5" }],
  }] } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [cutting] });
    if (path === `/api/techcards/projects/${cutting.id}`) return json(cutting);
    if (path.endsWith("/revisions")) return json({ items: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(cutting);
  render(<TechcardsPage principal={engineer} view="projects" />);
  const time = await screen.findByLabelText("Расчётное время");
  expect(time).toHaveTextContent("Расчётное время, итого2 ч 50 мин");
  expect(screen.getByRole("row", { name: /^ПВ3 250мм, обжатый терминал T1 200\sшт 1 ч 41 мин$/ })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent(/^Автомат резка \+ опрессовка/);
  expect(document.querySelector(".etk-op")).not.toHaveTextContent("— Шт.");
  expect(document.querySelector(".etk-op")).not.toHaveTextContent("cutWireCrimp");
});

it("prints the ETK through the shared print contract (etkPrint_)", async () => {
  const win = capturePrintFrames();
  const written = win.html;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [issuedEtk] });
    if (path === `/api/techcards/projects/${issuedEtk.id}`) return json(issuedEtk);
    if (path.endsWith("/revisions")) return json({ items: [{ id: "r1", revision: 1, reason: "Первая выдача", actor_name: "Инженер", occurred_at: "2026-09-29T10:00:00+02:00", document: {} }] });
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(issuedEtk);
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("Отрезать провод");
  await waitFor(() => expect(screen.getByText(/Первая выдача/)).toBeInTheDocument());
  // Печать — в нижней полосе листа (макет TC-MOCK): «Печать комплекта» — прежний полный комплект.
  fireEvent.click(screen.getByRole("button", { name: "Печать комплекта" }));

  await waitFor(() => expect(win.print).toHaveBeenCalled());
  const html = written.join("");
  expect(html).toContain("Технологическая карта сборки");
  expect(html).toContain("ТК.P-100.01.01");
  expect(html).not.toContain("CUT_WIRE_auto");
  expect(html).toContain("Операция 2. Опрессовка терминалов — XS1");
  expect(html).toContain("Автомат резки");
  expect(html).toContain("Первая выдача");
  expect(html).not.toContain("ГОСТ 3.1407-86");
});

const libraryItems = [
  { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка линейных материалов", steps: 2, controls: 1, tooling: 1,
    first_step: "Отрезать провод", step_text: "Отрезать провод Проверить длину", norms: { operation_seconds: "3,50", setup_seconds: "180" }, norms_known: true,
    changed_at: "2026-09-28T10:00:00+02:00", changed_by: "Технолог" },
  { id: "sdr", code: "SDR_TIN", title: "SDR_TIN | Лужение", name: "Лужение", category: "Лужение", steps: 1, controls: 0, tooling: 0,
    first_step: "Облудить жилу флюсом", step_text: "Облудить жилу флюсом", norms: null, norms_known: true, changed_at: null, changed_by: "" },
];

it("groups the library by category chips with counts, catalog meta and step-text search (openTcRecords)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<TechcardsPage principal={engineer} view="templates" />);
  expect(await screen.findByRole("button", { name: "Все · 2" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Резка · 1" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Пайка и лужение · 1" })).toBeInTheDocument();
  // БД-2: операции — строки таблицы с колонками «Шагов», «Контролей», «Оснастки», «Время, с».
  const row = screen.getByText("CUT_WIRE_auto").closest("tr") as HTMLElement;
  expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(expect.arrayContaining(["2", "1", "3,50", "28.09"]));
  expect(screen.getByRole("columnheader", { name: /Контролей/ })).toBeInTheDocument();
  expect(screen.getByText("нет норм")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Поиск: Операции"), { target: { value: "флюсом" } });
  expect(screen.queryByText("CUT_WIRE_auto")).not.toBeInTheDocument();
  expect(screen.getByText("SDR_TIN")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Поиск: Операции"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Резка · 1" }));
  expect(screen.queryByText("SDR_TIN")).not.toBeInTheDocument();
});

it("shows a template as a techcard sheet and saves an edit with who/when (portalTcRecordSave)", async () => {
  let sent: Record<string, unknown> | null = null;
  const detail = {
    ...libraryItems[0], changed_at: null, changed_by: "", version: "v1",
    document: {
      safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nРаботать в очках", defects: "ТИПОВЫЕ ДЕФЕКТЫ: заусенец", revision: "",
      steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "-" }, { number: "2", kind: "Контроль", text: "Проверить длину", tolerance: "±2 мм" }],
      tooling: [{ section: "Оборудование", number: "1", name: "Автомат резки", inventory_number: "ОБ.001", program: "5", parameters: "", norm: "", unit: "" }],
    },
    raw_rows: [],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path === "/api/techcards/templates/cut" && init?.method === "PUT") {
      sent = JSON.parse(String(init.body));
      return json({ ...detail, version: "v2", changed_at: "2026-09-29T10:00:00+02:00", changed_by: "Инженер",
        document: { ...detail.document, steps: [{ number: "1", kind: "Операция", text: "Отрезать провод в размер", tolerance: "-" }, detail.document.steps[1]] } });
    }
    if (path === "/api/techcards/templates/cut") return json(detail);
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<TechcardsPage principal={engineer} view="templates" />);
  // У технолога щелчок по строке открывает шаблон сразу в правке (владелец 17.10).
  fireEvent.click(await screen.findByText("CUT_WIRE_auto"));
  expect(await screen.findByText("Работать в очках")).toHaveClass("tc-preview");
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод в размер" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить шаблон" }));

  expect(await screen.findByText("Карточка CUT_WIRE_auto сохранена")).toBeInTheDocument();
  expect(sent).toMatchObject({
    base_version: "v1",
    name: "Резка",
    safety: "Работать в очках",
    steps: [{ kind: "Операция", text: "Отрезать провод в размер", tolerance: "-" }, { kind: "Контроль", text: "Проверить длину", tolerance: "±2 мм" }],
    tooling: [{ section: "Оборудование", name: "Автомат резки", inventory_number: "ОБ.001", program: "5" }],
  });
  expect(await screen.findByText(/Изменено .* · Инженер/)).toBeInTheDocument();
  expect(screen.getByText("Отрезать провод в размер")).toBeInTheDocument();
  // После записи — лист: оснастка, нормы, контроль.
  expect(screen.getByText("ОБ.001")).toBeInTheDocument();
  expect(screen.getByText("прогр. 5")).toBeInTheDocument();
  expect(screen.getByText("3,50 с")).toBeInTheDocument();
  expect(screen.getByText("180 с")).toBeInTheDocument();
  expect(screen.queryByText(/Перенесено из шаблона/)).toBeNull();
  expect(screen.getByText("Контроль", { selector: ".op-ctl-chip" })).toBeInTheDocument();
});

// Шаблоны-листы (каталог, окно листа, окно правки сетки): TcTemplateSheets.test.tsx.

it("merges БД.ОП into the operation cards: op-only codes get a card and every card opens its БД.ОП row", async () => {
  const paths: string[] = [];
  const ops = [
    { id: "o1", tab: "op", display_text: "Резка", source_sheet: "БД.ОП", fields: { opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "3,50", "Номер": "CUT_WIRE_auto", "Машина": "EW-05F", "Тип операции": "Погонный" } },
    { id: "o2", tab: "op", display_text: "Лазерная маркировка", source_sheet: "БД.ОП", fields: { opNumber: "LASER_MARK", opName: "Лазерная маркировка", tOp: "12", tPrep: "60", "Номер": "LASER_MARK", "Машина": "Лазер", "Программа": "7" } },
  ];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: ops });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "view" } }} view="templates" />);
  expect(await screen.findByText("LASER_MARK")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Все · 3" })).toBeInTheDocument();
  expect(screen.getByText("EW-05F")).toBeInTheDocument();
  expect(within(screen.getByText("LASER_MARK").closest("tr") as HTMLElement).getByText("нет шаблона")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Поиск: Операции"), { target: { value: "лазер" } });
  expect(screen.queryByText("CUT_WIRE_auto")).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("LASER_MARK"));
  expect(await screen.findByText(/Шаблона листа \(БД\.ТК\) у этой операции нет/)).toBeInTheDocument();
  expect(screen.queryByText("Программа")).toBeNull();
  expect(screen.getByText("Параметры операции")).toBeInTheDocument();
  expect(screen.getAllByText("60 с").length).toBeGreaterThan(0);
  expect(paths.some((path) => path.includes("tab=op"))).toBe(true);
});

it("ЭТК-3/ЭТК-6: an issued techcard shows a status chip and keeps the generator folded until «Пересобрать»", async () => {
  const issued: ProjectTechcard = { ...card, status: "Выдана", revision: 1, issued_at: "2026-10-10T10:00:00+02:00", document: {
    operations: [{ position: 1, code: "10", connector: "A", card: { name: "Сборка", steps: [{ number: "1", kind: "Операция", text: "Собрать" }] } }], warnings: [],
  } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [issued] });
    if (path === `/api/techcards/projects/${issued.id}`) return json(issued);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [] });
    if (path.endsWith("/revisions")) return json({ items: [] });
    if (path.includes("/kitsets/")) return json({ detail: "нет набора" }, 404);
    throw new Error(`Unexpected request: ${path}`);
  });

  openLinked(issued);
  render(<TechcardsPage principal={engineer} view="projects" />);
  const list = await screen.findByRole("region", { name: "Техкарты проектов" });
  expect(list.querySelector(".status-chip")?.textContent).toBe("Выдана");
  await screen.findByText("Собрать");
  // Лист выданной ЭТК — без второй полосы вкладок; «Пересобрать» — в нижней полосе.
  expect(screen.queryByRole("tab", { name: "Пересборка" })).toBeNull();
  // «Пересобрать» — слева, перед ревизией, не рядом с кнопками печати (ETK-MACHINE).
  expect(screen.getByRole("contentinfo")).toHaveTextContent(/^Пересобрать\s*Ред\. 1 от /);

  // RD9: «Пересобрать» открывает генератор в теле окна (вкладка «Пересборка»), лист — соседней вкладкой.
  fireEvent.click(screen.getByRole("button", { name: /Пересобрать/ }));
  expect(await screen.findByRole("tab", { name: "Пересборка", selected: true })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Лист ЭТК · ревизия 1" }));
  // Назад к листу — полоса вкладок снова уходит, лист со своей нижней полосой на месте.
  expect(screen.queryByRole("tab", { name: "Пересборка" })).toBeNull();
  expect(screen.getByRole("button", { name: /Пересобрать/ })).toBeVisible();
});

const opRows = [
  { id: "o1", tab: "op", display_text: "Резка", source_sheet: "БД.ОП", fields: { opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "3,50", "Номер": "CUT_WIRE_auto", "Название": "Резка", "Машина": "EW-05F", "Тип операции": "Погонный", "Время Операции": "3,50", "Уд.Цена МШ, сек": "0,1", "Цвет": "красный" } },
  { id: "o2", tab: "op", display_text: "Лазерная маркировка", source_sheet: "БД.ОП", fields: { opNumber: "LASER_MARK", opName: "Лазерная маркировка", tOp: "12", "Номер": "LASER_MARK", "Название": "Лазерная маркировка", "Машина": "Лазер", "Время Операции": "12" } },
];

it("edits БД.ОП right in the operations table: the time cell and the machine picked from БД.ОБ (owner 17.10: «как в Экселе»)", async () => {
  const patches: Array<{ id: string; edits: Array<Record<string, string>> }> = [];
  const ob = [
    { id: "e1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.015", "Наменование": "Автомат резки", "Для базы": "EW-05F" } },
    { id: "e2", tab: "ob", display_text: "y", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.016", "Наменование": "Автомат резки большой", "Для базы": "EW-09" } },
  ];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?tab=ob")) return json({ metadata: null, records: ob });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: opRows });
    const id = path.match(/tech-operations\/(o\d)$/)?.[1];
    if (id && init?.method === "PATCH") {
      patches.push({ id, ...JSON.parse(String(init.body)) });
      return json(opRows.find((row) => row.id === id));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  const row = (await screen.findByText("LASER_MARK")).closest("tr") as HTMLElement;
  const cell = (key: string) => row.querySelector(`td[data-col="${key}"]`) as HTMLElement;
  fireEvent.doubleClick(cell("seconds"));
  const time = within(row).getByRole("textbox");
  fireEvent.change(time, { target: { value: "15" } });
  fireEvent.keyDown(time, { key: "Enter" });
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toEqual({ id: "o2", edits: [{ field: "Время Операции", old: "12", value: "15" }] });

  await waitFor(() => expect(screen.getByText("LASER_MARK").closest("tr")?.querySelector('td[data-col="machine"]')).toBeTruthy());
  const machineRow = screen.getByText("LASER_MARK").closest("tr") as HTMLElement;
  fireEvent.doubleClick(machineRow.querySelector('td[data-col="machine"]') as HTMLElement);
  const pick = within(machineRow).getByRole("combobox");
  expect([...(pick as HTMLSelectElement).options].map((option) => option.value)).toEqual(["", "EW-05F", "EW-09", "Лазер"]);
  fireEvent.change(pick, { target: { value: "EW-09" } });
  await waitFor(() => expect(patches).toHaveLength(2));
  expect(patches[1]).toEqual({ id: "o2", edits: [{ field: "Машина", old: "Лазер", value: "EW-09" }] });
});

it("«Операции»: профессия и разряд комплекта ТД правятся в ячейке, пусто — «по ЕТКС»", async () => {
  const patches: Array<{ id: string; edits: Array<Record<string, string>> }> = [];
  const rows = [opRows[0], { ...opRows[1], fields: { ...opRows[1].fields, opProfession: "Оператор лазерной установки" } }];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?tab=ob")) return json({ metadata: null, records: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: rows });
    const id = path.match(/tech-operations\/(o\d)$/)?.[1];
    if (id && init?.method === "PATCH") {
      patches.push({ id, ...JSON.parse(String(init.body)) });
      return json(rows.find((row) => row.id === id));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  const row = (await screen.findByText("LASER_MARK")).closest("tr") as HTMLElement;
  expect(within(row).getByText("Оператор лазерной установки")).toBeInTheDocument();
  const cell = row.querySelector('td[data-col="grade"]') as HTMLElement;
  expect(cell.textContent).toBe("по ЕТКС");
  fireEvent.doubleClick(cell);
  const pick = within(row).getByRole("combobox");
  expect([...(pick as HTMLSelectElement).options].map((option) => option.value)).toEqual(["", "1", "2", "3", "4", "5", "6"]);
  fireEvent.change(pick, { target: { value: "4" } });
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toEqual({ id: "o2", edits: [{ field: "opGrade", old: "", value: "4" }] });
});

it("«Операции»: the cyclogram is open in the table — «Подготовка» first, a cell edit writes the recomputed time with it, the time cell then is a formula (owner 18.10)", async () => {
  const patches: Array<{ id: string; edits: Array<Record<string, string>> }> = [];
  const crimp = { id: "o3", tab: "op", display_text: "Опрессовка", source_sheet: "БД.ОП", fields: {
    opNumber: "PRS_TERMINAL_auto", opName: "Опрессовка", tOp: "6,00", tPrep: "120", "Номер": "PRS_TERMINAL_auto", "Название": "Опрессовка",
    "Время Операции": "6,00", "Время подготовки, сек": "120", "Время Чел, сек/оп; сек/м": "6,00", "Время машины, сек/оп; сек/м": "3,00",
    "Время ручных работ для взятия полуфабриката": "4", "Время ручных работ": "", "Время ручных работ для снятия полуфабриката": "2",
    "Скорость проката, сек/м": "", "Скорость работы инструмента": "3,0", "Кол-во операций инструмента": "1" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?tab=ob")) return json({ metadata: null, records: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [...opRows, crimp] });
    if (path.endsWith("/tech-operations/o3") && init?.method === "PATCH") {
      patches.push({ id: "o3", ...JSON.parse(String(init.body)) });
      return json(crimp);
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  const row = (await screen.findByText("PRS_TERMINAL_auto")).closest("tr") as HTMLElement;
  const keys = [...row.querySelectorAll("td[data-col]")].map((td) => td.getAttribute("data-col"));
  // Правятся ячейки циклограммы; «Время, с» при заполненной циклограмме — формула, не правится.
  expect(keys).toEqual(["profession", "grade", "prep", "cycle:take", "cycle:manual", "cycle:put", "cycle:roll", "cycle:tool", "cycle:toolOps"]);
  const heads = screen.getAllByRole("columnheader").map((th) => th.textContent ?? "");
  const at = (title: string) => heads.findIndex((text) => text.startsWith(title));
  expect(heads.some((text) => /Инструмент|Аппликаторы/.test(text))).toBe(false);
  expect(heads.slice(at("Подготовка, с"), at("Время, с") + 1).map((text) => text.replace(/[▲▼↑↓]/g, "").trim()))
    .toEqual(["Подготовка, с", "Взять ПФ, с", "Ручные, с", "Снять ПФ, с", "Прокат, м/с", "Ход инстр., с", "Ходов", "Время, с"]);
  const cell = (key: string) => row.querySelector(`td[data-col="${key}"]`) as HTMLElement;
  fireEvent.doubleClick(cell("cycle:manual"));
  const manual = within(row).getByRole("textbox");
  fireEvent.change(manual, { target: { value: "10" } });
  fireEvent.keyDown(manual, { key: "Enter" });
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0].edits).toEqual([
    { field: "Время Операции", old: "6,00", value: "16,00" },
    { field: "Время Чел, сек/оп; сек/м", old: "6,00", value: "16,00" },
    { field: "Время ручных работ", old: "", value: "10" },
  ]);
});

it("an operation without a template opens, edits its parameters and sends only the changed fields", async () => {
  const patches: Array<{ edits: Array<Record<string, string>> }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: opRows });
    if (path === "/api/references/tech-operations/o2" && init?.method === "PATCH") {
      const body = JSON.parse(String(init.body));
      patches.push(body);
      return json({ ...opRows[1], fields: { ...opRows[1].fields, "Машина": "Лазер-2" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  fireEvent.click(await screen.findByText("LASER_MARK"));
  expect(await screen.findByText(/Шаблона листа \(БД\.ТК\) у этой операции нет/)).toBeInTheDocument();
  expect(screen.queryByText(/Строка БД\.ОП/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  fireEvent.change(screen.getByLabelText("Машина"), { target: { value: "Лазер-2" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0].edits).toEqual([{ field: "Машина", old: "Лазер", value: "Лазер-2" }]);
  // окно карточки и таблица под ним (она не размонтируется) показывают новое значение
  expect(await within(screen.getByRole("dialog", { name: "Операция LASER_MARK" })).findByText("Лазер-2")).toBeInTheDocument();
  expect(within(screen.getByRole("table")).getByText("Лазер-2")).toBeInTheDocument();
  expect(window.location.search).toBe("?op=LASER_MARK");
  fireEvent.click(screen.getByRole("button", { name: "← Все операции" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(window.location.search).toBe("");
});

it("one «Править» edits the template and the parameters; an unchanged template is not re-saved, changed fields only", async () => {
  const calls: string[] = [];
  const patches: Array<{ edits: Array<Record<string, string>> }> = [];
  const detail = {
    ...libraryItems[0], changed_at: null, changed_by: "",
    document: { safety: "", defects: "", revision: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "-" }], tooling: [] },
    raw_rows: [],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: opRows });
    if (path === "/api/techcards/templates/cut") return json(detail);
    if (path === "/api/references/tech-operations/o1" && init?.method === "PATCH") {
      patches.push(JSON.parse(String(init.body)));
      return json({ ...opRows[0], fields: { ...opRows[0].fields, "Тип операции": "Статичный" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  fireEvent.click(await screen.findByText("CUT_WIRE_auto"));
  // Сразу правка: шаблон и параметры строки БД.ОП одной формой.
  const type = await screen.findByLabelText("Тип операции");
  expect(type).toHaveValue("Погонный");
  expect(screen.getByText("по длине")).toBeInTheDocument();
  fireEvent.change(type, { target: { value: "Статичный" } });
  expect(screen.getByText("фиксированное на штуку")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить шаблон" }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0].edits).toEqual([{ field: "Тип операции", old: "Погонный", value: "Статичный" }]);
  await waitFor(() => expect(screen.queryByRole("button", { name: "Сохранить шаблон" })).toBeNull());
  expect(calls.some((call) => call.startsWith("PUT"))).toBe(false);
});

it("a «Погонная» operation shows its machine nodes and the piece time for the wire length L", async () => {
  const crimp = { id: "o3", tab: "op", display_text: "Автомат резка + опрессовка", source_sheet: "БД.ОП", fields: {
    opNumber: "CUT_WIRE+1crimp", opName: "Автомат резка + опрессовка", tOp: "4,00", "Номер": "CUT_WIRE+1crimp", "Название": "Автомат резка + опрессовка",
    "Машина": "BZW-2.0", "Тип операции": "Погонный", "Время Операции": "4,00", "Расход на настройку м; шт;": "2", "Уд.Цена ЧЛ, сек": "0,42",
    "Время ручных работ для взятия полуфабриката": "", "Скорость проката, сек/м": "3", "Скорость работы инструмента": "0,2", "Кол-во операций инструмента": "5",
  } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [crimp] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  fireEvent.click(await screen.findByText("CUT_WIRE+1crimp"));
  const nodes = await screen.findByRole("group", { name: "Узлы станка и ручные работы" });
  expect(within(nodes).getByText("Скорость проката")).toBeInTheDocument();
  expect(within(nodes).getByText("Расход на настройку")).toBeInTheDocument();
  expect(within(nodes).getByText("м/с (подача)")).toBeInTheDocument();
  expect(nodes).toHaveTextContent("На 1 шт при L = мм: 1,03 с (подача 0,03 с + инструмент 1,00 с)");
  fireEvent.change(within(nodes).getByLabelText("L"), { target: { value: "1000" } });
  expect(nodes).toHaveTextContent("1,33 с (подача 0,33 с + инструмент 1,00 с)");
  // Служебных пояснений расчёта в карточке нет (walk 21.12, TCT-18).
  expect(nodes).not.toHaveTextContent("«Время операции» не применяется");
});

it("«Операции»: «+ Столбец» of БД.ОП — the own column stands after the code, is edited in the cell of a БД.ОП row and offers «Удалить»", async () => {
  const patches: Array<{ path: string; body: unknown }> = [];
  const own = opRows.map((row) => ({ ...row, fields: { ...row.fields, Полка: row.id === "o2" ? "Б-1" : "" } }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: ["Номер", "Полка"], custom_columns: ["Полка"], records: own });
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") {
      patches.push({ path, body: JSON.parse(String(init.body)) });
      return json(own[1]);
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  await screen.findByText("LASER_MARK");
  expect(screen.getByRole("button", { name: "+ Столбец" })).toBeInTheDocument();
  const heads = screen.getAllByRole("columnheader").map((head) => head.textContent);
  expect(heads.indexOf("Полка")).toBe(heads.indexOf("Категория") + 1);
  const cell = within(screen.getByText("LASER_MARK").closest("tr") as HTMLElement).getAllByRole("cell")[heads.indexOf("Полка")] as HTMLElement;
  expect(cell).toHaveTextContent("Б-1");
  fireEvent.click(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  const input = within(cell).getByRole("textbox");
  fireEvent.change(input, { target: { value: "Б-2" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(patches).toEqual([{ path: "/api/references/tech-operations/o2", body: { edits: [{ field: "Полка", old: "Б-1", value: "Б-2" }] } }]));

  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  fireEvent.click(screen.getByRole("button", { name: "Удалить столбец: Полка" }));
  expect(screen.getByRole("dialog", { name: "Удалить столбец" })).toHaveTextContent("записей — 1");
});

it("«Операции»: no own-column tools without the reference edit right", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, custom_columns: ["Полка"], records: opRows });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "view" } }} view="templates" />);
  await screen.findByText("LASER_MARK");
  expect(screen.queryByRole("button", { name: "+ Столбец" })).toBeNull();
  expect(document.querySelector("td.dt-editable")).toBeNull();
});

it("TC-ETK: the operation edit replaces the ETK window's body; after «Отмена» or «Изменений нет» × closes the window without asking", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [summary(issuedEtk)] });
    if (path === `/api/techcards/projects/${issuedEtk.id}`) return json(issuedEtk);
    if (path.endsWith("/revisions")) return json({ items: [] });
    if (path.includes("/operations/") && init?.method === "PUT") return json(issuedEtk);  // the server: no change
    return json({});
  });
  openLinked(issuedEtk);

  render(<TechcardsPage principal={engineer} view="projects" />);
  const dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  fireEvent.click(await within(dialog).findByRole("button", { name: /Править/ }));
  // the edit is the window's body: no window head, no second window; only a question may sit on top
  const edit = await within(dialog).findByRole("region", { name: /^Правка операции 1/ });
  expect(within(dialog).queryByRole("button", { name: "Закрыть" })).toBeNull();
  expect(screen.getAllByRole("dialog")).toHaveLength(1);

  // typed, then «Отмена» → «Выйти без сохранения» → back on the ETK; × closes at once
  fireEvent.change(within(edit).getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  fireEvent.click(within(edit).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Несохранённая правка операции" })).getByRole("button", { name: "Выйти без сохранения" }));
  await waitFor(() => expect(within(dialog).queryByRole("region", { name: /^Правка операции/ })).toBeNull());

  // a change the server finds none: «Изменений нет», and × still closes at once
  fireEvent.click(await within(dialog).findByRole("button", { name: /Править/ }));
  fireEvent.change(await within(dialog).findByLabelText("Шаг 1"), { target: { value: "Отрезать провод." } });
  fireEvent.click(await within(dialog).findByRole("button", { name: "Сохранить ревизию 2" }));
  expect(await within(dialog).findByText("Изменений нет — ревизия не создана")).toBeInTheDocument();
  await waitFor(() => expect(within(dialog).queryByRole("region", { name: /^Правка операции/ })).toBeNull());
  fireEvent.click((await within(dialog).findAllByRole("button", { name: "Закрыть" }))[0]);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(window.location.search).toBe("?section=techcards");
});

it("TC-ETK: typed input in the operation edit makes the window ask before it closes (the edit reports it)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [summary(issuedEtk)] });
    if (path === `/api/techcards/projects/${issuedEtk.id}`) return json(issuedEtk);
    if (path.endsWith("/revisions")) return json({ items: [] });
    return json({});
  });
  openLinked(issuedEtk);
  render(<TechcardsPage principal={engineer} view="projects" />);
  const dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  fireEvent.click(await within(dialog).findByRole("button", { name: /Править/ }));
  fireEvent.change(within(dialog).getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  // Esc in the field: the edit asks (its own question), the ETK window stays
  fireEvent.keyDown(within(dialog).getByLabelText("Шаг 1"), { key: "Escape" });
  const ask = await screen.findByRole("dialog", { name: "Несохранённая правка операции" });
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться к правке" }));
  expect(within(dialog).getByLabelText("Шаг 1")).toHaveValue("Отрезать провод по КД");
  expect(screen.getByRole("dialog", { name: "ЭТК P-100 · 01" })).toBeInTheDocument();
});

it("TC-PAGE: ?op=<код> opens that operation card over the table", async () => {
  window.history.replaceState({}, "", "/?section=tctemplates&op=LASER_MARK");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: libraryItems });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: opRows });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, erpref: "edit" } }} view="templates" />);
  const dialog = await screen.findByRole("dialog", { name: "Операция LASER_MARK" });
  expect(within(dialog).getByText(/Шаблона листа \(БД\.ТК\) у этой операции нет/)).toBeInTheDocument();
  expect(screen.getByRole("table")).toBeInTheDocument();
});

it("TC-PAGE: Esc in a field of the ETK window does not close it; typed input makes × ask, an untouched window closes at once", async () => {
  const sized = { ...issuedEtk, id: "40000000-0000-0000-0000-000000000009", document: {
    kit: { part_quantity: "10" },
    operations: [{
      position: 1, code: "CUT_WIRE", connector: "1", side: "", type: "cutWireStrip", title: "Резка с разделкой",
      fields: { strip: { a: true, b: false, lenA: "5", lenB: "", modeA: "full", modeB: "" } },
      card: { name: "Резка", safety: "", defects: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "" }], tooling: [] },
      components: [], semis: [], result: [], time: [],
    }],
  } } as unknown as ProjectTechcard;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [summary(sized)] });
    if (path === `/api/techcards/projects/${sized.id}`) return json(sized);
    return json({ items: [] });
  });
  const setter: Principal = { ...engineer, permissions: { techcards: "view", etksizes: "edit" } };
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={setter} view="projects" />);

  // ничего не набрано — × закрывает сразу
  fireEvent.click(await screen.findByText("P-100"));
  let dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  await within(dialog).findByLabelText("Зачистка начала (сторона А), мм");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  // набрал размер: Esc в поле окно не закрывает, × спрашивает
  fireEvent.click(screen.getByText("P-100"));
  dialog = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  const field = await within(dialog).findByLabelText("Зачистка начала (сторона А), мм");
  field.focus();
  fireEvent.change(field, { target: { value: "5,5" } });
  fireEvent.keyDown(field, { key: "Escape" });
  expect(screen.getByRole("dialog", { name: "ЭТК P-100 · 01" })).toBeInTheDocument();
  expect(field).toHaveValue("5,5");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(await screen.findByRole("dialog", { name: "Несохранённые правки" })).toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "ЭТК P-100 · 01" })).toBeInTheDocument();
  expect(field).toHaveValue("5,5");
});

it("«Срок»: day.month in the server's year, with the year otherwise", () => {
  const now = new Date("2026-12-10T09:00:00+01:00");
  expect(deadlineText("2026-12-24", now)).toBe("24.12");
  expect(deadlineText("2027-01-04", now)).toBe("04.01.2027");
  expect(deadlineText("2027-01-04", new Date("2026-12-31T23:30:00Z"))).toBe("04.01"); // в цеху уже 2027-й
  expect(deadlineText("2027-01-04", new Date("2026-12-31T22:30:00Z"))).toBe("04.01.2027"); // в цеху ещё 2026-й
  expect(deadlineText(null, now)).toBe("");
});

const listOf = (...rows: TechcardRow[]) => vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
  const path = String(input);
  if (path === "/api/techcards/projects") return json({ items: rows });
  return json({}, init?.method === "DELETE" ? 200 : 200);
});

it("L16: a never-built card reads «Не собрана» with its preset; КБ and «Изделие» are separate columns searched apart", async () => {
  const empty = summary({ ...card, id: "empty", project: "33МФ.2", item_index: "КБ1", product_name: "Стойка питания" }, { delete_holds: [] });
  const built = summary({ ...card, id: "built", project: "33МФ.2", item_index: "КБ2", product_name: "Жгут сети" }, { has_document: true });
  listOf(empty, built);
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("Стойка питания");
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("columnheader").map((head) => head.textContent)).toEqual(expect.arrayContaining(["КБ", "Изделие"]));
  const rows = within(table).getAllByRole("row").slice(1);
  expect(within(rows[0]).getAllByRole("cell").slice(0, 4).map((cell) => cell.textContent)).toEqual(["33МФ.2", "КБ1", "Стойка питания", "Не собрана"]);
  expect(within(rows[1]).getAllByRole("cell").slice(0, 4).map((cell) => cell.textContent)).toEqual(["33МФ.2", "КБ2", "Жгут сети", "Черновик"]);
  expect(within(rows[0]).getByText("Не собрана").closest("[data-tone]")).toHaveAttribute("data-tone", "neutral");
  fireEvent.click(screen.getByRole("button", { name: /Не собрана · 1/ }));
  expect(rowNames()).toEqual(["33МФ.2 КБ1"]);
  fireEvent.click(screen.getByRole("button", { name: /Не собрана · 1/ }));
  const search = screen.getByRole("searchbox");
  fireEvent.change(search, { target: { value: "КБ2" } });
  expect(rowNames()).toEqual(["33МФ.2 КБ2"]);
  fireEvent.change(search, { target: { value: "Стойка" } });
  expect(rowNames()).toEqual(["33МФ.2 КБ1"]);
});

it("L16: «Удалить карточку ТК» is offered only for a never-built card, asks, sends the version and removes the row", async () => {
  const empty = summary({ ...card, id: "empty", project: "33МФ.2", item_index: "КБ1", version: 3 }, { delete_holds: [] });
  const built = summary({ ...card, id: "built", project: "33МФ.2", item_index: "КБ2" }, { has_document: true });
  const calls: { path: string; method?: string; body?: string }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push({ path, method: init?.method, body: init?.body as string | undefined });
    if (path === "/api/techcards/projects") return json({ items: [empty, built] });
    if (path === "/api/techcards/projects/empty" && init?.method === "DELETE") return json({ id: "empty", project: "33МФ.2", item_index: "КБ1" });
    return json({});
  });
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  expect(screen.getAllByRole("button", { name: /^Удалить карточку ТК/ })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" }));
  const dialog = await screen.findByRole("dialog", { name: "Удалить карточку ТК" });
  expect(calls.some((call) => call.method === "DELETE")).toBe(false);
  const confirm = within(dialog).getByRole("button", { name: "Удалить карточку ТК" });
  await waitFor(() => expect(confirm).toBeEnabled());
  fireEvent.click(confirm);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.find((call) => call.method === "DELETE")).toMatchObject({ path: "/api/techcards/projects/empty", body: JSON.stringify({ version: 3 }) });
  expect(rowNames()).toEqual(["33МФ.2 КБ2"]);
  expect(screen.getByText("Карточка ТК 33МФ.2 · КБ1 удалена")).toBeInTheDocument();
});

it("L16: a refused delete shows the server's reason in the dialog and keeps the row; a viewer sees no delete action", async () => {
  const empty = summary({ ...card, id: "empty", project: "33МФ.2", item_index: "КБ1" }, { delete_holds: [] });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [empty] });
    if (init?.method === "DELETE") return json({ detail: "Карточку ТК 33МФ.2 · КБ1 удалить нельзя: по КБ1 есть заявка на комплектацию (1)" }, 422);
    return json({});
  });
  window.history.replaceState({}, "", "/?section=techcards");
  const view = render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  fireEvent.click(screen.getByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" }));
  const dialog = await screen.findByRole("dialog", { name: "Удалить карточку ТК" });
  const confirm = within(dialog).getByRole("button", { name: "Удалить карточку ТК" });
  await waitFor(() => expect(confirm).toBeEnabled());
  fireEvent.click(confirm);
  expect(await within(dialog).findByText(/есть заявка на комплектацию/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
  expect(rowNames()).toEqual(["33МФ.2 КБ1"]);
  view.unmount();
  render(<TechcardsPage principal={{ ...engineer, permissions: { ...engineer.permissions, techcards: "view" } }} view="projects" />);
  await screen.findByText("КБ1");
  expect(screen.queryByRole("button", { name: /^Удалить карточку ТК/ })).toBeNull();
});

it("L16: saved column layouts keep working — a layout saved before the «КБ» column still shows it", async () => {
  window.localStorage.setItem("erp-table:techcards-projects", JSON.stringify({ hidden: ["revision"], order: ["project", "item", "status", "revision", "operations", "pf"] }));
  listOf(summary({ ...card, id: "empty", project: "33МФ.2", item_index: "КБ1" }));
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  const heads = within(screen.getByRole("table")).getAllByRole("columnheader").map((head) => head.textContent);
  // Новая колонка встаёт рядом с «Проект», перед «Изделие»; сохранённые порядок и скрытые колонки целы.
  expect(heads.slice(0, 3)).toEqual(["Проект", "КБ", "Изделие"]);
  expect(heads).not.toContain("Ревизия");
});

it("L16: the confirm window names what holds the card, what is lost with it and the old drafts that go with it", async () => {
  const empty = summary({ ...card, id: "empty", project: "33МФ.2", item_index: "КБ1" }, { delete_holds: [] });
  const view = { holds: [] as string[], steps: [] as string[], lost: ["ввод генератора", "срок 15.01.2027"], drafts: ["черновик генератора: Иванов И., 19.12 13:00"] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/techcards/projects") return json({ items: [empty] });
    if (path === "/api/techcards/projects/empty/delete-preview") return json(view);
    return json({});
  });
  window.history.replaceState({}, "", "/?section=techcards");
  const first = render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  fireEvent.click(screen.getByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" }));
  const dialog = await screen.findByRole("dialog", { name: "Удалить карточку ТК" });
  expect(await within(dialog).findByText("Будут удалены: ввод генератора, срок 15.01.2027.")).toBeInTheDocument();
  expect(within(dialog).getByText(/уйдут старые черновики: черновик генератора: Иванов И\., 19\.12 13:00/)).toBeInTheDocument();
  first.unmount();
  view.holds = ["черновик генератора: Иванов И., 21.12 14:05"];
  view.steps = ["Дождитесь, пока человек закончит работу в генераторе."];
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  fireEvent.click(screen.getByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" }));
  const blocked = await screen.findByRole("dialog", { name: "Удалить карточку ТК" });
  expect(await within(blocked).findByText("черновик генератора: Иванов И., 21.12 14:05")).toBeInTheDocument();
  expect(within(blocked).getByText(/Дождитесь, пока человек закончит/)).toBeInTheDocument();
  expect(within(blocked).queryByRole("button", { name: "Удалить карточку ТК" })).toBeNull();
  expect(within(blocked).getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
});

it("L16: the row offers «Удалить» only when the server says the card is free, and says what holds the others", async () => {
  const free = summary({ ...card, id: "free", project: "33МФ.2", item_index: "КБ1" }, { delete_holds: [] });
  const held = summary({ ...card, id: "held", project: "33МФ.2", item_index: "КБ2" }, { delete_holds: ["резерв", "заявка"] });
  const old = summary({ ...card, id: "old", project: "33МФ.2", item_index: "КБ3" });
  listOf(free, held, old);
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  await screen.findByText("КБ1");
  const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
  expect(within(rows[0]).getByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" })).toHaveTextContent("Удалить");
  expect(within(rows[1]).queryByRole("button")).toBeNull();
  expect(within(rows[1]).getByText("держит: резерв, заявка")).toBeInTheDocument();
  expect(within(rows[2]).queryByRole("button")).toBeNull();
});

it("with no held card the action column keeps its fixed 150 px", async () => {
  listOf(summary({ ...card, id: "free", project: "33МФ.2", item_index: "КБ1" }, { delete_holds: [] }));
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  const cell = (await screen.findByRole("button", { name: "Удалить карточку ТК 33МФ.2 · КБ1" })).closest("td")!;
  expect(cell).not.toHaveClass("grow");
  expect(screen.getByRole("table").querySelector('th[data-col="__delete"]')).toHaveStyle({ width: "150px" });
});

it("the hold reason is whole: every holder in the cell text and in its title, nothing clips it", async () => {
  const long = "готовая продукция по заданию не принята ОТК, остаток 12 шт";
  listOf(
    summary({ ...card, id: "long", project: "33МФ.2", item_index: "КБ1" }, { delete_holds: [long] }),
    summary({ ...card, id: "many", project: "33МФ.2", item_index: "КБ2" }, { delete_holds: ["план проекта", "заявка", "готовая продукция", "отгрузка"] }),
  );
  window.history.replaceState({}, "", "/?section=techcards");
  render(<TechcardsPage principal={engineer} view="projects" />);
  const reason = await screen.findByText(`держит: ${long}`);
  expect(reason).toHaveClass("tc-hold");
  // The column takes the table's spare width first (`grow`) and only then wraps.
  expect(reason.closest("td")).toHaveClass("grow");
  expect(reason).toHaveAttribute("title", `Удалить нельзя — держит: ${long}`);
  expect(screen.getByText("держит: план проекта, заявка, готовая продукция, отгрузка")).toBeInTheDocument();
  const techcardsCss = readFileSync(`${(globalThis as unknown as { process: { cwd(): string } }).process.cwd()}/src/techcards.css`, "utf8") as string;
  const rule = techcardsCss.match(/\.data-table td \.tc-hold \{[^}]*\}/)?.[0] ?? "";
  expect(rule).toContain("white-space: normal");
  expect(techcardsCss.match(/[^{}]*tc-hold[^{]*\{[^}]*(ellipsis|line-clamp)/)).toBeNull();
});
