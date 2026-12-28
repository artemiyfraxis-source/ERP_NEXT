import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectNowTab } from "./ProjectNowTab";
import { kitsetsApi, type KitsetAssembly, type KitsetCard } from "./api";
import type { ProjectNow, ProjectNowKb } from "./projectsApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const kb = (over: Record<string, unknown> = {}) => ({
  index: "КБ2", name: "Жгут питания блока Molex 12P", run: "40", kit: "набрана", kit_request: "REQ.26.0000004",
  in_work: "0", task_id: "t2", tasks: 1, defects: 1, accepted: "40", waiting_pack: "5", packed: "15", sent: "20", ...over,
});

const now = (over: Partial<ProjectNow> = {}): ProjectNow => ({
  project: "614К.1", customer: "ООО «Стойка-Про»", deadline: "2027-01-02", work_days_left: 16, burning: false, next_step: "Изготовить 100 шт", next_place: "shop", ordered: "140", made: "40", shipped: "20",
  blocker_text: "", kit_eta: "2026-12-29", terminal: false, rights: { work: true, quality: true, shipping: true, kitting: true },
  kbs: [kb({ index: "КБ1", name: "Жгут питания стойки", run: "100", in_work: "100", task_id: "t1", defects: 0, accepted: "0", waiting_pack: "0", packed: "0", sent: "0" }), kb()],
  ...over,
});

const assemblyOf = (row: ProjectNowKb, patch: Partial<KitsetAssembly> = {}): KitsetAssembly => ({
  index: row.index, name: row.name, run: row.run, item: row.index, stage: { index: row.index, status: "В работе", manual: false, tc: true, kit: true, review: null },
  techcard: null, kd: [], components: [], ...patch,
});
const cardOf = (value: ProjectNow | null, patch: Partial<KitsetCard> = {}): KitsetCard => ({
  project: "614К.1", customer: "ООО «Стойка-Про»", calc_source: "", updated_at: "", updated_by: "", version: 3, status: "В работе", blocker: "",
  stages: ["Новый", "В работе", "Готово", "Отгружено"], review_values: ["не проверена", "проверена", "с погрешностями"],
  assemblies: (value?.kbs ?? []).map((row) => assemblyOf(row)), ...patch,
});
type TabProps = Parameters<typeof ProjectNowTab>[0];
const tab = (value: ProjectNow | null, patch: Partial<TabProps> = {}) => <ProjectNowTab card={cardOf(value)} now={value} canEdit={false} canGen={false} canManage permitPacking={vi.fn()} closeProject={vi.fn()} refreshKey={0}
  reload={vi.fn(async () => undefined)} setNote={vi.fn()} setError={vi.fn()} setWarning={vi.fn()} openGen={vi.fn()} openTc={vi.fn()} openDrawing={vi.fn()} {...patch} />;

const shipment = (id: string, status: string, picked: string, extra: Record<string, unknown> = {}) => ({
  id, number: `ОТГ-${id}`, version: 1, created_at: "2026-12-01T10:00:00", status, customer: "ООО «Стойка-Про»", receiver: "", shipping_point: "",
  contact: "", phone: "", terms: null, carrier: "СДЭК", deadline: null, upd_type: "ЭДО", upd_number: "", upd_date: null, upd_url: "", pl_number: `PL614К.1-${id}`,
  dn_number: "", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [],
  lines: [{ id: `l${id}`, good_id: "g2", project: "614К.1", item_index: "КБ2", article: "", name: "Жгут", requested: picked, picked, shortage: "0", unit: "шт", grn: null }],
  inherited: [], missing_data: [], missing_ship: [], ...extra,
});

