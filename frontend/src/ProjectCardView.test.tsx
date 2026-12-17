import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { kitsetsApi, techcardsApi, type KitsetAssembly, type KitsetCard, type Principal, type ProjectTechcard } from "./api";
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
  SpecTab: () => null,
  IssueKitWindow: ({ done }: { done: (text: string, reserveError: string) => void }) => <button type="button" onClick={() => done("Заявок создано: 1", "")}>Отправить: КБ1</button>,
}));
vi.mock("./ProjectTrack", () => ({ ProjectTrack: () => null }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: { tcgen: "edit", projects: "edit" } } as unknown as Principal;
const assembly = { index: "КБ1", name: "Жгут", run: 5, components: [], kd: [], techcard: null, stage: null } as unknown as KitsetAssembly;
const card = { project: "713К.4", customer: "", calc_source: "", updated_at: "", updated_by: "", version: 1, status: "Новый", blocker: "",
  stages: ["Новый"], review_values: [], assemblies: [assembly] } as KitsetCard;
const now = { project: "713К.4", terminal: "", kbs: [], shipments: [], deadline: null } as never;

beforeEach(() => {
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

  const forty = (patch: (n: number) => Partial<KitsetAssembly> = () => ({})): KitsetCard => ({ ...card,
    stages: ["Новый", "ТК готова", "КБ набрана", "В работе"],
    assemblies: Array.from({ length: 40 }, (_, i) => ({ ...assembly, index: `КБ${i + 1}`, name: `Жгут ${i + 1}`,
      techcard: { card_id: `c${i + 1}`, stages: 3, issued: true, revision: 1 }, ...patch(i + 1) })) as unknown as KitsetCard["assemblies"] });

  it("40 КБ with techcards give one «ТК» tab; the picker switches the КБ and the address follows (PRJ-18)", async () => {
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(forty());
    render(<KitsetCardView project="713К.4" principal={principal} canEdit canRequest={false} />);
    const tc = await screen.findByRole("tab", { name: "ТК" });
    expect(Array.from(document.querySelectorAll(".kit-card > .seg-tabs > button")).map((tab) => tab.textContent)).toEqual(["Где сейчас", "Состав", "Спецификация", "Снабжение", "Генератор", "ТК", "История"]);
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
    vi.spyOn(kitsetsApi, "get").mockResolvedValue(forty(() => ({ stage: { status: "КБ набрана", manual: false, review: { value: "не проверена", text: "" } } } as never)));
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
});
