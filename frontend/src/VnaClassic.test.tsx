// @ts-ignore — типы node в проекте не подключены, исходники читаются напрямую из src
import { readdirSync, readFileSync, statSync } from "node:fs";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AnalyserCard } from "./AnalyserCard";
import { chosenVnaWindow, keepVnaWindow } from "./vnaWindowChoice";

/* Путь назад, пока новое окно стенда не проверено на приборе: старое — рядом, на том же сеансе и калибровке. Данные выдуманные. */
declare const process: { cwd(): string };
const SRC = `${process.cwd()}/src`;
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const link = (reversed: boolean | null) => ({ instrument_id: "a7", number: "ВО.977", name: "Переход", text: "3,5 мм розетка – 3,5 мм розетка", article: "", serial_number: null, grn: "", reversed, turnable: true, source: "picked",
  set_at: null, confirmed: true, carried_over: false, status: null, f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null });
const bench = (links: object[] = []) => ({
  device: { pc_name: "ОТК-ВАЦ", agent_online: true, vna_online: true, agent_version: "2.14.0", instrument_number: "ВО.902", instrument_id: "vna", model: "Planar S50180", serial: "1", s2vna_ready: true, warmup_min: 60,
    temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null, temperatures: null }, due: [], restore_fence: null,
  session: { id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null,
    finished_at: null }], command: null, items: [], checks: [], cables: [] },
  stand: { source: "session", stored: links.length > 0, ports: [], links: [{ port: 1, links, unused: null }, { port: 2, links: [], unused: null }] } });
const NOTE = "Старое окно стенда — временно, до проверки нового на приборе · Новое окно";
let calls: string[];
function serve(links: object[] = []) {
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/production/vna-bench/state") return json(bench(links));
    if (url.startsWith("/api/production/vna-bench/history")) return json({ truncated: false, rows: [] });
    if (url.startsWith("/api/production/vna-bench/screens")) return json({ screens: [] });
    return json({ rows: [], tasks: [], instruments: [], targets: [], waiting_total: 0, generated_at: "" });
  });
}
const card = () => render(<AnalyserCard row={null} benchNumber="ВО.902" canQuality close={() => {}} />);
const isNew = () => waitFor(() => expect(document.querySelector(".vb")).not.toBeNull());
const isClassic = () => waitFor(() => { for (const css of Array.from(document.querySelectorAll("link[data-vna-classic]"))) fireEvent.load(css);   // jsdom таблиц не грузит
  expect(screen.getByRole("note")).toHaveTextContent(NOTE); expect(document.querySelector(".vnac-strip")).not.toBeNull(); expect(document.querySelector(".vb")).toBeNull(); }, { timeout: 15000 });
const old = () => screen.findByRole("button", { name: "Старое окно", hidden: true });

beforeEach(() => { window.localStorage.clear(); window.history.replaceState({}, "", "/?section=quality&tab=vna"); });
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("switches there and back on the same session: nothing is sent to the bench, the choice stays for the next opening", async () => {
  serve();
  const { unmount } = card();
  await isNew();
  expect(document.body).not.toHaveClass("vna-classic");
  fireEvent.click(await old());
  await isClassic();   // стенд пуст — без вопроса
  expect(screen.queryByRole("dialog", { name: "Перейти в старое окно?" })).not.toBeInTheDocument();
  expect(document.body).toHaveClass("vna-classic");
  expect(document.head.querySelectorAll("link[data-vna-classic]")).toHaveLength(2);
  expect(chosenVnaWindow()).toBe("classic");
  unmount();
  expect(document.body).not.toHaveClass("vna-classic");
  expect(document.head.querySelector("link[data-vna-classic]")).toBeNull();   // старых стилей на странице не осталось
  window.history.replaceState({}, "", "/?section=quality&tab=vna");   // открыли заново из меню — адрес без выбора
  card();
  await isClassic();
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  await isNew();
  expect(document.body).not.toHaveClass("vna-classic");
  expect(window.location.search).not.toContain("vna=classic");
  expect(chosenVnaWindow()).toBe("new");
  expect(calls.filter((call) => !call.startsWith("GET "))).toEqual([]);
}, 30000);

it.each([["an adapter", false], ["a turned adapter", true]])("%s on the stand: first what the old window cannot do; «Отмена» stays, the action goes", async (_name, reversed) => {
  serve([link(reversed)]);
  card();
  await isNew();
  fireEvent.click(await old());
  const question = await screen.findByRole("dialog", { name: "Перейти в старое окно?" });
  expect(question).toHaveTextContent("Перед переходом снимите переходы со схемы («Снять») — старое окно не умеет менять переходы, поставленные здесь.");
  expect(question).toHaveTextContent("Заменить там переход у КБ не получится: сервер откажет. Отказ из-за стороны перехода оно только покажет словами, план заново не прочитает.");
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Перейти в старое окно?" })).not.toBeInTheDocument());
  await isNew();
  expect(chosenVnaWindow()).toBe("new");
  fireEvent.click(await old());
  fireEvent.click(await screen.findByRole("button", { name: "Перейти в старое окно" }));
  await isClassic();
}, 30000);

