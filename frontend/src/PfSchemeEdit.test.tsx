import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute, EtkRouteBlock, ProjectTechcard } from "./api";
import { pfPayload } from "./EtkPfList";
import { EtkPfSchemeHost, pfRebase } from "./EtkPfSchemeHost";
import { DraftProvider, DraftStore } from "./formDrafts";
import { pfMoveCandidate, pfSchemeRoute } from "./PfSchemeEdit";
import { mergeBlocks, placeOp, setKit, setPerUnit, splitBlock, type Route } from "./routeLogic";
import { COAX_RULE } from "./routeRules";

/* Правка схемы ПФ на самой схеме (TC-E T4, макет 03): перенос операции мышью в другой ПФ и на пустое место, правило
   сервера в момент переноса, меню блока и операции (путь с клавиатуры), множитель, комплект, имя, сохранение, «Списком»,
   несохранённое не теряется. */

function block(key: string, name: string, ops: number[], extra: Partial<EtkRouteBlock> = {}): EtkRouteBlock {
  return { key, name, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: ops.length, ...extra };
}

/** 01 Резка → ПФ 1; 02 Опрессовка → ПФ 2; 05, 03 Монтаж → ПФ 3, изделие; 04 Скрутка → ПФ 4. */
const pf: EtkRoute = {
  source: "manual", final: "mount",
  blocks: [block("cut", "Провод отрезанный", [1]), block("crimp", "Провод с терминалом", [2]), block("mount", "Жгут", [5, 3], { final: true }), block("twist", "Пара скрученная", [4])],
  edges: [{ from: "cut", to: "crimp", per_unit: 1 }, { from: "crimp", to: "mount", per_unit: 2 }, { from: "twist", to: "mount", per_unit: 1 }],
};

const operations = [
  { position: 1, code: "CUT", type: "cutWire", title: "Резка", time: [{ name: "Провод", norm: "10" }], result: [{ name: "Провод отрезанный", norm: "10", unit: "шт" }] },
  { position: 2, code: "PRS", type: "prsTerm", title: "Опрессовка", time: [{ name: "Провод", norm: "5" }], result: [{ name: "Провод с терминалом", norm: "10", unit: "шт" }] },
  { position: 3, code: "INS", type: "insHousing", title: "Монтаж в колодку", time: [{ name: "Жгут", norm: "7,5" }], result: [{ name: "Жгут", norm: "10", unit: "шт" }] },
  { position: 4, code: "TWS", type: "twist", title: "Скрутка", time: [{ name: "Пара", norm: "3" }], result: [{ name: "Пара скрученная", norm: "10", unit: "шт" }] },
  { position: 5, code: "MNT", type: "insTerm", title: "Монтаж", time: [{ name: "Жгут", norm: "4" }], result: [{ name: "Жгут собранный", norm: "10", unit: "шт" }] },
];

function techcard(route: EtkRoute = pf, extra: Record<string, unknown> = {}, list: unknown[] = operations): ProjectTechcard {
  return {
    id: "t", version: 4, project: "P-1", item_index: "КБ1", product_name: "Жгут", revision: 2, status: "Выдана",
    document: { kit: { part_quantity: "10", name: "Жгут" }, operations: list, route, ...extra },
  } as unknown as ProjectTechcard;
}

type Op = (typeof operations)[number];

/** Черновики оболочки (formDrafts) — общие на тест, как у одного пользователя в одной вкладке. */
let store = new DraftStore();
beforeEach(() => { store = new DraftStore(); });

function host(card = techcard(), saved = vi.fn(), dirty?: (value: boolean) => void) {
  const route = card.document!.route as EtkRoute;
  const list = card.document!.operations as Op[];
  return <DraftProvider store={store} userId="u"><EtkPfSchemeHost card={card} route={route} list={list} batch={10} current={1} onPick={() => undefined} title={(op) => op.title}
    art={() => null} canEdit onRouteSaved={saved} onDirty={dirty} onListPick={() => undefined} listTitle={(op) => op.title} listSub={() => ""} /></DraftProvider>;
}

