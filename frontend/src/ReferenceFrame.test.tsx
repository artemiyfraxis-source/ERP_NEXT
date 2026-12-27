import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReferenceTabsHeader, type TabGroup } from "./ReferenceFrame";

/* Шапка «Базы данных» одной строкой (RD8): название, группа, вкладки группы с числами, «Ещё N ▾» для не поместившихся. */

const groups: TabGroup[] = [
  { title: "Разъёмы и контакты", tabs: [{ id: "connectors", label: "Разъёмы" }, { id: "coax", label: "Коаксиальные разъёмы" }, { id: "ter", label: "Терминалы" }, { id: "lug", label: "Наконечники" }] },
  { title: "Соответствия", tabs: [{ id: "suppliers", label: "Домен → поставщик" }, { id: "gauges", label: "Сечения AWG ↔ мм²" }] },
];
const counts: Record<string, number> = { connectors: 140, coax: 222, ter: 413, lug: 115, suppliers: 32, gauges: 24 };
const count = (def: { id: string }) => counts[def.id] ?? null;

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("ReferenceTabsHeader", () => {
  it("shows the title, the open group and its tabs with their counts; another group's tab is one menu away", () => {
    const pick = vi.fn();
    render(<ReferenceTabsHeader groups={groups} tab="ter" count={count} onPick={pick} />);
    expect(screen.getByRole("heading", { name: "База данных" })).toBeInTheDocument();
    const row = screen.getByRole("navigation", { name: "Вкладки группы" });
    expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual(["Разъёмы140", "Коаксиальные разъёмы222", "Терминалы413", "Наконечники115"]);
    expect(within(row).getByRole("button", { name: "Терминалы" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Группа вкладок: Разъёмы и контакты" }));
    const menu = screen.getByRole("menu", { name: "Вкладки базы данных" });
    expect(within(menu).getAllByRole("group").map((group) => group.getAttribute("aria-label"))).toEqual(["Разъёмы и контакты", "Соответствия"]);
    expect(within(menu).getByRole("menuitemradio", { name: "Терминалы" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "Сечения AWG ↔ мм²" }));
    expect(pick).toHaveBeenCalledWith("gauges");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("puts the tabs that do not fit into «Ещё N ▾» and keeps the open tab a button", () => {
    // 4 tabs of 150 px in a row of 420: two fit with room for «Ещё»; the open «Наконечники» takes the second place
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("rf-tab") ? 150 : 0; });
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("rf-tabs") ? 420 : 0; });
    const pick = vi.fn();
    render(<ReferenceTabsHeader groups={groups} tab="lug" count={count} onPick={pick} />);
    const row = screen.getByRole("navigation", { name: "Вкладки группы" });
    expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual(["Разъёмы140", "Наконечники115", "Ещё 2 ▾"]);
    fireEvent.click(within(row).getByRole("button", { name: "Ещё вкладки: 2" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Терминалы · 413" }));
    expect(pick).toHaveBeenCalledWith("ter");
  });

  it("REF-14: a journal open from a tab keeps that tab's group, with no tab pressed", () => {
    render(<ReferenceTabsHeader groups={groups} tab={null} groupOf="gauges" count={count} onPick={() => undefined} />);
    const row = screen.getByRole("navigation", { name: "Вкладки группы" });
    expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual(["Домен → поставщик32", "Сечения AWG ↔ мм²24"]);
    expect(within(row).getAllByRole("button").every((button) => button.getAttribute("aria-pressed") === "false")).toBe(true);
    expect(screen.getByRole("button", { name: "Группа вкладок: Соответствия" })).toBeInTheDocument();
  });

  it.each([
    [1920, 1080, 418, 418, 1220], // room to the right — under its button
    [1536, 864, 418, 300, 1220],
    [1366, 768, 418, 130, 1220],
    [1024, 768, 418, 16, 992],
    [390, 844, 180, 16, 358],
  ])("REF-W02: the group menu stays on a %i×%i screen (button at %i px)", (width, height, button, left, menuWidth) => {
    vi.stubGlobal("innerWidth", width);
    vi.stubGlobal("innerHeight", height);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ left: button, bottom: 66 } as DOMRect);
    render(<ReferenceTabsHeader groups={groups} tab="ter" count={count} onPick={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Группа вкладок: Разъёмы и контакты" }));
    const menu = screen.getByRole("menu", { name: "Вкладки базы данных" });
    expect(menu).toHaveStyle({ left: `${left}px`, width: `${menuWidth}px`, top: "70px", maxHeight: `${height - 86}px` });
    expect(left + menuWidth).toBeLessThanOrEqual(width - 16);
    vi.unstubAllGlobals();
  });

  it("a person with one tab (ОТК: «Средства измерений») gets no group menu", () => {
    render(<ReferenceTabsHeader groups={[{ title: "Техкарты", tabs: [{ id: "ob_measuring", label: "Средства измерений" }] }]} tab="ob_measuring" count={() => 14} onPick={() => undefined} />);
    expect(screen.queryByRole("button", { name: /^Группа вкладок/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Средства измерений" })).toHaveTextContent("14");
  });
});
