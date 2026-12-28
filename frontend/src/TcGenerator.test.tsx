import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator, opFingerprint } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { pressBuild, pressIssue, toCheck } from "./test/pressBuild";

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000001", version: 1, project: "P-100", item_index: "КБ1", product_name: "Жгут XHP 150мм",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-09-23T10:00:00+02:00", updated_at: "2026-09-23T10:00:00+02:00", issued_at: null,
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const records = (tab: string) => ({
  metadata: null, columns: [],
  records: tab === "ter" ? [{ id: "t1", tab: "ter", display_text: "XH", source_sheet: "", fields: { terArticle: "SXH-001T-P0.6", terLPlus: "5", terStep: "2.50", terApplicator: "S12" } }] : [],
});

function mockApi(extra?: (path: string, init?: RequestInit) => Response | undefined) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const custom = extra?.(path, init);
    if (custom) return custom;
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "prsA", code: "PRS", side: "A", title: "PRS_TERMINAL | Опрессовка терминалов (А)", name: "", category: "Опрессовка терминалов", steps: 1, tooling: 1 },
    ] });
    if (path.startsWith("/api/references/tech-operations?")) return json(records(new URLSearchParams(path.split("?")[1]).get("tab") || ""));
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "S12", crimp_height: "0,8", pull_force: "", by_section: [{ section: "0,12 мм²", crimp_height: "0,8", pull_force: "", applicator: "S12", range_only: false, found: true }] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

afterEach(() => vi.restoreAllMocks());

function kitOf(name: string, components: Array<{ type: string; name: string; art: string; kd?: string; qty: number }>, calc_ops: KitsetBom["calc_ops"] = []): KitsetBom {
  return {
    project: "P-100", index: "КБ1", name, run: "1", part_qty: "1", calc_source: "https://docs.google.com/spreadsheets/d/calc/edit",
    components: components.map((item, i) => ({ id: `kit-${i}`, kd: "", ...item })), calc_ops,
  };
}

const XH = [
  { type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 },
  { type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
  { type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
];

it("seeds the form from the kit and sends the SUPPLYMAP config to the build", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);

  expect(await screen.findByRole("tab", { name: "Межплатная", selected: true })).toBeInTheDocument();
  expect((await screen.findAllByText("Резка — МГТФ 0,12"))[0]).toBeInTheDocument();
  expect(screen.getAllByText("Опрессовка терминалов А1")[0]).toBeInTheDocument();
  expect(await screen.findAllByText(/Подбор по сечению: 0,12 мм² → S12/)).toHaveLength(2);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();

  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  const config = onBuild.mock.calls[0][0];
  expect(config.wires).toEqual([{ name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 2, length: 160 }]);
  expect(config.ops.map((op: { type: string }) => op.type)).toEqual(["cutWire", "prsTerm", "prsTerm"]);
  expect(config.partQty).toBe(1);
  expect(config).not.toHaveProperty("tcgen");
});

it("pairs the pin lists of both ends in order and shows the crossover under the connectors", async () => {
  mockApi();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
  const [pinsA, pinsB] = await screen.findAllByPlaceholderText("1, 3 или 1-2");
  // Подсказка про стыковку по жилам и текстовая сводка «провод · А1 → В1: 1→2» убраны (владелец 14.10): схема связей показывает то же.
  expect(screen.queryByText(/Контакты стыкуются по жилам/)).toBeNull();
  fireEvent.change(pinsA, { target: { value: "1-2" } });
  fireEvent.change(pinsB, { target: { value: "2, 1" } });
  const links = await screen.findByLabelText("Соединения по распиновке");
  expect(links).not.toHaveTextContent(/А1 → [ВБ]1/);
  expect(links.querySelectorAll("b")).toHaveLength(0);
  expect(links.querySelector(".pin-routes")).toBeNull();
  const svg = within(links).getByRole("img", { name: "Провода с контакта на контакт, сростки и хвосты" });
  expect([...svg.querySelectorAll(".pin-links-line")].map((l) => `${l.getAttribute("data-a")}→${l.getAttribute("data-b")}`)).toEqual(["А1·1→В1·2", "А1·2→В1·1"]);
});

it("adds a missing coax connector to БД.КОАКС through the references record", async () => {
  let created: unknown;
  mockApi((path, init) => {
    if (path === "/api/references/tech-operations" && init?.method === "POST") {
      created = JSON.parse(String(init.body));
      return json({ id: "c1", tab: "coax", display_text: "SMA-J", source_sheet: "", fields: {} }, 201);
    }
    return undefined;
  });
  render(<TcGenerator card={{ ...card, product_name: "Сборка RG316 150mm" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Сборка RG316 150mm", [
    { type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 },
    { type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
  ])} />);

  expect(await screen.findByRole("tab", { name: "КОАКС", selected: true })).toBeInTheDocument();
  expect(screen.getByText("⚠ «SMA-J» нет в БД.КОАКС — добавьте ниже")).toBeInTheDocument();
  expect(screen.queryByLabelText("d1 A")).toBeNull();
  fireEvent.change(screen.getByLabelText("l1 A"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить в БД.КОАКС" }));

  await waitFor(() => expect(created).toEqual({ tab: "coax", fields: {
    coaxArticle: "SMA-J", coaxWire: "RG316", l1: "4", pinType: "пайка", shieldType: "обжим", connArticle: "SMA-J",
  } }));
});

it("chooses coax stripping on the rotary machine or separately and keeps the choice in the saved form (owner 14.10)", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={{ ...card, product_name: "Сборка RG316 150mm" }} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Сборка RG316 150mm", [
    { type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 },
    { type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
    { type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
  ])} />);

  const mode = await screen.findByRole("radiogroup", { name: "Разделка" });
  expect(within(mode).getByRole("radio", { name: "Резка с разделкой на станке" })).toHaveAttribute("aria-checked", "true");
  // Ø кабеля неизвестен — большой станок; выбор технолога сохраняется.
  const machine = screen.getByRole("radiogroup", { name: "Станок" });
  expect(within(machine).getByRole("radio", { name: /BZW-50X \(большой\)/ })).toHaveAttribute("aria-checked", "true");
  fireEvent.click(within(machine).getByRole("radio", { name: /BZW-886\+Q2 \(малый\)/ }));
  expect(screen.getAllByText("Резка с разделкой (А и Б)")[0]).toBeInTheDocument();
  expect(screen.queryByText("Разделка коаксиала (А)")).toBeNull();

  fireEvent.click(within(mode).getByRole("radio", { name: "Резка, затем разделка А и Б" }));
  expect(screen.queryByRole("radiogroup", { name: "Станок" })).toBeNull();
  expect(screen.getAllByText("Разделка коаксиала (А)")[0]).toBeInTheDocument();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  const config = onBuild.mock.calls[0][0];
  // В моке только карта CUT_WIRE_auto — операции без карты в сборку не идут.
  expect(config.ops.map((op: { opKey: string }) => op.opKey)).toEqual(["coaxCut"]);
  expect(config.ops[0]).not.toHaveProperty("machine");
  expect(config.gen_state.S.coax).toMatchObject({ stripMode: "separate", machine: "small" });
});

