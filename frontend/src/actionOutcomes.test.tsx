import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actionName, nextPress, OutcomeLines, useOutcomes, type Outcomes } from "./actionOutcomes";
import type { DispatchShipment } from "./productionIntakeApi";
import { NoUpdWindow, ShipWithoutDataWindow } from "./ShipmentCard";

/* Правило итогов — перебором, а не случаями: действия × порядок ответов × что закрыто × чем кончились. Окна настоящие,
   третье действие идёт через тот же `run`, что кнопки страницы и карточки. После обоих ответов каждый отказ стоит на экране и
   назван своим действием, каждая удача сказана один раз, ничего не стёрто. */

const shipment = { id: "s1", version: 3, status: "Упакована", created_at: "2026-12-10T09:00:00", pl_number: "PL900К.1-1", no_upd_offered: false,
  lines: [{ id: "l1", project: "900К.1", item_index: "КБ2", picked: "5" }] } as unknown as DispatchShipment;
const TITLE = "900К.1 · КБ2 · PL900К.1-1";
const about = { id: "s1", title: TITLE };
const KEYS = ["bare", "noupd", "cancel"] as const;
type Key = typeof KEYS[number];
/** Как действие зовёт его окно и строка итога; чем кончается удача. */
const WINDOW: Partial<Record<Key, string>> = { bare: "Отметить отгруженной без данных", noupd: "Отгрузка без УПД" };
const DONE: Record<Key, string> = { bare: "Отмечена отгруженной без данных: ", noupd: "Отгрузка без УПД разрешена: ", cancel: "Заявка отменена: " };
const ENDPOINT: Record<Key, string> = { bare: "/ship", noupd: "/approve-no-upd", cancel: "/cancel" };

let answers: Partial<Record<Key, (response: Response) => void>>;
const reload = vi.fn();
beforeEach(() => {
  answers = {}; reload.mockClear();
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/no-upd-approvers")) return Promise.resolve(new Response(JSON.stringify({ approvers: [{ id: "a1", name: "Уполномоченный" }] })));
    return new Promise<Response>((resolve) => { answers[KEYS.find((key) => url.endsWith(ENDPOINT[key]))!] = resolve; });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function Card({ outcomes }: { outcomes: Outcomes }) {
  const [open, setOpen] = useState<Key[]>(["bare", "noupd"]);
  const close = (key: Key) => () => setOpen((now) => now.filter((item) => item !== key));
  const report = (key: Key) => async (told: Parameters<Outcomes["tell"]>[2]) => { outcomes.tell(`${key}:s1`, about, told); await reload(); };
  return <>
    <button type="button" onClick={() => void outcomes.run("cancel:s1", about, async () => { const response = await fetch("/api/s1/cancel"); if (!response.ok) throw new Error((await response.json()).detail); return {}; }, `Заявка отменена: ${TITLE}`, reload)}>cancel</button>
    {(["bare", "noupd"] as const).map((key) => <button key={key} type="button" onClick={close(key)}>закрыть {key}</button>)}
    {open.includes("bare") && <ShipWithoutDataWindow shipment={shipment} gaps={["трек-номер"]} close={close("bare")} report={report("bare")} />}
    {open.includes("noupd") && <NoUpdWindow shipment={shipment} close={close("noupd")} report={report("noupd")} />}
  </>;
}
function Screen() {
  const outcomes = useOutcomes();
  const [card, setCard] = useState(true);
  return <><OutcomeLines outcomes={outcomes} /><button type="button" onClick={() => setCard(false)}>закрыть карточку</button>{card && <Card outcomes={outcomes} />}</>;
}
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name, hidden: true }));
const start: Record<Key, () => void> = {
  bare: () => { fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } }); press("Отметить отгруженной"); },
  noupd: () => { fireEvent.change(screen.getByLabelText("Разрешительный ПИН"), { target: { value: "1234" } }); press("Разрешить отгрузку без УПД"); },
  cancel: () => press("cancel"),
};
const reply = (key: Key, ok: boolean) => act(async () => {
  answers[key]!(new Response(JSON.stringify(ok ? { shipment, closed: false } : { detail: `отказ ${key}` }), { status: ok ? 200 : 422 }));
  await new Promise((resolve) => setTimeout(resolve, 0));
});
/** Отказ стоит ровно один раз и назван: именем действия в строке или заголовком своего ещё открытого окна. */
function expectRefusal(key: Key) {
  const found = screen.getAllByRole("alert", { hidden: true }).filter((item) => item.textContent!.includes(`отказ ${key}`));
  expect(found).toHaveLength(1);
  const inside = found[0].closest('[role="dialog"]')?.getAttribute("aria-label");
  expect(inside ?? found[0].textContent).toContain(inside ? WINDOW[key] : `${actionName(`${key}:s1`)} · ${TITLE}: `);
}

