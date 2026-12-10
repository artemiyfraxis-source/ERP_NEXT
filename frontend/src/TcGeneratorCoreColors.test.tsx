import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import { resetPinoutHousings } from "./PinoutDiagram";
import type { KitsetBom, ProjectTechcard } from "./api";

vi.setConfig({ testTimeout: 30_000 });

// Владелец 14.10: «цвета многожильного так и не добавил». «Межплатная» КБ1 «Кабель TC-BLS-5-BLS-5-400-RLB»: UL2575 26AWG
// без записи БД.ПРОВ — один кабель на 4 жилы, а цвета жил видно и задают в строке «Кабели» («Цвета жил»).
const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000077", version: 1, project: "621К.2", item_index: "КБ1", product_name: "Кабель TC-BLS-5-BLS-5-400-RLB",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-10-14T10:00:00+03:00", updated_at: "2026-10-14T10:00:00+03:00", issued_at: null,
};
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const DS5 = { art: "I-DS1071-SCB01X5", family: "Connfly DS1071", title: "Connfly DS1071", pitch: 2, rows: 1, cols: 5, n: 5, kind: "grid", color: "#efe6cf",
  latch: "windows", grid: [[1, 2, 3, 4, 5]] };
let prov: unknown[] = [];

beforeAll(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});
afterAll(() => { vi.unstubAllGlobals(); });
beforeEach(() => {
  resetPinoutHousings();
  window.localStorage.clear();
  prov = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.startsWith("/api/techcards/connector-families")) return json({ items: [], match: path.includes("I-DS1071-SCB01X5") ? DS5 : null });
    if (path.startsWith("/api/references/tech-operations?tab=prov")) return json({ metadata: null, columns: [], records: prov });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [] });
    if (path.includes("/harness/") && method === "GET") return json({ document: null, design: null, revision: null, warnings: [] });
    if (method !== "GET") throw new Error(`Unexpected write: ${method} ${path}`);
    return json({ metadata: null, items: [], columns: [], records: [] });
  });
});

const kitOf = (wire: string): KitsetBom => ({
  project: "621К.2", index: "КБ1", name: card.product_name, run: "50", part_qty: "50", calc_source: "", calc_ops: [],
  components: ([
    ["Соед", "I-DS1071-SCB01X5", 2], ["Терминал", "T-DS1071-SC600", 8], ["Провод", wire, 0.42], ["ТУТ", "ТУТ 6/3мм", 0.06],
  ] as Array<[string, string, number]>).map(([type, art, qty], i) => ({ id: `kit-${i}`, kd: "", type, name: art, art, qty })),
});
const palette = () => screen.getByRole("group", { name: "Провода" });
const dot = (num: string) => within(palette()).getByRole("button", { name: `Цвет жилы ${num}` });
const fill = (pin: number) => document.querySelector(`.pin-links-table[data-end="А1"] [data-pin="${pin}"] .pin-links-swatch`)?.getAttribute("fill");

it("UL2575 26AWG without a БД.ПРОВ record: 1 cable × 4 cores, uncoloured cores ask «?»", async () => {
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("UL2575 26AWG")} />);
  expect(await screen.findByLabelText("Жил в кабеле 1")).toHaveValue("4");
  expect(screen.getByLabelText("Кол-во кабеля 1")).toHaveValue("1");
  await waitFor(() => expect(within(palette()).getAllByRole("button", { name: /Цвет жилы/ })).toHaveLength(4));
  expect(dot("1.3")).toHaveAttribute("title", "выбрать цвет жилы");
  expect(dot("1.3")).toHaveTextContent("?");
  expect(screen.getByRole("button", { name: "Цвета жил: кабель 1" })).toHaveTextContent(/Цвета жил:0 из 41\?2\?3\?4\?/);
});

it("НВ4 0,2 stays a single wire ×4: no «Цвета жил»", async () => {
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("НВ4 0,2")} />);
  expect(await screen.findByLabelText("Жил в кабеле 1")).toHaveValue("1");
  expect(screen.getByLabelText("Кол-во кабеля 1")).toHaveValue("4");
  expect(screen.queryByRole("button", { name: /^Цвета жил/ })).toBeNull();
});