it("a collet centre contact from БД.КОАКС selects «Цанга, без пайки» and drops the pin soldering (16.10)", async () => {
  mockApi((path) => (path.startsWith("/api/references/tech-operations?") && path.includes("tab=coax") ? json({ metadata: null, columns: [],
    records: [{ id: "c1", tab: "coax", display_text: "N-111C/8D", source_sheet: "", fields: {
      coaxArticle: "N-111C/8D", coaxWire: "8D-FB", "Тип экрана": "обжим", "Центральный контакт": "цанговый, не требует пайки", L1: "9" } }] }) : undefined));
  render(<TcGenerator card={{ ...card, product_name: "Сборка 8D-FB 1m" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Сборка 8D-FB 1m", [
    { type: "Кабель", name: "8D-FB", art: "8D-FB", qty: 1 },
    { type: "Соед", name: "N", art: "N-111C/8D", qty: 1 },
  ])} />);

  const pin = await screen.findByRole("radiogroup", { name: "Тип пина А" });
  await waitFor(() => expect(within(pin).getByRole("radio", { name: "Цанга, без пайки" })).toHaveAttribute("aria-checked", "true"));
  expect(screen.queryByText("Пайка центрального контакта (А)")).toBeNull();
  expect(screen.getAllByText("Монтаж корпуса (А) — цанговый контакт, без пайки")[0]).toBeInTheDocument();
});

it("a crimped centre contact from БД.КОАКС selects «Обжим» and the pin is pressed, not soldered (19.10)", async () => {
  mockApi((path) => (path.startsWith("/api/references/tech-operations?") && path.includes("tab=coax") ? json({ metadata: null, columns: [],
    records: [{ id: "c1", tab: "coax", display_text: "SMA-JW3", source_sheet: "", fields: {
      coaxArticle: "SMA-JW3", coaxWire: "RG-316", "Тип пина": "обжим", "Тип экрана": "обжим", L1: "2,6" } }] }) : undefined));
  render(<TcGenerator card={{ ...card, product_name: "Сборка RG-316 0,3m" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Сборка RG-316 0,3m", [
    { type: "Кабель", name: "RG-316", art: "RG-316", qty: 1 },
    { type: "Соед", name: "SMA", art: "SMA-JW3", qty: 1 },
  ])} />);

  const pin = await screen.findByRole("radiogroup", { name: "Тип пина А" });
  expect(within(pin).getAllByRole("radio").map((radio) => radio.textContent)).toEqual(["Пайка", "Пайка внутри корпуса", "Обжим", "Цанга, без пайки"]);
  await waitFor(() => expect(within(pin).getByRole("radio", { name: "Обжим" })).toHaveAttribute("aria-checked", "true"));
  expect(screen.getAllByText("Опрессовка центрального контакта (А)")[0]).toBeInTheDocument();
  expect(screen.queryByText("Пайка центрального контакта (А)")).toBeNull();
});

it("takes cut lengths and tinning from the КБn sheet of the calculation (tcCalcOps_)", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP", XH, [
    { code: "CUT_WIRE", comp: "МГТФ 0,12", n: "2", l: "0,16", req: "L=150мм" },
  ])} />);

  await waitFor(() => expect(screen.getByLabelText("Длина по чертежу")).toHaveValue("150"));
  expect(screen.queryByLabelText("Строки расчёта КБn")).not.toBeInTheDocument();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  expect(onBuild.mock.calls[0][0].wires[0].length).toBe(160);
});

it("works off the wire replaced in the calc and shows the КД article under it", async () => {
  const resolved: unknown[] = [];
  mockApi((path, init) => {
    if (path === "/api/references/technology/resolve-terminal") resolved.push(JSON.parse(String(init?.body)));
    return undefined;
  });
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", [
    { type: "Провод", name: "Силиконовый 30AWG черный", art: "Силиконовый 30AWG черный", kd: "Силиконовый 28AWG черный", qty: 0.3 },
    ...XH.slice(1),
  ])} />);

  const sheet = await screen.findByRole("region", { name: "Данные из листа" });
  expect(sheet).toHaveTextContent("Силиконовый 30AWG черныйпо КД: Силиконовый 28AWG черный");
  expect((await screen.findAllByText("Резка — Силиконовый 30AWG черный"))[0]).toBeInTheDocument();
  await waitFor(() => expect(resolved.length).toBeGreaterThan(0));
  expect(resolved.map((body) => (body as { wires: string[] }).wires)).toContainEqual(["Силиконовый 30AWG черный"]);
  expect(JSON.stringify(resolved)).not.toContain("28AWG");
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  expect(onBuild.mock.calls[0][0].wires[0]).toMatchObject({ name: "Силиконовый 30AWG черный", art: "Силиконовый 30AWG черный" });
});

