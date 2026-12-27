import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actionName, nextPress, OutcomeLines, useOutcomes, type Outcomes } from "./actionOutcomes";
import store from "./actionOutcomes.tsx?raw";
import type { DispatchShipment } from "./productionIntakeApi";
import { NoUpdWindow, ShipWithoutDataWindow, type Report } from "./ShipmentCard";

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
  const report = (key: Key) => async (told: Parameters<Outcomes["tell"]>[2], press: number) => { outcomes.tell(`${key}:s1`, about, told, press); await reload(); };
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
    "отказ A": () => tell("bare:s1", about, { error: "нет даты" }, nextPress()), "удача A": () => tell("bare:s1", about, { done: "отмечена" }, nextPress()),
    "отказ B": () => tell("pack:900К.1", undefined, { error: "нет места" }, nextPress()), "удача B": () => tell("pack:900К.1", undefined, { done: "упаковано" }, nextPress()), "новое нажатие": begin,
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
    tell("ship:s1", about, { error: "изменилась" }, nextPress()); tell("ship:s2", { id: "s2", title: "901К.1" }, { error: "нет трека" }, nextPress());
    tell("pack:900К.1", undefined, { done: "Упаковано 1 КБ", said: ["перепечатайте PL"], error: "Не упаковано 1 КБ" }, nextPress());
  } })} />);
  press("go");
  expect(alerts()).toEqual(["Отгрузить: изменилась", "Отгрузить · 901К.1: нет трека", "Упаковать: Не упаковано 1 КБ"]);
  expect(screen.getByText("Упаковано 1 КБ")).toHaveClass("success-banner");
  expect(within(screen.getByText("перепечатайте PL").closest(".warning-inline") as HTMLElement).getByText("перепечатайте PL")).toBeInTheDocument();
});

it("печать журнала, таблицы и карточки снимает просьбу перепечатать; своё новое слово прежнюю просьбу не стирает", () => {
  render(<Board steps={({ tell, begin, printing, drop }) => ({
    "просьба": () => tell("pack:s1:КБ1", about, { done: "Добавлено", said: ["перепечатайте PL", "проверьте УПД"] }, nextPress()), "нажатие": begin,
    "то же без просьбы": () => tell("pack:s1:КБ1", about, { done: "Добавлено ещё", said: ["проверьте вес"] }, nextPress()), "тихая удача": () => drop("pack:s1:КБ1", nextPress()),
    "печать другой": () => printing("s2")(), "печать": () => printing("s1")(),
  })} />);
  const words = () => [...document.querySelectorAll(".warning-inline > div")].map((item) => item.textContent);
  press("просьба");
  expect(words()).toEqual(["перепечатайте PL", "проверьте УПД"]);
  press("нажатие");
  expect(words()).toEqual(["Упаковать: перепечатайте PL"]);
  press("то же без просьбы");
  expect(words()).toEqual(["перепечатайте PL", "проверьте вес"]);
  press("нажатие"); press("тихая удача"); press("печать другой");
  expect(words()).toEqual(["Упаковать: перепечатайте PL"]);
  press("печать");
  expect(words()).toEqual([]);
});

/** Одно действие одной отправки нажато дважды: 1-е и 2-е. Перебор: в каком порядке ответили, чем, и нажал ли человек между ответами
 *  другое (прочитанная удача уходит). Удача, раз пришла, стоит, пока не прочтут; отказ виден только последнего нажатия; один отказ,
 *  когда дело сделано, не стоит никогда. */
