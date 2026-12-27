import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import cases from "./projectNextStep.cases.json";
import { ApiError, kitsetsApi, techcardsApi, type KitsetAssembly, type KitsetCard, type Principal, type ProjectTechcard } from "./api";
import { KitsetCardView } from "./ProjectCardView";
import { projectNowApi } from "./projectsApi";

// Тяжёлые куски заменены заглушками: проверяется проводка карточки, а не сами генератор и спецификация.
vi.mock("./ProjectEtk", () => ({
  EtkSheet: () => null,
  useCardSetupUnits: () => [],
  useTechcard: () => ({ card: null, setCard: () => undefined, error: "" }),
  pendingTechcard: (project: string, index: string) => ({ id: `pending:${project}:${index}`, project, item_index: index }),
  GeneratorPane: ({ card, ensureCard }: { card: { id: string }; ensureCard: () => Promise<{ id: string }> }) =>
    <button type="button" onClick={() => void ensureCard()}>первое действие {card.id}</button>,
}));
vi.mock("./ProjectSpecTab", () => ({
  SpecTab: ({ reload }: { reload: () => Promise<void> }) => <button type="button" onClick={() => void reload()}>фоновое сохранение</button>,
  IssueKitWindow: ({ done }: { done: (text: string, reserveError: string) => void }) => <button type="button" onClick={() => done("Заявок создано: 1", "")}>Отправить: КБ1</button>,
}));
vi.mock("./ProjectTrack", () => ({ ProjectTrack: ({ version }: { version: string }) => <output>история {version}</output>, journalText: () => "" }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: { tcgen: "edit", projects: "edit" } } as unknown as Principal;
const assembly = { index: "КБ1", name: "Жгут", run: 5, components: [], kd: [], techcard: null, stage: null } as unknown as KitsetAssembly;
const card = { project: "713К.4", customer: "", calc_source: "", updated_at: "", updated_by: "", version: 1, status: "Новый", blocker: "",
  stages: ["Новый"], review_values: [], assemblies: [assembly] } as KitsetCard;
const now = { project: "713К.4", terminal: "", kbs: [], shipments: [], deadline: null } as never;

beforeEach(() => {
  window.history.replaceState({}, "", "/");
  vi.spyOn(kitsetsApi, "get").mockResolvedValue(card);
  vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ assemblies: [{ index: "КБ1", request: null, has_items: true, nothing_to_pick: false }] } as never);
  vi.spyOn(projectNowApi, "now").mockResolvedValue(now);
});