it("says beside «нет нормы» why the base gives the wire nothing", async () => {
  const gap = "в ячейке есть запись о нескольких проводах в контакте — для одного провода значение не взято";
  const nothing = { applicator: "S12", crimp_height: "", pull_force: "" };
  const section = { section: "0,12 мм²", ...nothing, range_only: false, found: false };
  const shown = async (answer: unknown, line: string) => {
    mockApi((path) => (path === "/api/references/technology/resolve-terminal" ? json(answer) : undefined));
    const view = render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
    expect(await screen.findAllByText(line)).toHaveLength(2);
    view.unmount();
  };
  await shown({ ...nothing, by_section: [{ ...section, gap }] }, `Подбор по сечению: 0,12 мм² → нет нормы: ${gap}`);
  // Сечения нет в названии провода: строк по сечениям нет, причина — у всего ответа.
  await shown({ ...nothing, by_section: [], gap }, `Подбор по сечению: сечение? → нет нормы: ${gap}`);
  // Ответ прежней версии: причины нет — строка как была.
  await shown({ ...nothing, by_section: [section] }, "Подбор по сечению: 0,12 мм² → нет нормы");
});

it("shows the norm the server gave a wire: of the contact's table, the calculated one with its mark, or the reason beyond the limit", async () => {
  const near = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
  const far = "провод толще последнего в таблице контакта (22 AWG) на 4 шага по AWG, допустимо не больше 1";
  const row = { section: "0,5 мм² (20 AWG)", crimp_height: "", pull_force: "", applicator: "", range_only: false, found: false };
  const shown = async (own: Record<string, unknown>, line: string) => {
    mockApi((path) => (path === "/api/references/technology/resolve-terminal" ? json({ applicator: "S12", crimp_height: "", pull_force: "", by_section: [{ ...row, ...own }] }) : undefined));
    const view = render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
    expect(await screen.findAllByText(line)).toHaveLength(2);
    view.unmount();
  };
  await shown({ found: true, crimp_height: "0,70-0,80", pull_force: "39,2", applicator: "S12" }, "Подбор по сечению: 0,5 мм² (20 AWG) → S12, h=0,70-0,80, F=39,2");
  // Усилие у расчётной нормы — с других контактов, а пометки о нём в ответе нет: числа без неё не показываем.
  await shown({ crimp_height: "0,77-0,88", pull_force: "39,2", note: near }, `Подбор по сечению: 0,5 мм² (20 AWG) → h=0,77-0,88 (${near})`);
  await shown({ gap: far }, `Подбор по сечению: 0,5 мм² (20 AWG) → нет нормы: ${far}`);
  // Высота вне таблицы от прежнего сервера — без пометки: своей нормой производителя она не выглядит.
  await shown({ crimp_height: "0,77-0,88" }, "Подбор по сечению: 0,5 мм² (20 AWG) → h=0,77-0,88 (расчётная: нет в таблице производителя)");
});

it("names a wire that goes nowhere and a double crimp with one wire before the ETK is issued, and the build itself stays the same", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
  const [pinsA, pinsB] = await screen.findAllByPlaceholderText("1, 3 или 1-2");
  fireEvent.change(pinsA, { target: { value: "1" } });
  fireEvent.change(pinsB, { target: { value: "1" } });
  fireEvent.click(screen.getAllByRole("checkbox", { name: /Двойной обжим/ })[0]);
  for (const button of screen.getAllByRole("button", { name: "Подтвердить распиновку" })) fireEvent.click(button);
  expect(screen.getAllByText("✓ Проверена: 1 провод, прямой порядок, без контакта: № 1.2")).toHaveLength(2);

  toCheck();
  const check = screen.getByRole("region", { name: "Проверка перед выпуском" });
  expect(check).toHaveTextContent("№ 1.2 МГТФ 0,12 — на схеме нет контакта ни на одном разъёме.");
  expect(check).toHaveTextContent("А1 (XHP-2), контакт 1 — подключите второй провод или снимите двойной обжим.");
  // «К распиновке» — к разъёму, раскрытым; потом выпуск с причиной.
  const row = within(check).getAllByRole("listitem").find((item) => item.textContent?.includes("Двойной обжим с одним проводом"))!;
  fireEvent.click(within(row).getByRole("button", { name: "К распиновке" }));
  expect(await screen.findByLabelText("Контакты А1: МГТФ 0,12")).toHaveValue("1");
  toCheck();
  pressIssue("образец");
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  const texts = ["Провод не подключён: № 1.2 МГТФ 0,12 — на схеме нет контакта ни на одном разъёме", "Двойной обжим с одним проводом: А1 (XHP-2), контакт 1 — подключите второй провод или снимите двойной обжим"];
  const sent = onBuild.mock.calls[0][4] as Array<{ key: string; reason: string; form?: true }>;
  for (const text of texts) expect(sent.filter((entry) => entry.key === text).map((entry) => [entry.reason, entry.form])).toEqual([["образец", undefined], ["", true]]);
  expect(JSON.stringify(onBuild.mock.calls[0][0])).not.toMatch(/не подключён|с одним проводом/);
});