const pairs = [["bare", "noupd"], ["bare", "cancel"], ["noupd", "cancel"]] as const;
describe.each(pairs)("%s и %s", (a, b) => {
  describe.each(["первый, потом второй", "второй, потом первый"])("отвечает %s", (order) => {
    describe.each(["окно открыто", "окно закрыто", "карточка закрыта"])("%s", (closed) => {
      it.each([[true, true], [true, false], [false, true], [false, false]])("удались: %s, %s", async (aOk, bOk) => {
        render(<Screen />);
        await screen.findByRole("option", { name: "Уполномоченный", hidden: true });
        const ok = { [a]: aOk, [b]: bOk } as Record<Key, boolean>;
        start[a](); start[b]();
        await vi.waitFor(() => expect(Object.keys(answers)).toHaveLength(2));
        if (closed === "окно закрыто") for (const key of [a, b]) if (key !== "cancel") press(`закрыть ${key}`);
        if (closed === "карточка закрыта") press("закрыть карточку");
        for (const key of order.startsWith("первый") ? [a, b] : [b, a]) await reply(key, ok[key]);
        for (const key of [a, b]) {
          const said = screen.queryAllByText((text) => text.startsWith(DONE[key]));
          expect([key, said.length]).toEqual([key, ok[key] ? 1 : 0]);
          if (ok[key]) expect(said[0]).toHaveClass("success-banner"); else expectRefusal(key);
        }
        expect(screen.queryAllByRole("alert", { hidden: true })).toHaveLength([aOk, bOk].filter((value) => !value).length);
      });
    });
  });
});

function Board({ steps }: { steps: (outcomes: Outcomes) => Record<string, () => void> }) {
  const outcomes = useOutcomes();
  return <><OutcomeLines outcomes={outcomes} own="s1" />{Object.entries(steps(outcomes)).map(([name, run]) => <button key={name} type="button" onClick={run}>{name}</button>)}</>;
}
const alerts = () => screen.queryAllByRole("alert").map((item) => item.textContent);

it("отказ снимает только своя удача или человек: чужая удача, новое нажатие и чужой отказ его не трогают", () => {
  render(<Board steps={({ tell, begin }) => ({
    "отказ A": () => tell("bare:s1", about, { error: "нет даты" }), "удача A": () => tell("bare:s1", about, { done: "отмечена" }),
    "отказ B": () => tell("pack:900К.1", undefined, { error: "нет места" }), "удача B": () => tell("pack:900К.1", undefined, { done: "упаковано" }), "новое нажатие": begin,
  })} />);
  press("отказ A"); press("отказ B");
  expect(alerts()).toEqual(["Отметить отгруженной без данных: нет даты", "Упаковать: нет места"]);
  press("удача B"); press("новое нажатие");
  expect(alerts()).toEqual(["Отметить отгруженной без данных: нет даты"]);
  expect(screen.queryByText("упаковано")).toBeNull();  // прочитанную удачу убирает нажатие человека
  press("отказ B"); press("удача A");
  expect(alerts()).toEqual(["Упаковать: нет места"]);
  press("Закрыть сообщение: Упаковать");
  expect(alerts()).toEqual([]);
  expect(screen.getByText("отмечена")).toHaveClass("success-banner");
});

it("одно действие двух отправок — две строки; сделано частично — и удача, и отказ в одной; чтение и печать стоят отдельно", () => {
  render(<Board steps={({ tell }) => ({ go: () => {
    tell("ship:s1", about, { error: "изменилась" }); tell("ship:s2", { id: "s2", title: "901К.1" }, { error: "нет трека" });
    tell("pack:900К.1", undefined, { done: "Упаковано 1 КБ", said: ["перепечатайте PL"], error: "Не упаковано 1 КБ" });
  } })} />);
  press("go");
  expect(alerts()).toEqual(["Отгрузить: изменилась", "Отгрузить · 901К.1: нет трека", "Упаковать: Не упаковано 1 КБ"]);
  expect(screen.getByText("Упаковано 1 КБ")).toHaveClass("success-banner");
  expect(within(screen.getByText("перепечатайте PL").closest(".warning-inline") as HTMLElement).getByText("перепечатайте PL")).toBeInTheDocument();
});

it("печать журнала, таблицы и карточки снимает просьбу перепечатать; своё новое слово прежнюю просьбу не стирает", () => {
  render(<Board steps={({ tell, begin, printing, drop }) => ({
    "просьба": () => tell("pack:s1:КБ1", about, { done: "Добавлено", said: ["перепечатайте PL", "проверьте УПД"] }), "нажатие": begin,
    "то же без просьбы": () => tell("pack:s1:КБ1", about, { done: "Добавлено ещё", said: ["проверьте вес"] }), "тихая удача": () => drop("pack:s1:КБ1", nextPress()),
    "печать другой": () => printing("s2")(), "печать": () => printing("s1")(),
  })} />);
  const words = () => [...document.querySelectorAll(".warning-inline > div")].map((item) => item.textContent);
  press("просьба");
  expect(words()).toEqual(["перепечатайте PL", "проверьте УПД"]);
  press("нажатие");
  expect(words()).toEqual(["Упаковать: перепечатайте PL"]);
  press("то же без просьбы");
  expect(words()).toEqual(["перепечатайте PL", "проверьте вес"]);
  press("тихая удача"); press("печать другой");
  expect(words()).toEqual(["Упаковать: перепечатайте PL"]);
  press("печать");
  expect(words()).toEqual([]);
});

it("«подождите» — не попытка: удача той, что шла, его убирает", () => {
  render(<Board steps={({ tell }) => { const first = 1e9; return { "подождите": () => tell("cancel:s1", about, { error: "подождите" }, null), "удача": () => tell("cancel:s1", about, { done: "отменена" }, first) }; }} />);
  press("подождите");
  expect(alerts()).toEqual(["Отменить заявку: подождите"]);
  press("удача");
  expect(alerts()).toEqual([]);
});
