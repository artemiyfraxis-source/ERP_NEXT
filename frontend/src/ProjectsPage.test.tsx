import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectsPage, deleteSummary, kitBatch } from "./ProjectsPage";
import { productionPlanApi, type KbProgressState } from "./api";

// Редактор чертежа — внутри карточки проекта вкладкой; сам редактор в jsdom не нужен, достаточно заглушки с «← Назад».
vi.mock("./HarnessPage", () => ({
  HarnessPage: ({ project, index, onBack }: { project: string; index: string; onBack: () => void }) =>
    <section aria-label={`Редактор ${project} ${index}`}><button onClick={onBack}>← Назад</button></section>,
}));

const editor = {
  user: { id: "u1", email: "engineer@example.test", name: "Технолог", department: "Производство" },
  roles: ["tech_lead"], access_level: "tech_lead", permissions: { projects: "edit" as const },
};
const viewer = { ...editor, permissions: { projects: "view" as const } };

const statuses = ["Новый", "В работе", "ОТК", "Принято складом", "Упаковано", "Отгружено", "Отменён"];
const tiles = [
  {
    project: "708К.4", customer: "ООО Заказчик", calc_source: "708К.4 Расчет.xlsx", updated_at: "2026-09-29T10:00:00",
    updated_by: "Технолог", assemblies: 2, lines: 3, kbs: ["КБ1", "КБ2"], status: "Новый", blocker: "", tc_ready: true, kit_picked: false, tc_manual: "да", kit_manual: null,
    deadline: "2026-12-25", work_days_left: 3, burning: true, next_step: "Набрать комплект", next_place: "kit", ordered: "12", made: "4", shipped: "0", blocker_text: "", kit_eta: null, terminal: false,
    kb_stages: [
      { index: "КБ1", status: "ТК готова", manual: false, tc: true, kit: false, review: { value: "проверена", text: "", who: "" } },
      { index: "КБ2", status: "Новый", manual: false, tc: false, kit: false, review: null },
    ],
  },
  {
    project: "591К.3", customer: "АО Другой", calc_source: "", updated_at: "2026-09-20T10:00:00", updated_by: "",
    assemblies: 2, lines: 1, kbs: ["КБ1", "КБ2"], status: "В работе", blocker: "СТОП",
    deadline: null, work_days_left: null, burning: false, next_step: "Изготовить 5 шт", next_place: "shop", ordered: "5", made: "0", shipped: "0", blocker_text: "ждём оплату", kit_eta: null, terminal: false,
    kb_stages: [
      { index: "КБ1", status: "В работе", manual: true, tc: true, kit: false, review: null },
      { index: "КБ2", status: "В работе", manual: true, tc: false, kit: false, review: null },
    ],
  },
];
const card = {
  project: "708К.4", customer: "ООО Заказчик", calc_source: "708К.4 Расчет.xlsx", updated_at: "2026-09-29T10:00:00",
  updated_by: "Технолог", version: 2, status: "Новый", blocker: "", stages: statuses.slice(0, 6),
  review_values: ["не проверена", "проверена", "с погрешностями"],
  assemblies: [{
    index: "КБ1", name: "Жгут питания", run: "10", item: "708К.4КБ1",
    stage: { index: "КБ1", status: "Новый", manual: false, tc: false, kit: false, review: null },
    techcard: null, kd: [],
    components: [
      { art: "UL1007 22AWG", type: "Провод", name: "", link: "", per: "1.5", scrap: "5", batch: "15.75", unit: "м", lot: null },
      { art: "43025-0400", type: "Разъём", name: "Корпус Molex", link: "Склад", per: "2", scrap: "5", batch: "21", unit: "шт", lot: null },
    ],
  }],
};