it("asks for a contact with two wires as for two — wire by wire, as the card will have it — and shows their height with its mark", async () => {
  const note = "по сумме сечений 0,24 мм² — подтвердить на пробных образцах", asked: Array<Record<string, unknown>> = [];
  mockApi((path, init) => {
    if (path !== "/api/references/technology/resolve-terminal") return undefined;
    const body = JSON.parse(String(init?.body));
    asked.push(body);
    return body.per ? json({ applicator: "S12", crimp_height: "0,9", pull_force: "11", by_section: [{ section: "2×0,12 мм² (26 AWG)", crimp_height: "0,9", pull_force: "11", applicator: "S12", range_only: false, found: true, note }] }) : undefined;
  });
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findAllByText(/Подбор по сечению/);
  // Провод в контакте один — запрос тот же, что был: ни слова о контактах.
  const one = { article: "SXH-001T-P0.6", wires: ["МГТФ 0,12"], folded: false };
  expect(asked).toEqual([one, one]);
  asked.length = 0;
  fireEvent.click(screen.getAllByRole("checkbox", { name: /Двойной обжим/ })[0]);
  await waitFor(() => expect(asked).toHaveLength(2));
  expect(asked).toEqual([{ ...one, contacts: [{ count: 2, contacts: [] }], per: 2, doubled: [] }, one]);
  expect(await screen.findByText(`Подбор по сечению: 2×0,12 мм² (26 AWG) → S12, h=0,9 (${note}), F=11`)).toBeInTheDocument();
  expect(screen.getByText("Подбор по сечению: 0,12 мм² → S12, h=0,8")).toBeInTheDocument();
});

it("shows the kit error instead of a hand-made composition", async () => {
  mockApi();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kitError="Карточка набора «P-100» не найдена" />);
  // Обход 08.12 (TC-23): не служебное «Карточка набора … не найдена», а что случилось и что нельзя.
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Проекта «P-100» больше нет — состав .* не прочитать, собрать или пересобрать ЭТК нельзя\.$/);
  expect(screen.queryByRole("button", { name: "Создать" })).not.toBeInTheDocument();
});

it("L16: the delete-draft dialog does not promise a rebuild when the project is gone", async () => {
  mockApi();
  const built = { ...card, document: { operations: [] }, updated_at: "2026-09-23T10:00:00+02:00" };
  const { unmount } = render(<TcGenerator card={built} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kitError="Карточка набора «P-100» не найдена" />);
  fireEvent.click(await screen.findByRole("button", { name: "Удалить черновик ЭТК" }));
  const dialog = await screen.findByRole("dialog", { name: "Удалить черновик ЭТК" });
  expect(dialog).toHaveTextContent("Проекта больше нет: после удаления собрать ЭТК заново будет нельзя.");
  expect(dialog).not.toHaveTextContent("можно собрать заново");
  unmount();
});