it("«Цвета жил»: core 3 white shows on the chip and in the scheme row; the 4-core preset fills all", async () => {
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("UL2575 26AWG")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  await waitFor(() => expect(fill(3)).toBeTruthy());
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 3" }));
  fireEvent.click(within(pop).getByRole("button", { name: "Жила 3: белый" }));
  expect(dot("1.3")).toHaveAttribute("title", "белый");
  expect(within(palette()).getAllByRole("button", { name: /^1\.3/ })[0]).toHaveTextContent("белый");
  expect(fill(3)).toBe("#ffffff");
  expect(within(pop).getByRole("group", { name: "Жила 3" })).toHaveTextContent("белый");
  // Типовой порядок — по щелчку, все четыре.
  fireEvent.click(within(pop).getByRole("button", { name: "Схема Типовой порядок цеха: красный, чёрный, белый, зелёный" }));
  expect(["1.1", "1.2", "1.3", "1.4"].map((n) => dot(n).getAttribute("title"))).toEqual(["красный", "чёрный", "белый", "зелёный"]);
  expect(open).toHaveTextContent(/1красный2чёрный3белый4зелёный/);
  // Сбросить жилу — снова «?».
  fireEvent.click(within(pop).getByRole("button", { name: "Сбросить цвет жилы 2" }));
  expect(dot("1.2")).toHaveAttribute("title", "выбрать цвет жилы");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Цвета жил кабель 1" })).toBeNull();
});

it("a БД.ПРОВ record with colours is the default; a pick overrides it, a reset returns it", async () => {
  prov = [{ id: "p1", tab: "prov", display_text: "UL2575 26AWG", source_sheet: "БД.ПРОВ",
    fields: { "Марка": "UL2575 26AWG", "Число жил": "4", "Цвета": "белый, коричневый, зелёный, жёлтый" } }];
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("UL2575 26AWG")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  await waitFor(() => expect(open).toHaveTextContent(/1белый2коричневый3зелёный4жёлтый/));
  expect(screen.getByLabelText("Кол-во кабеля 1")).toHaveValue("1");
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 2" }));
  fireEvent.click(within(pop).getByRole("button", { name: "Жила 2: красный" }));
  expect(dot("1.2")).toHaveAttribute("title", "красный");
  fireEvent.click(within(pop).getByRole("button", { name: "Сбросить цвет жилы 2" }));
  expect(dot("1.2")).toHaveAttribute("title", "коричневый");
});

it("15.10 more colours: «тёмно-синий» from the palette and a custom «болотный» are saved and painted in the scheme row", async () => {
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("UL2575 26AWG")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  await waitFor(() => expect(fill(3)).toBeTruthy());
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  fireEvent.click(within(pop).getByRole("button", { name: "Жила 1: тёмно-синий" }));
  expect(dot("1.1")).toHaveAttribute("title", "тёмно-синий");
  expect(fill(1)).toBe("#1b3a8a");
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 2" }));
  fireEvent.click(within(pop).getByRole("button", { name: "Свой цвет…" }));
  fireEvent.change(within(pop).getByLabelText("Название цвета"), { target: { value: "Болотный" } });
  fireEvent.change(within(pop).getByLabelText("Цвет (hex)"), { target: { value: "#6b7a3b" } });
  fireEvent.click(within(pop).getByRole("button", { name: "Добавить" }));
  expect(dot("1.2")).toHaveAttribute("title", "болотный");
  expect(fill(2)).toBe("#6b7a3b");
  // Свой цвет остаётся в палитре карты: его можно поставить и на другую жилу.
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 4" }));
  fireEvent.click(within(pop).getByRole("button", { name: "Жила 4: болотный" }));
  expect(fill(4)).toBe("#6b7a3b");
});

// 10.12 (713К.4, «цвета многожильного провода не могу настроить»): цвета жил — из «Цвета жил» записи многожильного
// кабеля, типовые схемы одним щелчком, двухцветная жила полосой, «Вернуть из справочника».
const LIYCY = (colors: string, cores = "4") => [{ id: "m1", tab: "cab_multi", cable_kind: "multi", display_text: "LiYCY 4x0,5", source_sheet: "БД.ПРОВ",
  fields: { "Марка": "LiYCY 4x0,5", "Число жил": cores, "Цвета": "серый (RAL 7032)", "Цвета жил": colors, "Экран": "оплётка луж. медь" } }];