const preview = (over: Record<string, unknown> = {}) => ({
  project: "708К.4", value: "В работе", kb: "", direction: "forward", reason_required: false, error: "", message: "",
  terminal: "", blocker: "", warnings: [], preview_token: "tok-kit",
  kbs: [{ kb: "КБ1", label: "КБ1", from: "Новый", to: "В работе", skipped: ["ТК готова", "КБ набрана"], change: true, note: "", warnings: [] }],
  ...over,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** Открыть карточку 708К.4 из списка; первая вкладка — «Где сейчас» с таблицей КБ. */
async function openCard(tab = "Где сейчас") {
  fireEvent.click(await screen.findByText("708К.4"));
  fireEvent.click(await screen.findByRole("tab", { name: tab }));
}

const now = {
  project: "708К.4", customer: "ООО Заказчик", deadline: "2026-12-25", work_days_left: 3, burning: true, next_step: "Набрать комплект", next_place: "kit", ordered: "10", made: "4", shipped: "0",
  blocker_text: "", kit_eta: null, terminal: false, rights: { work: false, quality: false, shipping: false, kitting: false },
  kbs: [{ index: "КБ1", name: "Жгут питания", run: "10", kit: "", kit_request: "", in_work: null, task_id: null, tasks: 0,
    defects: null, accepted: null, waiting_pack: null, packed: null, sent: null }],
};

describe("ProjectsPage", () => {
  // Часы цеха стоят на 29.09.2026: даты в тестах (дедлайн 20.10, закупка 06.10) остаются «будущими» в любой год.
  afterEach(() => { vi.useRealTimers(); });

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-09-29T09:00:00Z") });
    vi.restoreAllMocks();
    localStorage.clear();
    window.history.replaceState({}, "", "/?section=projects");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = decodeURIComponent(String(input));
      const method = init?.method || "GET";
      if (url.startsWith("/api/techcards/kitsets?sort=")) return json({ items: tiles, statuses });
      if (url === "/api/techcards/kitsets/708К.4" && method === "GET") return json(card);
      if (url === "/api/techcards/kitsets/708К.4/now") return json(now);
      if (url.startsWith("/api/techcards/kitsets/708К.4/status/preview")) return json(preview());
      if (url === "/api/techcards/kitsets/708К.4/lines") return json({ res: { updated: 1 } });
      if (url === "/api/techcards/kitsets/708К.4/issue" && method === "GET") return json({ project: "708К.4", assemblies: [{ index: "КБ1", name: "Жгут питания", run: "10", has_items: true, request: null }] });
      if (url === "/api/techcards/kitsets/708К.4/issue") return json({ created: [{ no: "В-26-0001", index: "КБ1", shortfall: ["x"] }], skipped: [], message: "Заявок создано: 1, из них ждут поставки: 1." });
      if (url.startsWith("/api/techcards/kitsets/lots")) return json({ lots: [{ lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", article: "43025-0400", name: "Корпус Molex", unit: "шт", storage_location: "1F4", available: "15", reserved: "5" }] });
      return json({});
    }));
  });

  it("lists projects as a dense table: deadline, work days left, made / shipped, blocker and the next step", async () => {
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table");
    const row = within(table).getByText("708К.4").closest("tr")!;
    expect(row).toHaveTextContent("ООО Заказчик");
    expect(row).toHaveTextContent("25.12.2026");
    expect(within(row).getByText("3")).toHaveClass("tone-danger"); // 3 рабочих дня — горит
    expect(row).toHaveTextContent("4 из 12");
    expect(row).toHaveTextContent("Набрать комплект");
    const blocked = within(table).getByText("591К.3").closest("tr")!;
    expect(within(blocked).getByText("СТОП")).toHaveClass("status-chip");
    expect(blocked).toHaveTextContent("ждём оплату");
    expect(blocked).toHaveTextContent("не задан");
    expect(within(blocked).getByText("1 из 2")).toBeTruthy(); // ТК выдана на одну КБ из двух
    expect(blocked).toHaveTextContent("Изготовить 5 шт"); // «Дальше» — от сервера, по этапу
    // ТК отмечена готовой вручную, а выдана на одну КБ из двух — ячейка говорит, что выдано на самом деле.
    expect(within(row).getByText("1 из 2").getAttribute("title")).toBe("отмечено вручную: ТК готова");
    // Фильтры названы утвердительно и считают свои строки; по умолчанию — открытые.
    expect(screen.getByRole("button", { name: "Открытые · 2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Горят · 1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Без срока · 1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "ТК не проверены · 1" })).toBeTruthy();
    expect(screen.queryByText(/Скрыть/)).toBeNull();
    expect(document.body.textContent).not.toMatch(/[⛔🗑✓]/u);
  });

  it("makes «Дальше» the row's action: a link to where the step is done, plain text without the right", async () => {
    const { unmount } = render(<ProjectsPage principal={editor} />);
    let table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: /^Осталось/ })).toBeTruthy();
    // Без права на комплектацию — текст и кто делает.
    expect(within(table).queryByRole("button", { name: "Набрать комплект" })).toBeNull();
    expect(within(table).getByText("Набрать комплект").getAttribute("title")).toMatch(/набирает склад/);
    unmount();
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit" as const, fulfillment: "view" as const } }} />);
    table = await screen.findByRole("table");
    fireEvent.click(within(table).getByRole("button", { name: "Набрать комплект" }));
    expect(window.location.search).toBe(`?section=kitting&q=${encodeURIComponent("708К.4")}`);
  });

  it("makes «Дальше» of the card's facts strip the same link as in the list", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4");
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit" as const, fulfillment: "view" as const } }} />);
    const strip = await screen.findByLabelText("Факты проекта");
    fireEvent.click(await within(strip).findByRole("button", { name: "Набрать комплект" }));
    expect(window.location.search).toBe(`?section=kitting&q=${encodeURIComponent("708К.4")}`);
  });

  it("shows the techcard check as one chip: with defects in red, then unchecked (signal of the old tile)", async () => {
    const stage = (index: string, review: string | null) => ({ index, status: "Новый", manual: false, tc: true, kit: false, review: review ? { value: review, text: "", who: "" } : null });
    const checked = [
      { ...tiles[0], project: "600К.1", tc_ready: undefined, tc_manual: null, kb_stages: [stage("КБ1", "проверена"), stage("КБ2", null)] },
      { ...tiles[0], project: "610К.1", tc_ready: undefined, tc_manual: null, kb_stages: [stage("КБ1", "с погрешностями"), stage("КБ2", null)] },
      { ...tiles[0], project: "620К.1", tc_ready: undefined, tc_manual: null, kb_stages: [stage("КБ1", "проверена")] },
      // «ТК готова» вручную, а ни одной ТК не выдано.
      { ...tiles[0], project: "630К.1", tc_ready: true, tc_manual: "да", kb_stages: [{ ...stage("КБ1", null), tc: false }] },
    ];
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => String(input).startsWith("/api/techcards/kitsets?sort=")
      ? json({ items: checked, statuses }) : base(input, init));
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table");
    expect(within(within(table).getByText("600К.1").closest("tr")!).getByText("не проверена 1")).toBeTruthy();
    expect(within(within(table).getByText("610К.1").closest("tr")!).getByText("с погрешностями 1").getAttribute("data-tone")).toBe("danger");
    expect(within(within(table).getByText("620К.1").closest("tr")!).getByText("проверена")).toBeTruthy();
    expect(within(within(table).getByText("630К.1").closest("tr")!).getByText("нет · вручную «готова»")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "ТК не проверены · 2" }));
    expect(within(table).queryByText("620К.1")).toBeNull();
    expect(within(table).queryByText("630К.1")).toBeNull(); // ТК нет вовсе — это «Без техкарты», не «не проверены»
  });

  it("filters by the chips and searches by number or customer", async () => {
    const shipped = { ...tiles[1], project: "500К.1", customer: "ООО Старый", status: "Отгружено", blocker: "", blocker_text: "", terminal: false };
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => String(input).startsWith("/api/techcards/kitsets?sort=")
      ? json({ items: [...tiles, shipped], statuses }) : base(input, init));
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table");
    expect(within(table).queryByText("500К.1")).toBeNull(); // отгруженный — в «Закрытых»
    fireEvent.click(screen.getByRole("button", { name: "Закрытые · 1" }));
    expect(within(table).getByText("500К.1")).toBeTruthy();
    expect(within(table).queryByText("708К.4")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "С блокером · 1" }));
    expect(within(table).getByText("591К.3")).toBeTruthy();
    expect(within(table).queryByText("708К.4")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Все/ }));
    fireEvent.change(screen.getByLabelText("Поиск проекта"), { target: { value: "заказчик" } });
    expect(within(table).getByText("708К.4")).toBeTruthy();
    expect(within(table).queryByText("591К.3")).toBeNull();
  });

  it("opens the card by a row click and keeps it in the address: F5 and browser «Назад» (PRJ-05)", async () => {
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table");
    fireEvent.click(within(table).getByText("708К.4"));
    expect(await screen.findByText("Жгут питания")).toBeTruthy();
    expect(new URLSearchParams(window.location.search).get("project")).toBe("708К.4");
    fireEvent.click(screen.getByRole("tab", { name: "Спецификация" }));
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("spec");
    // «← Проекты» убирает проект из адреса.
    fireEvent.click(screen.getByRole("button", { name: "← Проекты" }));
    expect(await screen.findByRole("table")).toBeTruthy();
    expect(window.location.search).toBe("?section=projects");
    // Ссылка на вкладку открывает её сразу.
    window.history.pushState({}, "", "/?section=projects&project=708К.4&tab=spec");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByRole("tab", { name: "Спецификация", selected: true })).toBeTruthy();
    window.history.pushState({}, "", "/?section=projects&tab=internal");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByRole("tab", { name: "Внутренние", selected: true })).toBeTruthy();
  });

  it("shows the two marks next to the stage in the card header and sets them by hand from the menu", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const marked = { ...card, tc_ready: true, kit_picked: false, tc_manual: "да", kit_manual: null };
    const calls: unknown[] = [];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/status") { calls.push(JSON.parse(String(init?.body))); return json({ events: 1, card: marked }); }
      if (url === "/api/techcards/kitsets/708К.4") return json(marked);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    const ready = await screen.findByText("ТК готова", { selector: ".proj-mark" });
    expect(ready.getAttribute("data-tone")).toBe("success");
    expect(ready.getAttribute("title")).toBe("ТК готова — вручную");
    fireEvent.click(screen.getByRole("button", { name: "Статус проекта 708К.4: Новый" }));
    const menu = screen.getByRole("menu", { name: "Статус проекта 708К.4" });
    expect(within(menu).getByRole("menuitemradio", { name: "ТК: да" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "КБ: да" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ action: "marker", field: "kit_picked", value: "да" });
  });

  it("«Где сейчас» has no marks column: the marks live once, in the header (PJ-CARD F-11)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const marked = { ...card, assemblies: [{ ...card.assemblies[0], stage: { ...card.assemblies[0].stage, tc: true, kit: false } }] };
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4") return json(marked);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table", { name: "Где сейчас по КБ" });
    expect(within(table).queryByRole("columnheader", { name: "Отметки" })).toBeNull();
    expect(within(table).queryByText("ТК готова")).toBeNull();
  });

  it("edits only the selected КБ quantities and refreshes its stage and counts after saving", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    let saved = false;
    const posted: unknown[] = [];
    const state: KbProgressState = { project: card.project, kb: "КБ2", run: 10, sequence: 7,
      counts: { started: null, done: null, qc: null, passed: null }, warnings: [], unavailable: "" };
    const updated = { ...state, sequence: 8, counts: { started: 4, done: 4, qc: null, passed: null } };
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4") return json({ ...card, assemblies: [card.assemblies[0], {
        ...card.assemblies[0], index: "КБ2", name: "Второй жгут", stage: { ...card.assemblies[0].stage,
          status: saved ? "В работе" : "Новый", ...(saved ? { progress: { run: 10, counts: updated.counts, warnings: [] } } : {}) },
      }] });
      if (url === "/api/techcards/kitsets/708К.4/progress/КБ2") {
        if (init?.method === "POST") { posted.push(JSON.parse(String(init.body))); saved = true; return json(updated); }
        return json(state);
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Количества КБ2" }));
    const dialog = await screen.findByRole("dialog", { name: "Количества КБ" });
    expect(within(dialog).getByText("Количества · 708К.4 · КБ2")).toBeInTheDocument();
    expect(await within(dialog).findByLabelText("Начато")).toHaveValue("");
    expect(within(dialog).getByLabelText("ОТК прошло")).toHaveValue("");
    fireEvent.change(within(dialog).getByLabelText("Готово"), { target: { value: "4" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить количества" }));
    await waitFor(() => expect(posted).toEqual([{ counts: { done: 4 }, expected_sequence: 7, expected_run: 10 }]));
    await waitFor(() => expect(screen.getByLabelText("Этап КБ2")).toHaveDisplayValue("В работе"));
    expect(screen.getByLabelText("Количества КБ2", { selector: "div" })).toHaveTextContent("начато 4 · готово 4");
    expect(vi.mocked(fetch).mock.calls.some(([input]) => decodeURIComponent(String(input)).includes("/progress/КБ1"))).toBe(false);
    expect(vi.mocked(fetch).mock.calls.filter(([input]) => decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4")).toHaveLength(2);
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("refreshes quantities after a conflict and retries using the fresh sequence and run", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    let loads = 0;
    const posted: unknown[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) !== "/api/techcards/kitsets/708К.4/progress/КБ1") return base(input, init);
      const state: KbProgressState = { project: card.project, kb: "КБ1", run: loads > 1 ? 12 : 10, sequence: loads > 1 ? 9 : 7,
        counts: { started: loads > 1 ? 3 : 1, done: null, qc: null, passed: null }, warnings: [], unavailable: "" };
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return posted.length === 1 ? json({ detail: "Количества КБ изменились — обновите и повторите." }, 409) : json({ ...state, counts: { ...state.counts, started: 5 } });
      }
      loads++;
      return json({ ...state, ...(loads > 1 ? { sequence: 9, run: 12, counts: { ...state.counts, started: 3 } } : {}) });
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Количества КБ1" }));
    await screen.findByLabelText("Начато");
    fireEvent.change(screen.getByLabelText("Начато"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить количества" }));
    expect(await screen.findByText("Количества КБ изменились — обновите и повторите.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Начато")).toHaveValue("3"));
    expect(screen.getByText("Тираж КБ: 12")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Начато"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить количества" }));
    await waitFor(() => expect(posted).toEqual([
      { counts: { started: 2 }, expected_sequence: 7, expected_run: 10 },
      { counts: { started: 5 }, expected_sequence: 9, expected_run: 12 },
    ]));
  });

  it("shows an unavailable run and unknown quantities without inventing zeros", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/progress/КБ1"
      ? json({ project: card.project, kb: "КБ1", run: null, sequence: 7, counts: { started: null, done: null, qc: null, passed: null }, warnings: [], unavailable: "Тираж КБ не задан." }) : base(input, init));
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Количества КБ1" }));
    expect(await screen.findByText("Тираж КБ: —")).toBeInTheDocument();
    expect(screen.getByText("Тираж КБ не задан.")).toBeInTheDocument();
    for (const name of ["Начато", "Готово", "На ОТК", "ОТК прошло"]) expect(screen.getByLabelText(name)).toHaveValue("");
    expect(screen.getByRole("button", { name: "Сохранить количества" })).toBeDisabled();
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("shows quantities to a viewer but hides the edit action", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const progress = { run: 10, counts: { started: 0, done: null, qc: null, passed: null }, warnings: [] };
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4"
      ? json({ ...card, assemblies: [{ ...card.assemblies[0], stage: { ...card.assemblies[0].stage, progress } }] }) : base(input, init));
    render(<ProjectsPage principal={viewer} />);
    expect(await screen.findByLabelText("Количества КБ1")).toHaveTextContent("начато 0");
    expect(screen.queryByRole("button", { name: /Количества/ })).toBeNull();
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/progress/"))).toBe(false);
  });

  it.each(["loading", "error", "unavailable", "loaded"] as const)("focuses quantities and closes with Escape from the active element in the %s state", async (phase) => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) !== "/api/techcards/kitsets/708К.4/progress/КБ1") return base(input, init);
      if (phase === "loading") return new Promise<Response>(() => {});
      if (phase === "error") return json({ detail: "Количества недоступны." }, 503);
      return json({ project: card.project, kb: "КБ1", run: phase === "unavailable" ? null : 10, sequence: 7,
        counts: { started: null, done: null, qc: null, passed: null }, warnings: [], unavailable: phase === "unavailable" ? "Тираж КБ не задан." : "" });
    });
    render(<ProjectsPage principal={editor} />);
    const trigger = await screen.findByRole("button", { name: "Количества КБ1" });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "Enter" });
    // jsdom does not generate the browser's native click after Enter; detail 0 is keyboard activation.
    fireEvent.click(trigger, { detail: 0 });
    const dialog = screen.getByRole("dialog", { name: "Количества КБ" });
    if (phase === "error") await screen.findByText("Количества недоступны.");
    else if (phase === "unavailable") await screen.findByText("Тираж КБ не задан.");
    else if (phase === "loaded") await screen.findByText("Тираж КБ: 10");
    else expect(within(dialog).getByText("Загрузка…")).toBeInTheDocument();
    const active = document.activeElement;
    fireEvent.keyDown(active!, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Количества КБ" })).toBeNull();
    expect(dialog.contains(active)).toBe(true);
    expect(trigger).toHaveFocus();
  });

  it("uses the production plan progress endpoints with the same unwrapped state and concurrency guards", async () => {
    const state: KbProgressState = { project: "708К.4", kb: "КБ2", run: 10, sequence: 7,
      counts: { started: 2, done: null, qc: null, passed: null }, warnings: [], unavailable: "" };
    vi.mocked(fetch).mockResolvedValue(json(state));
    expect(await productionPlanApi.kbProgress("708К.4", "КБ2")).toEqual(state);
    expect(decodeURIComponent(String(vi.mocked(fetch).mock.calls[0][0]))).toBe("/api/production/plan/kb-progress?project=708К.4&kb=КБ2");
    vi.mocked(fetch).mockResolvedValue(json(state));
    expect(await productionPlanApi.saveKbProgress("708К.4", "КБ2", { started: 2 }, 7, 10)).toEqual(state);
    const [url, init] = vi.mocked(fetch).mock.calls[1];
    expect(url).toBe("/api/production/plan/kb-progress");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ project: "708К.4", kb: "КБ2", counts: { started: 2 }, expected_sequence: 7, expected_run: 10 });
  });

  it("changes the project status in one click from the table row: stage, СТОП with a reason, close", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/status") {
        calls.push({ url, body: JSON.parse(String(init?.body)) });
        return json({ events: 1, card });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    const chip = await screen.findByRole("button", { name: "Статус проекта 708К.4: Новый" });
    fireEvent.click(chip);
    const menu = screen.getByRole("menu", { name: "Статус проекта 708К.4" });
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "В работе" }));
    // Этап ставится после подтверждения в окне с предпросмотром.
    const dialog = await screen.findByRole("dialog", { name: "Смена этапа" });
    expect(await within(dialog).findByText("пропущены: ТК готова, КБ набрана")).toBeTruthy();
    expect(calls).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Сменить этап" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ action: "status", value: "В работе", reason: "", preview_token: "tok-kit" });
    expect(screen.queryByText("Жгут питания")).toBeNull(); // клик по статусу не открыл карточку

    fireEvent.click(screen.getByRole("button", { name: "Статус проекта 708К.4: Новый" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "СТОП" }));
    const reason = screen.getByLabelText("Причина СТОП");
    expect(screen.getByRole("button", { name: "Поставить" })).toBeDisabled();
    fireEvent.change(reason, { target: { value: "ждём оплату" } });
    fireEvent.click(screen.getByRole("button", { name: "Поставить" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body).toEqual({ action: "block", value: "СТОП", text: "ждём оплату" });

    fireEvent.click(screen.getByRole("button", { name: "Статус проекта 708К.4: Новый" }));
    // «Отменён» — только через окно с обязательной причиной; щелчки в окне карточку не открывают.
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Отменён" }));
    const closing = await screen.findByRole("dialog", { name: "Отменить проект 708К.4" });
    expect(calls).toHaveLength(2);
    fireEvent.change(within(closing).getByLabelText("Причина отмены проекта"), { target: { value: "заказчик отказался" } });
    fireEvent.click(within(closing).getByRole("button", { name: /^Отменить проект / }));
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls[2].body).toEqual({ action: "status", value: "Отменён", text: "заказчик отказался" });
    expect(screen.queryByText("Жгут питания")).toBeNull();
    // У проекта с активным блокером в меню — «Снять СТОП».
    fireEvent.click(screen.getByRole("button", { name: "Статус проекта 591К.3: В работе, блокер СТОП" }));
    expect(screen.getByRole("menuitem", { name: "Снять СТОП" })).toBeTruthy();
  });

  it("«Где сейчас» has no finished-goods column and never asks for it (owner 14.10)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    render(<ProjectsPage principal={editor} />);
    expect(await screen.findByLabelText("Этап КБ1")).toBeTruthy();
    expect(screen.queryByRole("columnheader", { name: "Готовая продукция" })).toBeNull();
    expect(vi.mocked(fetch).mock.calls.some(([target]) => String(target).includes("/finished-goods/"))).toBe(false);
  });

  /** Предпросмотр сервера (`POST …/run/preview`): окно показывает только его. */
  const runPreview = (over: Record<string, unknown> = {}) => ({
    project: "708К.4", index: "КБ1", run_from: "10", run_to: "90", version: 2, refusals: [], warnings: [],
    lines: [{ art: "UL1007 22AWG", name: "Провод", unit: "м", before: "15", after: "135", short: "20" }],
    tasks: 1, ordered: { from: "10", to: "90" }, ship_error: "", kit: { no: "REQ.26.0000142", status: "Новая", changed: true, items: { "UL1007 22AWG": "15 → 135" } },
    kit_error: "", journal: "Тираж КБ1: 10 → 90 · причина: …", reason_placeholder: "…", reserve: false, ...over,
  });

  it("a failed «Подтянуть КД» next to a successful quantity change says whose failure it is (PRJ-18)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url.endsWith("/documents/from-folder")) return json({ detail: "Нет доступа к папке" }, 422);
      if (url.endsWith("/run/preview")) return json(runPreview({ run_to: JSON.parse(String(init?.body)).run }));
      if (url.endsWith("/run")) return json({ res: { project: "708К.4", index: "КБ1", run: "90", run_from: "10", version: 3, ship_error: "", kit: null, kit_error: "", reserve_error: "", journal: "" } });
      if (url === "/api/techcards/kitsets/708К.4") return json({ ...card, calc_source: "https://docs.google.com/spreadsheets/d/1AbC/edit" });
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Подтянуть КД из папки" }));
    await waitFor(() => expect(document.querySelector(".kit-outcome .error-banner")).not.toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Изменить тираж КБ1: 10" }));
    const dialog = screen.getByRole("dialog", { name: "Изменить тираж КБ1" });
    fireEvent.change(within(dialog).getByLabelText("Станет"), { target: { value: "90" } });
    expect(await within(dialog).findByText("135")).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "добавили" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    expect(await screen.findByText("КБ1: тираж 10 → 90")).toBeTruthy();
    expect(document.querySelector(".kit-outcome .error-banner")?.textContent).toBe("Подтянуть КД: Нет доступа к папке");
  });

  it("changes a КБ run in a window that shows the server's preview, and offers a retry when a follow-up failed (115К.5, #1343)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    let current: unknown = card;
    const puts: unknown[] = [];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/run/preview") return json(runPreview({ run_to: JSON.parse(String(init?.body)).run }));
      if (url === "/api/techcards/kitsets/708К.4/run") {
        const body = JSON.parse(String(init?.body));
        puts.push(body);
        current = { ...card, version: 2 + puts.length, assemblies: [{ ...card.assemblies[0], run: "90", run_manual: true }] };
        return json({ res: {
          project: "708К.4", index: "КБ1", run: "90", run_from: puts.length === 1 ? "10" : "90", version: 2 + puts.length, ship_error: "",
          kit: { id: "k1", no: "REQ.26.0000142", status: "Недоукомплектован", changed: true },
          kit_error: "", reserve_error: puts.length === 1 ? "нет связи со складом" : "", journal: puts.length === 1 ? "Тираж КБ1: 10 → 90 · причина: заказчик добавил 80 шт" : "",
        } });
      }
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(current);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    expect(screen.queryByText("вручную")).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Изменить тираж КБ1: 10" }));
    const dialog = screen.getByRole("dialog", { name: "Изменить тираж КБ1" });
    expect(within(dialog).queryByRole("textbox", { name: "Было" })).toBeNull(); // «Было» — текст, не поле
    const next = within(dialog).getByLabelText("Станет");
    fireEvent.change(next, { target: { value: "2,5" } });
    expect(within(dialog).getByText("Тираж — целое число от 1.")).toBeTruthy();
    fireEvent.change(next, { target: { value: "90" } });
    // Что пересчитается — ответ сервера, как есть.
    expect(await within(dialog).findByText("135")).toBeTruthy();
    expect(within(dialog).getByText("не хватает 20")).toBeTruthy();
    expect(within(dialog).getByText("«Заказано» в готовой продукции: 10 → 90 шт.")).toBeTruthy();
    expect(within(dialog).getByText(/Заявка на комплектацию REQ\.26\.0000142 пересчитается: UL1007 22AWG 15 → 135/)).toBeTruthy();
    // Без причины — ошибка под полем «Причина», не баннером.
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    expect(within(dialog).getByLabelText("Причина").getAttribute("aria-describedby")).toBe("run-change-reason-error");
    expect(document.getElementById("run-change-reason-error")?.textContent).toMatch(/Напишите причину/);
    expect(puts).toHaveLength(0);
    const previews = () => vi.mocked(fetch).mock.calls.filter(([url]) => decodeURIComponent(String(url)).endsWith("/run/preview"));
    const asked = previews().length;
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "заказчик добавил 80 шт" } });
    // Причина не гоняет пробный прогон сервера: запись «Истории» — из шаблона предпросмотра.
    expect(within(dialog).getByText("В «Историю» проекта: «Тираж КБ1: 10 → 90 · причина: заказчик добавил 80 шт».")).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(previews()).toHaveLength(asked);
    expect(JSON.parse(String(previews()[0][1]?.body))).toEqual({ index: "КБ1", run: "90", version: 2 });
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    expect(await screen.findByText("КБ1: тираж 10 → 90; заявка на комплектацию REQ.26.0000142 — Недоукомплектован")).toBeTruthy();
    expect(puts[0]).toEqual({ index: "КБ1", run: "90", version: 2, reason: "заказчик добавил 80 шт", confirmed: [] });
    // Резерв не пошёл следом: окно остаётся и предлагает пересчёт тем же тиражом (B3).
    const retry = await within(dialog).findByRole("button", { name: "Повторить пересчёт заявки/заказа" });
    expect(within(dialog).getByText("Резерв ГРН пересчитан не полностью: нет связи со складом")).toBeTruthy();
    fireEvent.click(retry);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Изменить тираж КБ1" })).toBeNull());
    expect(puts[1]).toEqual({ index: "КБ1", run: "90", version: 3, reason: "", confirmed: [] });
    const marker = await screen.findByText("вручную");
    expect(marker.getAttribute("title")).toBe("Тираж введён вручную — «Обновить из расчёта» его не меняет");
    expect(screen.getByRole("button", { name: "Изменить тираж КБ1: 90" })).toBeTruthy();
  });

  it("shows the server's refusal under «Станет» and asks to confirm the warnings before saving (N1)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const puts: unknown[] = [];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/run/preview") {
        const run = JSON.parse(String(init?.body)).run;
        return json(run === "6" ? runPreview({ run_to: "6", lines: [], refusals: ["Тираж КБ1 не может быть меньше 8: столько уже принято на склад ГП (8 шт)."] })
          : runPreview({ run_to: run, warnings: [{ code: "work", text: "Работа по КБ1 начата (ПЗ-0001): количество в заданиях цеха само не меняется." }] }));
      }
      if (url === "/api/techcards/kitsets/708К.4/run") { puts.push(JSON.parse(String(init?.body))); return json({ res: { project: "708К.4", index: "КБ1", run: "90", run_from: "10", version: 3, ship_error: "", kit: null, kit_error: "", reserve_error: "" } }); }
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(card);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Изменить тираж КБ1: 10" }));
    const dialog = screen.getByRole("dialog", { name: "Изменить тираж КБ1" });
    fireEvent.change(within(dialog).getByLabelText("Станет"), { target: { value: "6" } });
    expect(await within(dialog).findByText(/не может быть меньше 8/)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 6" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Станет"), { target: { value: "90" } });
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "по письму" } });
    expect(await within(dialog).findByText(/Работа по КБ1 начата/)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Понимаю — изменить тираж" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    await waitFor(() => expect(puts).toEqual([{ index: "КБ1", run: "90", version: 2, reason: "по письму", confirmed: ["work"] }]));
  });

  it("re-reads the preview when the server says the warnings changed since it was shown", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    let issued = false;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/run/preview") {
        return json(runPreview(issued ? { warnings: [{ code: "kit", text: "Комплект КБ1 уже выдан (REQ.26.0000142 — КБ Выдана)." }] } : {}));
      }
      if (url === "/api/techcards/kitsets/708К.4/run") {
        issued = true;
        return json({ detail: { message: "Предупреждения изменились — посмотрите ещё раз: …", warnings: [], confirm: true, changed: true } }, 409);
      }
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(card);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Изменить тираж КБ1: 10" }));
    const dialog = screen.getByRole("dialog", { name: "Изменить тираж КБ1" });
    fireEvent.change(within(dialog).getByLabelText("Станет"), { target: { value: "90" } });
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "по письму" } });
    await within(dialog).findByText("135");
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    expect(await within(dialog).findByText("Предупреждения изменились — посмотрите ещё раз.")).toBeTruthy();
    expect(await within(dialog).findByText(/Комплект КБ1 уже выдан/)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" })).toBeDisabled();
  });

  it("explains a run already changed (lost answer) instead of a bare 409 and offers the retry (N2)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/run/preview") return json(runPreview());
      if (url === "/api/techcards/kitsets/708К.4/run") return json({ detail: {
        message: "Тираж КБ1 уже изменён на 90 — вероятно, ответ на прошлое сохранение потерялся.", already: true, index: "КБ1", run: "90", version: 3,
      } }, 409);
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(card);
      return json({});
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Изменить тираж КБ1: 10" }));
    const dialog = screen.getByRole("dialog", { name: "Изменить тираж КБ1" });
    fireEvent.change(within(dialog).getByLabelText("Станет"), { target: { value: "90" } });
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "по письму" } });
    await within(dialog).findByText("135");
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить тираж 10 → 90" }));
    expect(await within(dialog).findByText(/уже изменён на 90/)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Повторить пересчёт заявки/заказа" })).toBeTruthy();
  });

  it("shows the run as a plain number with its «вручную» mark to a viewer", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    const manual = { ...card, assemblies: [{ ...card.assemblies[0], run: "90", run_manual: true }] };
    vi.mocked(fetch).mockImplementation(async () => json(manual));
    render(<ProjectsPage principal={viewer} />);
    expect(await screen.findByText("вручную")).toBeTruthy();
    expect(screen.queryByLabelText("Кол-во КБ1")).toBeNull();
    expect(screen.getByText("90")).toBeTruthy();
  });

  it("shows the status, active blocker and journal in the project card", async () => {
    const held = { ...card, status: "В работе", blocker: "СТОП", deadline: "2026-10-20",
      blocker_info: { type: "СТОП", text: "ждём оплату", since: "2026-09-28T10:00:00", who: "РП" },
      journal: [{ id: "e1", occurred_at: "2026-09-28T10:00:00", who: "РП", kind: "Блокер", blocker: "СТОП", text: "ждём оплату", item_index: "", value: "" }] };
    const posted: unknown[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(held);
      if (url === "/api/techcards/kitsets/708К.4/journal") { posted.push(JSON.parse(String(init?.body))); return json({ card: held }); }
      return base(input, init);
    });
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    render(<ProjectsPage principal={editor} />);
    expect(await screen.findByRole("button", { name: "Статус проекта 708К.4: В работе, блокер СТОП" })).toBeTruthy();
    expect(screen.getByText("с 28.09.2026 · ждём оплату — РП")).toBeTruthy();
    expect(document.querySelector(".kit-blocker .status-chip")?.textContent).toBe("СТОП");
    fireEvent.click(screen.getByRole("tab", { name: "История" }));
    // Комментарий — растущее поле; Enter записывает, как раньше в однострочном; вида записи «Дедлайн» здесь больше нет.
    expect(screen.queryByLabelText("Вид записи")).toBeNull();
    const text = screen.getByLabelText("Комментарий");
    expect(text.tagName).toBe("TEXTAREA");
    fireEvent.change(text, { target: { value: "позвонили заказчику" } });
    fireEvent.keyDown(text, { key: "Enter" });
    await waitFor(() => expect(posted).toEqual([{ kind: "note", text: "позвонили заказчику", deadline: null }]));
  });

  it("changes one КБ stage from «Где сейчас» through the confirm dialog and shows the journal «было → стало»", async () => {
    const skippedCard = { ...card, status: "В работе",
      assemblies: [{ ...card.assemblies[0], stage: { ...card.assemblies[0].stage, status: "Отгружено", manual: true, skipped: ["КБ на складе"] } }],
      journal: [{ id: "e1", occurred_at: "2026-09-28T10:00:00", who: "РП", kind: "Этап КБ", blocker: "", text: "В работе → Отгружено · пропущены: КБ на складе · причина: сделали вживую", item_index: "КБ1", value: "Отгружено", from_value: "В работе", reason: "сделали вживую" }] };
    const marks: unknown[] = [];
    const previews: string[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(skippedCard);
      if (url.startsWith("/api/techcards/kitsets/708К.4/status/preview")) { previews.push(url); return json(preview({ direction: "back", reason_required: true, kb: "КБ1" })); }
      if (url === "/api/techcards/kitsets/708К.4/marks") { marks.push(JSON.parse(String(init?.body))); return json({ msg: "КБ1: Отгружено → Новый." }); }
      return base(input, init);
    });
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    render(<ProjectsPage principal={editor} />);
    const select = await screen.findByLabelText("Этап КБ1");
    expect(screen.getByText("пропущен").getAttribute("title")).toBe("Пропущены: КБ на складе");
    fireEvent.change(select, { target: { value: "Новый" } });
    const dialog = await screen.findByRole("dialog", { name: "Смена этапа" });
    const confirm = await within(dialog).findByRole("button", { name: "Сменить этап" });
    expect(previews[0]).toBe("/api/techcards/kitsets/708К.4/status/preview?value=Новый&kb=КБ1");
    await waitFor(() => expect(within(dialog).getByText("Причина (обязательно: этап назад)")).toBeTruthy());
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Причина смены этапа"), { target: { value: "ошибка" } });
    fireEvent.click(confirm);
    await waitFor(() => expect(marks).toEqual([{ kb: "КБ1", kind: "stage", value: "Новый", text: "", reason: "ошибка", preview_token: "tok-kit" }]));

    // Список сервера не прочитан (в тесте его нет) — журнал карточки виден и без него.
    fireEvent.click(screen.getByRole("tab", { name: "История" }));
    expect(await screen.findByText("В работе → Отгружено · пропущены: КБ на складе · причина: сделали вживую")).toBeTruthy();
  });

  it("shows the status as a plain badge to a viewer", async () => {
    render(<ProjectsPage principal={viewer} />);
    expect(await screen.findByText("708К.4")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Статус проекта/ })).toBeNull();
  });

  it("creates a project from the calculation link, as SUPPLYMAP does", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/load") return json({ res: { project: "708К.4.1", assemblies: 1, lines: 1, erp: "", erp_error: "", ship: "", ship_error: "", ship_to_error: "", deadline_error: "" } });
      // После «Создать» страница открывает карточку нового проекта.
      if (url === "/api/techcards/kitsets/708К.4.1" && !init?.method) return json({ ...card, project: "708К.4.1" });
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Создать проект из расчёта" }));
    fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: " https://docs.google.com/spreadsheets/d/1AbC/edit " } });
    fireEvent.click(screen.getByRole("button", { name: "Создать проект" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url) === "/api/techcards/kitsets/load")).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url) === "/api/techcards/kitsets/load")!;
    const body = JSON.parse(String(init?.body));
    expect(body.url).toBe("https://docs.google.com/spreadsheets/d/1AbC/edit");
    expect(body.content_b64).toBeUndefined();    // Дождаться открытой карточки: иначе её загрузка дорисовывается уже после теста.
    expect(await screen.findByRole("tab", { name: "Где сейчас", selected: true })).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("project")).toBe("708К.4.1");
  });

  it("files purchase requests with the project only when the box is ticked", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/requests/schema") return json({ purposes: ["RND", "Обеспечение производства"], delivery_points: ["Москва", "Раменское"] });
      if (url === "/api/techcards/kitsets/load") return json({ res: {
        project: "708К.4", assemblies: 1, lines: 2, erp_error: "", ship_error: "", ship_to_error: "", deadline_error: "",
        requests: { created: 5, existing: 0, skipped: [] }, requests_error: "",
      } });
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit" as const, newrequest: "edit" as const } }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Создать проект из расчёта" }));
    fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/1AbC/edit" } });
    fireEvent.click(screen.getByLabelText("Сразу создать заявки на закупку по листу ЗКП"));
    await waitFor(() => expect((screen.getByLabelText("Назначение заявок") as HTMLSelectElement).value).toBe("Обеспечение производства"));
    fireEvent.change(screen.getByLabelText("Дедлайн закупки"), { target: { value: "2026-10-06" } });
    fireEvent.click(screen.getByRole("button", { name: "Создать проект и заявки" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url) === "/api/techcards/kitsets/load")).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url) === "/api/techcards/kitsets/load")!;
    expect(JSON.parse(String(init?.body)).requests).toEqual({
      purpose: "Обеспечение производства", delivery_point: "Москва", procurement_deadline: "2026-10-06",
    });
  });

  it("keeps the summary with the rows left out over the opened card until it is hidden", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      if (String(input) === "/api/techcards/kitsets/load") return json({ res: {
        project: "708К.4", assemblies: 1, lines: 2, erp_error: "", ship_error: "", ship_to_error: "", deadline_error: "",
        requests: { created: 5, existing: 0, skipped: ["DB-9M", "Маркировка кабеля — расходник маркиратора, закупка по составу не требуется"] }, requests_error: "",
        notes: ["КБ1: тираж 10 → 25 по расчёту.", "КБ2: новые строки из расчёта: DB-9M."],
      } });
      return base(input, init);
    });
    const view = render(<ProjectsPage key="list" principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Создать проект из расчёта" }));
    fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/1AbC/edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Создать проект" }));
    expect(await screen.findByRole("tab", { name: "Где сейчас", selected: true })).toBeInTheDocument();
    view.rerender(<ProjectsPage key="card" principal={editor} />);  // оболочка монтирует раздел заново при переходе
    expect(await screen.findByRole("tab", { name: "Где сейчас", selected: true })).toBeInTheDocument();
    const text = /Проект «708К\.4»: сборок 1, позиций 2, заявок на закупку 5, без количества пропущены: DB-9M, расходник маркиратора не закупаем: Маркировка кабеля/;
    expect(screen.getByText(text)).toBeInTheDocument();
    expect([...document.querySelectorAll(".warning-banner li")].map((item) => item.textContent))
      .toEqual(["КБ1: тираж 10 → 25 по расчёту.", "КБ2: новые строки из расчёта: DB-9M."]);
    fireEvent.click(screen.getByRole("button", { name: "Скрыть" }));
    expect(screen.queryByText(text)).toBeNull();
    expect(screen.getByRole("tab", { name: "Где сейчас", selected: true })).toBeInTheDocument();
  });

  it("shows purposes in words, the server's reason of a 503 as it is, and asks before closing a filled window", async () => {
    let loadRefusal = "Расчёт по ссылке сейчас не читается: чтение Google Таблиц на сервере не настроено. Сообщите администратору.";
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/requests/schema") return json({ purposes: ["RND", "FRX", "Обеспечение производства"], delivery_points: ["Москва"] });
      if (url === "/api/techcards/kitsets/load") return json({ detail: loadRefusal }, 503);
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit" as const, newrequest: "edit" as const } }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Создать проект из расчёта" }));
    const dialog = screen.getByRole("dialog", { name: "Создать проект из расчёта" });
    fireEvent.click(within(dialog).getByLabelText("Сразу создать заявки на закупку по листу ЗКП"));
    await waitFor(() => expect(within(dialog).getByRole("option", { name: "НИОКР (опытный образец)" })).toBeTruthy());
    expect(within(dialog).getByRole("option", { name: "Собственные нужды компании" })).toBeTruthy();
    expect(within(dialog).queryByRole("option", { name: "RND" })).toBeNull();
    fireEvent.change(within(dialog).getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/1AbC/edit" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Создать проект и заявки" }));
    expect(await within(dialog).findByText(/Расчёт по ссылке сейчас не читается/)).toBeTruthy();
    // Другая причина 503 не выдаётся за ненастроенный Google.
    loadRefusal = "Производство занято другим запросом — повторите позже";
    fireEvent.click(within(dialog).getByRole("button", { name: "Создать проект и заявки" }));
    expect(await within(dialog).findByText(loadRefusal)).toBeTruthy();
    expect(within(dialog).queryByText(/Google/)).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(within(dialog).getByText("Закрыть без сохранения? Введённое пропадёт.")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть без сохранения" }));
    expect(screen.queryByRole("dialog", { name: "Создать проект из расчёта" })).toBeNull();
  });

  it("hides the requests box without the right to file requests", async () => {
    render(<ProjectsPage principal={editor} />);
    fireEvent.click(await screen.findByRole("button", { name: "Создать проект из расчёта" }));
    expect(screen.queryByLabelText("Сразу создать заявки на закупку по листу ЗКП")).toBeNull();
  });

  it("refreshes from the stored calculation link with the card's own number (kitRefresh)", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const linked = { ...card, calc_source: "https://docs.google.com/spreadsheets/d/1AbC/edit" };
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/load") return json({ res: { project: "708К.4", assemblies: 1, lines: 2 } });
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(linked);
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    expect(screen.getByRole("menuitem", { name: "Открыть расчёт" }).getAttribute("href")).toBe(linked.calc_source);
    fireEvent.click(screen.getByRole("menuitem", { name: /Обновить из расчёта/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url) === "/api/techcards/kitsets/load")).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url) === "/api/techcards/kitsets/load")!;
    expect(JSON.parse(String(init?.body))).toEqual({ url: linked.calc_source, number: "708К.4" });
    expect(document.querySelector(".warning-banner")).toBeNull();  // проверять нечего (и в ответе прежней версии поля нет)
  });

  it("«Обновить из расчёта» называет, что проверить: строки одного артикула, снятый ГРН, резерв", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const linked = { ...card, calc_source: "https://docs.google.com/spreadsheets/d/1AbC/edit" };
    const notes = ["КБ1, артикул ТТК 4,8/1,6мм: в расчёте изменилось число строк — значения взяты из расчёта. Было: «Трубка» на 1 шт 0.5; «Трубка» на 1 шт 0.3. Проверьте и задайте заново.",
      "КБ1: ГРН FRX.26.0000001 снят с «Трубка»: строки больше нет в расчёте."];
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/load") return json({ res: { project: "708К.4", assemblies: 1, lines: 2, notes, reserve_error: "партия занята" } });
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(linked);
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Обновить из расчёта/ }));
    // Каждое замечание — своей строкой, порядок как пришёл.
    await waitFor(() => expect([...document.querySelectorAll(".warning-banner li")].map((item) => item.textContent))
      .toEqual([...notes, "Резерв ГРН пересчитан не полностью: партия занята"]));
    expect(document.querySelector(".warning-banner")?.textContent).toMatch(/^Обновить из расчёта: /);
    expect(document.querySelectorAll(".warning-banner")).toHaveLength(1);
    // Одно замечание — просто текст, без списка из одного пункта.
    notes.length = 1;
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/load") return json({ res: { project: "708К.4", assemblies: 1, lines: 2, notes, reserve_error: "" } });
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(linked);
      return base(input, init);
    });
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Обновить из расчёта/ }));
    await waitFor(() => expect(document.querySelector(".warning-banner")?.textContent).toBe(`Обновить из расчёта: ${notes[0]}`));
    expect(document.querySelector(".warning-banner li")).toBeNull();
  });

  it("shows the project folder link and sets it from the «Ещё» menu with a Russian error for a bad address", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const folder = "https://drive.google.com/drive/folders/abc";
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/folder" && init?.method === "PUT") return json({ card: { ...card, folder_url: JSON.parse(String(init.body)).url || null } });
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    expect(screen.queryByRole("menuitem", { name: "Открыть папку проекта" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: "Ссылка на папку проекта…" }));
    const input = await screen.findByLabelText("Ссылка на папку");
    fireEvent.change(input, { target: { value: "drive.google.com/x" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ссылку" }));
    expect((await screen.findByRole("alert")).textContent).toContain("http://");
    fireEvent.change(input, { target: { value: folder } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ссылку" }));
    await waitFor(() => expect(screen.queryByLabelText("Ссылка на папку")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    const link = screen.getByRole("menuitem", { name: "Открыть папку проекта" });
    expect(link.getAttribute("href")).toBe(folder);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener");
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/folder"))!;
    expect(JSON.parse(String(init?.body))).toEqual({ url: folder });
  });

  it("finds the project folder from the calculation link with «Папка?» and then shows «Папка»", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const folder = "https://drive.google.com/drive/folders/fold123";
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/folder/from-calc" && init?.method === "POST") return json({ card: { ...card, folder_url: folder } });
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Найти папку по расчёту" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/folder/from-calc"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    const link = await screen.findByRole("menuitem", { name: "Открыть папку проекта" });
    expect(link.getAttribute("href")).toBe(folder);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(screen.queryByRole("menuitem", { name: "Найти папку по расчёту" })).toBeNull();
  });

  it("shows a Russian error when the folder cannot be found by the calculation", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      if (String(input).endsWith("/folder/from-calc")) return json({ detail: "Нет доступа к файлу расчёта у сервисного аккаунта ERP" }, 422);
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Найти папку по расчёту" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Нет доступа к файлу расчёта");
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    expect(screen.getByRole("menuitem", { name: "Найти папку по расчёту" })).toBeTruthy();
  });

  it("shows the facts strip and keeps the header to one primary button with the rest under «Ещё ▾»", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=708К.4");
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/issue" && (init?.method || "GET") === "GET") {
        return json({ project: "708К.4", assemblies: [{ index: "КБ1", name: "Жгут питания", has_items: true, request: null }] });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    const strip = await screen.findByLabelText("Факты проекта");
    await waitFor(() => expect(strip).toHaveTextContent("25.12.2026"));
    expect(strip).toHaveTextContent("ООО Заказчик");
    expect(strip).toHaveTextContent("3 раб. дн.");
    expect(strip).toHaveTextContent("4 из 10");
    // Тот же «Дальше», что в строке списка, и то же правило: без права на комплектацию — текст и кто делает шаг.
    expect(within(strip).queryByRole("button", { name: "Набрать комплект" })).toBeNull();
    expect(within(strip).getByText("Набрать комплект").getAttribute("title")).toMatch(/набирает склад/);
    expect(screen.getByRole("tab", { name: "Где сейчас", selected: true })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Генератор" })).toBeNull(); // без права на генератор вкладки нет (PRJ-03)
    expect(await screen.findByRole("button", { name: "Отправить на комплектацию" })).toHaveClass("primary");
    expect(document.querySelector(".kit-links")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Открыть расчёт", "Найти папку по расчёту", "Подтянуть КД из папки", "Обновить из расчёта", "Ссылка на папку проекта…", "Удалить проект…",
    ]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Удалить проект…" }));
    expect(await screen.findByRole("dialog", { name: "Удалить проект 708К.4" })).toBeTruthy();
  });

  it("opens the assembly techcard right inside the project card, as SUPPLYMAP does", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const etk = {
      id: "tc-1", version: 1, project: "708К.4", item_index: "КБ1", product_name: "Жгут питания", source_calculation: "",
      deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
      created_at: "2026-09-29T10:00:00", updated_at: "2026-09-29T10:00:00", issued_at: null,
    };
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/techcards/КБ1") return json({ card_id: "tc-1" });
      if (url === "/api/techcards/projects/tc-1") return json(etk);
      if (url.endsWith("/revisions")) return json({ items: [] });
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", techcards: "edit", tcgen: "edit" } }} />);
    await openCard();
    // SUPPLYMAP renderSostav_: клик по строке сборки открывает её генератор.
    fireEvent.click(await screen.findByText("Жгут питания"));
    expect(await screen.findByRole("tab", { name: "Генератор", selected: true })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "КБ1", selected: true })).toBeTruthy();
    // RD9: «Проверить ЭТК» → «Проверка» → «Выпуск»; сборка сама ничего не выпускает, блока «Ещё» в генераторе нет.
    expect(await screen.findByRole("button", { name: "Проверить ЭТК" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Создать техкарты" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Выпустить ЭТК" })).toBeNull();
    expect(screen.queryByText("Ещё")).toBeNull();
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("gen:КБ1");  // F5 откроет ту же сборку
  });

  it("says there is no connection instead of reading the composition forever", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const etk = {
      id: "tc-1", version: 1, project: "708К.4", item_index: "КБ1", product_name: "Жгут питания", source_calculation: "",
      deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
      created_at: "2026-09-29T10:00:00", updated_at: "2026-09-29T10:00:00", issued_at: null,
    };
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/techcards/КБ1") return json({ card_id: "tc-1" });
      if (url === "/api/techcards/projects/tc-1") return json(etk);
      if (url.includes("/bom/")) throw new TypeError("Failed to fetch");
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", techcards: "edit", tcgen: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByText("Жгут питания"));
    expect(await screen.findByText(/Нет связи с ERP/)).toBeTruthy();
    expect(screen.queryByText("Читаю состав КБ1…")).toBeNull();
  });

  it("shows an issued techcard on its own tab and sends «Пересобрать» to the generator", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    const etk = {
      id: "tc-1", version: 3, project: "708К.4", item_index: "КБ1", product_name: "Жгут питания", source_calculation: "",
      deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
      document: { operations: [{ position: 1, code: "CUT_WIRE_auto", card: { name: "Резка", steps: [{ number: "1", kind: "Операция", text: "Отрезать" }] }, result: [], time: [] }], warnings: [] },
      created_at: "2026-09-29T10:00:00", updated_at: "2026-09-29T10:00:00", issued_at: "2026-09-29T10:00:00",
    };
    const issuedCard = { ...card, assemblies: [{ ...card.assemblies[0], techcard: { card_id: "tc-1", status: "Выдана", issued: true, stages: 1, revision: 1 } }] };
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(issuedCard);
      if (url === "/api/techcards/kitsets/708К.4/techcards/КБ1") return json({ card_id: "tc-1" });
      if (url === "/api/techcards/projects/tc-1") return json(etk);
      if (url.endsWith("/revisions")) return json({ items: [] });
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", techcards: "edit", tcgen: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "ТК КБ1: не проверена" }));
    expect(await screen.findByRole("tab", { name: "ТК", selected: true })).toBeTruthy();
    expect(await screen.findByText("Отрезать")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Пересобрать/ }));
    expect(await screen.findByRole("tab", { name: "Генератор", selected: true })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Проверить ЭТК" })).toBeTruthy();
  });

  it("deletes a project only from «Ещё» through the confirm window and reports back in the list (ПР-2)", async () => {
    const deleted: string[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && init?.method === "DELETE") {
        deleted.push(url);
        return json({ res: { deleted: 3, erp: { "Проект": 1 } } });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    expect(await screen.findByText("Жгут питания")).toBeTruthy();
    // «Отгрузить» нет совсем, рабочие действия и удаление — только внутри «Ещё».
    expect(screen.queryByRole("button", { name: "Отгрузить" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Обновить из расчёта/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Удалить/ })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("708К.4");

    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    expect(screen.getByRole("menuitem", { name: "Обновить из расчёта" })).toBeTruthy();
    expect(screen.getAllByRole("menuitem").at(-1)?.textContent).toBe("Удалить проект…");
    fireEvent.click(screen.getByRole("menuitem", { name: "Удалить проект…" }));
    const dialog = screen.getByRole("dialog", { name: "Удалить проект 708К.4" });
    expect(within(dialog).getAllByRole("heading", { level: 3 }).map((head) => head.textContent)).toEqual(["Уйдёт", "Останется"]);
    // Отмена ничего не удаляет; красная кнопка фокуса не получает — Enter по ошибке её не нажмёт.
    expect(document.activeElement?.textContent).not.toBe("Удалить проект 708К.4");
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(deleted).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Удалить проект…" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Удалить проект 708К.4" }));
    await waitFor(() => expect(deleted).toHaveLength(1));
    expect(await screen.findByText("Проект «708К.4» удалён. Удалено строк: спецификация 3, проект 1")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Проекты" })).toBeTruthy();
  });

  it("says honestly that a project is not in ERP and offers the way back instead of a timed redirect", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/999К.9") return json({ detail: { message: "Карточка набора «999К.9» не найдена", gone: true } }, 404);
      return base(input, init);
    });
    window.history.replaceState({}, "", "/?section=projects&project=999К.9");
    render(<ProjectsPage principal={editor} />);
    expect(await screen.findByText("Проекта «999К.9» в ERP нет: его удалили или в ссылке другой номер.")).toBeTruthy();
    expect(screen.queryByText(/уже удалена/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "К списку проектов" }));
    expect(await screen.findByText("708К.4")).toBeTruthy();
  });

  it("opens the generator of the first assembly at once when the project has one or two (ПР-10)", async () => {
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/techcards/КБ1") return json({ card_id: "tc-1" });
      if (url === "/api/techcards/projects/tc-1") return json({
        id: "tc-1", version: 1, project: "708К.4", item_index: "КБ1", product_name: "Жгут питания", source_calculation: "",
        deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
        created_at: "2026-09-29T10:00:00", updated_at: "2026-09-29T10:00:00", issued_at: null,
      });
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", techcards: "edit", tcgen: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Генератор" }));
    expect(await screen.findByRole("tab", { name: "КБ1", selected: true })).toBeTruthy();
    expect(screen.queryByText(/Выбери/)).toBeNull();
  });

  it("hides writing controls for view-only access", async () => {
    render(<ProjectsPage principal={viewer} />);
    await screen.findByText("708К.4");
    expect(screen.queryByRole("button", { name: "Создать проект из расчёта" })).toBeNull();
    expect(screen.queryByLabelText("Удалить 708К.4")).toBeNull();
  });

  it("autosaves one spec row with the recalculated batch and picks a warehouse lot", async () => {
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Спецификация" }));
    const per = screen.getByLabelText("На 1 шт UL1007 22AWG");
    fireEvent.change(per, { target: { value: "2" } });
    expect([screen.getByText("20 шт"), screen.getByText("20 м")]).toHaveLength(2);  // вровень: 2 × 10, без запаса на брак
    fireEvent.blur(per);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/techcards/kitsets/708%D0%9A.4/lines", expect.objectContaining({ method: "PUT" })));
    const saved = vi.mocked(fetch).mock.calls.find(([url]) => decodeURIComponent(String(url)).endsWith("/lines"));
    expect(JSON.parse(String(saved?.[1]?.body)).edits).toEqual([{ index: "КБ1", art: "UL1007 22AWG", pos: 0, per: "2", base: { per: "1,5" } }]);  // только изменённая ячейка

    fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[1]);
    expect(await screen.findByText("из них резерв проекта 5 шт")).toBeTruthy();
    const lotsCall = vi.mocked(fetch).mock.calls.find(([url]) => decodeURIComponent(String(url)).startsWith("/api/techcards/kitsets/lots"));
    expect(decodeURIComponent(String(lotsCall?.[0]))).toContain("&project=708К.4");  // its own «Со склада» reserve counts as free
    fireEvent.click(screen.getByRole("button", { name: "Выбрать" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "FRX.26.0000001" })).toBeTruthy());
    const lotCall = vi.mocked(fetch).mock.calls.filter(([url]) => decodeURIComponent(String(url)).endsWith("/lines")).at(-1);
    expect(JSON.parse(String(lotCall?.[1]?.body)).edits[0].lot).toEqual({ lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "" });
  });

  describe("ГРН в спецификации: резерв при выборе", () => {
    const lot = { lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "" };
    const withLot = (reserve: unknown) => ({
      ...card,
      assemblies: [{ ...card.assemblies[0], components: [card.assemblies[0].components[0], { ...card.assemblies[0].components[1], lot, reserve }] }],
    });
    function serve(cardBody: unknown, extra?: (url: string, method: string) => Response | undefined) {
      const base = vi.mocked(fetch).getMockImplementation()!;
      vi.mocked(fetch).mockImplementation(async (input, init) => {
        const url = decodeURIComponent(String(input));
        const method = init?.method || "GET";
        if (url === "/api/techcards/kitsets/708К.4" && method === "GET") return json(cardBody);
        return extra?.(url, method) ?? base(input, init);
      });
    }
    async function openSpec() {
      render(<ProjectsPage principal={editor} />);
      await openCard();
      fireEvent.click(await screen.findByRole("tab", { name: "Спецификация" }));
    }

    it("shows the reserved part against the batch need and the new wording", async () => {
      serve(withLot({ quantity: "6", unit: "шт", lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "" }));
      await openSpec();
      expect(await screen.findByRole("button", { name: "FRX.26.0000001 · резерв 6 из 20\u00a0шт" })).toBeTruthy();
      expect(screen.getByText(/резервируется сразу при выборе/)).toBeTruthy();
      expect(screen.queryByText(/при отправке на комплектацию;/)).toBeNull();
    });

    it("a ГРН with nothing held and no reason from an older server promises no reserve", async () => {
      serve(withLot(null));
      await openSpec();
      expect(await screen.findByRole("button", { name: "FRX.26.0000001 · данных о резерве нет" })).toBeTruthy();
    });

    it("sends the lot version from the list with the pick", async () => {
      serve(card, (url) => url.startsWith("/api/techcards/kitsets/lots")
        ? json({ lots: [{ lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", article: "43025-0400", name: "Корпус Молекс", unit: "шт", storage_location: "1F4", available: "15", version: 7 }] })
        : undefined);
      await openSpec();
      fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[1]);
      fireEvent.click(await screen.findByRole("button", { name: "Выбрать" }));
      await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/lines"))).toBe(true));
      const saved = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith("/lines")).at(-1);
      expect(JSON.parse(String(saved?.[1]?.body)).edits[0].lot).toEqual({ lot_id: "l1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", version: 7 });
    });

    it("on 409 explains the stale lot, keeps the picker open, reloads the lots and drops the pick", async () => {
      serve(card, (url, method) => url.endsWith("/lines") && method === "PUT" ? json({ detail: "conflict" }, 409) : undefined);
      await openSpec();
      fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[1]);
      fireEvent.click(await screen.findByRole("button", { name: "Выбрать" }));
      expect(await screen.findByText("Партия изменилась — обновите список ГРН")).toBeTruthy();
      await waitFor(() => expect(vi.mocked(fetch).mock.calls.filter(([url]) => decodeURIComponent(String(url)).startsWith("/api/techcards/kitsets/lots")).length).toBeGreaterThan(1));
      expect(screen.getByRole("dialog", { name: "Выбор ГРН" })).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
      expect(screen.getAllByRole("button", { name: "выбрать со склада" })).toHaveLength(2);
    });

    it("opens the lot picker as a window: search focused, × and Esc close it, no «Закрыть» button", async () => {
      await openSpec();
      fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[1]);
      const dialog = await screen.findByRole("dialog", { name: "Выбор ГРН" });
      expect(dialog.className).toContain("page-window");
      await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Поиск по складу")));
      expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
      fireEvent.keyDown(screen.getByLabelText("Поиск по складу"), { key: "Escape" });
      expect(screen.queryByRole("dialog", { name: "Выбор ГРН" })).toBeNull();
      fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[1]);
      fireEvent.click(await screen.findByRole("button", { name: "Закрыть окно" }));
      expect(screen.queryByRole("dialog", { name: "Выбор ГРН" })).toBeNull();
    });

    it("shows a non-empty reserve_error of the issue as a warning", async () => {
      serve(card, (url, method) => url.endsWith("/issue")
        ? method === "GET"
          ? json({ project: "708К.4", assemblies: [{ index: "КБ1", name: "Жгут питания", has_items: true, request: null }] })
          : json({ created: [], skipped: [], message: "Заявок создано: 0.", reserve_error: "FRX.26.0000001: партия занята" })
        : undefined);
      await openSpec();
      fireEvent.click(await screen.findByRole("button", { name: "Отправить на комплектацию" }));
      fireEvent.change(await screen.findByLabelText("Дедлайн"), { target: { value: "2099-10-20" } });
      fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
      const warning = await screen.findByText(/FRX\.26\.0000001: партия занята/);
      expect(warning.closest(".warning-banner")).toBeTruthy();
    });

    it("lists a КБ already sent with its request number and sends only the rest (прод 180К.11)", async () => {
      const posts: string[] = [];
      serve(card, (url, method) => {
        if (!url.endsWith("/issue")) return undefined;
        if (method === "GET") return json({ project: "708К.4", assemblies: [
          { index: "КБ1", name: "Жгут питания", has_items: true, request: { id: "r1", no: "REQ.26.0000018", status: "Недоукомплектован" } },
          { index: "КБ2", name: "Жгут сигнальный", has_items: true, request: null },
        ] });
        posts.push(url);
        return json({ created: [{ no: "REQ.26.0000030", index: "КБ2", shortfall: [] }], skipped: [], message: "Заявок создано: 1; уже отправлены: КБ1 (REQ.26.0000018)." });
      });
      await openSpec();
      fireEvent.click(await screen.findByRole("button", { name: "Отправить на комплектацию · 1 КБ" }));

      const list = await screen.findByRole("list", { name: "КБ проекта" });
      expect(within(list).getByText("уже отправлена: REQ.26.0000018 · Недоукомплектован")).toBeTruthy();
      expect(within(list).getByText("не отправлена")).toBeTruthy();
      fireEvent.change(screen.getByLabelText("Дедлайн"), { target: { value: "2099-10-20" } });
      fireEvent.click(screen.getByRole("button", { name: "Отправить: КБ2" }));
      await waitFor(() => expect(posts).toHaveLength(1));
    });

    it("the number on the main button is the number the window offers to send", async () => {
      const row = (index: string, request: object | null = null) => ({ index, name: "Жгут", has_items: true, request });
      // КБ1 отмечена набранной, заявки у неё нет: окно её перечислит, кнопка её считает.
      serve({ ...card, assemblies: [{ ...card.assemblies[0], stage: { ...card.assemblies[0].stage, kit: true } }] }, (url, method) => url.endsWith("/issue") && method === "GET"
        ? json({ project: "708К.4", assemblies: [row("КБ1"), row("КБ2"), row("КБ3", { id: "r1", no: "REQ.26.0000018", status: "Новая" })] }) : undefined);
      await openSpec();
      fireEvent.click(await screen.findByRole("button", { name: "Отправить на комплектацию · 2 КБ" }));
      expect(await screen.findByLabelText("Все неотправленные: 2 КБ")).toBeTruthy();
    });

    it("sends nothing when every КБ already has its request", async () => {
      serve(card, (url, method) => url.endsWith("/issue") && method === "GET"
        ? json({ project: "708К.4", assemblies: [
          { index: "КБ1", name: "Жгут питания", has_items: true, request: { id: "r1", no: "REQ.26.0000018", status: "Новая" } },
        ] })
        : undefined);
      await openSpec();
      fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 708К.4" }));
      fireEvent.click(await screen.findByRole("menuitem", { name: "Отправить на комплектацию…" }));

      expect(await screen.findByText(/Все КБ уже отправлены: КБ1 \(REQ\.26\.0000018\)/)).toBeTruthy();
      expect((screen.getByRole("button", { name: "Отправить" }) as HTMLButtonElement).disabled).toBe(true);
      expect(screen.queryByLabelText("Дедлайн")).toBeNull();
    });
  });

  it("shows a piece line's batch in whole pieces while typing", async () => {
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Спецификация" }));
    fireEvent.change(screen.getByLabelText("На 1 шт 43025-0400"), { target: { value: "1,5" } });
    // Выдаём вровень (10.10.2026): запас на брак не добавляется — 1,5 × 10 = 15 шт; провод 1,5 × 10 = 15 м.
    expect([screen.getByText("15 шт"), screen.getByText("15 м")]).toHaveLength(2);
  });

  it("orders what the project lacks from «Снабжение»: picked lines, the project deadline, the result banner", async () => {
    const supplyLine = { kbs: ["КБ1"], kitted: "0", grn: "", received: false, rows: [] };
    const lines = [
      { ...supplyLine, art: "UL1007 22AWG", name: "", need: "15.75", unit: "м", free: "0", ordered: "0", short: "15.75", stage: "не заведено" },
      { ...supplyLine, art: "43025-0400", name: "Корпус Molex", need: "20", unit: "шт", free: "15", ordered: "3", short: "2", stage: "Запрос · Новый" },
      { ...supplyLine, art: "43030-0007", name: "", need: "32", unit: "шт", free: "0", ordered: "32", short: "0", stage: "Закупка · В работе" },
    ];
    let done = false;
    const orders: unknown[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json({ ...card, deadline: "2026-10-20" });
      if (url === "/api/techcards/kitsets/708К.4/supply") {
        return json({ project: "708К.4", lines: done ? lines.map((line) => ({ ...line, short: "0", ordered: line.need })) : lines });
      }
      if (url === "/api/techcards/kitsets/708К.4/order-missing") {
        orders.push(JSON.parse(String(init?.body)));
        done = true;
        return json({ created: [{ art: "43025-0400", name: "Корпус Molex", quantity: "2", unit: "шт", legacy_id: "SM-20261005-01" }], skipped: [], message: "Заявки созданы: 1." });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", newrequest: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));

    expect(await screen.findByRole("button", { name: "Заказать недостающее (2)" })).toBeTruthy();
    expect((screen.getByLabelText("Срок закупки") as HTMLInputElement).value).toBe("2026-10-20");
    expect(screen.queryByLabelText("Заказать 43030-0007")).toBeNull();  // covered by the purchase: nothing to pick
    fireEvent.click(screen.getByLabelText("Заказать 43025-0400"));
    fireEvent.click(screen.getByRole("button", { name: "Заказать недостающее (1)" }));

    expect(await screen.findByText("Заявки созданы: 1.")).toBeTruthy();
    expect(orders).toEqual([{ articles: ["43025-0400"], deadline: "2026-10-20" }]);
    await waitFor(() => expect((screen.getByRole("button", { name: "Заказать недостающее (0)" }) as HTMLButtonElement).disabled).toBe(true));
  });

  it("selects duplicate articles independently by unit and sends their supply keys", async () => {
    const orders: unknown[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json({ ...card, deadline: "2026-10-20" });
      if (url.endsWith("/supply")) return json({ project: "708К.4", lines: ["м", "шт"].map((unit) => ({
        key: `ref-1\u001f${unit}`, art: "REF-1", name: "Материал", unit, need: "15", short: "15", free: "0",
        ordered: "0", kitted: "0", grn: "", stage: "не заведено", rows: [], kbs: ["КБ1"],
      })) });
      if (url.endsWith("/order-missing")) {
        orders.push(JSON.parse(String(init?.body)));
        return json({ created: [], skipped: [], message: "Заявки созданы." });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", newrequest: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));
    const metres = await screen.findByLabelText("Заказать REF-1 (м)");
    const pieces = screen.getByLabelText("Заказать REF-1 (шт)");
    fireEvent.click(metres);
    expect(metres).toBeChecked();
    expect(pieces).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Заказать недостающее (1)" }));
    await screen.findByText("Заявки созданы.");
    expect(orders).toEqual([{ articles: ["ref-1\u001fм"], deadline: "2026-10-20" }]);
    await waitFor(() => expect(metres).not.toBeChecked());
    fireEvent.click(metres);
    fireEvent.click(pieces);
    fireEvent.click(screen.getByRole("button", { name: "Заказать недостающее (2)" }));
    await waitFor(() => expect(orders).toHaveLength(2));
    expect(orders[1]).toEqual({ articles: ["ref-1\u001fм", "ref-1\u001fшт"], deadline: "2026-10-20" });
  });

  it("counts stock without a ГРН in «Снабжение»: its own column, from stock, nothing to order", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/supply") {
        return json({ project: "708К.4", lines: [
          { art: "43025-0400", name: "Корпус Molex", kbs: ["КБ1"], need: "20", unit: "шт", free: "0", off_book: "20", ordered: "0", kitted: "0", short: "0", grn: "", stage: "Закупка · Готово · без ГРН", received: false,
            rows: [{ where: "Закупка", status: "Готово · без ГРН", source_id: "ЗК-2" }],
            state: "stock", state_label: "Со склада", state_tone: "info", state_hint: "Закупка отметила «Есть на складе, без ГРН»: 20" },
          { art: "43030-0007", name: "Контакт", kbs: ["КБ2"], need: "32", unit: "шт", free: "0", off_book: "12", ordered: "18", kitted: "0", short: "2", grn: "", stage: "Закупка · В работе", received: false, rows: [],
            state: "short", state_label: "Не хватает 2", state_tone: "danger", state_hint: "Нужно 32 → не хватает 2" },
        ] });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "edit", newrequest: "edit" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));

    expect(await screen.findByRole("columnheader", { name: /Без ГРН/ })).toBeTruthy();
    expect(screen.getByText(/^12\s?шт/)).toBeTruthy();
    const stage = screen.getAllByText("Со склада").find((node) => node.className === "tone-info")!;
    // The chain and where to bind the ГРН stay in the tooltip.
    expect(stage.getAttribute("title")).toContain("Цепочка: Закупка · Готово · без ГРН");
    expect(stage.getAttribute("title")).toContain("ЗК-2 → «Привязать ГРН»");
    expect(screen.getAllByText(/^Не хватает$/).some((node) => node.className === "tone-danger")).toBe(true);
    const fromStock = screen.getAllByText("Со склада").find((node) => node.tagName === "DT")!.parentElement!;
    expect(fromStock.querySelector("dd")!.textContent).toBe("1");
    expect(screen.queryByText("не заведено")).toBeNull();
    expect(screen.queryByLabelText("Заказать 43025-0400")).toBeNull();  // covered without a ГРН: nothing to order
    expect(screen.getByLabelText("Заказать 43030-0007")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Заказать недостающее (1)" })).toBeTruthy();
  });

  it("shows where a name comes from, and «—» with the reason for an unknown article", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/supply") {
        return json({ project: "708К.4", lines: [
          { art: "XHP-4", name: "Корпус JST XH 4 конт.", name_source: "ref", name_hint: "Из справочника ERP", kbs: ["КБ1"], need: "20", unit: "шт", free: "20", ordered: "0", kitted: "0", short: "0", grn: "", stage: "со склада", received: false, rows: [], state: "stock", state_label: "Со склада", state_tone: "info" },
          { art: "QWE-1", name: "", name_source: "", name_hint: "Артикул неизвестен: нет в справочниках ERP, на складе не найдено, сайт elitan.ru не отдал название", kbs: ["КБ1"], need: "1", unit: "шт", free: "0", ordered: "0", kitted: "0", short: "1", grn: "", stage: "не заведено", received: false, rows: [], state: "short", state_label: "Не хватает 1", state_tone: "danger" },
        ] });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));
    expect((await screen.findByText("Корпус JST XH 4 конт.")).getAttribute("title")).toBe("Из справочника ERP");
    const unknown = screen.getByText("артикул неизвестен").parentElement!;
    expect(unknown.getAttribute("title")).toContain("сайт elitan.ru не отдал название");
    // No stock rights: no «Возможно есть» column and no request for it.
    expect(screen.queryByRole("columnheader", { name: /Возможно есть/ })).toBeNull();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/candidates"))).toBe(false);
  });

  it("colours the rows short of stock by «Возможно есть» for whoever may see the warehouse", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    const asked: unknown[] = [];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/supply") {
        return json({ project: "708К.4", lines: [
          { art: "SXH-001T-P0.6", name: "Контакт обжимной JST XH гнездо", kbs: ["КБ1"], need: "80", unit: "шт", free: "0", ordered: "0", kitted: "0", short: "80", grn: "", stage: "не заведено", received: false, rows: [], state: "short", state_label: "Не хватает 80", state_tone: "danger" },
          { art: "QWE-1", name: "", kbs: ["КБ1"], need: "1", unit: "шт", free: "0", ordered: "0", kitted: "0", short: "1", grn: "", stage: "не заведено", received: false, rows: [], state: "short", state_label: "Не хватает 1", state_tone: "danger" },
          { art: "LP-12-C04PE-02-001", name: "Разъём CNLINKO LP-12 вилка 4 конт.", kbs: ["КБ1"], need: "20", unit: "шт", free: "25", ordered: "0", kitted: "0", short: "0", grn: "", stage: "со склада", received: false, rows: [], state: "stock", state_label: "Со склада", state_tone: "info" },
        ] });
      }
      if (url === "/api/issues/projects/708К.4/candidates") {
        asked.push(JSON.parse(String(init?.body)));
        return json({ positions: [
          { article: "SXH-001T-P0.6", name: "Контакт обжимной JST XH гнездо", unit: "шт", more: 0, candidates: [
            { id: "l1", lot_id: "l1", warehouse: "ЦАР", grn: "OLD.26.0000002", package: "", article: "SXH001TP06", name: "Контакт SXH 0,6", unit: "шт", storage_location: "1F4", available: "40", kind: "fuzzy", match: "fuzzy-separators" },
          ] },
          { article: "QWE-1", name: "", unit: "шт", more: 0, candidates: [] },
        ] });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={{ ...editor, permissions: { projects: "view", warehouse: "view" } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));

    expect(await screen.findByText("ГРН OLD.26.0000002 · 40 шт")).toBeTruthy();
    expect(screen.getByText("похожий артикул · ЦАР")).toBeTruthy();
    // Only the positions short of stock are asked about, with the names the list shows.
    expect(asked).toEqual([{ positions: [
      { article: "SXH-001T-P0.6", name: "Контакт обжимной JST XH гнездо", unit: "шт" }, { article: "QWE-1", name: "", unit: "шт" },
    ] }]);
    expect(screen.getByText("ГРН OLD.26.0000002 · 40 шт").closest("tr")!.className).toContain("cand-maybe");
    expect(screen.getByText("не найдено").closest("tr")!.className).toContain("cand-none");
    expect(screen.getByText("Разъём CNLINKO LP-12 вилка 4 конт.").closest("tr")!.className).not.toContain("cand-");
    expect(screen.getByLabelText("Цвета строк").textContent).toContain("возможно есть: похожий артикул или не хватает");
  });

  it("shows «Снабжение» without the order button to whoever cannot file requests", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/supply") {
        return json({ project: "708К.4", lines: [{ art: "43025-0400", name: "Корпус Molex", kbs: ["КБ1"], need: "20", unit: "шт", free: "15", ordered: "0", kitted: "0", short: "5", grn: "", stage: "не заведено", received: false, rows: [] }] });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Снабжение" }));
    expect(await screen.findByText("Корпус Molex")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Заказать недостающее/ })).toBeNull();
    expect(screen.queryByLabelText("Заказать 43025-0400")).toBeNull();
  });

  it("sends the kit to picking only with a deadline", async () => {
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Спецификация" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отправить на комплектацию" }));
    fireEvent.change(await screen.findByLabelText("Дедлайн"), { target: { value: "" } });  // подставлен дедлайн проекта
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
    expect(await screen.findByText("Укажите дедлайн.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Дедлайн"), { target: { value: "2020-10-10" } });
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
    expect(screen.getByText("Дедлайн уже прошёл — выберите сегодня или позже.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Дедлайн"), { target: { value: "2099-10-10" } });
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
    expect(await screen.findByText("Заявок создано: 1, из них ждут поставки: 1. КБ1 — В-26-0001 (недобор)")).toBeTruthy();
  });

  it("links КД from ERP, shows old Drive links as archive and detaches from ERP", async () => {
    const withKd = { ...card, assemblies: [{ ...card.assemblies[0], kd: [
      { id: "d1", index: "КБ1", name: "708К.4КБ1 — Чертёж.pdf", size: 13, stored: true, url: null, uploaded_at: "2026-09-29T10:00:00", who: "Технолог" },
      { id: "d0", index: "КБ1", name: "708К.4КБ1 — Старый.pdf", size: null, stored: false, url: "https://drive.google.com/file/d/f-old/view", uploaded_at: "2026-09-29T09:00:00", who: "Технолог" },
    ] }] };
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(withKd);
      if (url === "/api/techcards/kitsets/708К.4/documents/d1") return json({ res: { deleted: 1 } });
      return base(input, init);
    });
    const confirm = vi.spyOn(window, "confirm");
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: /^КД КБ1: / }));
    expect((await screen.findByRole("link", { name: "Чертёж.pdf" })).getAttribute("href"))
      .toBe("/api/techcards/kitsets/708%D0%9A.4/documents/d1");
    expect(screen.getByRole("link", { name: "Старый.pdf" }).getAttribute("href")).toBe("https://drive.google.com/file/d/f-old/view");
    expect(screen.getByText("На Диске (архив)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Отвязать КД Чертёж.pdf" }));
    const detach = await screen.findByRole("dialog", { name: "Отвязать «Чертёж.pdf» от КБ1" });
    expect(detach).toHaveTextContent("Файл «Чертёж.pdf» и строка вложения удалятся из ERP.");
    fireEvent.click(within(detach).getByRole("button", { name: "Отвязать КД" }));
    expect(confirm).not.toHaveBeenCalled();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/techcards/kitsets/708%D0%9A.4/documents/d1", expect.objectContaining({ method: "DELETE" })));
  });

  it("КД-ячейка: «Создать в редакторе» без чертежа, «Чертёж жгута» с чертежом (не файл), ссылка в генераторе", async () => {
    const drawing = { id: "h1", index: "КБ1", name: "708К.4КБ1 — Чертёж жгута.harness.json", size: 900, stored: true, url: null, uploaded_at: "2026-09-29T10:00:00", who: "Технолог", kind: "harness" as const };
    const base = vi.mocked(fetch).getMockImplementation()!;
    let current: unknown = card;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET") return json(current);
      return base(input, init);
    });
    const view = render(<ProjectsPage principal={{ ...editor, permissions: { ...editor.permissions, tcgen: "view" as const } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Действия с КБ1" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Файлы и чертёж КД…" }));
    expect(await screen.findByRole("button", { name: "Создать в редакторе" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "＋ файл" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Чертёж жгута" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Чертёж" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Создать в редакторе" }));
    // Редактор открывается вкладкой карточки, а не уходит на отдельный экран.
    expect(await screen.findByRole("region", { name: "Редактор 708К.4 КБ1" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Чертёж", selected: true })).toBeTruthy();
    expect(window.location.search).not.toContain("harness=");
    fireEvent.click(screen.getByRole("button", { name: "← Назад" }));
    expect(await screen.findByRole("button", { name: "Добавить КД КБ1" })).toBeTruthy();
    view.unmount();

    window.history.replaceState({}, "", "/?section=projects");
    current = { ...card, assemblies: [{ ...card.assemblies[0], kd: [drawing] }] };
    render(<ProjectsPage principal={{ ...editor, permissions: { ...editor.permissions, tcgen: "view" as const } }} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: /^КД КБ1: / }));
    const open = await screen.findByRole("button", { name: "Чертёж жгута" });
    expect(screen.getByRole("tab", { name: "Чертёж" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Создать в редакторе" })).toBeNull();
    expect(screen.queryByRole("link", { name: /harness/ })).toBeNull(); // не файл для скачивания
    expect(screen.getByRole("button", { name: "＋ файл" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(screen.getByRole("tab", { name: "Генератор" }));
    fireEvent.click(await screen.findByRole("tab", { name: "КБ1" }));
    expect((await screen.findAllByRole("button", { name: "Чертёж жгута" })).length).toBeGreaterThan(0);
    expect(open).toBeTruthy();
  });

  it("чертёж жгута: «Отвязать» оставляет его в КД, «Вернуть» привязывает обратно; файл КД так не удаляется", async () => {
    const drawing = { id: "h1", index: "КБ1", name: "708К.4КБ1 — Чертёж жгута", size: 900, stored: true, url: null, uploaded_at: "2026-10-06T14:30:00", who: "Технолог", kind: "harness" as const };
    const base = vi.mocked(fetch).getMockImplementation()!;
    let kd: unknown[] = [drawing];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      const method = init?.method || "GET";
      if (url === "/api/techcards/kitsets/708К.4" && method === "GET") return json({ ...card, assemblies: [{ ...card.assemblies[0], kd }] });
      if (url.endsWith("/harness/КБ1/unlink")) { kd = [{ ...drawing, kind: "harness_unlinked" }]; return json({ document: kd[0] }); }
      if (url.endsWith("/harness/КБ1/restore")) { kd = [drawing]; return json({ document: drawing, design: {}, version: "v1", warnings: [] }); }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: /^КД КБ1: / }));
    fireEvent.click(await screen.findByRole("button", { name: "Отвязать…" }));
    const unlink = await screen.findByRole("dialog", { name: "Отвязать чертёж жгута от КБ1" });
    expect(unlink).toHaveTextContent("вернуть его можно кнопкой «Вернуть»");
    fireEvent.click(within(unlink).getByRole("button", { name: "Отвязать" }));
    expect(await screen.findByText("Отвязанный чертёж жгута")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Чертёж жгута" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Отвязать КД/ })).toBeNull(); // не файл КД: удалить его нельзя
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Вернуть" }));
    expect(await screen.findByRole("button", { name: "Чертёж жгута" })).toBeTruthy();
    const restore = vi.mocked(fetch).mock.calls.find(([url]) => decodeURIComponent(String(url)).endsWith("/restore"))!;
    expect(JSON.parse(String(restore[1]!.body))).toEqual({ document_id: "h1" });
  });

  it("отвязанный чертёж жгута: «Удалить» с подтверждением; у привязанного кнопки нет", async () => {
    const drawing = { id: "h1", index: "КБ1", name: "Чертёж жгута", size: 900, stored: true, url: null, uploaded_at: "2026-10-06T14:30:00", who: "Технолог", kind: "harness" as const };
    const base = vi.mocked(fetch).getMockImplementation()!;
    let kd: unknown[] = [drawing, { ...drawing, id: "h0", kind: "harness_unlinked" }];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      const method = init?.method || "GET";
      if (url === "/api/techcards/kitsets/708К.4" && method === "GET") return json({ ...card, assemblies: [{ ...card.assemblies[0], kd }] });
      if (url.endsWith("/harness/КБ1/unlinked/h0") && method === "DELETE") { kd = [drawing]; return json({ res: { deleted: 1, revisions: 2 } }); }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: /^КД КБ1: / }));
    const remove = await screen.findByRole("button", { name: "Удалить…" });
    expect(screen.getAllByRole("button", { name: "Удалить…" })).toHaveLength(1); // только у отвязанного
    fireEvent.click(remove);
    const ask = await screen.findByRole("dialog", { name: "Удалить отвязанный чертёж КБ1" });
    expect(ask).toHaveTextContent("сохранён 06.10.2026");
    fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false); // отказались
    fireEvent.click(remove);
    fireEvent.click(within(await screen.findByRole("dialog", { name: "Удалить отвязанный чертёж КБ1" })).getByRole("button", { name: "Удалить чертёж" }));
    await waitFor(() => expect(screen.queryByText("Отвязанный чертёж жгута")).toBeNull());
    expect(screen.queryByRole("button", { name: "Удалить…" })).toBeNull();
    expect(screen.getByRole("button", { name: "Чертёж жгута" })).toBeTruthy();
  });

  it("чертёж жгута: без права правки нет «Отвязать» и «Вернуть»", async () => {
    const drawing = { id: "h1", index: "КБ1", name: "Чертёж жгута", size: 900, stored: true, url: null, uploaded_at: "2026-10-06T14:30:00", who: "Технолог", kind: "harness" as const };
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4" && (init?.method || "GET") === "GET")
        return json({ ...card, assemblies: [{ ...card.assemblies[0], kd: [drawing, { ...drawing, id: "h0", kind: "harness_unlinked" }] }] });
      return base(input, init);
    });
    render(<ProjectsPage principal={viewer} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: /^КД КБ1: / }));
    expect(await screen.findByRole("button", { name: "Чертёж жгута" })).toBeTruthy();
    expect(screen.getByText("Отвязанный чертёж жгута")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Отвязать/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Вернуть" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Удалить/ })).toBeNull();
  });

  it("opens the history of the project only on the «История» tab", async () => {
    const trackCalls: string[] = [];
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/techcards/kitsets/708К.4/track") {
        trackCalls.push(url);
        return json({ project: "708К.4", entries: [
          { at: "2026-10-04T14:30:00", module: "Техкарты", kind: "Техкарта выдана", ref: "708К.4КБ1", status: "Выдана", item_index: "КБ1" },
          { at: null, module: "Отгрузка", kind: "Отправка уехала", ref: "ОТ-0001", status: "Запланирована", item_index: "" },
        ] });
      }
      return base(input, init);
    });
    window.history.replaceState({}, "", "/?section=projects&project=708К.4&tab=sostav");
    render(<ProjectsPage principal={editor} />);
    const tab = await screen.findByRole("tab", { name: "История" });
    expect(trackCalls).toHaveLength(0);
    fireEvent.click(tab);
    expect(await screen.findByText("04.10.2026 14:30")).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("Отправка уехала")).toBeTruthy();
    expect(trackCalls).toHaveLength(1);
  });

  it("pulls drawings from the folder and shows the short result", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/documents/from-folder") {
        expect(init?.method).toBe("POST");
        return json({ card, res: {
          attached: [["КБ1", "чертёж.pdf"]], already_present: 2,
          assemblies_without_files: ["КБ3"], files_unmatched: ["лишний.pdf"], failed: [],
          folder_url: "https://drive.google.com/drive/folders/root", folder_found_now: true,
        } });
      }
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Подтянуть КД из папки" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Вложено файлов: 1; уже были 2; без файлов: КБ3; не к чему привязать: лишний.pdf");
  });

  it("shows a pull error in the existing alert", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (decodeURIComponent(String(input)) === "/api/techcards/kitsets/708К.4/documents/from-folder") return json({ detail: "Нет доступа к папке" }, 422);
      return base(input, init);
    });
    render(<ProjectsPage principal={editor} />);
    await openCard();
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 708К.4" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Подтянуть КД из папки" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к папке");
  });

  it("mirrors the server batch formula and delete summary", () => {
    // Выдаём вровень (10.10.2026): «% брака» хранится, но к «На партию» не добавляется.
    expect(kitBatch("1,5", "10", "5", "м")).toBe(15);
    expect(kitBatch("1,5", "3", "5", "м")).toBe(4.5);
    expect(kitBatch("", "10", "5", "м")).toBe(0);
    // Штучное — вверх до целого (половинки штуки не бывает): 4,5 → 5; целое остаётся целым.
    expect(kitBatch("1,5", "3", "5", "шт")).toBe(5);
    expect(kitBatch("0.333", "3", "5", "шт")).toBe(1);  // 0,999 → 1
    expect(kitBatch("2", "10", "5", "шт")).toBe(20);
    expect(kitBatch("0.1", "30", "0", "шт")).toBe(3);
    expect(kitBatch("", "10", "5", "шт")).toBe(0);
    expect(deleteSummary({ project: "708К.4", deleted: 3, erp: { "Проекты": 1 }, cards: { cards: 2, revisions: 1 }, gp: { deleted: 2, kept: 1 } }))
      .toBe("Удалено строк: спецификация 3, проекты 1, техкарты 2, склад ГП 2. На складе ГП осталось с движением: 1");
    const tails = {
      fulfillment: { deleted: 12, kept: 1 }, production: { deleted: 1, kept: 0 }, requests: { deleted: 3, kept: 0 },
      journal: { deleted: 4, kept: 0 },
      freed: 0, kept: [{ section: "fulfillment", label: "ЗК-0005 · 719К.2 · КБ3", reason: "по нему уже выдано со склада" }],
      message: "Удалено: 12 запросов на комплектацию, 1 производственное задание, 3 заявки на закупку, 4 записи журнала проекта. "
        + "Осталось: 1 запрос на комплектацию — по нему уже выдано со склада (ЗК-0005 · 719К.2 · КБ3).",
    };
    // Журнал проекта (`journal.deleted`) назван в итоге сервера — вместе с хвостами, отдельной строки у него нет.
    expect(deleteSummary({ project: "719К.2", deleted: 3, erp: {}, cards: { cards: 0, revisions: 0 }, gp: { deleted: 0, kept: 0 }, journal: { deleted: 4 }, tails, tails_error: "" }))
      .toBe("Удалено строк: спецификация 3. " + tails.message);
    expect(deleteSummary({ project: "719К.2", deleted: 3, erp: {}, cards: { cards: 0, revisions: 0 }, gp: { deleted: 0, kept: 0 }, journal: { deleted: 0 }, tails: null, tails_error: "" }))
      .toBe("Удалено строк: спецификация 3");
    expect(deleteSummary({ project: "719К.2", deleted: 3, erp: {}, cards: { cards: 0, revisions: 0 }, gp: { deleted: 0, kept: 0 }, tails: null, tails_error: "Задания не удалены: сбой" }))
      .toBe("Удалено строк: спецификация 3. Задания не удалены: сбой");
    // «Удалять нечего» после «Удалено строк» не говорится; что осталось и почему — говорится.
    const nothing = "Удалять нечего: журнала, заданий, запросов на комплектацию и заявок без движения нет";
    const left = (message: string) => deleteSummary({ project: "719К.2", deleted: 3, erp: {}, cards: { cards: 0, revisions: 0 }, gp: { deleted: 0, kept: 0 }, tails: { ...tails, message }, tails_error: "" });
    expect(left(`${nothing}.`)).toBe("Удалено строк: спецификация 3");
    expect(left(`${nothing}; резерв снят по 2 строкам. Осталось: 1 задание — в работе (ПЗ-1).`)).toBe("Удалено строк: спецификация 3. Резерв снят по 2 строкам. Осталось: 1 задание — в работе (ПЗ-1).");
  });
});

describe("раскладка таблицы проектов по ширине экрана", () => {
  it("1366 остаётся прежней, шире — ступени 1500 / 1900 / 2200", async () => {
    const { projectsLayout } = await import("./ProjectsTable");
    expect([1366, 1499, 1500, 1899, 1900, 2199, 2200, 2560].map(projectsLayout))
      .toEqual(["narrow", "narrow", "wide", "wide", "wider", "wider", "huge", "huge"]);
  });

  it("стили ступеней снимают 140 px и две строки только от 1500 px", async () => {
    // @ts-ignore — типы node в проекте не подключены (как в stylesheetClasses.test.ts)
    const { readFileSync } = await import("node:fs");
    const cwd = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
    const css = readFileSync(`${cwd}/src/projectsList.css`, "utf8") as string;
    expect(css).toMatch(/\.projects-table \.grid td\.text \{[^}]*max-width: 140px/);
    expect(css).toMatch(/\.projects-wide \.grid td\.text[^{]*\{ max-width: none; \}/);
    expect(css).toMatch(/\.projects-wider \.projects-blocker[^{]*\{ flex-wrap: nowrap/);
  });
});