it("keeps hand-typed times through other form edits and drops them with a note only when the operation disappears", async () => {
  mockApi((path) => (path.startsWith("/api/references/tech-operations?") && path.includes("tab=op")
    ? json({ metadata: null, columns: [], records: [{ id: "o1", tab: "op", display_text: "", source_sheet: "", fields: { opNumber: "CUT_WIRE_auto", opName: "Резка", tPrep: "30", tOp: "5", tMachine: "" } }] })
    : undefined));
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);

  expect((await screen.findAllByText("Резка — МГТФ 0,12"))[0]).toBeInTheDocument();
  const prep = () => screen.getAllByLabelText(/^Подготовка, сек: /)[0];
  await waitFor(() => expect(prep()).toHaveValue("30"));
  fireEvent.change(prep(), { target: { value: "45" } });
  expect(prep()).toHaveValue("45");
  // Другая правка формы время не трогает (раньше молча возвращала 30 из БД.ОП).
  fireEvent.change(screen.getByLabelText("Длина по чертежу"), { target: { value: "200" } });
  expect(prep()).toHaveValue("45");
  expect(screen.queryByText(/введённое время снято/)).not.toBeInTheDocument();
  // Операция исчезла (кабеля нет) — время снимается, и это сказано на экране.
  fireEvent.click(screen.getByRole("button", { name: /^Удалить кабель/ }));
  expect(await screen.findByText(/операции больше нет в сборке — введённое время снято/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Понятно" }));
  expect(screen.queryByText(/введённое время снято/)).not.toBeInTheDocument();
});

it("a hand-typed time belongs to what the operation is done on: other edits keep it, another connector drops it with a note", async () => {
  mockApi((path) => (path.startsWith("/api/references/tech-operations?") && path.includes("tab=op")
    ? json({ metadata: null, columns: [], records: [{ id: "o2", tab: "op", display_text: "", source_sheet: "", fields: { opNumber: "PRS_TERMINAL", opName: "Опрессовка", tPrep: "30", tOp: "5", tMachine: "" } }] })
    : undefined));
  const kit = kitOf("Жгут XHP 150мм", [...XH, { type: "Соед", name: "Колодка XH 3", art: "XHP-3", qty: 2 }]);
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Межплатная" }));
  expect((await screen.findAllByText("Опрессовка терминалов А1"))[0]).toBeInTheDocument();
  const prs = () => screen.getByLabelText(/^Подготовка, сек: Опрессовка терминалов А1/) as HTMLInputElement;
  await waitFor(() => expect(prs()).toHaveValue("30"));
  fireEvent.change(prs(), { target: { value: "77" } });
  // Правка, не касающаяся операции, время не трогает.
  fireEvent.change(screen.getByLabelText("Длина по чертежу"), { target: { value: "200" } });
  expect(prs()).toHaveValue("77");
  expect(screen.queryByText(/введённое снято/)).not.toBeInTheDocument();
  // Сменился разъём — другая работа: время взято из БД.ОП, это сказано.
  fireEvent.change(screen.getByLabelText("Разъём А1"), { target: { value: "kit-3" } });
  expect(await screen.findByText(/изменились разъём, терминал или число/)).toBeInTheDocument();
  await waitFor(() => expect(prs()).toHaveValue("30"));
});

it("operation fingerprint: connector, terminal and the «× N» group size change it; the time-irrelevant fields do not", () => {
  const ep = (id: string, connId: string, termId = "t") => ({ id, connId, termId, method: "crimp", double: false }) as never;
  const spec = (patch: Record<string, unknown>) => ({ opKey: "prsA1", label: "Опрессовка терминалов А1…А3", type: "prs", epId: "e1", epIds: ["e1", "e2", "e3"], ...patch }) as never;
  const ends = [ep("e1", "c1"), ep("e2", "c1"), ep("e3", "c1")];
  const base = opFingerprint(spec({}), ends);
  expect(opFingerprint(spec({ marks: [{ art: "x" }] }), ends)).toBe(base);
  expect(opFingerprint(spec({}), [ep("e1", "c2"), ep("e2", "c1"), ep("e3", "c1")])).not.toBe(base);
  expect(opFingerprint(spec({}), [ep("e1", "c1", "t2"), ep("e2", "c1"), ep("e3", "c1")])).not.toBe(base);
  expect(opFingerprint(spec({ epIds: ["e1", "e2"] }), ends)).not.toBe(base);
  expect(opFingerprint(spec({ units: 4 }), ends)).not.toBe(base);
});

it("RD9: «Проверить ЭТК» → «Проверка» → «Сохранить черновик ЭТК» / «Выпустить ЭТК»; у выданной — «Выпустить ревизию N»", async () => {
  mockApi();
  const onBuild = vi.fn();
  const { unmount } = render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
  expect(await screen.findByRole("button", { name: "Проверить ЭТК" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Создать" })).not.toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Шаги генератора" })).toHaveTextContent("ЭТК ещё не собрана");
  toCheck();
  expect(screen.getByRole("button", { name: "Сохранить черновик ЭТК" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(1));
  expect(onBuild.mock.calls[0][3]).toBe("draft");
  pressIssue();
  await waitFor(() => expect(onBuild).toHaveBeenCalledTimes(2));
  expect(onBuild.mock.calls[1][3]).toBe("issue");
  unmount();
  render(<TcGenerator card={{ ...card, status: "Выдана", revision: 1 }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  expect(await screen.findByRole("button", { name: "Выпустить ревизию 2" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Сохранить черновик ЭТК" })).not.toBeInTheDocument();
});

it("RD9: без права выпуска — только «Сохранить черновик ЭТК» с причиной", async () => {
  mockApi();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} canIssue={false} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  expect(screen.queryByRole("button", { name: "Выпустить ЭТК" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сохранить черновик ЭТК" })).toHaveClass("primary");
  expect(screen.getByText(/Выпускает технолог с правом «Техкарты проектов»/)).toBeInTheDocument();
});

it("RD9: выданная ЭТК без права выпуска — ни «сохраните черновик», ни кнопок записи: ревизию выпускает другой", async () => {
  mockApi();
  render(<TcGenerator card={{ ...card, status: "Выдана", revision: 1 }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} canIssue={false} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  expect(screen.getByText("Ревизию выпускает сотрудник с правом выпуска ЭТК")).toBeInTheDocument();
  expect(screen.queryByText(/сохраните черновик/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Выпустить|Сохранить черновик ЭТК/ })).not.toBeInTheDocument();
});

/** Принятое из списка генератора — без проверок экрана (`form`: их ЭТК пишет в `document.warnings`, обход 21.12 TC-01). */
const notForm = (entries: unknown) => (Array.isArray(entries) ? entries.filter((entry) => !(entry as { form?: true }).form) : entries);
const formOnly = (entries: unknown) => (Array.isArray(entries) ? entries.filter((entry) => (entry as { form?: true }).form) : entries);
/** Проверки экрана формы «Жгут XHP 150мм» этого файла — уходят в сборку непринятыми (`reason` пустой), ЭТК пишет их в `warnings`. */
const formEntry = (key: string, text: string) => ({ key, text, reason: "", form: true });
const XH_FORM = [
  formEntry("Операция без карточки: «Монтаж в разъём А1 — XHP-2» не войдёт в ЭТК — заведите карточку операции (принятием не снимается)",
    "Операция без карточки. 3 «Монтаж в разъём А1 — XHP-2» не войдёт в ЭТК — заведите карточку операции. Принять как есть нельзя."),
  formEntry("Операция без карточки: «Монтаж в разъём Б1 — XHP-2» не войдёт в ЭТК — заведите карточку операции (принятием не снимается)",
    "Операция без карточки. 5 «Монтаж в разъём Б1 — XHP-2» не войдёт в ЭТК — заведите карточку операции. Принять как есть нельзя."),
  formEntry("Нет распиновки — разъём А1 (XHP-2): провода без номеров гнёзд (1 из 1)", "Предупреждение формы. Нет распиновки — разъём А1 (XHP-2): провода без номеров гнёзд (1 из 1)"),
  formEntry("Нет распиновки — разъём Б1 (XHP-2): провода без номеров гнёзд (1 из 1)", "Предупреждение формы. Нет распиновки — разъём Б1 (XHP-2): провода без номеров гнёзд (1 из 1)"),
  formEntry("В справочнике нет операции INS_TUT_long (карта и строка БД.ОП) — правила 7 недоступны: карта собрана по правилам 3",
    "Предупреждение формы. В справочнике нет операции INS_TUT_long (карта и строка БД.ОП) — правила 7 недоступны: карта собрана по правилам 3"),
];

it("RD9: принятое в выданной ЭТК — «Принято: причина — кто, когда»; принятие уходит в предпросмотр (у выданной это изменение)", async () => {
  mockApi();
  const accepted = { key: "Нет схемы ПФ", text: "Нет схемы ПФ. Собранная ЭТК без схемы", reason: "старая", by: "Анна Петрова", at: "2026-12-10T14:30:00+01:00" };
  const buildPreview = vi.fn(async (config: Record<string, unknown>, _accepted?: unknown) => ({
    ...card, status: "Выдана", revision: 1, changes: [], document: { operations: [{ code: "X" }], warnings: [], build_config: config, accepted_warnings: [accepted] },
  }) as unknown as ProjectTechcard);
  render(<TcGenerator card={{ ...card, status: "Выдана", revision: 1, document: { ...(card.document ?? {}), accepted_warnings: [accepted] } as ProjectTechcard["document"] }}
    busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} buildPreview={buildPreview} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  // Принятое уходит, когда его строка есть в «Проверке» — так же, как при выпуске (подпись — из строки).
  await waitFor(() => expect(notForm(buildPreview.mock.calls.at(-1)?.[1])).toEqual([
    { key: "Нет схемы ПФ", text: expect.stringMatching(/^Нет схемы ПФ\. Собранная ЭТК без схемы/), reason: "старая" }]));
  expect(formOnly(buildPreview.mock.calls.at(-1)?.[1])).toEqual(XH_FORM);
  const row = (await screen.findByText("Нет схемы ПФ.")).closest("li")!;
  expect(row).toHaveTextContent(/Принято: старая — Анна Петрова, 10\.12 \d\d:\d\d/);
  fireEvent.click(within(row).getByRole("button", { name: "Вернуть" }));
  fireEvent.click(within(row).getByRole("button", { name: "Принять как есть…" }));
  fireEvent.change(within(row).getByLabelText("Причина: Нет схемы ПФ"), { target: { value: "одна операция" } });
  fireEvent.click(within(row).getByRole("button", { name: "Принять" }));
  await waitFor(() => expect(buildPreview.mock.calls.at(-1)![1]).toContainEqual(expect.objectContaining({ key: "Нет схемы ПФ", reason: "одна операция" })));
});

it("RD9: предпросмотр шлёт принятое как выпуск — по строкам «Проверки»; исчезло предупреждение — принятое по нему не уходит", async () => {
  mockApi();
  const norm = "Операция 2 (PRS_TERM): нет нормы терминала XHP-T 0.5 для 0,5 мм² (20 AWG)";
  let calls = 0;
  const buildPreview = vi.fn(async (config: Record<string, unknown>, _accepted?: Array<{ key: string }>) => {
    calls += 1;
    // Первый ответ — без нормы терминала; дальше норму добавили, предупреждения нет.
    return { ...card, changes: null, document: { operations: [{ code: "X" }], route: { blocks: [], edges: [] }, build_config: config,
      warnings: calls === 1 ? [norm] : [] } } as unknown as ProjectTechcard;
  });
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} buildPreview={buildPreview} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  const row = (await screen.findByText("Нет нормы обжима.")).closest("li")!;
  fireEvent.click(within(row).getByRole("button", { name: "Принять как есть…" }));
  fireEvent.change(within(row).getByLabelText("Причина: Нет нормы обжима"), { target: { value: "норма будет" } });
  fireEvent.click(within(row).getByRole("button", { name: "Принять" }));
  await waitFor(() => expect(buildPreview.mock.calls.some((call) => (call[1] ?? []).some((item) => item.key === norm))).toBe(true));
  // Ответ без предупреждения: строки нет — следующий предпросмотр принятое по ней не шлёт.
  await waitFor(() => expect(notForm(buildPreview.mock.calls.at(-1)![1])).toEqual([]));
  expect(formOnly(buildPreview.mock.calls.at(-1)![1])).toEqual(XH_FORM);
  expect(screen.queryByText("Нет нормы обжима.")).toBeNull();
});

it("RD9: «Нет нормы обжима» — «Открыть терминал…» в строке открывает «Базу данных» → «Терминалы» в новой вкладке", async () => {
  mockApi();
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const buildPreview = vi.fn(async (config: Record<string, unknown>, _accepted?: unknown) => ({
    ...card, changes: null, document: { operations: [{ code: "X" }], route: { blocks: [], edges: [] }, build_config: config,
      warnings: ["Операция 2 (PRS_TERM): нет нормы терминала XHP-T 0.5 для 0,5 мм² (20 AWG)"] },
  }) as unknown as ProjectTechcard);
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} buildPreview={buildPreview} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  const row = (await screen.findByText("Нет нормы обжима.")).closest("li")!;
  expect(row).toHaveTextContent("высота обжима будет «нет в карте»");
  expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual(["Открыть терминал…", "Принять как есть…"]);
  fireEvent.click(within(row).getByRole("button", { name: "Открыть терминал…" }));
  expect(open).toHaveBeenCalledWith(expect.stringContaining("?section=references&tab=ter&q=XHP-T%200.5"), "_blank", "noopener");
  open.mockRestore();
});

it("«Маркировка по КД»: fills marks by connectors and from the harness drawing and sends them to the build", async () => {
  mockApi((path) => {
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "mark", code: "INS_MARK_HARNESS", side: "", title: "INS_MARK_HARNESS | Маркировка жгута", name: "Маркировка жгута", category: "Монтаж маркировки", steps: 1, tooling: 1 },
    ] });
    if (path === `/api/techcards/kitsets/${encodeURIComponent("P-100")}/harness/${encodeURIComponent("КБ1")}`) return json({
      document: null, version: "v1", warnings: [],
      design: { connectors: [{ id: "x1", designation: "X1", partNumber: "XHP-2" }], wires: [{ id: "w1", circuit: "708К.4КБ1" }] },
    });
    return undefined;
  });
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()}
    kit={kitOf("Жгут XHP 150мм", [...XH, { type: "Маркировка", name: "Маркировка", art: "Маркировка", qty: 1 }])} />);

  expect(await screen.findByText("бирки из состава: Маркировка × 1")).toBeInTheDocument();
  expect(screen.getByText(/Метки не заданы — в маркировку пойдут бирки из состава/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "По разъёмам" }));
  expect(screen.getByLabelText("Надпись 1")).toHaveValue("А1");
  expect(screen.getByLabelText("Материал 1")).toHaveValue("Маркировка");
  fireEvent.click(screen.getByRole("button", { name: "Из чертежа жгута" }));
  expect(await screen.findByDisplayValue("708К.4КБ1")).toBeInTheDocument();
  expect(screen.getByLabelText("Материал 4")).toHaveValue("Маркировка");
  expect(screen.getAllByRole("option", { name: "Хлястик" }).length).toBeGreaterThan(0);
  fireEvent.change(screen.getByLabelText("Материал 4"), { target: { value: "Хлястик" } });
  expect(screen.getByText("4 метки · 5 шт. на изделие")).toBeInTheDocument();

  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  const op = onBuild.mock.calls[0][0].ops.find((item: { type: string }) => item.type === "insMark");
  expect(op.templateId).toBe("mark");
  expect(op.marks.map((mark: { text: string; art: string; place: string; qty: number }) => [mark.text, mark.art, mark.place, mark.qty])).toEqual([
    ["А1", "Маркировка", "у разъёма", 1], ["Б1", "Маркировка", "у разъёма", 1], ["X1", "Маркировка", "у разъёма", 1],
    ["708К.4КБ1", "Хлястик", "на обоих концах", 2],
  ]);
});

it("«Термоусадка на жгут»: без ТТК/ТУТ в составе включённый переключатель говорит об этом, а не рисует пустую полоску", async () => {
  mockApi();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);

  (await screen.findAllByText("Резка — МГТФ 0,12"))[0];
  fireEvent.click(screen.getByRole("switch", { name: /Термоусадка на жгут/ }));
  expect(screen.getByText(/В составе проекта нет термоусадки \(ТТК\/ТУТ\)/)).toBeInTheDocument();
});