describe.each(["run", "report"])("два нажатия одного действия, итог через %s", (way) => {
  describe.each([[1, 2], [2, 1]])("отвечают: %i, потом %i", (first, second) => {
    describe.each(["подряд", "между ответами нажали другое"])("%s", (between) => {
      it.each([[true, true], [true, false], [false, true], [false, false]])("удались: первое %s, второе %s", async (one, two) => {
        const ok: Record<number, boolean> = { 1: one, 2: two }, answer: Record<number, () => void> = {};
        const work = (n: number) => new Promise<unknown>((resolve, reject) => { answer[n] = () => ok[n] ? resolve({}) : reject(new Error(`отказ ${n}`)); });
        const go = ({ run, tell, begin }: Outcomes, n: number) => () => {
          if (way === "run") { void run("ship:s1", about, () => work(n), `Отгружено ${n}`, reload); return; }
          begin();
          const press = nextPress();
          void work(n).then(() => tell("ship:s1", about, { done: `Отгружено ${n}` }, press), (reason: Error) => tell("ship:s1", about, { error: reason.message }, press));
        };
        render(<Board steps={(outcomes) => ({ "нажать 1": go(outcomes, 1), "нажать 2": go(outcomes, 2), "другое": outcomes.begin })} />);
        const reply = (n: number) => act(async () => { answer[n](); await new Promise((resolve) => setTimeout(resolve, 0)); });
        const shown = () => ({ done: [...document.querySelectorAll(".success-banner")].map((item) => item.textContent), refused: alerts() });
        const done = (n: number) => [`Отгружено ${n}`], refused = (n: number) => [`Отгрузить: отказ ${n}`];
        press("нажать 1"); press("нажать 2");
        await reply(first);
        expect(shown()).toEqual({ done: ok[first] ? done(first) : [], refused: ok[first] ? [] : refused(first) });
        const read = between !== "подряд";
        if (read) press("другое");
        await reply(second);
        // Прочитанную удачу возвращает отказ, нажатый до того, как она пришла; отказ первого после ответа на второе — запоздал.
        const expected = ok[second] ? done(ok[first] && !read ? 2 : second) : ok[first] && (!read || second === 2) ? done(first) : [];
        expect(shown()).toEqual({ done: expected, refused: ok[2] ? [] : refused(2) });
      });
    });
  });
});

/* То же свойством, а не случаями: случайные цепочки шагов над одним действием одной отправки. Каждая повторяется по своему номеру и
   зерну; на поломке печатается самая короткая цепочка, которая её повторяет. */
const SEED = 20261227, CHAINS = 2400, LONGEST = 10;
const REST = ["прочли", "×", "откатили", "экран обновился", "читаем доску", "доска: уехала", "доска: не уехала"] as const;
type Step = { kind: "нажатие" | typeof REST[number] } | { kind: "удача" | "отказ"; of: number };
const show = (steps: Step[]) => steps.map((step) => "of" in step ? `${step.kind}(${step.of})` : step.kind).join(" → ");
function chance(seed: number) {
  let state = seed >>> 0;
  return () => { state = (state + 0x6d2b79f5) >>> 0; let mixed = Math.imul(state ^ (state >>> 15), 1 | state); mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed; return ((mixed ^ (mixed >>> 14)) >>> 0) / 2 ** 32; };
}
function chain(random: () => number): Step[] {
  const steps: Step[] = [], waiting: number[] = [];
  let count = 0;
  for (let left = 1 + Math.floor(random() * LONGEST); left > 0; left -= 1) {
    const roll = random();
    if (roll < 0.3 || (!waiting.length && roll < 0.65)) { count += 1; waiting.push(count); steps.push({ kind: "нажатие" }); }
    else if (roll < 0.65) { const [of] = waiting.splice(Math.floor(random() * waiting.length), 1); steps.push({ kind: random() < 0.5 ? "удача" : "отказ", of }); }
    else steps.push({ kind: REST[Math.floor((roll - 0.65) / 0.35 * REST.length)] ?? "прочли" });
  }
  return steps;
}
/** Проходит цепочку; вернёт, что нарушено после какого шага, или пусто. После каждого шага:
 *  I1а (дело делают один раз — «Отгрузить»): удача пришла и не откачена — отказ без неё рядом не стоит никогда;
 *  I1б (дело повторяют — короба, PL и DN): удача стоит рядом с отказом тогда и только тогда, когда его нажали до её прихода —
 *      прочитанная удача прошлого раза к новому отказу не возвращается;
 *  I2: виден отказ последнего отказанного нажатия;
 *  I3: после отката нет удачи, нажатой до него, — и той, чей ответ пришёл уже после;
 *  I4: под чужим ключом ничего нет; I5: строка одна;
 *  I6: доску начали читать после удачи, и по ней отправка не уехала — «Отгружено» не стоит, откатить могли на другом ПК;
 *  I7: отказ последнего отказанного нажатия виден, пока его не закрыли (×) и на нажатое позже не ответила удача. */