describe("ProjectNowTab", () => {
  afterEach(() => { vi.useRealTimers(); });
  beforeEach(() => {
    vi.restoreAllMocks();
    // Доска показывает отгруженное за 30 дней: «сегодня» тестов — постоянное, иначе отправка 08.12 с 08.01 пропадёт из таблицы.
    vi.useFakeTimers({ now: new Date("2026-12-27T10:00:00Z"), toFake: ["Date"] });
    window.history.replaceState({}, "", "/?section=projects&project=614К.1");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/shipping/intake") return json({ rows: [] });
      if (url.startsWith("/api/shipping/shipments")) return json({ shipments: [shipment("1", "Отгружена", "20", { shipped_at: "2026-12-08", track_number: "СДЭК-1048822031", upd_number: "УПД-0614/1" }), shipment("2", "Упакована", "15")] });
      if (url.startsWith("/api/shipping/project-addressees")) return json({ addressees: [] });
      return json({});
    }));
  });

  it("shows a row per КБ with numbers that lead where they come from", async () => {
    render(tab(now()));
    const table = screen.getByRole("table", { name: "Где сейчас по КБ" });
    const row = within(table).getByText("КБ2").closest("tr")!;
    expect(row).toHaveTextContent("набрана");
    fireEvent.click(within(row).getByRole("button", { name: "1" }));
    expect(window.location.search).toBe(`?section=quality&project=${encodeURIComponent("614К.1")}`);
    const first = within(table).getByText("КБ1").closest("tr")!;
    fireEvent.click(within(first).getByRole("button", { name: "100" }));
    expect(window.location.search).toBe("?section=production&task=t1");
    // «Отгружено» КБ2 — одна отправка: ссылка ведёт прямо в её окно на доске.
    await screen.findByText("PL614К.1-1");
    fireEvent.click(within(row).getByRole("button", { name: "20" }));
    expect(window.location.search).toBe("?section=intake&shipment=1");
    // Ноль — не ссылка.
    expect(within(first).queryByRole("button", { name: "0" })).toBeNull();
    // «На ГП» — доска приёмки, суженная до проекта.
    fireEvent.click(within(row).getByRole("button", { name: "40" }));
    expect(window.location.search).toBe(`?section=intake&q=${encodeURIComponent("614К.1")}`);
  });

  it("says a kit with a closed remainder is not issued, with the board's word", () => {
    render(tab(now({ kbs: [kb({ kit: "остаток закрыт", kit_note: "Комплект выдан не полностью — остаток закрыт" })] })));
    const chip = screen.getByText("остаток закрыт");
    expect(chip.closest("[title]")?.getAttribute("title")).toBe("Комплект выдан не полностью — остаток закрыт · Заявка REQ.26.0000004");
  });

  it("lets a manual «КБ набрана» win in the row and keeps the closed remainder in the tooltip", () => {
    render(tab(now({ kbs: [kb({ kit: "набрана · отмечено вручную", kit_note: "Комплект выдан не полностью — остаток закрыт" })] })));
    const chip = screen.getByText("набрана · отмечено вручную");
    expect(chip.closest("[title]")?.getAttribute("title")).toBe("Комплект выдан не полностью — остаток закрыт · Заявка REQ.26.0000004");
  });

  it("lists the project's shipments with track and УПД", async () => {
    render(tab(now()));
    const block = await screen.findByRole("region", { name: "Отгрузки проекта" });
    const sent = (await within(block).findByText("PL614К.1-1")).closest("tr")!;
    expect(sent).toHaveTextContent("08.12.2026");
    expect(sent).toHaveTextContent("СДЭК-1048822031");
    expect(sent).toHaveTextContent("№ УПД-0614/1");
    expect(within(block).getByText("PL614К.1-2").closest("tr")).toHaveTextContent("Упаковано");
  });

  it("names the stage of a shipment as the board does: word, colour, the record status in the hint", async () => {
    const answer = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => String(input).startsWith("/api/shipping/shipments") ? json({ shipments: [
      shipment("1", "Новая", "0"), shipment("2", "Упакована", "5"), shipment("3", "Собрана", "5", { ready_to_ship: true }), shipment("4", "Закрыта", "5", { shipped_at: "2026-12-08" }),
    ] }) : answer(input, init));
    render(tab(now()));
    const block = within(await screen.findByRole("region", { name: "Отгрузки проекта" }));
    await block.findByText("PL614К.1-1");
    expect(block.getByRole("columnheader", { name: "Этап" })).toBeInTheDocument();
    const chip = (id: string) => { const found = block.getByText(`PL614К.1-${id}`).closest("tr")!.querySelector(".status-chip")!; return [found.textContent, found.getAttribute("data-tone")]; };
    expect(["1", "2", "3", "4"].map(chip)).toEqual([["Не набрано", "neutral"], ["Упаковано", "info"], ["На отгрузку", "info"], ["Отгружено", "success"]]);
    expect(block.getByText("Отгружено")).toHaveAttribute("title", "Статус «Закрыта»: уехала, документы на месте");
  });

  it("hides the columns of sections the reader cannot open and says so", () => {
    const limited = now({
      rights: { work: false, quality: false, shipping: false, kitting: true },
      kbs: [kb({ in_work: null, task_id: null, defects: null, accepted: null, waiting_pack: null, packed: null, sent: null })],
    });
    render(tab(limited, { canManage: false }));
    const table = screen.getByRole("table", { name: "Где сейчас по КБ" });
    expect(within(table).queryByRole("columnheader", { name: "Брак" })).toBeNull();
    expect(within(table).queryByRole("columnheader", { name: "Отгружено" })).toBeNull();
    expect(within(table).getByRole("columnheader", { name: "Комплектация" })).toBeTruthy();
    expect(screen.getByText(/«ОТК», «Приёмка с производства» вам не открыты/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Отгрузки проекта" })).toBeNull();
    // Ничего из закрытых разделов не читается; вопросы по КБ партнёра — часть самой карточки.
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url)).filter((url) => !url.endsWith("/partner-questions"))).toEqual([]);
  });

  it("one row answers «где КБ и что дальше»: stage, manual quantities next to task runs, techcard and actions (PRJ-11)", () => {
    const value = now({ kbs: [kb({ index: "КБ1", in_work: "10", task_id: null, tasks: 0, accepted: "0", waiting_pack: "0", packed: "0", sent: "0" })] });
    const [setNote, openTc] = [vi.fn(), vi.fn()];
    const assemblies = [assemblyOf(value.kbs[0], {
      stage: { index: "КБ1", status: "В работе", manual: true, tc: true, kit: true, review: { value: "проверена", text: "", who: "" }, progress: { run: 40, counts: { started: 10, done: 4, qc: null, passed: null }, warnings: [] } },
      techcard: { card_id: "t", status: "Выдана", issued: true, stages: 3, revision: 2 },
    })];
    render(tab(value, { canEdit: true, canGen: true, card: cardOf(value, { assemblies }), setNote, openTc }));
    const row = within(screen.getByRole("table", { name: "Где сейчас по КБ" })).getByText("КБ1").closest("tr")!;
    expect(within(row).getByLabelText("Этап КБ1")).toHaveDisplayValue("В работе");
    expect(row).toHaveTextContent("вручную");
    expect(row).toHaveTextContent("начато 10 · готово 4");
    fireEvent.click(within(row).getByRole("button", { name: "ТК КБ1: проверена" }));
    expect(openTc).toHaveBeenCalledWith("КБ1");
    // Число внесено вручную, задания цеха нет — оно ведёт туда, где его правят.
    vi.spyOn(kitsetsApi, "kbProgress").mockResolvedValue({ project: "614К.1", kb: "КБ1", run: 40, sequence: 1, counts: { started: 10, done: 4, qc: null, passed: null }, warnings: [], unavailable: "" });
    fireEvent.click(within(row).getByRole("button", { name: "10" }));
    expect(screen.getByRole("dialog", { name: "Количества КБ" })).toBeTruthy();
  });

  it("marks the techcard check from «⋯»; Esc closes the menu and gives the focus back", async () => {
    const value = now({ kbs: [kb({ index: "КБ1" })] });
    const assemblies = [assemblyOf(value.kbs[0], { techcard: { card_id: "t", status: "Выдана", issued: true, stages: 3, revision: 2 } })];
    const mark = vi.spyOn(kitsetsApi, "mark").mockResolvedValue({ msg: "" });
    const [setNote, reload] = [vi.fn(), vi.fn(async () => undefined)];
    render(tab(value, { canEdit: true, card: cardOf(value, { assemblies }), setNote, reload }));
    const dots = screen.getByRole("button", { name: "Действия с КБ1" });
    fireEvent.click(dots);
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Открыть ТК", "Проверка ТК: проверена", "Проверка ТК: с погрешностями…",
      "Количества…", "Изменить тираж…", "Файлы и чертёж КД…", "Снять с заказа…"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(dots).toHaveFocus();
    fireEvent.click(dots);
    fireEvent.click(screen.getByRole("menuitem", { name: "Проверка ТК: проверена" }));
    await waitFor(() => expect(setNote).toHaveBeenCalledWith("КБ1: ТК проверена"));
    expect(mark).toHaveBeenCalledWith("614К.1", { kb: "КБ1", kind: "tcReview", value: "проверена", text: "" });
    expect(reload).toHaveBeenCalled();
  });

  const shippedAll = { next_step: "Закрыть проект", next_place: "close", ordered: "70", made: "70", shipped: "70", over_shipped: "230", kbs: [kb({ index: "КБ1", run: "70", accepted: "300", waiting_pack: "0", packed: "0", sent: "300" })] };

  it("a fully shipped project says so; the button is the card's main one, not a second here (PRJ-15)", () => {
    render(tab(now(shippedAll), { canEdit: true }));
    expect(screen.getByText(/Весь тираж отгружен/).parentElement).toHaveTextContent("70 из 70 шт. Сверх тиража уехало 230 шт.");
    expect(screen.getByTitle("Отгружено больше тиража на 230 шт")).toHaveTextContent("+230");
    expect(screen.queryByRole("button", { name: /Закрыть проект/ })).toBeNull();
  });

  it("a remainder is the person's choice, closed here; a viewer sees the words without the button; other steps show no notice", () => {
    const closeProject = vi.fn();
    const rest = now({ ...shippedAll, next_step: "Остаток 10: доделать или закрыть", ordered: "90", made: "80", shipped: "80", over_shipped: "0" });
    render(tab(rest, { canEdit: true, closeProject }));
    expect(screen.getByText(/Всё сделанное отгружено/).parentElement).toHaveTextContent("80 из 90 шт. Остаток 10 шт: доделать или закрыть проект.");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть проект…" }));
    expect(closeProject).toHaveBeenCalled();
    cleanup();
    render(tab(rest));
    expect(screen.getByText("Закрывает менеджер проекта.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Закрыть проект…" })).toBeNull();
    cleanup();
    render(tab(now({ next_step: "Отправить на комплектацию", next_place: "send", ordered: "80", made: "40", shipped: "40" }), { canEdit: true }));
    expect(screen.queryByText(/отгружен/)).toBeNull();
  });

  it("«КД» says what is there: the count opens the window, «＋» or «Добавить КД» picks a file at once", async () => {
    const value = now({ kbs: [kb({ index: "КБ1" }), kb({ index: "КБ2" })] });
    const assemblies = [assemblyOf(value.kbs[0], { kd: [{ id: "d1", name: "КБ1 — чертёж.pdf", kind: "drawing", stored: true, url: "" }] as never }), assemblyOf(value.kbs[1])];
    const add = vi.spyOn(kitsetsApi, "addDocument").mockResolvedValue({ res: { name: "a.pdf" } } as never);
    const [setNote, reload] = [vi.fn(), vi.fn(async () => undefined)];
    render(tab(value, { canEdit: true, card: cardOf(value, { assemblies }), setNote, reload }));
    expect(screen.getByRole("button", { name: /^КД КБ1: 1\sфайл$/ })).toHaveTextContent(/^1\sфайл$/);
    expect(screen.getByRole("button", { name: "Добавить файл КД КБ1" })).toBeInTheDocument();
    const picker = screen.getByTestId("kd-file");
    const click = vi.spyOn(picker, "click").mockImplementation(() => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Добавить КД КБ2" }));
    expect(click).toHaveBeenCalled();
    fireEvent.change(picker, { target: { files: [new File(["x"], "a.pdf", { type: "application/pdf" })] } });
    await waitFor(() => expect(add).toHaveBeenCalledWith("614К.1", expect.objectContaining({ index: "КБ2", file_name: "a.pdf" })));
    await waitFor(() => expect(setNote).toHaveBeenCalledWith("КБ2: КД приложена — a.pdf"));
    cleanup();
    render(tab(value, { card: cardOf(value, { assemblies }) }));  // читатель: «нет» — просто слово
    expect(screen.queryByRole("button", { name: /КД КБ2/ })).toBeNull();
    expect(screen.getAllByText("нет").length).toBeGreaterThan(0);
  });

  it("goods that may not be packed are named once, with one button for the project", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => json(String(input) === "/api/shipping/intake"
      ? { rows: ["КБ1", "КБ2"].map((index) => ({ project: "614К.1", customer: "ООО «Стойка-Про»", deadline: null, item_index: index, name: "Жгут", unit: "шт", stage: "В работе", project_stage: "В работе", needed: "40", launched: "40",
        delivered: "0", accepted: "5", packed: "0", sent: "0", remaining: "0", good_id: index, good_version: 1, grn: null, location: "", tasks: [] })) } : {})));
    const permitPacking = vi.fn();
    render(tab(now({ kbs: [kb({ index: "КБ1", waiting_pack: "5" }), kb({ index: "КБ2", waiting_pack: "5" })] }), { permitPacking }));
    const buttons = await screen.findAllByRole("button", { name: "Разрешить упаковку…" });
    expect(buttons).toHaveLength(1);
    expect(screen.getByText(/Упаковка не разрешена/).parentElement).toHaveTextContent("КБ1, КБ2 — 10 шт на складе ГП.");
    fireEvent.click(buttons[0]);
    expect(permitPacking).toHaveBeenCalled();
  });

  it("stands without the numbers: they are still read, failed or came from an older server", () => {
    const { rerender } = render(tab(null, { canEdit: true, card: cardOf(now()) }));
    const table = () => screen.getByRole("table", { name: "Где сейчас по КБ" });
    expect(within(table()).getByLabelText("Этап КБ2")).toBeTruthy();
    expect(within(table()).queryByRole("columnheader", { name: "Отгружено" })).toBeNull();
    // Ответ без прав, строк КБ и новых полей.
    rerender(tab({ project: "614К.1", customer: "", next_step: "", next_place: "" } as unknown as ProjectNow, { canEdit: true, card: cardOf(now()) }));
    expect(within(table()).getByLabelText("Этап КБ2")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/undefined|NaN|null/);
  });
});
