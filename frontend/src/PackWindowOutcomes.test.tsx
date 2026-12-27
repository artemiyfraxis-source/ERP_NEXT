import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actionName, OutcomeLines, useOutcomes } from "./actionOutcomes";
import { PackWindow } from "./PackWindow";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";

/* Итог каждого действия окна упаковки — перебором, а не случаями: действия × чем кончилось × что стало с окном и данными доски.
   Правило одно: строка называет действие и отправку, стоит один раз, переживает перечитывание и закрытое окно, под чужой отправкой
   не показывается, чужой поздний ответ её не стирает. Новое действие окна без строки в `ACTIONS` роняет последний тест. */

vi.mock("./shippingPrint", async (original) => ({ ...await original<typeof import("./shippingPrint")>(), openShippingForms: vi.fn(), openBoxLabels: vi.fn() }));

const delivery = { receiver: "ООО Ромашка", contact: "", phone: "+7 900 000-00-00", shipping_point: "Москва", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" };
const kb = { project: "П", item_index: "КБ1", name: "Сборка", needed: "20", unit: "шт", accepted: "20", packed: "4", good_id: "g1", good_version: 2, pack_permission_remaining: "6", pack_decided: true } as IntakeRow;
/** КБ1 и КБ9 едут в разные места: вместе их не упаковать. */
const ROWS = [kb, { ...kb, item_index: "КБ9", good_id: "g9" }];
const make = (id: string, pl: string, item_index: string, over: Record<string, unknown> = {}) => ({ id, version: 5, number: "", status: "Упакована", pl_number: pl, dn_number: pl.replace("PL", "DN"),
  created_at: "2026-12-01T10:00:00", ...delivery, upd_number: "", upd_url: "", upd_date: null, tk_note: "", track_number: "", missing_data: [], missing_ship: ["трек-номер"], missing_ship_codes: ["track_number"], ready_to_ship: true, ready_for_track: true, inherited: [], boxes: [],
  lines: [{ id: `${id}-l`, project: "П", item_index, picked: "4", name: "Сборка", unit: "шт" }], ...over }) as unknown as DispatchShipment;
/** p1 — отправка действия, p2 — с ней можно объединить, p3 — набрана, едет в другое место. */
const BOARD = [make("p1", "PLП-1", "КБ2"), make("p2", "PLП-2", "КБ3"), make("p3", "PLП-3", "КБ4", { status: "Собрана", shipping_point: "Казань" })];
const P1 = "П · КБ2 · PLП-1", P3 = "П · КБ4 · PLП-3";
const rights = { canEdit: true, canManage: true, canWarehouse: true, canUnship: false };

/** Ответ на запрос действия держит тест; остальные шаги той же цепочки проходят сами. */
let armed: { gate: RegExp; name: string; refusal: () => Response } | null, failing: RegExp | null, held: Record<string, (ok: boolean) => void>, made: number, warnings: string[];
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
beforeEach(() => {
  armed = null; failing = null; held = {}; made = 8; warnings = [];
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    const id = url.match(/shipments\/([^/]+)/)?.[1] ?? "";
    const shipment = [...BOARD].find((item) => item.id === id) ?? make(id, `PLП-${id.slice(1)}`, "КБ1");
    const good = () => {
      if (url.includes("item-addressees")) return json({ items: [{ item_index: "КБ1", effective: delivery }, { item_index: "КБ9", effective: { ...delivery, shipping_point: "Тула" } }] });
      if (url.includes("project-ship")) { const next = body.shipment_id ? BOARD[0] : make(`s${++made}`, `PLП-${made}`, "КБ1"); return json({ shipment: next, shipped: false, closed: false, why: "", replayed: false }); }
      if (url.endsWith("/print") || url.includes("/print?") || url.endsWith("/labels")) return json({ forms: [], labels: [] });
      if (id) return json({ shipment: { ...shipment, version: 9 }, warnings: url.endsWith("/documents") ? warnings : [] });
      return json({ addressee: { version: 2 } });
    };
    if (armed?.gate.test(url)) {
      const { name, refusal } = armed; armed = null;
      return new Promise<Response>((resolve) => { held[name] = (ok) => resolve(ok ? good() : refusal()); });
    }
    if (failing?.test(url)) { failing = null; return Promise.resolve(json({ detail: "первый сбой" }, 422)); }
    return Promise.resolve(good());
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** Страница: хранилище итогов живёт на ней, перечитывание меняет версии всех отправок — строки окна монтируются заново. */
function Page({ rows = [kb] }: { rows?: IntakeRow[] }) {
  const outcomes = useOutcomes();
  const [shipments, setShipments] = useState(BOARD);
  const [open, setOpen] = useState(0);
  const reload = async () => setShipments((now) => now.map((item) => ({ ...item, version: item.version + 1 })));
  return <>
    <button type="button" onClick={() => setOpen(0)}>убрать окно</button><button type="button" onClick={() => setOpen((turn) => turn + 1)}>новое окно</button>
    <button type="button" onClick={() => void reload()}>перечитать</button>
    {open ? <PackWindow key={open} project="П" rows={rows} shipments={shipments} rights={rights} reload={reload} outcomes={outcomes} close={() => setOpen(0)} onOpenShipment={vi.fn()} /> : <OutcomeLines outcomes={outcomes} />}
  </>;
}
/** Кнопка по имени прямо из разметки: перебор большой, а `getByRole` считает доступность всей страницы на каждый щелчок. */
const button = (name: string | RegExp, root: ParentNode = document) => {
  const found = [...root.querySelectorAll("button")].filter((item) => { const own = item.getAttribute("aria-label") ?? item.textContent!; return typeof name === "string" ? own === name : name.test(own); });
  if (found.length !== 1) throw new Error(`Кнопок «${name}»: ${found.length}`);
  return found[0];
};
const press = (name: string | RegExp, root?: ParentNode) => { const found = button(name, root); expect(found).toBeEnabled(); return act(async () => { fireEvent.click(found); }); };
const line = (title: string) => button(`Открыть ${title}`).closest("tr")!;
const tap = (title: string, name: string) => press(name, line(title));
/** Пункт меню «⋯» отправки: список открыт поверх окна, а не в строке. */
const pick = async (title: string, name: string) => { await tap(title, `Действия ${title}`); await press(name, document.querySelector(".row-action-popup")!); };
const windowOf = (title: string | RegExp) => [...document.querySelectorAll('[role="dialog"]')].find((item) => { const own = item.getAttribute("aria-label") ?? ""; return typeof title === "string" ? own === title : title.test(own); });
const agree = async (title: RegExp, name: RegExp) => { await waitFor(() => expect(windowOf(title)).toBeDefined()); await press(name, windowOf(title)); };
const send = async (where: string, name: RegExp) => {
  await screen.findByLabelText("Куда упаковать");
  fireEvent.change(screen.getByLabelText("Куда упаковать"), { target: { value: where } });
  await waitFor(() => expect(button(name)).toBeEnabled());
  await press(name);
};
const packNew = () => send("new", /^Упаковать 6 шт/);

interface Action {
  /** Ключ итога; `about` — чьё имя стоит в отказе, `done` — удача (нет — действие о ней молчит, как и раньше). */
  key: string; about: string | RegExp; done?: RegExp; gate: RegExp; press: () => Promise<unknown>;
  /** Какие вызовы `PackWindow.tsx` этим действием пройдены: вместе они — все запросы окна. */
  api: string[];
  /** Чем отвечает отказ, если не обычными 422. */
  refusal?: () => Response;
  /** Что сделать до самого действия. */
  before?: () => Promise<unknown>;
}
const MADE = /П · КБ1 · PLП-\d+/, PACKED = /^Упаковано: П · PLП-\d+$/;
const ACTIONS: Record<string, Action> = {
  "упаковать в отправку": { api: ["shippingApi.projectShip"], key: "pack", about: P1, done: /^Добавлено в PLП-1: КБ1 · 6 шт$/, gate: /project-ship/, press: () => send("p1", /^Добавить в PLП-1/) },
  "больше заказа": { api: [], key: "pack", about: "П · КБ1", done: PACKED, gate: /project-ship/, press: packNew,
    refusal: () => json({ kind: "beyond_order", detail: "отказ «больше заказа»", rows: [{ good_id: "g1", project: "П", item_index: "КБ1", ordered: "5", remainder: "1", requested: "6" }] }, 409) },
  "шаг упаковки": { api: ["shippingApi.boxes", "saveShipment", "shippingApi.issueDocument"], key: "pack", about: MADE, done: PACKED, gate: /shipments\/s\d+\/boxes/, press: packNew },
  "повторить шаг": { api: ["shippingApi.boxes"], key: "pack", about: MADE, done: PACKED, gate: /shipments\/s\d+\/boxes/, press: () => press("Повторить: Короба"),
    before: async () => { failing = /shipments\/s\d+\/boxes/; await packNew(); await waitFor(() => button("Повторить: Короба")); } },
  // После шагов: удавшаяся упаковка новой сняла бы её прежний отказ — это её же действие.
  "упаковать новой": { api: ["shippingApi.projectShip", "shippingApi.itemAddressees", "intakeApi.dispatch"], key: "pack", about: "П · КБ1", done: PACKED, gate: /project-ship/, press: packNew },
  "отгрузить": { api: ["shippingApi.action"], key: "ship", about: P1, done: /^Отгружено: П · КБ2 · PLП-1$/, gate: /p1\/ship$/, press: async () => { await tap(P1, "Отгрузить"); await agree(/^Отгрузить .*\?$/, /^Отгрузить/); } },
  "вернуть набранное": { api: ["shippingApi.unpick"], key: "unpick", about: P3, done: /^Возвращено на склад: П · КБ4 · PLП-3$/, gate: /p3\/unpick/, press: async () => { await pick(P3, "Вернуть на склад"); await agree(/^Вернуть набранное/, /^Вернуть/); } },
  "вернуть упакованное": { api: ["shippingApi.action"], key: "cancel", about: P1, done: /^Возвращено на склад: П · КБ2 · PLП-1$/, gate: /p1\/cancel/, press: async () => { await pick(P1, "Вернуть на склад"); await agree(/^Отменить заявку/, /^Вернуть и отменить/); } },
  "объединить": { api: ["shippingApi.merge"], key: "merge", about: P1, done: /^П · КБ2 · PLП-1: Объединено в PLП-2\.$/, gate: /p1\/merge/, press: async () => { await pick(P1, "Объединить с PLП-2"); await agree(/^Объединить/, /^Объединить/); } },
  "перевыпустить PL/DN": { api: [], key: "boxes", about: P1, done: /^Перевыпущены: PLП-1 и DNП-1$/, gate: /p1\/boxes/, press: async () => {
    await pick(P1, "Перевыпустить PL/DN");
    await press("Перевыпустить", windowOf(`Документы ${P1}`)); await agree(/^Перевыпустить PLП-1/, /^Перевыпустить/);
  } },
  "трек-номер": { api: ["saveShipment"], key: "track", about: P1, gate: /p1\/(head|documents)/, press: async () => {
    await press(/^вписать: /, line(P1));
    const field = line(P1).querySelector("input")!;
    fireEvent.change(field, { target: { value: "TK-1" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
  } },
  "печать PL": { api: ["printShipment"], key: "print-pl", about: P1, gate: /p1\/print/, press: () => tap(P1, "PL") },
  "печать DN": { api: ["printShipment"], key: "print-dn", about: P1, gate: /p1\/print/, press: () => tap(P1, "DN") },
  "этикетки": { api: ["printShipment"], key: "print-labels", about: P1, gate: /p1\/labels/, press: () => tap(P1, "Этикетки коробов") },
};
/** `as` — имя нажатия, когда одно действие жмут дважды. */
const start = async (name: string, as = name) => {
  const action = ACTIONS[name];
  await action.before?.();
  armed = { gate: action.gate, name: as, refusal: action.refusal ?? (() => json({ detail: `отказ «${name}»` }, 422)) };
  await action.press();
  await waitFor(() => expect(Object.keys(held)).toContain(as));
};
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
const reply = async (name: string, ok: boolean) => { await act(async () => { held[name](ok); }); for (let turn = 0; turn < 3; turn += 1) await settle(); };

const refusals = () => [...document.querySelectorAll(".act-refusal > .error-banner")].map((item) => item.textContent!);
const successes = () => [...document.querySelectorAll(".success-banner")].map((item) => item.textContent!);
/** Итог действия стоит один раз: отказ назван действием и отправкой, удача — отправкой. */
function expectTold(name: string, ok: boolean) {
  const { key, about, done } = ACTIONS[name];
  const mine = refusals().filter((text) => text.includes(`отказ «${name}»`));
  expect([name, "отказов", mine.length]).toEqual([name, "отказов", ok ? 0 : 1]);
  if (!ok) expect(mine[0]).toMatch(new RegExp(`^${actionName(key)} · ${typeof about === "string" ? about : about.source}: `));
  else if (done) expect([name, "удач", successes().filter((text) => done.test(text)).length]).toEqual([name, "удач", 1]);
}
const words = () => [...document.querySelectorAll(".warning-inline > div")].map((item) => item.textContent!);
const reopen = async () => { await press("убрать окно"); await press("новое окно"); };
const outer = () => [...document.querySelectorAll(".intake-pack > .pack-outcomes .error-banner, .intake-pack > .pack-outcomes .success-banner")].length;
/** «Документы X» показывает только итоги X, а свои окно упаковки на это время уступает ему. */
async function expectOnlyOwnInDocuments(name: string, ok: boolean) {
  for (const title of [P1, P3]) {
    if (!windowOf(`Документы ${title}`)) await pick(title, "Перевыпустить PL/DN");
    const dialog = windowOf(`Документы ${title}`)!;
    const shown = [...dialog.querySelectorAll(".act-refusal, .success-banner")].map((item) => item.textContent!);
    expect(shown.filter((text) => text.includes(`отказ «${name}»`))).toHaveLength(!ok && ACTIONS[name].about === title ? 1 : 0);
    if (ACTIONS[name].about !== title) expect(shown).toEqual([]);
    expect(outer()).toBe(0);
    await press("Закрыть окно", dialog);
  }
}

const names = Object.keys(ACTIONS);
describe.each(names)("%s", (name) => {
  describe.each(["окно открыто", "окно закрыто до ответа", "окно открыто заново до ответа"])("%s", (window) => {
    it.each([true, false])("удалось: %s", async (ok) => {
      render(<Page />);
      await press("новое окно");
      await start(name);
      await press("перечитать");  // чужое событие доски, пока ждём ответа
      if (window !== "окно открыто") await press("убрать окно");
      if (window === "окно открыто заново до ответа") await press("новое окно");
      await reply(name, ok);
      if (name === "больше заказа" && !ok && window === "окно открыто") {  // ещё не отказ: окно спрашивает
        expect(refusals()).toEqual([]);
        await press("Вернуться", windowOf("Больше заказа"));
        return;
      }
      expectTold(name, ok);
      await press("перечитать"); await press("перечитать");
      expectTold(name, ok);
      if (window === "окно закрыто до ответа") { await press("новое окно"); expectTold(name, ok); }
      await expectOnlyOwnInDocuments(name, ok);
      expectTold(name, ok);
      if (!ok) {
        await press("убрать окно");
        expectTold(name, ok);
        await press(/^Закрыть сообщение/);
        expect(refusals().filter((text) => text.includes(`отказ «${name}»`))).toEqual([]);
      }
    });
  });
});

/** Поздняя удача A из закрытого окна против отказа каждого другого действия из новых окон: никто никого не стирает. */
it.each(names)("поздний ответ «%s» чужих отказов не трогает", async (late) => {
  render(<Page />);
  await press("новое окно");
  await start(late);
  // «Больше заказа» — то же действие, что «упаковать новой»: у них одна строка.
  const others = names.filter((name) => name !== late && name !== "больше заказа");
  for (const name of others) { await reopen(); await start(name); await reopen(); await reply(name, false); }
  await reply(late, true);
  for (const name of others) expectTold(name, false);
  expectTold(late, true);
});

it("удача снимает прежний отказ той же упаковки, и из закрытого окна тоже; отказ другого действия стоит", async () => {
  render(<Page />);
  await press("новое окно");
  await start("упаковать новой"); await reply("упаковать новой", false);
  await start("печать PL"); await reply("печать PL", false);
  await press("убрать окно"); await press("новое окно");
  await start("упаковать новой"); await reply("упаковать новой", true);
  expect(refusals()).toEqual([`Печать PL · ${P1}: отказ «печать PL»`]);
  expect(successes()).toEqual(["Упаковано: П · PLП-9"]);
});

/** Одно действие нажато дважды: из закрытого окна и из нового. Прав ответ второго, в каком бы порядке они ни пришли. */
describe.each(names.filter((name) => ACTIONS[name].about !== MADE && name !== "больше заказа"))("«%s» дважды", (name) => {
  it("опоздавший отказ первого не встаёт поверх удачи второго", async () => {
    render(<Page />);
    await press("новое окно");
    await start(name, "первое"); await reopen(); await start(name, "второе");
    await reply("второе", true); await reply("первое", false);
    expectTold(name, true);
    await press("убрать окно");
    expectTold(name, true);
  });
  it("опоздавшая удача первого не стирает отказа второго и сама не теряется; второй такой же отказ — та же строка", async () => {
    render(<Page />);
    await press("новое окно");
    await start(name, "первое"); await reopen(); await start(name, "второе");
    await reply("второе", false); await reply("первое", true);
    expectTold(name, false);
    if (ACTIONS[name].done) expect(successes().filter((text) => ACTIONS[name].done!.test(text))).toHaveLength(1);
    await reopen(); await start(name, "третье"); await reply("третье", false);
    expectTold(name, false);
  });
});

it("отказ одной КБ удача другой не снимает: у упаковки в ключе набор КБ", async () => {
  render(<Page rows={ROWS} />);
  await press("новое окно");
  await start("упаковать новой"); await reply("упаковать новой", false);
  const tick = (index: string) => act(async () => { fireEvent.click(screen.getByRole("checkbox", { name: `Упаковать ${index}` })); });
  await tick("КБ1"); await tick("КБ9");
  armed = { gate: /project-ship/, name: "КБ9", refusal: () => json({}, 422) };  // отправок с такой доставкой нет — сразу новая
  await waitFor(() => expect(button(/^Упаковать 6 шт/)).toBeEnabled());
  await press(/^Упаковать 6 шт/); await waitFor(() => expect(held).toHaveProperty("КБ9")); await reply("КБ9", true);
  expect(refusals()).toEqual(["Упаковать · П · КБ1: отказ «упаковать новой»"]);
  expect(successes()).toEqual(["Упаковано: П · PLП-9"]);
});

it("слова сервера без зелёной строки названы действием и отправкой", async () => {
  warnings = ["проверьте номер у перевозчика"];
  render(<Page />);
  await press("новое окно");
  await start("трек-номер"); await press("убрать окно"); await reply("трек-номер", true);
  expect(words()).toEqual([`Трек-номер · ${P1}: проверьте номер у перевозчика`]);
});

describe("просьба перепечатать документы", () => {
  const P2 = "П · КБ3 · PLП-2", ASK = "Перепечатайте PL, DN и этикетки коробов";
  const merged = async () => { render(<Page />); await press("новое окно"); await start("объединить"); await reply("объединить", true); };
  const print = async (title: string, document: string) => { await tap(title, document); await settle(); };
  it("стоит после новых действий, перечитывания и закрытого окна, названа своей отправкой; × её убирает", async () => {
    await merged();
    expect(words()).toEqual([ASK]);
    await start("отгрузить"); await reply("отгрузить", true);
    expect(successes()).toEqual([`Отгружено: ${P1}`]);
    expect(words()).toEqual([`Объединить · ${P2}: ${ASK}`]);
    await press("перечитать"); await press("убрать окно");
    expect(words()).toEqual([`Объединить · ${P2}: ${ASK}`]);
    await press("Закрыть слова сервера: Объединить");
    expect(words()).toEqual([]);
  });
  it.each(["PL", "DN", "Этикетки коробов"])("напечатали %s этой отправки — снята, другой — стоит", async (document) => {
    await merged();
    await print(P1, document);
    expect(words()).toEqual([ASK]);
    await print(P2, document);
    expect(words()).toEqual([]);
  });
  it("печать, начатая до неё, и отказ печати её не снимают", async () => {
    render(<Page />);
    await press("новое окно");
    const hold = async (as: string) => { armed = { gate: /p2\/labels/, name: as, refusal: () => json({ detail: "принтер" }, 422) }; await tap(P2, "Этикетки коробов"); };
    await hold("раньше"); await start("объединить"); await reply("объединить", true);
    await reply("раньше", true);
    expect(words()).toEqual([ASK]);
    await hold("отказ"); await reply("отказ", false);
    expect(words()).toEqual([ASK]);
  });
});

it("в перечне — все действия окна: ни одного ключа и запроса мимо него, итоги пишет одно место", () => {
  const source = Object.values(import.meta.glob("./PackWindow.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>)[0];
  const from = source.indexOf("function useWindowActs("), to = source.indexOf("\n}\n", from);
  const hook = source.slice(from, to), rest = source.slice(0, from) + source.slice(to);
  expect(from).toBeGreaterThan(0);
  // Мимо `useWindowActs` в хранилище не пишут, и ключ каждого действия виден в исходнике словом.
  expect(rest).not.toMatch(/\boutcomes\.(?!begin\b)\w+|\b(?:tell|drop|run)\b\s*[,(}]/);
  const calls = [...rest.matchAll(/\b(?:act|beside)\(([^,]*),/g)].map((match) => match[1]);
  expect(calls.filter((key) => !/^"[\w-]+"$/.test(key))).toEqual([]);
  const keys = [...calls.map((key) => key.slice(1, -1)), ...[...hook.matchAll(/(?<!id: )`([\w-]+):\$\{/g)].map((match) => match[1])];
  const sorted = (list: string[]) => [...new Set(list)].sort();
  expect(sorted(keys)).toEqual(sorted(Object.values(ACTIONS).map(({ key }) => key)));
  const requests = [...source.matchAll(/\b(?:shippingApi|intakeApi)\.\w+|\b(?:saveShipment|printShipment)(?=\()/g)].map(([text]) => text);
  expect(sorted(requests)).toEqual(sorted(Object.values(ACTIONS).flatMap(({ api }) => api)));
  expect(source).not.toMatch(/useMutate|<Banners|printError|success-banner|<ServerSaid/);
});