it("«Термоусадка на жгут»: ТТК из состава даёт поля отрезка и их количество", async () => {
  mockApi();
  render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()}
    kit={kitOf("Жгут XHP 150мм", [...XH, { type: "Трубка", name: "ТТК 6/3", art: "ТТК 6/3", qty: 2 }])} />);

  (await screen.findAllByText("Резка — МГТФ 0,12"))[0];
  const toggle = screen.getByRole("switch", { name: /Термоусадка на жгут/ });
  if (!(toggle as HTMLInputElement).checked) fireEvent.click(toggle);
  expect(await screen.findByLabelText("ТТК 6/3: отрезок")).toHaveValue("2000");
  expect(screen.getByLabelText("ТТК 6/3: отрезков на изделие")).toHaveValue("1");
  expect(screen.queryByText(/В составе проекта нет термоусадки/)).toBeNull();
});

it("«Маркировать изделие»: одна метка «На изделии» с хлястиком, повторное нажатие дубль не добавляет", async () => {
  mockApi();
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kitOf("Жгут XHP 150мм", XH)} />);

  (await screen.findAllByText("Резка — МГТФ 0,12"))[0];
  fireEvent.click(screen.getByRole("switch", { name: /Маркировка ветвей и изделия/ }));
  fireEvent.click(screen.getByRole("button", { name: "+ Метка" }));
  expect(screen.getByLabelText("Материал 1")).toHaveValue("Термотрубка");
  const product = screen.getByRole("button", { name: "Маркировать изделие" });
  fireEvent.click(product);
  expect(screen.getByLabelText("Что маркируем 2")).toHaveValue("Изделие КБ1");
  expect(screen.getByLabelText("Надпись 2")).toHaveValue("КБ1");
  expect(screen.getByLabelText("Материал 2")).toHaveValue("Хлястик");
  expect(screen.getByLabelText("Где 2")).toHaveValue("item");
  expect(screen.getByLabelText("На изделие 2")).toHaveValue("1");
  expect(product).toBeDisabled();
  expect(screen.queryByLabelText("Надпись 3")).toBeNull();
});