it("the cable's reference «Цвета жил» fill the cores; a per-card change shows «изменено» and «Вернуть из справочника» returns them", async () => {
  prov = LIYCY("белый, коричневый, зелёный, жёлтый");
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("LiYCY 4x0,5")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  await waitFor(() => expect(open).toHaveTextContent(/4 из 4 · DIN 47100/));
  expect(open).not.toHaveClass("is-warn");
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  expect(pop).toHaveTextContent("из справочника");
  expect(within(pop).queryByRole("button", { name: "Вернуть из справочника" })).toBeNull();
  fireEvent.click(within(pop).getByRole("button", { name: "Схема Типовой порядок цеха: красный, чёрный, белый, зелёный" }));
  expect(pop).toHaveTextContent("изменено для этой КБ");
  expect(open).toHaveTextContent(/4 из 4 · Типовой порядок цеха/);
  fireEvent.click(within(pop).getByRole("button", { name: "Вернуть из справочника" }));
  expect(open).toHaveTextContent(/4 из 4 · DIN 47100/);
  expect(dot("1.2")).toHaveAttribute("title", "коричневый");
});

it("a two-colour core: base, then «Полоса» — «белый/синий» on the chip and in the pinout", async () => {
  prov = LIYCY("");
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("LiYCY 4x0,5")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  expect(open).toHaveClass("is-warn");
  expect(open).toHaveTextContent(/0 из 4/);
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  expect(pop).toHaveTextContent("в справочнике цветов нет");
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 4" }));
  expect(within(pop).getByRole("radio", { name: "Полоса" })).toBeDisabled();
  fireEvent.click(within(pop).getByRole("button", { name: "Жила 4: белый" }));
  fireEvent.click(within(pop).getByRole("radio", { name: "Полоса" }));
  fireEvent.click(within(pop).getByRole("button", { name: "Полоса жилы 4: синий" }));
  expect(dot("1.4")).toHaveAttribute("title", "белый/синий");
  expect(within(pop).getByRole("group", { name: "Жила 4" })).toHaveTextContent("белый/синий");
  fireEvent.click(within(pop).getByRole("button", { name: "Без полосы" }));
  expect(dot("1.4")).toHaveAttribute("title", "белый");
});

it("«Полоса» is off for PE and the base colour is off as a stripe; a typo in the reference is amber, not «4 из 4»", async () => {
  // Ревью #1369, п. 6 и п. 3.
  prov = LIYCY("жёлто-зелёный, белй, зелёный, жёлтый");
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("LiYCY 4x0,5")} />);
  const open = await screen.findByRole("button", { name: "Цвета жил: кабель 1" });
  await waitFor(() => expect(open).toHaveTextContent(/3 из 4/));
  expect(open).toHaveClass("is-warn");
  fireEvent.click(open);
  const pop = screen.getByRole("dialog", { name: "Цвета жил кабель 1" });
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 1" }));
  expect(within(pop).getByRole("radio", { name: "Полоса" })).toBeDisabled();
  fireEvent.click(within(pop).getByRole("button", { name: "Выбрать жилу 3" }));
  fireEvent.click(within(pop).getByRole("radio", { name: "Полоса" }));
  expect(within(pop).getByRole("button", { name: "Полоса жилы 3: зелёный" })).toBeDisabled();
  fireEvent.click(within(pop).getByRole("button", { name: "Полоса жилы 3: жёлтый" }));
  // жёлтый на зелёном — это PE, а не пара «зелёный/жёлтый» (так ГОСТ пишет «зелёно-жёлтый»)
  expect(within(pop).getByRole("group", { name: "Жила 3" })).toHaveTextContent("жёлто-зелёный");
});

it("the shield of a screened cable: a choice in the pinout — insulate, to the case, or to a contact", async () => {
  prov = LIYCY("белый, коричневый, зелёный, жёлтый");
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("LiYCY 4x0,5")} />);
  const choice = await screen.findByRole("combobox", { name: "Экран 1.Э" });
  await waitFor(() => expect(palette()).toHaveTextContent("А1·4 → В1·4"));
  expect(choice).toHaveValue("insulate");
  expect(palette()).toHaveTextContent("скрутить и изолировать");
  fireEvent.change(choice, { target: { value: "case" } });
  expect(screen.getByRole("combobox", { name: "Экран 1.Э" })).toHaveValue("case");
  expect(palette()).toHaveTextContent("на корпус");
  // Схема связей: у А1 и у В1 строка «корп.» — экран → корпус разъёма (ревью #1369, п. 5).
  await waitFor(() => expect(document.querySelectorAll('.pin-links-row.is-case[data-pin="корпус"]')).toHaveLength(2));
  expect(document.querySelector(".pin-links-row.is-case")).toHaveTextContent(/экран LiYCY 4x0,5.*на корпус/);
  // «на контакт…» — экран в руку, дальше щелчок по контакту.
  fireEvent.change(screen.getByRole("combobox", { name: "Экран 1.Э" }), { target: { value: "pin" } });
  expect(screen.getByRole("status")).toHaveTextContent("щёлкните контакт");
});
