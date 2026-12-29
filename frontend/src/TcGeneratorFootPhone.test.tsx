import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
// @ts-ignore — типы node в проекте не подключены
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";

/* Строка действий генератора на телефоне (390 px): «Удалить черновик ЭТК» уходила за левый край и не нажималась, а низ строки — под край экрана (28.12.2026). Раскладки в jsdom нет, поэтому проверяются
   обе половины: все действия стоят в строке прямыми кнопками и работают, а правило до 640 px переносит их рядами и ни одну не прячет. */
const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000390", version: 1, project: "P-390", item_index: "КБ1", product_name: "Жгут XHP 150мм", source_calculation: "", deadline: null,
  status: "Черновик", revision: 0, document: { operations: [] } as ProjectTechcard["document"], manual_operation_keys: [],
  created_at: "2026-12-28T10:00:00+01:00", updated_at: "2026-12-28T10:00:00+01:00", issued_at: null,
};
const kit: KitsetBom = { project: "P-390", index: "КБ1", name: "Жгут XHP 150мм", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: [
  { id: "k0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 }, { id: "k1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
  { id: "k2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 }] };
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
let asked: string[] = [];

beforeEach(() => {
  asked = [];
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    asked.push(path);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [{ id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 }] });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [] });
    if (path.includes("/generator-draft")) return json({ draft: null });
    return json({ metadata: null, columns: [], records: [], items: [], cards: [] });
  });
});
afterEach(() => vi.restoreAllMocks());

const foot = () => document.querySelector<HTMLElement>(".tcgen .gen-foot")!;
const names = () => within(foot()).getAllByRole("button").map((button) => button.textContent);

it("у черновика все действия обоих шагов — кнопками в строке: удаление первым, главная последней, и каждое работает", async () => {
  const onBuild = vi.fn().mockResolvedValue(true);
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  expect(names()).toEqual(["Удалить черновик ЭТК", "Поправить вручную", "Проверить ЭТК"]);
  expect([...foot().querySelectorAll("button")].map((button) => [button.classList.contains("danger"), button.classList.contains("primary")])).toEqual([[true, false], [false, false], [false, true]]);

  // Удаление — только через окно.
  fireEvent.click(within(foot()).getByRole("button", { name: "Удалить черновик ЭТК" }));
  const ask = screen.getByRole("dialog", { name: "Удалить черновик ЭТК" });
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  const before = asked.length;
  fireEvent.click(within(foot()).getByRole("button", { name: "Поправить вручную" }));
  await waitFor(() => expect(asked.slice(before).some((path) => path.includes("assembly"))).toBe(true));

  fireEvent.click(within(foot()).getByRole("button", { name: "Проверить ЭТК" }));
  expect(names()).toEqual(["← Исходные данные", "Сохранить черновик ЭТК", "Выпустить ЭТК"]);
  fireEvent.click(within(foot()).getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  fireEvent.click(within(foot()).getByRole("button", { name: "← Исходные данные" }));
  expect(names()).toContain("Удалить черновик ЭТК");
});

it("до 640 px строка переносится рядами: кнопки не уже подписи и не ниже 40 px, ни одна не спрятана", () => {
  const css = String(readFileSync("src/styles.css", "utf8")), rules = [...css.matchAll(/@media \(max-width: 640px\) \{\s*(\.tcgen \.gen-foot \{[\s\S]*?)\n\}/g)].map((found) => found[1]);
  expect(rules).toHaveLength(1);
  const rule = (selector: string) => rules[0].split("\n").map((line) => line.trim()).find((line) => line.startsWith(`${selector} {`)) ?? "";
  expect(rule(".tcgen .gen-foot")).toContain("flex-wrap: wrap");
  expect(rule(".tcgen .gen-foot > button")).toMatch(/min-height: 40px;.*white-space: nowrap/);
  expect(rule(".tcgen .gen-foot > .danger")).toMatch(/margin-right: auto/);
  // Страница листается целиком с той же ширины, что и `.workspace` без своей прокрутки: строка — у края экрана, а не на 20 px ниже.
  const page = /@media ([^{]+)\{(?:(?!@media)[\s\S])*?\.workspace \{[^}]*overflow: visible/.exec(css)![1].trim(), wide = css.lastIndexOf(".tcgen .gen-foot { bottom: -20px;");
  expect(css.indexOf(`@media ${page} { .tcgen .gen-foot { bottom: 0; } }`)).toBeGreaterThan(wide);
  // Прячется только сводка, а не действие.
  expect(rules[0].split("\n").filter((line) => /display: none|visibility: hidden/.test(line)).map((line) => line.trim())).toEqual([".tcgen .gen-foot > .gen-foot-sum { display: none; }"]);
});