it("adds a technologist's component to the kit without reseeding the form and removes it again", async () => {
  mockApi();
  const tube = { id: "kit-3", type: "ТТК", name: "Трубка ТТК 4,8/1,6", art: "ТТК 4,8/1,6мм", kd: "", qty: "0.04", manual: true };
  const start = kitOf("Жгут XHP 150мм", XH);
  const add = vi.fn(async () => ({ bom: { ...start, components: [...start.components, tube] }, note: "КБ1 уже отправлена на комплектацию — в её заявку строка не попадёт" }));
  const remove = vi.fn(async () => start);
  function Pane() {
    const [kit, setKit] = useState(start);
    return <TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} kitEdit={{ add, remove, apply: setKit }} />;
  }
  render(<Pane />);
  const sheet = await screen.findByRole("region", { name: "Данные из листа" });
  fireEvent.click(await screen.findByRole("tab", { name: "Сложная сборка" }));
  fireEvent.click(within(sheet).getByRole("button", { name: "+ Комплектующее" }));
  const form = within(sheet).getByRole("form", { name: "Добавить комплектующее" });
  const submit = within(form).getByRole("button", { name: "Добавить в комплектацию" });
  expect(submit).toBeDisabled();
  fireEvent.change(within(form).getByLabelText("Тип"), { target: { value: "ТТК" } });
  fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "Трубка ТТК 4,8/1,6" } });
  fireEvent.change(within(form).getByLabelText("Артикул"), { target: { value: "ТТК 4,8/1,6мм" } });
  fireEvent.change(within(form).getByLabelText("Кол-во на изделие"), { target: { value: "0,04" } });
  fireEvent.click(submit);

  await waitFor(() => expect(add).toHaveBeenCalledWith({ type: "ТТК", name: "Трубка ТТК 4,8/1,6", art: "ТТК 4,8/1,6мм", per: "0,04" }));
  expect(await within(sheet).findByText("добавил технолог")).toBeInTheDocument();
  expect(within(sheet).getByRole("status")).toHaveTextContent("уже отправлена на комплектацию");
  // Состав сменился, а форма не пересеяна: выбранная вкладка осталась.
  expect(screen.getByRole("tab", { name: "Сложная сборка", selected: true })).toBeInTheDocument();

  fireEvent.click(within(sheet).getByRole("button", { name: "Убрать ТТК 4,8/1,6мм из комплектации" }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("ТТК 4,8/1,6мм"));
  await waitFor(() => expect(within(sheet).queryByText("добавил технолог")).toBeNull());
});