const edit = () => screen.getByRole("region", { name: "Правка схемы ПФ" });
const pfBox = (number: number) => within(edit()).getByRole("region", { name: new RegExp(`^ПФ ${number} · `) });
const blocks = () => within(edit()).getAllByRole("region").filter((item) => item.getAttribute("aria-label")?.startsWith("ПФ "));
/** Номер ПФ по названию (номера ПФ меняются вместе с составом — по первой операции). */
const numberOf = (name: string) => Number(/^ПФ (\d+) · /.exec(blocks().find((item) => item.getAttribute("aria-label")!.endsWith(` · ${name}`))!.getAttribute("aria-label")!)![1]);
const grip = (number: string) => within(edit()).getByRole("button", { name: new RegExp(`^Операция ${number} .*: перенести$`) });
const opsOf = (number: number) => within(within(pfBox(number)).getByRole("list", { name: `Операции ПФ ${number}` })).getAllByRole("button", { name: /: перенести$/ })
  .map((button) => button.getAttribute("aria-label")!.slice(9, 11));

function open(card = techcard(), saved = vi.fn()) {
  const view = render(host(card, saved));
  fireEvent.click(screen.getByRole("button", { name: "Править схему" }));
  return view;
}

/** Протащить операцию: нажать на ручку, провести над `over` (что лежит под рукой), отпустить. */
function dragTo(handle: HTMLElement, over: Element, release = true) {
  const original = document.elementFromPoint;
  document.elementFromPoint = vi.fn(() => over) as typeof document.elementFromPoint;
  fireEvent.pointerDown(handle, { pointerId: 1, button: 0, clientX: 10, clientY: 10 });
  act(() => { window.dispatchEvent(Object.assign(new Event("pointermove"), { pointerId: 1, clientX: 60, clientY: 0 })); });
  if (release) act(() => { window.dispatchEvent(Object.assign(new Event("pointerup"), { pointerId: 1, clientX: 60, clientY: 0 })); });
  document.elementFromPoint = original;
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

describe("PfSchemeEdit — the same scheme, edited in place", () => {
  it("«Править схему» keeps the scheme with its blocks; each operation has a handle and each block its menu", () => {
    open();
    expect(screen.getByText("Правка схемы")).toBeInTheDocument();
    expect(blocks().map((item) => item.getAttribute("aria-label"))).toEqual([
      "ПФ 1 · Провод отрезанный", "ПФ 2 · Провод с терминалом", "ПФ 3 · Жгут", "ПФ 4 · Пара скрученная",
    ]);
    expect(opsOf(3)).toEqual(["05", "03"]);
    // Множитель — по смыслу сервера: штук этого ПФ на одну штуку следующего (изделия).
    expect(within(pfBox(2)).getByRole("textbox", { name: "Штук ПФ 2 на одно изделие" })).toHaveValue("2");
    expect(within(pfBox(1)).getByRole("textbox", { name: "Штук ПФ 1 на одну штуку ПФ 2" })).toHaveValue("1");
    expect(within(pfBox(3)).getByRole("button", { name: "Меню ПФ 3" })).toBeInTheDocument();
    expect(screen.getByText("Сохранение даст ревизию 3")).toBeInTheDocument();
  });

  it("drags an operation onto a place in another ПФ, counts the change and undoes it", () => {
    open();
    const target = within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!;
    dragTo(grip("03"), target);
    expect(opsOf(2)).toEqual(["03", "02"]);
    expect(opsOf(numberOf("Жгут"))).toEqual(["05"]);
    expect(screen.getByText("изменений:")).toHaveTextContent("изменений: 1");
    fireEvent.click(screen.getByRole("button", { name: "↶ Вернуть" }));
    expect(opsOf(3)).toEqual(["05", "03"]);
  });

  it("drops an operation on empty space: a new ПФ that feeds the old one", () => {
    const { container } = open();
    dragTo(grip("03"), container.querySelector(".pfs-canvas")!);
    expect(blocks()).toHaveLength(5);
    // Новый ПФ встал по своей операции третьим.
    expect(opsOf(3)).toEqual(["03"]);
  });

  it("says why a move is not allowed while the operation is dragged, over the target, and does not move it", () => {
    open();
    // Резка (единственная в ПФ 1) — в изделие: ПФ 1 сливается с изделием, из изделия пошла бы стрелка в ПФ 2.
    dragTo(grip("01"), within(pfBox(3)).getByRole("list", { name: "Операции ПФ 3" }).querySelector("li")!, false);
    const hint = screen.getByRole("alert");
    expect(hint).toHaveTextContent(/^Сюда нельзя/);
    expect(hint).toHaveTextContent("из итогового блока «Жгут» не может выходить стрелка");
    expect(pfBox(3)).toHaveClass("pfe-bad");
    act(() => { window.dispatchEvent(Object.assign(new Event("pointerup"), { pointerId: 1 })); });
    expect(blocks()).toHaveLength(4);
    expect(screen.getByRole("alert")).toHaveTextContent("Не перенесено — из итогового блока «Жгут» не может выходить стрелка");
  });

  it("every drag has a keyboard way: the handle opens the operation menu — «Перенести в ПФ…», «Выделить в новый ПФ»", () => {
    open();
    fireEvent.click(grip("03"));
    const menu = screen.getByRole("menu", { name: /^Операция 03/ });
    expect(within(menu).getByRole("menuitem", { name: "Выше в ПФ" })).toBeEnabled();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Перенести в ПФ…" }));
    const targets = screen.getByRole("menu", { name: /^Операция 03/ });
    // В изделие из ПФ 1 нельзя — пункт недоступен, причина рядом.
    fireEvent.click(within(targets).getByRole("menuitem", { name: /ПФ 2 Провод с терминалом/ }));
    expect(opsOf(2)).toEqual(["02", "03"]);
    fireEvent.click(grip("01"));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Перенести в ПФ…" }));
    const blocked = within(screen.getByRole("menu")).getByRole("menuitem", { name: /^ПФ 4 Жгут/ });
    expect(blocked).toBeDisabled();
    expect(screen.getByRole("menu")).toHaveTextContent("из итогового блока «Жгут» не может выходить стрелка");
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(grip("02"));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Выделить в новый ПФ" }));
    expect(blocks()).toHaveLength(5);
  });

  it("the menu is a fixed layer (not clipped by the scheme window), kept inside the window bounds", () => {
    open();
    fireEvent.click(within(pfBox(3)).getByRole("button", { name: "Меню ПФ 3" }));
    const menu = screen.getByRole("menu");
    expect(menu.style.maxHeight).not.toBe("");
    expect(parseFloat(menu.style.left)).toBeGreaterThanOrEqual(8);
    expect(parseFloat(menu.style.top)).toBeGreaterThanOrEqual(8);
    expect(parseFloat(menu.style.left) + 272).toBeLessThanOrEqual(window.innerWidth);
  });

  it("the block menu: split after an operation, merge with a ПФ, kit flag, rename, pieces per next ПФ", async () => {
    open();
    fireEvent.click(within(pfBox(3)).getByRole("button", { name: "Меню ПФ 3" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Разделить после операции…" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "после 05 Монтаж" }));
    expect(blocks()).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "↶ Вернуть" }));

    fireEvent.click(within(pfBox(4)).getByRole("button", { name: "Меню ПФ 4" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitemcheckbox", { name: /Комплект/ }));
    expect(pfBox(4).querySelector(".pfe-brow")).toHaveTextContent("комплект");
    fireEvent.click(within(pfBox(4)).getByRole("button", { name: "Меню ПФ 4" }));
    // «Множитель…»: поле на каждую стрелку, подпись — как у блока («на ПФ M» / «на изделие»).
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: /^Множитель…×1 на изделие$/ }));
    expect(within(screen.getByRole("menu")).getByRole("textbox", { name: "Штук ПФ 4 на одно изделие" })).toHaveValue("1");
    fireEvent.click(within(screen.getByRole("menu")).getByRole("button", { name: "Отмена" }));
    fireEvent.click(within(pfBox(4)).getByRole("button", { name: "Меню ПФ 4" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Объединить с ПФ…" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: /ПФ 3 Жгут/ }));
    expect(blocks()).toHaveLength(3);

    fireEvent.click(within(pfBox(2)).getByRole("button", { name: "Переименовать ПФ 2" }));
    const name = within(screen.getByRole("menu")).getByRole("textbox", { name: /Название ПФ 2/ });
    fireEvent.change(name, { target: { value: "Обжатый провод" } });
    fireEvent.submit(name.closest("form")!);
    expect(pfBox(2)).toHaveAttribute("aria-label", "ПФ 2 · Обжатый провод");

    const per = within(pfBox(2)).getByRole("textbox", { name: "Штук ПФ 2 на одно изделие" });
    fireEvent.change(per, { target: { value: "3" } });
    fireEvent.blur(per);
    expect(within(pfBox(2)).getByRole("textbox", { name: "Штук ПФ 2 на одно изделие" })).toHaveValue("3");
    const again = within(pfBox(2)).getByRole("textbox", { name: "Штук ПФ 2 на одно изделие" });
    fireEvent.change(again, { target: { value: "0" } });
    fireEvent.blur(again);
    expect(await screen.findByText("Штук — число больше нуля")).toBeInTheDocument();
  });

  it("saves like the list: the revision, kept hand names, new pieces; then back to the scheme", async () => {
    const bodies: Array<Record<string, unknown>> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Response(JSON.stringify({ ...techcard(), version: 5, revision: 3 }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const saved = vi.fn();
    open(techcard(), saved);
    fireEvent.click(within(pfBox(2)).getByRole("button", { name: "Переименовать ПФ 2" }));
    const name = within(screen.getByRole("menu")).getByRole("textbox", { name: /Название ПФ 2/ });
    fireEvent.change(name, { target: { value: "Обжатый провод" } });
    fireEvent.submit(name.closest("form")!);
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(bodies[0].version).toBe(4);
    const route = bodies[0].route as { blocks: Array<{ key: string; name?: string; ops: number[] }> };
    // Переименованный ПФ сохраняет своё имя и с новым составом; изменённое изделие сервер назовёт сам.
    expect(route.blocks.map((item) => [item.key, item.name ?? "", item.ops])).toEqual([
      ["cut", "Провод отрезанный", [1]], ["crimp", "Обжатый провод", [3, 2]], ["twist", "Пара скрученная", [4]], ["mount", "", [5]],
    ]);
    expect(screen.queryByRole("region", { name: "Правка схемы ПФ" })).toBeNull();
  });

  it("shows the server's 422 as it is", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "Схема полуфабрикатов: что-то не так" }), { status: 422, headers: { "Content-Type": "application/json" } }));
    open();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));
    expect(await screen.findByText("Схема полуфабрикатов: что-то не так")).toBeInTheDocument();
    expect(edit()).toBeInTheDocument();
  });

  it("never drops an edit silently: «Отмена» asks, «Списком» carries it, a closed sheet reopens with it", () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { unmount } = open();
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(ask).toHaveBeenCalled();
    expect(edit()).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Списком" }));
    const nav = screen.getByRole("navigation", { name: "Правка ПФ" });
    expect(within(within(nav).getAllByRole("region")[1]).getAllByRole("button", { name: /^\d\d/ }).map((button) => button.textContent?.slice(0, 2))).toEqual(["03", "02"]);
    fireEvent.click(within(nav).getByRole("button", { name: "На схеме" }));
    expect(opsOf(2)).toEqual(["03", "02"]);

    unmount();
    render(host());
    expect(screen.getByText(/^Продолжена несохранённая правка от \d\d:\d\d$/)).toBeInTheDocument();
    expect(opsOf(2)).toEqual(["03", "02"]);
    ask.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(screen.getByRole("button", { name: "Править схему" })).toBeInTheDocument();
  });

  it("a resumed edit is announced in the list mode too, with «Отбросить»; the sheet window learns about unsaved edits", () => {
    const dirty = vi.fn();
    const { unmount } = render(host(techcard(), vi.fn(), dirty));
    fireEvent.click(screen.getByRole("button", { name: "Править схему" }));
    expect(dirty).toHaveBeenLastCalledWith(false);
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    expect(dirty).toHaveBeenLastCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "Списком" }));
    unmount();
    expect(dirty).toHaveBeenLastCalledWith(false);
    render(host(techcard(), vi.fn(), dirty));
    expect(screen.getByRole("navigation", { name: "Правка ПФ" })).toBeInTheDocument();
    expect(screen.getByText(/^Продолжена несохранённая правка от/)).toBeInTheDocument();
    expect(dirty).toHaveBeenLastCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "Отбросить" }));
    expect(screen.queryByText(/^Продолжена несохранённая правка/)).toBeNull();
    expect(within(within(screen.getByRole("navigation", { name: "Правка ПФ" })).getAllByRole("region")[1]).getAllByRole("button", { name: /^\d\d/ })
      .map((button) => button.textContent?.slice(0, 2))).toEqual(["02"]);
    expect(dirty).toHaveBeenLastCalledWith(false);
  });

  it("a card changed under an open edit: no save over it; «Отбросить правку» or «Перенести на новую версию»", async () => {
    const puts: Array<Record<string, unknown>> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      puts.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Response(JSON.stringify({ ...techcard(), version: 6, revision: 3 }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const saved = vi.fn();
    const { rerender } = open(techcard(), saved);
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    // Пока правка открыта, карточку пересохранили (эскиз, «Править операцию»): версия 5, ревизия та же.
    const newer = { ...techcard(), version: 5 } as ProjectTechcard;
    rerender(host(newer, saved));
    expect(screen.getByRole("alert")).toHaveTextContent("Карточка изменилась (версия 4 → 5), правка схемы устарела");
    expect(screen.getByRole("button", { name: "Сохранить схему" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));
    expect(puts).toHaveLength(0);
    // Операции те же — правку можно перенести; сохраняется против новой версии.
    fireEvent.click(screen.getByRole("button", { name: "Перенести на новую версию" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(opsOf(2)).toEqual(["03", "02"]);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(puts).toHaveLength(1);
    expect(puts[0].version).toBe(5);
  });

  it("a stale edit whose operations changed can only be discarded", () => {
    const fetch = vi.spyOn(globalThis, "fetch");
    const { rerender } = open();
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    const rebuilt = techcard(pf, {}, [...operations.slice(0, 4), { ...operations[4], code: "MNT2" }]);
    rerender(host({ ...rebuilt, version: 7, revision: 3 } as ProjectTechcard));
    expect(screen.getByRole("alert")).toHaveTextContent("Карточка изменилась (ред. 2 → 3), правка схемы устарела — её операции уже не те, перенести нельзя");
    expect(screen.queryByRole("button", { name: "Перенести на новую версию" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Отбросить правку" }));
    expect(screen.getByRole("button", { name: "Править схему" })).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("«Готово» on an untouched generated name changes nothing", () => {
    open();
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    // ПФ 2 сменил состав — имя ему даст сервер («Жгут» — продукт последней операции); «✎ → Готово» его не закрепляет.
    fireEvent.click(within(pfBox(2)).getByRole("button", { name: "Переименовать ПФ 2" }));
    const name = within(screen.getByRole("menu")).getByRole("textbox", { name: /Название ПФ 2/ });
    expect(name).toHaveValue("Провод с терминалом");
    fireEvent.submit(name.closest("form")!);
    expect(screen.getByText("изменений:")).toHaveTextContent("изменений: 1");
    // Новый ПФ без своего имени: в поле — имя от сервера (продукт 02); «Готово» его своим не делает.
    dragTo(grip("02"), document.body.querySelector(".pfs-canvas")!);
    expect(screen.getByText("изменений:")).toHaveTextContent("изменений: 2");
    const fresh = numberOf("Провод с терминалом");
    fireEvent.click(within(pfBox(fresh)).getByRole("button", { name: `Переименовать ПФ ${fresh}` }));
    const generated = within(screen.getByRole("menu")).getByRole("textbox", { name: /Название ПФ/ });
    expect(generated).toHaveValue("Провод с терминалом");
    fireEvent.submit(generated.closest("form")!);
    expect(screen.getByText("изменений:")).toHaveTextContent("изменений: 2");
  });

  it("Escape during a drag cancels only the drag; with the block menu open it closes only the menu (the sheet window never sees it)", () => {
    const outer = vi.fn();
    document.addEventListener("keydown", outer, true);
    try {
      open();
      dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!, false);
      expect(pfBox(2)).toHaveClass("pfe-ok");
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(outer).not.toHaveBeenCalled();
      expect(pfBox(2)).not.toHaveClass("pfe-ok");
      act(() => { window.dispatchEvent(Object.assign(new Event("pointerup"), { pointerId: 1 })); });
      expect(opsOf(3)).toEqual(["05", "03"]);
      fireEvent.click(within(pfBox(3)).getByRole("button", { name: "Меню ПФ 3" }));
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(screen.queryByRole("menu")).toBeNull();
      expect(outer).not.toHaveBeenCalled();
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(outer).toHaveBeenCalledTimes(1);
    } finally { document.removeEventListener("keydown", outer, true); }
  });

  it("a 409 on save keeps the draft and shows the server's message", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "Карточку изменили — обновите страницу" }), { status: 409, headers: { "Content-Type": "application/json" } }));
    open();
    dragTo(grip("03"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelector("li")!);
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));
    expect(await screen.findByText("Карточку изменили — обновите страницу")).toBeInTheDocument();
    expect(opsOf(2)).toEqual(["03", "02"]);
  });

  it("coax: the finishing rule is said at drag time in the server's words", () => {
    const coaxOps: Array<[string, string]> = [["coaxCut", "coaxCut"], ["coaxPin", "coaxPinA"], ["coaxProtectIns", "coaxProtectIns"], ["coaxInsLabel", "coaxInsLabel"],
      ["coaxHeat", "coaxHeat"], ["coaxConnColor", "coaxConnColor"]];
    const list = coaxOps.map(([type], index) => ({ position: index + 1, code: type.toUpperCase(), type, title: `Операция ${index + 1}`, result: [{ name: `П${index + 1}`, norm: "1", unit: "шт" }] }));
    const route: EtkRoute = { source: "generated", final: "final",
      blocks: [block("cut", "Кабель", [1]), block("final", "Кабель К1", [2, 3, 4, 5, 6], { final: true })], edges: [{ from: "cut", to: "final", per_unit: 1 }] };
    open(techcard(route, { build_config: { mode: "coax", ops: coaxOps.map(([type, opKey]) => ({ type, opKey })) } }, list));
    // Цветовую маркировку — перед наклейкой этикеток.
    dragTo(grip("06"), within(pfBox(2)).getByRole("list", { name: "Операции ПФ 2" }).querySelectorAll("li")[2], false);
    expect(screen.getByRole("alert")).toHaveTextContent(COAX_RULE.color);
    act(() => { window.dispatchEvent(Object.assign(new Event("pointerup"), { pointerId: 1 })); });
  });
});

describe("pure helpers", () => {
  const route: Route = { blocks: pf.blocks.map(({ key, name, ops, final, components }) => ({ key, name, ops, final, components })), edges: pf.edges };
  /** Та же схема с подписями стрелок и комплектом: что уходит на сервер. */
  const rich: Route = {
    blocks: route.blocks.map((item) => (item.key === "cut" ? { ...item, kit: true } : item)),
    edges: [{ from: "cut", to: "crimp", per_unit: 1, item: "ПВ3 0,5 ×1" }, { from: "crimp", to: "mount", per_unit: 2, item: "провод с терминалом" }, { from: "twist", to: "mount", per_unit: 1, item: "пара" }],
  };
  const sent = (next: Route) => pfPayload(next, rich) as { blocks: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> };

  it("saved arrows and kit flags for every edit, exactly", () => {
    // В новый ПФ: новый ПФ питает прежний, 1 шт, без подписи; прежние стрелки — как были.
    expect(sent(placeOp(rich, 5, null)).edges).toEqual([
      { from: "cut", to: "crimp", per_unit: 1, item: "ПВ3 0,5 ×1" }, { from: "crimp", to: "mount", per_unit: 2, item: "провод с терминалом" },
      { from: "twist", to: "mount", per_unit: 1, item: "пара" }, { from: "b1", to: "mount", per_unit: 1 },
    ]);
    // Разделить: голова получает входы блока (с их подписями), хвост — выходы; между ними 1 шт.
    expect(sent(splitBlock(rich, "mount", 5, true)).edges).toEqual([
      { from: "cut", to: "crimp", per_unit: 1, item: "ПВ3 0,5 ×1" }, { from: "crimp", to: "b1", per_unit: 2, item: "провод с терминалом" },
      { from: "twist", to: "b1", per_unit: 1, item: "пара" }, { from: "b1", to: "mount", per_unit: 1 },
    ]);
    // Объединить: стрелка между ними уходит внутрь ПФ — её подписи больше негде быть; остальные сохраняют свои.
    const merged = sent(mergeBlocks(rich, "cut", "crimp", true));
    expect(merged.edges).toEqual([{ from: "crimp", to: "mount", per_unit: 2, item: "провод с терминалом" }, { from: "twist", to: "mount", per_unit: 1, item: "пара" }]);
    // Отметка «комплект» — у того, в кого объединили (здесь её нет), отметка поглощённого не переносится.
    expect(merged.blocks.map((item) => [item.key, item.kit ?? false])).toEqual([["crimp", false], ["mount", false], ["twist", false]]);
    // Две стрелки в одну (ПФ 4 → ПФ 3 сливается с ПФ 2, оба шли в изделие): штуки складываются, подписи — через «; ».
    expect(sent(mergeBlocks(rich, "twist", "crimp", true)).edges).toEqual([
      { from: "cut", to: "crimp", per_unit: 1, item: "ПВ3 0,5 ×1" }, { from: "crimp", to: "mount", per_unit: 3, item: "провод с терминалом; пара" },
    ]);
    expect(sent(setKit(rich, "twist", true)).blocks.map((item) => [item.key, item.kit ?? false])).toEqual([["cut", true], ["crimp", false], ["mount", false], ["twist", true]]);
    expect(sent(setKit(rich, "mount", true)).blocks.find((item) => item.key === "mount")!.kit).toBeUndefined();
    expect(sent(setPerUnit(rich, "crimp", "mount", 2.5)).edges[1]).toEqual({ from: "crimp", to: "mount", per_unit: 2.5, item: "провод с терминалом" });
  });

  it("pfRebase: same operations (even reordered) carry over, a changed set does not", () => {
    const state = { draft: route, base: null, renamed: ["crimp"] };
    expect(pfRebase(state, ["a#1", "b#1"], ["b#1", "a#1"])!.draft.blocks.slice(0, 2).map((item) => item.ops)).toEqual([[2], [1]]);
    expect(pfRebase(state, ["a#1", "b#1"], ["a#1", "c#1"])).toBeNull();
    expect(pfRebase(state, ["a#1"], ["a#1", "b#1"])).toBeNull();
  });

  it("pfMoveCandidate: own place and a sole operation to a new ПФ change nothing; a place below itself counts without it", () => {
    expect(pfMoveCandidate(route, 5, "mount", 0)).toBeNull();
    expect(pfMoveCandidate(route, 5, "mount", 1)).toBeNull();
    expect(pfMoveCandidate(route, 5, "mount", 2)!.blocks.find((item) => item.key === "mount")!.ops).toEqual([3, 5]);
    expect(pfMoveCandidate(route, 1, null, 0)).toBeNull();
    expect(pfMoveCandidate(route, 9, "mount", 0)).toBeNull();
  });

  it("pfSchemeRoute: times per piece from the ETK rows, the final block, kit kept", () => {
    const scheme = pfSchemeRoute({ ...route, blocks: route.blocks.map((item) => (item.key === "cut" ? { ...item, kit: true } : item)) }, operations, 10);
    expect(scheme.final).toBe("mount");
    const cut = scheme.blocks.find((item) => item.key === "cut")!;
    expect([cut.minutes, cut.unit_minutes, cut.kit]).toEqual([10, 1, true]);
    expect(scheme.blocks.find((item) => item.key === "mount")!.rolled_minutes).toBeCloseTo(1.15 + 2 * (0.5 + 1) + 0.3);
  });
});