function broken(steps: Step[], action: "ship" | "boxes"): string {
  const key = `${action}:s1`, once = action === "ship";
  let outcomes!: Outcomes, bump!: () => void;
  const Host = () => { outcomes = useOutcomes(); const [, set] = useState(0); bump = () => set((now) => now + 1); return <OutcomeLines outcomes={outcomes} own="s1" />; };
  const view = render(<Host />);
  /** Номер нажатия и шаг, на котором нажали; шаг, на котором пришла удача. */
  const presses: Array<{ press: number; step: number }> = [], arrived = new Map<number, { step: number; press: number }>(), answered = new Set<number>();
  let latest = 0, rolledBack = 0, closed = 0, reading = 0, failure = "";
  /** Удачи, которых по данным доски уже нет. */
  const gone = new Set<number>();
  const standing = (of: number) => presses[of - 1].press > rolledBack && !gone.has(of);
  for (const [index, step] of steps.entries()) {
    act(() => {
      if (step.kind === "нажатие") { outcomes.begin(); presses.push({ press: nextPress(), step: index }); }
      else if (step.kind === "прочли") outcomes.begin();
      else if (step.kind === "×") { if (outcomes.lines.some((item) => item.key === key && item.error)) closed = latest; outcomes.close(key); }
      else if (step.kind === "экран обновился") bump();
      else if (step.kind === "читаем доску") reading = nextPress();
      else if (step.kind === "доска: уехала" || step.kind === "доска: не уехала") {
        const press = reading || nextPress(), left = step.kind === "доска: уехала"; reading = 0;
        outcomes.board(press, [{ id: "s1", status: left ? "Отгружена" : "Упакована" }, { id: "s2", status: "Новая" }]);
        if (once && !left) for (const [of, at] of arrived) if (at.press < press) gone.add(of);
      }
      else if (step.kind === "откатили") { outcomes.begin(); const press = nextPress(); outcomes.tell("unship:s1", about, { done: "Откачено" }, press); if (once) rolledBack = press; }
      else if ("of" in step && presses[step.of - 1] && !answered.has(step.of)) {
        const { press } = presses[step.of - 1]; answered.add(step.of);
        if (step.kind === "удача") { outcomes.tell(key, about, { done: `Сделано ${step.of}` }, press); arrived.set(step.of, { step: index, press: nextPress() }); }
        else { outcomes.tell(key, about, { error: `отказ ${step.of}` }, press); latest = Math.max(latest, step.of); }
      }
    });
    const done = [...view.container.querySelectorAll(".success-banner")].map((item) => item.textContent!.match(/Сделано (\d+)/)?.[1]).filter(Boolean).map(Number);
    const refused = [...view.container.querySelectorAll("[role=alert]")].map((item) => Number(item.textContent!.match(/отказ (\d+)$/)![1]));
    const keys = outcomes.lines.map((item) => item.key);
    const since = refused.length ? presses[refused[0] - 1].step : 0;
    if (once && refused.length && !done.length && [...arrived.keys()].some(standing)) failure = "I1а: отказ без удачи рядом";
    else if (!once && refused.length && !done.length && [...arrived.values()].some((at) => at.step > since)) failure = "I1б: отказ стёр удачу, пришедшую после его нажатия";
    else if (!once && refused.length && done.some((of) => arrived.get(of)!.step < since)) failure = "I1б: рядом с новым отказом удача прошлого раза";
    else if (refused.some((of) => of !== latest)) failure = "I2: отказ не последнего отказанного нажатия";
    else if (latest > closed && !refused.length && ![...arrived.keys()].some((of) => of > latest)) failure = "I7: отказа не видно";
    else if (done.some((of) => presses[of - 1].press < rolledBack)) failure = "I3: стоит удача, нажатая до отката";
    else if (once && done.length && ![...arrived.keys()].some(standing)) failure = "I6: «Отгружено», хотя по доске не уехала";
    else if (keys.some((item) => item !== key && item !== "unship:s1")) failure = "I4: строка под чужим ключом";
    else if (new Set(keys).size !== keys.length || done.length > 1 || refused.length > 1) failure = "I5: строка дважды";
    if (failure) { failure = `${failure} после шага ${index + 1}: ${show(steps)}`; break; }
  }
  view.unmount();
  return failure;
}
function shortest(steps: Step[], check: (steps: Step[]) => string): string {
  for (let at = 0; at < steps.length; at += 1) { const less = steps.filter((_, index) => index !== at); if (check(less)) return shortest(less, check); }
  return check(steps);
}
function firstBroken(check: (steps: Step[]) => string): string {
  const random = chance(SEED);
  for (let number = 1; number <= CHAINS; number += 1) { const steps = chain(random); if (check(steps)) return `зерно ${SEED}, цепочка ${number}: ${shortest(steps, check)}`; }
  return "";
}

it.each([["ship", "дело делают один раз"], ["boxes", "дело повторяют"]] as const)(`свойство «%s» (%s): ${CHAINS} цепочек до ${LONGEST} шагов, зерно ${SEED}`, { timeout: 120_000 },
  (action, _what) => { expect(firstBroken((steps) => broken(steps, action))).toBe(""); });