describe("KitsetCardView", () => {
  it("opening «Генератор» creates no techcard; the first real action does, once (PRJ-04)", async () => {
    const open = vi.spyOn(kitsetsApi, "openTechcard").mockResolvedValue({ card_id: "c1" });
    vi.spyOn(techcardsApi, "get").mockResolvedValue({ id: "c1" } as ProjectTechcard);
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Генератор" }));
    const action = await screen.findByRole("button", { name: /первое действие pending:713К\.4:КБ1/ });
    expect(open).not.toHaveBeenCalled();
    fireEvent.click(action);
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    expect(open).toHaveBeenCalledWith("713К.4", "КБ1");
  });

  it("after sending to kitting «Где сейчас» is read again without F5 (PRJ-05)", async () => {
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("button", { name: "Отправить на комплектацию" }));
    await waitFor(() => expect(projectNowApi.now).toHaveBeenCalledTimes(1));
    const before = vi.mocked(kitsetsApi.get).mock.calls.length;
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
    await waitFor(() => expect(projectNowApi.now).toHaveBeenCalledTimes(2));
    expect(vi.mocked(kitsetsApi.get).mock.calls.length).toBe(before + 1);
  });

  it("состояние отправки не прочиталось или все КБ отправлены: «Отправить на комплектацию…» остаётся в «Ещё ▾»", async () => {
    for (const answer of [async () => { throw new Error("нет связи"); }, async () => ({ assemblies: [{ index: "КБ1", request: { id: "r", no: "REQ-1", status: "Новая" }, has_items: true }] })]) {
      vi.spyOn(kitsetsApi, "issueState").mockImplementation(answer as never);
      const view = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
      await waitFor(() => expect(kitsetsApi.issueState).toHaveBeenCalled());
      expect(screen.queryByRole("button", { name: "Отправить на комплектацию" })).toBeNull();
      fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 713К.4" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Отправить на комплектацию…" }));
      expect(await screen.findByRole("button", { name: "Отправить: КБ1" })).toBeInTheDocument();  // окно открылось — о сбое скажет оно
      view.unmount();
    }
  });

  it("«Ещё ▾» focuses the first item on open and moves with the arrows (PRJ-25)", async () => {
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 713К.4" }));
    const items = screen.getAllByRole("menuitem");
    expect(items.length).toBeGreaterThan(1);
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0], { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1], { key: "End" });
    expect(document.activeElement).toBe(items[items.length - 1]);
    fireEvent.keyDown(items[items.length - 1], { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  /** Отказ сервера: слово в слово то, что карточка получила заранее в `delete_refusal`. */
  const REFUSAL = "У проекта 713К.4 есть выданные ЭТК: 2 (КБ1, КБ2) и выпуски ТД: 3, их хранят 5 лет — удалить нельзя. Вместо удаления проект закрывают: "
    + "этап ▾ → «Отгружено», если заказ выполнен, или «Отменён» — он уходит в «Закрытые».";
  const held: KitsetCard = { ...card, delete_holds: ["выданные ЭТК (2)", "выпуски ТД (3)"], delete_refusal: REFUSAL };
  const openMenu = async () => fireEvent.click(await screen.findByRole("button", { name: "Ещё действия с проектом 713К.4" }));

  it("a project with issued ЭТК offers no delete: the menu row names what holds it, the window says it in the server's words", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(held);
    const remove = vi.spyOn(kitsetsApi, "remove");
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await openMenu();
    expect(screen.queryByRole("menuitem", { name: /Удалить проект/ })).toBeNull();
    const row = screen.getAllByRole("menuitem").at(-1)!;
    expect(row.textContent).toBe("Удалить нельзя — держит: выданные ЭТК (2), выпуски ТД (3)");
    fireEvent.click(row);
    const dialog = await screen.findByRole("dialog", { name: "Проект 713К.4 удалить нельзя" });
    expect(within(dialog).getByText(REFUSAL)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Удалить/ })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(remove).not.toHaveBeenCalled();
  });

  it("whoever only views the project sees neither the delete nor what holds it", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue({ ...held, calc_source: "https://docs.google.com/spreadsheets/d/x/edit" });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit={false} canRequest={false} />);
    await openMenu();
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Открыть расчёт"]);
  });

  it("an answer without the new fields (old server) offers the delete as before; issued meanwhile — the refusal as is, then the reason in the menu", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValueOnce(card).mockResolvedValue(held);
    const remove = vi.spyOn(kitsetsApi, "remove").mockRejectedValue(new ApiError(REFUSAL, 409, REFUSAL));
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Удалить проект…" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Удалить проект 713К.4" })).getByRole("button", { name: "Удалить проект 713К.4" }));
    const refused = await screen.findByRole("dialog", { name: "Проект 713К.4 не удалён" });
    expect(within(refused).getByRole("alert").textContent).toBe(REFUSAL);
    expect(within(refused).queryByText("Уйдёт")).toBeNull();
    expect(within(refused).queryByRole("button", { name: /Удалить/ })).toBeNull();
    fireEvent.click(within(refused).getByRole("button", { name: "Закрыть окно" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(remove).toHaveBeenCalledTimes(1);
    await openMenu();
    expect(await screen.findByRole("menuitem", { name: "Удалить нельзя — держит: выданные ЭТК (2), выпуски ТД (3)" })).toBeInTheDocument();
  });

  it("a failure that is not a refusal keeps the delete window and its button for another try", async () => {
    vi.spyOn(kitsetsApi, "remove").mockRejectedValue(new ApiError("Сервер не ответил", 502, "Сервер не ответил"));
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Удалить проект…" }));
    const dialog = screen.getByRole("dialog", { name: "Удалить проект 713К.4" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Удалить проект 713К.4" }));
    expect((await within(dialog).findByRole("alert")).textContent).toBe("Сервер не ответил");
    expect(within(dialog).getByRole("button", { name: "Удалить проект 713К.4" })).toBeEnabled();
  });

  const forty = (patch: (n: number) => Partial<KitsetAssembly> = () => ({})): KitsetCard => ({ ...card,
    stages: ["Новый", "ТК готова", "КБ набрана", "В работе"],
    assemblies: Array.from({ length: 40 }, (_, i) => ({ ...assembly, index: `КБ${i + 1}`, name: `Жгут ${i + 1}`,
      techcard: { card_id: `c${i + 1}`, stages: 3, issued: true, revision: 1 }, ...patch(i + 1) })) as unknown as KitsetCard["assemblies"] });

  it("40 КБ with techcards give one «ТК» tab; the picker switches the КБ and the address follows (PRJ-18)", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(forty());
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    const tc = await screen.findByRole("tab", { name: "ТК" });
    expect(Array.from(document.querySelectorAll(".kit-card > .seg-tabs > button")).map((tab) => tab.textContent)).toEqual(["Где сейчас", "Спецификация", "Снабжение", "Генератор", "ТК", "История"]);
    fireEvent.click(tc);
    const picker = await screen.findByRole("combobox", { name: "КБ для вкладки «ТК»" });
    expect(picker).toHaveValue("КБ1");
    expect(picker.querySelectorAll("option")).toHaveLength(40);
    fireEvent.change(picker, { target: { value: "КБ7" } });
    expect(screen.getByRole("combobox", { name: "КБ для вкладки «ТК»" })).toHaveValue("КБ7");
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("tc:7".replace("7", "КБ7"));
    expect(screen.getByRole("tab", { name: "ТК" })).toHaveAttribute("aria-selected", "true");
  });

  it("an old link tab=tc:КБ5 opens КБ5 in the single «ТК» tab (PRJ-18)", async () => {
    window.history.replaceState({}, "", "/?section=projects&project=713К.4&tab=" + encodeURIComponent("tc:КБ5"));
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(forty());
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    expect(await screen.findByRole("combobox", { name: "КБ для вкладки «ТК»" })).toHaveValue("КБ5");
    expect(screen.getByRole("tab", { name: "ТК" })).toHaveAttribute("aria-selected", "true");
    window.history.replaceState({}, "", "/");
  });

  it("all КБ already «КБ набрана»: «Отправить на комплектацию» is not the main button, only in «Ещё ▾»", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue({ ...forty(), kit_picked: true });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await screen.findByRole("tab", { name: "ТК" });
    await waitFor(() => expect(kitsetsApi.issueState).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Отправить на комплектацию" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Ещё действия с проектом 713К.4" }));
    expect(await screen.findByRole("menuitem", { name: "Отправить на комплектацию…" })).toBeInTheDocument();
  });

  it("«Генератор»: 8 КБ или меньше — кнопки, больше — выбор списком; снятая с заказа видна, но не выбирается", async () => {
    const few = { ...card, assemblies: ["КБ1", "КБ2"].map((index) => ({ ...assembly, index })) } as unknown as KitsetCard;
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(few);
    const { unmount } = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Генератор" }));
    expect(await screen.findByRole("tab", { name: "КБ2" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "КБ для вкладки «Генератор»" })).toBeNull();
    unmount();
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(forty((n) => (n === 3 ? { excluded: { who: "A", at: "2026-12-01T10:00:00", reason: "x" } } : { techcard: null })));
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Генератор" }));
    const picker = await screen.findByRole("combobox", { name: "КБ для вкладки «Генератор»" });
    expect(screen.queryByRole("tab", { name: "КБ2" })).toBeNull();
    expect(screen.getByRole("option", { name: /КБ3 .*снята с заказа/ })).toBeDisabled();
    fireEvent.change(picker, { target: { value: "КБ9" } });
    expect(await screen.findByRole("button", { name: /первое действие pending:713К\.4:КБ9/ })).toBeInTheDocument();
  });

  // Настоящая лестница сервера (`production/plan.py` KIT_STAGES): «КБ набрана» — отметка, а не этап (PRJ-02).
  const STAGES = ["Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено"];
  const kb = (index: string, status: string, kit: boolean) => ({ ...assembly, index, stage: { index, status, manual: false, tc: true, kit, review: null } }) as unknown as KitsetAssembly;
  const withKbs = (kbs: KitsetAssembly[], patch: Partial<KitsetCard> = {}): KitsetCard => ({ ...card, stages: STAGES, terminals: ["Отменён"], kit_picked: false, assemblies: kbs, ...patch });
  const unsent = (...indexes: string[]) => vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "713К.4", assemblies: indexes.map((index) => ({ index, name: "", has_items: true, request: null })) });
  const at = (patch: object) => vi.spyOn(projectNowApi, "now").mockResolvedValue({ project: "713К.4", terminal: false, kbs: [], deadline: null, ordered: "10", made: "0", shipped: "0", next_step: "", next_place: "", ...patch } as never);
  const SEND = "Отправить на комплектацию";
  const steps = cases as Array<Omit<(typeof cases)[number], "steps"> & { steps: Array<[string, string]> }>;
  const mainButton = async (value: KitsetCard, now: object = {}) => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(value); at(now);
    const view = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await waitFor(() => expect(kitsetsApi.issueState).toHaveBeenCalled());
    await screen.findByRole("table", { name: "Где сейчас по КБ" });
    await new Promise((done) => setTimeout(done, 0));
    const label = view.container.querySelector(".kit-head-end > .primary")?.textContent ?? "";
    view.unmount(); vi.mocked(kitsetsApi.issueState).mockClear();
    return label;
  };

  it("главная кнопка: не отправлено, часть набрана, «КБ набрана», сделано, отгружено, отменён (PRJ-02)", async () => {
    unsent("КБ1", "КБ2");
    expect(await mainButton(withKbs([kb("КБ1", "Новый", false), kb("КБ2", "Новый", false)]))).toBe(SEND);
    expect(await mainButton(withKbs([kb("КБ1", "В работе", true), kb("КБ2", "Новый", false)]))).toBe(SEND);  // КБ2 ещё не набрана; окно перечислит обе
    vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "713К.4", assemblies: [
      { index: "КБ1", name: "", has_items: true, request: null }, { index: "КБ2", name: "", has_items: true, request: null }, { index: "КБ3", name: "", has_items: true, request: { id: "r", no: "REQ-3", status: "Новая" } }] });
    // Число — как в окне: и КБ1, отмеченная набранной без заявки.
    expect(await mainButton(withKbs([kb("КБ1", "В работе", true), kb("КБ2", "Новый", false), kb("КБ3", "Новый", false)]))).toBe(`${SEND} · 2 КБ`);
    unsent("КБ1", "КБ2");
    expect(await mainButton(withKbs([kb("КБ1", "В работе", true), kb("КБ2", "Новый", true)]))).toBe("");
    expect(await mainButton(withKbs([kb("КБ1", "Новый", false), kb("КБ2", "Новый", false)], { kit_picked: true }))).toBe("");  // отметка проекта вручную
    expect(await mainButton(withKbs([kb("КБ1", "В работе", true), { ...kb("КБ2", "Новый", false), excluded: { who: "А", at: "", reason: "x" } }]))).toBe("");  // КБ2 снята с заказа
    expect(await mainButton(withKbs([kb("КБ1", "Готово", true), kb("КБ2", "Готово", true)]))).toBe("");
    expect(await mainButton(withKbs([kb("КБ1", "Новый", false)]), { made: "10", shipped: "10" })).toBe("");  // всё принято на склад ГП
    expect(await mainButton(withKbs([kb("КБ1", "Новый", false)], { status: "Отменён" }), { terminal: true })).toBe("");
    // Ответ без `stage.kit` и без отметки проекта (прежний сервер): кнопка остаётся.
    expect(await mainButton({ ...card, stages: STAGES })).toBe(SEND);
  });

  /** Кнопки шапки человека со всеми правами на ответ `now` случая: главная и простые рядом с ней. */
  const everyRight = { ...principal, permissions: { ...principal.permissions, shipping: "edit" } } as Principal;
  const buttonsOf = async (item: (typeof steps)[number], who: Principal = everyRight, canEdit = true) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
    vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "713К.4", assemblies: [{ index: item.kbs?.at(-1)?.index ?? "КБ1", name: "", has_items: true, request: item.to_send ? null : { id: "r", no: "REQ-1", status: "Новая" } }] });
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs((item.kbs ?? [{ index: "КБ1", excluded: false }]).map((own) => ({ ...kb(own.index, item.stage, item.kit_picked), ...(own.excluded ? { excluded: { who: "А", at: "", reason: "x" } } : {}) })), { status: item.stage, kit_picked: item.kit_picked, review_values: [] }));
    at({ ordered: item.ordered, made: item.made, shipped: item.shipped, terminal: item.stage === "Отменён", kbs: [{ index: "КБ1", waiting_pack: String(item.shelf) }],
      next_step: item.steps.map(([step]) => step).join(" · "), next_place: item.steps[0]?.[1] ?? "", next_steps: item.steps.map(([step, place]) => ({ step, place })) });
    const view = render(<KitsetCardView project="713К.4" principal={who} canEdit={canEdit} canRequest={false} />);
    await screen.findByLabelText("Факты проекта");
    await waitFor(() => expect(canEdit ? kitsetsApi.issueState : projectNowApi.now).toHaveBeenCalled());
    await new Promise((done) => setTimeout(done, 0));
    const plain = (button: Element) => button.textContent!.replace(/ · \d+ КБ$/, "");
    const result = { main: [...view.container.querySelectorAll(".kit-head-end > .primary")].map(plain).join(), second: [...view.container.querySelectorAll(".kit-head-end > .secondary")].map(plain),
      next: view.container.querySelector(".pf-wrap .pf-value")!.textContent };
    view.unmount();
    return result;
  };

  // Та же таблица, что проверяет `project_now.next_actions` на сервере: слова кнопки и «Дальше» расходиться не могут.
  it.each(steps)("кнопки шага: $name", async (item) => {
    const { main, second, next } = await buttonsOf(item);
    expect({ main, second }).toEqual({ main: item.main, second: item.second });
    expect(next).toBe(item.steps.map(([step]) => step).join(" · ") || "—");
  });

  it("главная кнопка — первый шаг, который человек может сделать: технолог без правки проектов выпускает ТК, у менеджера без генератора ТК нет", async () => {
    const both = steps.find((item) => item.name === "новый: не отправлен и без ТК")!;
    const only = (permissions: object) => ({ ...principal, roles: ["staff"], access_level: "staff", permissions }) as unknown as Principal;
    expect(await buttonsOf(both, only({ projects: "view", tcgen: "edit" }), false)).toMatchObject({ main: "Выпустить ТК", second: [] });
    expect(await buttonsOf(both, only({ projects: "edit" }))).toMatchObject({ main: "Отправить на комплектацию", second: [], next: "Отправить на комплектацию · Выпустить ТК" });
  });

  it("«Закрыть проект» открывает окно этапа «Отгружено»; само ничего не закрывается (PRJ-15)", async () => {
    unsent();
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs([kb("КБ1", "Готово", true)], { status: "Готово", kit_picked: true }));
    at({ ordered: "70", made: "70", shipped: "70", next_step: "Закрыть проект", next_place: "close" });
    const preview = vi.spyOn(kitsetsApi, "stagePreview").mockResolvedValue({ value: "Отгружено", kb: "", direction: "forward", reason_required: false, error: "", kbs: [], warnings: [], leaves: [], close: [], keep: [], preview_token: "tok" } as never);
    const set = vi.spyOn(kitsetsApi, "setStatus").mockResolvedValue({ events: 1, card: {} } as never);
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    const button = await screen.findByRole("button", { name: "Закрыть проект" });
    expect(button).toHaveClass("primary");
    expect(preview).not.toHaveBeenCalled();
    fireEvent.click(button);
    const confirm = within(await screen.findByRole("dialog", { name: "Смена этапа" })).getByRole("button", { name: "Сменить этап" });
    await waitFor(() => expect(confirm).toBeEnabled());
    expect(preview).toHaveBeenCalledWith("713К.4", "Отгружено");
    fireEvent.click(confirm);
    expect(await screen.findByText("Проект 713К.4 закрыт: этап «Отгружено».")).toBeInTheDocument();
    expect(set).toHaveBeenCalledWith("713К.4", { action: "status", value: "Отгружено", reason: "", preview_token: "tok" });
  });

  it("пока отправка читается, «Выпустить ТК» не показана — кнопка не меняется под курсором; не прочиталась — показана", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs([kb("КБ1", "Новый", false)])); at({ next_step: "Выпустить ТК", next_place: "tc" });
    let answer!: (value: never) => void, refuse!: (reason: Error) => void;
    vi.spyOn(kitsetsApi, "issueState").mockImplementation(() => new Promise((done, failed) => { answer = done; refuse = failed; }));
    const show = async () => {
      const view = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
      await screen.findByRole("table", { name: "Где сейчас по КБ" });
      const main = () => view.container.querySelector(".kit-head-end > .primary")?.textContent ?? "";
      await waitFor(() => expect(kitsetsApi.issueState).toHaveBeenCalled());
      expect(main()).toBe("");
      return { main, unmount: () => { view.unmount(); vi.mocked(kitsetsApi.issueState).mockClear(); } };
    };
    let shown = await show();
    answer({ assemblies: [{ index: "КБ1", has_items: true, request: null }] } as never);
    await waitFor(() => expect(shown.main()).toBe(SEND));
    shown.unmount();
    shown = await show();
    refuse(new Error("нет связи"));
    await waitFor(() => expect(shown.main()).toBe("Выпустить ТК"));
  });

  it("старая ссылка `tab=sostav` открывает «Где сейчас»; вкладки «Состав» нет, поле КД принимает только документы", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs([kb("КБ1", "Новый", false)])); at({});
    window.history.replaceState({}, "", "/?section=projects&project=713К.4&tab=sostav");
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    expect(await screen.findByRole("tab", { name: "Где сейчас", selected: true })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Состав" })).toBeNull();
    expect(screen.getByRole("table", { name: "Где сейчас по КБ" })).toBeInTheDocument();
    const accept = screen.getByTestId("kd-file").getAttribute("accept")!.split(",");
    expect(accept).toEqual(expect.arrayContaining([".pdf", ".dwg", ".step", ".zip"]));
    expect(accept).not.toContain(".exe");
    window.history.replaceState({}, "", "/");
  });

  it("«Дальше» и «Выпустить ТК» возвращают в генератор той же КБ", async () => {
    vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "713К.4", assemblies: [] });
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs(["КБ1", "КБ2", "КБ4"].map((index) => kb(index, "Новый", false)))); at({ next_step: "Выпустить ТК", next_place: "tc" });
    const { container } = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Генератор" }));
    fireEvent.click(await screen.findByRole("tab", { name: "КБ4" }));
    for (const step of [() => container.querySelector(".kit-head-end > .primary")!, () => within(screen.getByLabelText("Факты проекта")).getByRole("button", { name: "Выпустить ТК" })]) {
      fireEvent.click(screen.getByRole("tab", { name: "Где сейчас" }));
      fireEvent.click(step());
      expect(await screen.findByRole("tab", { name: "КБ4", selected: true })).toBeInTheDocument();
    }
  });

  it("отправлять нечего, а ТК нет — главная кнопка «Выпустить ТК» открывает генератор; без права на него её нет", async () => {
    vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "713К.4", assemblies: [] });
    const step = { next_step: "Выпустить ТК", next_place: "tc" };
    expect(await mainButton(withKbs([kb("КБ1", "Новый", false)]), step)).toBe("Выпустить ТК");
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(withKbs([kb("КБ1", "Новый", false)])); at(step);
    const { container } = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await waitFor(() => expect(container.querySelector(".kit-head-end > .primary")).not.toBeNull());
    fireEvent.click(container.querySelector(".kit-head-end > .primary")!);
    expect(await screen.findByRole("tab", { name: "Генератор", selected: true })).toBeInTheDocument();
    expect(container.querySelector(".kit-head-end > .primary")).toBeNull();
    cleanup();
    const viewer = { ...principal, permissions: { projects: "edit" } } as unknown as Principal;
    const view = render(<KitsetCardView project="713К.4" principal={viewer} canEdit canRequest={false} />);
    await screen.findByLabelText("Факты проекта");
    expect(view.container.querySelector(".kit-head-end > .primary")).toBeNull();
  });

  const linked: KitsetCard = { ...card, calc_source: "https://docs.google.com/spreadsheets/d/x/edit" };
  const choose = async (name: string) => { await openMenu(); fireEvent.click(await screen.findByRole("menuitem", { name })); };

  it("удача снимает ошибку только своего действия; чужая свежая ошибка и × (PRJ-18)", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(linked);
    vi.spyOn(kitsetsApi, "pullKd").mockRejectedValueOnce(new Error("Google не настроен")).mockResolvedValue({ card: linked,
      res: { attached: [["КБ1", "a.pdf"]], already_present: 0, assemblies_without_files: [], files_unmatched: [], failed: [], folder_url: "", folder_found_now: false } });
    vi.spyOn(kitsetsApi, "load").mockRejectedValue(new Error("Расчёт не читается"));
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await choose("Подтянуть КД из папки");
    expect((await screen.findByRole("alert")).textContent).toBe("Подтянуть КД: Google не настроен");
    await choose("Подтянуть КД из папки");
    expect((await screen.findByRole("status")).textContent).toBe("Вложено файлов: 1");
    expect(screen.queryByRole("alert")).toBeNull();
    await choose("Обновить из расчёта");
    expect((await screen.findByRole("alert")).textContent).toBe("Обновить из расчёта: Расчёт не читается");
    // Удача другого действия и фоновое сохранение «Спецификации» свежую ошибку расчёта не стирают.
    await choose("Подтянуть КД из папки");
    await waitFor(() => expect(kitsetsApi.pullKd).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole("tab", { name: "Спецификация" }));
    const reads = vi.mocked(projectNowApi.now).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "фоновое сохранение" }));
    await waitFor(() => expect(vi.mocked(projectNowApi.now).mock.calls.length).toBeGreaterThan(reads));
    expect(screen.getByRole("alert").textContent).toBe("Обновить из расчёта: Расчёт не читается");
    expect(screen.getByRole("status").textContent).toBe("Вложено файлов: 1");
    fireEvent.click(screen.getAllByRole("button", { name: "Закрыть сообщение" })[0]);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status")).toBeInTheDocument();
  });

  it("замечания обновления переживают удачу другого действия и уходят со следующим обновлением (PRJ-18)", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(linked);
    vi.spyOn(kitsetsApi, "pullKd").mockResolvedValue({ card: linked,
      res: { attached: [], already_present: 2, assemblies_without_files: [], files_unmatched: [], failed: [], folder_url: "", folder_found_now: false } });
    const load = vi.spyOn(kitsetsApi, "load").mockResolvedValue({ res: { project: "713К.4", assemblies: 1, lines: 3, notes: ["КБ1: тираж 1 → 2 по расчёту."] } as never });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await choose("Обновить из расчёта");
    expect((await screen.findByRole("alert")).textContent).toBe("Обновить из расчёта: КБ1: тираж 1 → 2 по расчёту.");
    await choose("Подтянуть КД из папки");
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Новых файлов нет, уже были 2"));
    expect(screen.getByRole("alert").textContent).toBe("Обновить из расчёта: КБ1: тираж 1 → 2 по расчёту.");
    load.mockResolvedValue({ res: { project: "713К.4", assemblies: 1, lines: 3, notes: [] } as never });
    await choose("Обновить из расчёта");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("«Где сейчас» не прочиталось: ошибка держится до удачного чтения, а не до первой удачи другого действия", async () => {
    vi.spyOn(projectNowApi, "now").mockRejectedValueOnce(new Error("нет связи")).mockResolvedValue(now);
    vi.spyOn(kitsetsApi, "get").mockResolvedValueOnce(linked).mockResolvedValue({ ...linked, version: 2 });
    vi.spyOn(kitsetsApi, "load").mockResolvedValue({ res: { project: "713К.4", assemblies: 1, lines: 3, notes: [] } as never });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    expect((await screen.findByRole("alert")).textContent).toBe("нет связи");
    await choose("Обновить из расчёта");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByRole("status").textContent).toBe("Расчёт прочитан, менять нечего: КБ в заказе 1, строк состава 3");
  });

  it("«Обновить из расчёта» говорит, сколько обновлено и что не вышло: реестр, «Заказано», резерв (PRJ-10)", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(linked);
    const load = vi.spyOn(kitsetsApi, "load").mockResolvedValue({ res: { project: "713К.4", assemblies: 4, lines: 47, notes: ["КБ1: тираж 10 → 25 по расчёту."],
      erp_error: "реестр занят", ship_error: "по КБ2 принято 40 шт", ship_to_error: "", deadline_error: "", reserve_error: "" } });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    await choose("Обновить из расчёта");
    expect((await screen.findByRole("status")).textContent).toBe("Обновлено из расчёта: КБ в заказе 4, строк состава 47");
    expect(within(screen.getByRole("alert")).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "КБ1: тираж 10 → 25 по расчёту.", "Проект не записан в реестр ERP: реестр занят", "«Заказано» готовой продукции не обновлено: по КБ2 принято 40 шт"]);
    // Ответ прежнего сервера без чисел и замечаний: просто «обновлено», без «менять нечего».
    load.mockResolvedValue({ res: { project: "713К.4" } as never });
    await choose("Обновить из расчёта");
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Обновлено из расчёта"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("поздний ответ: начатое раньше чтение не ложится поверх нового, закрытая карточка никуда не уводит", async () => {
    const waiting: Array<(value: KitsetCard) => void> = [];
    vi.spyOn(kitsetsApi, "get").mockResolvedValueOnce(linked).mockImplementation(() => new Promise((done) => { waiting.push(done); }));
    vi.spyOn(kitsetsApi, "load").mockResolvedValue({ res: { project: "713К.4", assemblies: 1, lines: 1, notes: [] } as never });
    const removed: Array<(value: never) => void> = [];
    vi.spyOn(kitsetsApi, "remove").mockImplementation(() => new Promise((done) => { removed.push(done as never); }));
    const back = vi.fn();
    const view = render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} back={back} />);
    await choose("Обновить из расчёта");
    await waitFor(() => expect(waiting).toHaveLength(1));
    fireEvent.click(await screen.findByRole("button", { name: SEND }));
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ1" }));
    await waitFor(() => expect(waiting).toHaveLength(2));
    waiting[1]({ ...linked, customer: "новый заказчик", version: 3 });
    expect(await screen.findByText("новый заказчик")).toBeInTheDocument();
    waiting[0]({ ...linked, customer: "старый заказчик", version: 2 });
    await new Promise((done) => setTimeout(done, 0));
    expect(screen.queryByText("старый заказчик")).toBeNull();
    await choose("Удалить проект…");
    fireEvent.click(screen.getByRole("button", { name: "Удалить проект 713К.4" }));
    view.unmount();
    removed[0]({ res: { deleted: 1, erp: {} } } as never);
    await new Promise((done) => setTimeout(done, 0));
    expect(back).not.toHaveBeenCalled();
  });

  it("«Генератор»: КБ — в адресе; прежняя ссылка tab=gen — выбор; незнакомая КБ говорит об этом (PRJ-27)", async () => {
    const three = { ...card, assemblies: ["КБ1", "КБ2", "КБ4"].map((index) => ({ ...assembly, index })) } as unknown as KitsetCard;
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(three);
    const open = (tab: string) => {
      window.history.replaceState({}, "", `/?section=projects&project=713К.4&tab=${encodeURIComponent(tab)}`);
      return render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    };
    let view = open("gen");
    expect(await screen.findByText("Выберите сборку — генератор откроется здесь.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "КБ4" }));
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("gen:КБ4");
    fireEvent.click(screen.getByRole("tab", { name: "Где сейчас" }));
    fireEvent.click(screen.getByRole("tab", { name: "Генератор" }));
    expect(screen.getByRole("tab", { name: "КБ4", selected: true })).toBeInTheDocument();
    view.unmount();
    view = open("gen:КБ4");  // F5
    expect(await screen.findByRole("tab", { name: "КБ4", selected: true })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /первое действие pending:713К\.4:КБ4/ })).toBeInTheDocument();
    view.unmount();
    open("gen:КБ9");
    expect(await screen.findByText("КБ9 в проекте нет — выберите сборку из списка.")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "КБ4" })).toBeInTheDocument();
    window.history.replaceState({}, "", "/");
  });

  it("комментарий уходит в журнал, «История» перечитывается", async () => {
    vi.spyOn(kitsetsApi, "journal").mockResolvedValue({ card: { ...card, journal: [{ id: "j1" }] } as KitsetCard });
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    fireEvent.click(await screen.findByRole("tab", { name: "История" }));
    const before = screen.getByText(/^история /).textContent;
    fireEvent.change(screen.getByLabelText("Комментарий"), { target: { value: "позвонили" } });
    fireEvent.click(screen.getByRole("button", { name: "Записать комментарий" }));
    await waitFor(() => expect(screen.getByText(/^история /).textContent).toContain("j1"));
    expect(screen.getByText(/^история /).textContent).not.toBe(before);
    expect(screen.getByLabelText("Комментарий")).toHaveValue("");
  });
});