it("`?vna=classic` opens the old one and is remembered; `?vna=new` brings the new one back; a closed browser storage keeps the choice in the address", () => {
  window.history.replaceState({}, "", "/?section=quality&tab=vna&vna=classic");
  expect(chosenVnaWindow()).toBe("classic");
  window.history.replaceState({}, "", "/?section=quality&tab=vna");
  expect(chosenVnaWindow()).toBe("classic");
  window.history.replaceState({}, "", "/?section=quality&tab=vna&vna=new");
  expect(chosenVnaWindow()).toBe("new");
  expect(window.location.search).toBe("?section=quality&tab=vna");
  expect(chosenVnaWindow()).toBe("new");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("closed"); });
  keepVnaWindow("classic");
  expect(window.location.search).toContain("vna=classic");
  expect(chosenVnaWindow()).toBe("classic");
});

const files = (dir: string): string[] => (readdirSync(dir) as string[]).flatMap((name) => statSync(`${dir}/${name}`).isDirectory() ? files(`${dir}/${name}`) : [`${dir}/${name}`]);
const read = (path: string) => readFileSync(path, "utf8") as string;

it("the old window is not in the bundle of the new one: the only way in is the import on demand", () => {
  const into = files(SRC).filter((path) => /\.tsx?$/u.test(path) && !path.includes("/vnaClassic/") && !/\.test\./u.test(path))
    .flatMap((path) => read(path).split("\n").filter((line) => /["']\.{1,2}\/(?:.*\/)?vnaClassic\//u.test(line)).map((line) => `${path.slice(SRC.length + 1)}: ${line.trim()}`));
  expect(into).toEqual(['AnalyserCard.tsx: const VnaClassic = lazy(() => import("./vnaClassic/VnaClassic"));']);
  // И обратно: старое живёт на своих клиенте, моделях и стилях — правка нового его не меняет.
  const own = new Set((readdirSync(`${SRC}/vnaClassic`) as string[]).map((name) => name.replace(/\.tsx?$/u, "")));
  const borrowed = files(`${SRC}/vnaClassic`).filter((path) => /\.tsx?$/u.test(path)).flatMap((path) => [...read(path).matchAll(/["']\.\.\/([^"']+)["']/gu)].map((match) => match[1]).filter((name) => own.has(name)));
  expect(borrowed).toEqual([]);
});

/** Правила таблицы стилей: селектор и объявления (внутри @media — тоже). */
function rules(css: string): { selector: string; body: string }[] {
  const text = css.replace(/\/\*[\s\S]*?\*\//gu, ""), found: { selector: string; body: string }[] = [], open: string[] = [];
  let buffer = "";
  for (const char of text) {
    if (char === "{") { open.push(buffer.trim()); buffer = ""; }
    else if (char === "}") {
      const head = open.pop() ?? "";
      if (!head.startsWith("@")) {
        let depth = 0, one = "";
        for (const letter of `${head},`) {
          depth += letter === "(" ? 1 : letter === ")" ? -1 : 0;
          if (letter === "," && depth === 0) { found.push({ selector: one.trim().replace(/\s+/gu, " "), body: buffer.trim().replace(/\s+/gu, " ") }); one = ""; } else one += letter;
        }
      }
      buffer = "";
    } else buffer += char;
  }
  return found;
}
const SHEETS = ["VnaStand.css", "VnaWizard.css"], SCOPE = ":where(.vna-classic) ";

it("the styles do not mix: every old rule lives under `.vna-classic`, and no rule of the new window reaches the old one", () => {
  const classic = [...SHEETS, "VnaClassic.css"].flatMap((name) => rules(read(`${SRC}/vnaClassic/${name}`)));
  expect(classic.length).toBeGreaterThan(400);
  expect(classic.map((rule) => rule.selector).filter((selector) => !selector.startsWith(SCOPE) && !selector.startsWith(".vna-classic-line"))).toEqual([]);
  // Правило нового окна, все классы которого есть в разметке старого, а такого же правила у старого нет.
  const markup = files(`${SRC}/vnaClassic`).filter((path) => /\.tsx$/u.test(path)).map(read).join("\n").replace(/\b(?:name|id|htmlFor)="[^"]*"/gu, ""), words = new Set(markup.match(/[A-Za-z][\w-]+/gu)), stems = [...words].filter((word) => word.length > 4 && word.endsWith("-"));
  const known = new Set(classic.map((rule) => `${rule.selector.slice(SCOPE.length)}{${rule.body}`));
  const reaches = SHEETS.flatMap((name) => rules(read(`${SRC}/${name}`))).filter((rule) => !known.has(`${rule.selector}{${rule.body}`))
    .filter((rule) => [...rule.selector.matchAll(/\.([A-Za-z][\w-]*)/gu)].every(([, name]) => words.has(name) || stems.some((stem) => name.startsWith(stem)))).map((rule) => rule.selector);
  expect(reaches).toEqual([]);
  // Имена старых таблиц — `vnac-…`: в разметке нового окна их нет.
  expect(files(SRC).filter((path) => /\.tsx?$/u.test(path) && !path.includes("/vnaClassic/") && !/\.test\./u.test(path) && read(path).includes("vnac-"))).toEqual([]);
});