it("границы словами: прошлая удача повторяемого дела не возвращается, удача откаченного не встаёт, доска важнее памяти", () => {
  const step = (kind: "нажатие" | typeof REST[number]) => ({ kind }) as Step, yes = (of: number): Step => ({ kind: "удача", of }), no = (of: number): Step => ({ kind: "отказ", of });
  expect(broken([step("нажатие"), yes(1), step("нажатие"), step("нажатие"), no(3)], "boxes")).toBe("");
  expect(broken([step("нажатие"), step("нажатие"), step("откатили"), no(2), yes(1)], "ship")).toBe("");
  // Откатили на другом ПК: хранилище об этом узнаёт из доски. Чтение, начатое до удачи, ничего о ней не говорит.
  expect(broken([step("нажатие"), yes(1), step("прочли"), step("доска: не уехала"), step("нажатие"), no(2)], "ship")).toBe("");
  expect(broken([step("нажатие"), step("нажатие"), step("читаем доску"), yes(1), step("доска: не уехала"), no(2)], "ship")).toBe("");
});

it("удача без своей строки («Отгружено 3 отправки») помнится: отказ другого нажатия встаёт вместе с ней; × убирает только отказ", () => {
  const before = nextPress(), late = nextPress();
  render(<Board steps={({ tell, drop }) => ({ "удача": () => drop("ship:s1", before, "Отгружено: s1"), "отказ": () => tell("ship:s1", about, { error: "изменилась" }, late) })} />);
  press("удача"); press("отказ");
  expect(alerts()).toEqual(["Отгрузить: изменилась"]);
  expect(screen.getByText("Отгружено: s1")).toHaveClass("success-banner");
  press("Закрыть сообщение: Отгрузить");
  expect(alerts()).toEqual([]);
  expect(screen.getByText("Отгружено: s1")).toBeInTheDocument();
});

/** Номер нажатия берут до запроса и отдают с ответом: взятый на ответе, он считал бы порядок прихода. Без номера не собирается (тип). */
describe("каждая запись в хранилище — с номером своего нажатия", () => {
  const sources = Object.entries(import.meta.glob("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>)
    .filter(([path]) => !/\.test\.tsx?$/.test(path) && path !== "./actionOutcomes.tsx");
  const WRITE = /\.(?:tell|drop)\(|\b(?:report|onLate|onDone)\(/;
  /** Номер взят отдельной строкой, и следом идёт запрос, а не сразу запись его итога. */
  const wrong = (text: string) => [...text.matchAll(/nextPress\(\)/g)].filter(({ index }) => {
    const rest = text.slice(index).split("\n").filter((row) => !/^\s*const \w+ = \(.*=>/.test(row)).join("\n");
    const write = rest.search(WRITE), request = rest.search(/\bawait\b/);
    return !/\w = $/.test(text.slice(0, index)) || request < 0 || (write >= 0 && write < request);
  }).length;
  it("во всех экранах", () => {
    const takers = sources.filter(([, text]) => /nextPress\(\)/.test(text));
    expect(takers.length).toBeGreaterThan(5);
    expect(takers.filter(([, text]) => wrong(text) > 0).map(([path]) => path)).toEqual([]);
    const loose = [...sources, ["./actionOutcomes.tsx", store] as const].filter(([, text]) => /\bpress\?:/.test(text)).map(([path]) => path);
    expect(loose).toEqual([]);
    expect(sources.filter(([, text]) => /outcomes\.tell\((?:[^()]|\([^()]*\))*, (?:undefined|0)\)/.test(text)).map(([path]) => path)).toEqual([]);
  });
  it("охрана ловит номер, взятый на ответе", () => {
    expect(wrong("await send(); outcomes.tell(key, about, told, nextPress());")).toBe(1);
    expect(wrong("await send(); const press = nextPress(); report(told, press); await reload();")).toBe(1);
    expect(wrong("const press = nextPress(); await send(); report(told, press);")).toBe(0);
  });
  it("тип не пускает запись без номера", () => {
    // @ts-expect-error номер нажатия обязателен
    const tell: (outcomes: Outcomes) => void = (outcomes) => outcomes.tell("ship:s1", about, { done: "Отгружено" });
    // @ts-expect-error номер нажатия обязателен
    const report: (send: Report) => void = (send) => void send({ error: "отказ" });
    expect([tell, report]).toHaveLength(2);
  });
});

it("«подождите» — не попытка: удача той, что шла, его убирает", () => {
  render(<Board steps={({ tell }) => { const first = 1e9; return { "подождите": () => tell("cancel:s1", about, { error: "подождите" }, null), "удача": () => tell("cancel:s1", about, { done: "отменена" }, first) }; }} />);
  press("подождите");
  expect(alerts()).toEqual(["Отменить заявку: подождите"]);
  press("удача");
  expect(alerts()).toEqual([]);
});