it("coax shield is a select per side: one «обе стороны» while A and B match, split on demand, state shape unchanged", async () => {
  mockApi();
  render(<TcGenerator card={{ ...card, product_name: "Сборка RG316 150mm" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf("Сборка RG316 150mm", [
    { type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 },
    { type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
    { type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
  ])} />);

  const both = await screen.findByRole("combobox", { name: "Экран, обе стороны" });
  expect(screen.queryByRole("radiogroup", { name: /экран/i })).toBeNull();
  expect(within(both).getAllByRole("option")).toHaveLength(3);
  expect(within(both).getAllByRole("option").map((option) => option.textContent)).toEqual(["Обжим втулки", "Пайка экрана", "Прижимной (зажим)"]);
  expect(both).toHaveValue("обжим");
  expect(screen.queryByRole("combobox", { name: "Экран, сторона А" })).toBeNull();

  fireEvent.change(both, { target: { value: "пайка" } });
  expect(screen.getByRole("combobox", { name: "Экран, обе стороны" })).toHaveValue("пайка");

  fireEvent.click(screen.getByRole("button", { name: "разные для А и Б" }));
  expect(screen.getByRole("combobox", { name: "Экран, сторона А" })).toHaveValue("пайка");
  fireEvent.change(screen.getByRole("combobox", { name: "Экран, сторона Б" }), { target: { value: "прижим" } });
  expect(screen.getByRole("combobox", { name: "Экран, сторона А" })).toHaveValue("пайка");
  expect(screen.getByRole("combobox", { name: "Экран, сторона Б" })).toHaveValue("прижим");
  expect(screen.queryByRole("button", { name: "как у А" })).toBeNull();

  // Вернули В к А — появляется «как у А», по клику снова один выбор.
  fireEvent.change(screen.getByRole("combobox", { name: "Экран, сторона Б" }), { target: { value: "пайка" } });
  fireEvent.click(screen.getByRole("button", { name: "как у А" }));
  expect(screen.getByRole("combobox", { name: "Экран, обе стороны" })).toHaveValue("пайка");
});

it("RD9: у выданной ЭТК «Проверка» показывает, что изменит ревизия; без изменений — ревизия не выпускается", async () => {
  mockApi();
  const issued = { ...card, status: "Выдана" as const, revision: 3 };
  const preview = (changes: unknown[]) => vi.fn().mockResolvedValue({ ...issued, document: { operations: [], warnings: [] }, changes });
  const same = preview([]);
  const { unmount } = render(<TcGenerator card={issued} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} buildPreview={same} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  expect(await screen.findByText("Изменений нет — новая ревизия не нужна", {}, { timeout: 4000 })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Выпустить ревизию 4" })).toBeDisabled();
  expect(screen.getByRole("region", { name: "Что изменится в ревизии 4" })).toHaveTextContent("Собранная ЭТК совпадает с выданной");
  unmount();

  const changed = preview([{ operation_key: "k", label: "Резка — МГТФ 0,12", field: "Шаг 2", old: "Зачистить 5 мм", new: "Зачистить 6 мм" }]);
  render(<TcGenerator card={issued} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} buildPreview={changed} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  toCheck();
  const table = await screen.findByRole("region", { name: "Что изменится в ревизии 4" }, { timeout: 4000 });
  await waitFor(() => expect(table).toHaveTextContent("Зачистить 6 мм"));
  expect(screen.getByRole("button", { name: "Выпустить ревизию 4" })).toBeEnabled();
});

it("RD9: отказ «ЭТК изменилась…» — блокирующая строка «Проверки» с «Открыть свежую ЭТК», форма остаётся", async () => {
  mockApi();
  const text = "ЭТК 621К.2 КБ1 изменилась после того, как вы открыли форму: сейчас черновик от 10.12.2026 13:30. Ваши правки не сохранены — перенесите их в свежую ЭТК.";
  const onBuild = vi.fn().mockRejectedValue(new Error(text));
  const onReload = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} onReload={onReload} kit={kitOf("Жгут XHP 150мм", XH)} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  pressBuild();
  const row = (await screen.findByText("ЭТК изменили, пока вы проверяли.")).closest("li")!;
  expect(row).toHaveTextContent("сейчас черновик от 10.12.2026 13:30");
  expect(screen.getByRole("button", { name: "Выпустить ЭТК" })).toBeDisabled();
  fireEvent.click(within(row).getByRole("button", { name: "Открыть свежую ЭТК" }));
  await waitFor(() => expect(onReload).toHaveBeenCalled());
  expect(screen.queryByText("ЭТК изменили, пока вы проверяли.")).not.toBeInTheDocument();
});
