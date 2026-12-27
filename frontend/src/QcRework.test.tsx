import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcBoardView } from "./QcBoard";
import { defectPieces, defectRows, matchPiece, pieceCounts, QcDefectsTab, replaceOptions, reworkRows, rowActions, type DefectFilter, type ReworkRow } from "./QcRework";
import cases from "./qcDefects.cases.json";
import type { QcBoard, QcBoardGroup, QcCounts, QcProject, QcRejectionPiece, QcRejectionPieces, QcRejectionRow } from "./qualityApi";

/* Вкладка «Брак и доработка» доски ОТК: коробки и изделия одной таблицей, у строки — её следующий шаг. Данные — форма
   ответа `GET /qc/rejections` шага T2 (task_id, project, item_index, version, pieces — все ключи, rework_boxes). */

const counts = (extra: Partial<QcCounts> = {}): QcCounts => ({ items: 0, idle: 0, waiting: 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0, ...extra });
const ZERO = { pending: 0, rework: 0, rechecking: 0, accepted: 0, conceded: 0, scrapped: 0, rejected_again: 0, use_as_is: 0 };
const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3600 * 1000).toISOString();

const row = (extra: Partial<QcRejectionRow> = {}): QcRejectionRow => ({
  id: "r47", box_id: "b2", box_number: "К-02", box_code: "831К.КБ4-02", item: "831К..КБ4", inspected_at: hoursAgo(30), rejected: 2,
  defect_number: "Б-0047", defect_character: "4.2.3 Обрыв жилы", defect_description: "у разъёма X2", status: "Решение принято",
  version: "v1", pieces: { ...ZERO, rework: 1, rechecking: 1 },
  decision: { id: "d47", disposition: "Доработка", decided_by: "Петров И.", decided_at: hoursAgo(26), act_reference: "ОТК-15/12" },
  task_id: "t831", project: "831К", item_index: "КБ4", inspector: "Соколова Е.", rework_boxes: [{ id: "bR", number: "000003-1", code: "831К.КБ4-03", version: 1, inspected: false }], ...extra,
});
/** КБ партией на 50 штук, 2 забраковано коробкой: одна на доработке, одна сдана снова. */
const project = (extra: Partial<QcProject> = {}): QcProject => ({
  key: "831К", project: "831К", customer: "Заказчик Север", deadline: null, last_handed_at: null, active: true, counts: counts({ items: 50, accepted: 48, rework: 1, waiting: 1 }),
  kbs: [{ task_id: "t831", task_number: "ПЗ-0831", kb: "КБ4", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 50, handed_at: null, control: "", escalated: false,
    vswr_mode: "none", vswr_norm: null, batch: true, counts: counts({ items: 50, accepted: 48, rework: 1, waiting: 1 }), last_accepted_at: null, done: false }],
  ...extra,
});
const piece = (n: number, state: QcRejectionPiece["state"], extra: Partial<QcRejectionPiece> = {}): QcRejectionPiece => ({
  serial_id: `s${n}`, position: n, number: `FRX.831К.КБ4.${n}`, short: `.КБ4.${n}`, state, released_at: hoursAgo(26), closed_at: null, closed_by: null,
  rework_box: null, ...extra,
});
const pieces = (list: QcRejectionPiece[], version = "v1"): QcRejectionPieces => ({
  inspection_id: "r47", defect_number: "Б-0047", box: "831К.КБ4-02", rejected: list.length, decision: row().decision, version, counts: {},
  task: { id: "t831", number: "ПЗ-0831", project: "831К", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 50 }, pieces: list,
});
const entryOf = (value: QcRejectionRow, batch: boolean | null = true): ReworkRow => ({ ...reworkRows([value], [project()])[0], batch });

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}
type Call = { path: string; method: string; body: unknown };
/** Сервер для окон: изделия брака и команды; ответы команд — из `answers` (путь → ответ). */
function serve(read: QcRejectionPieces[], answers: Record<string, () => Response>) {
  const calls: Call[] = [];
  let reads = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path.endsWith("/pieces")) return json(read[Math.min(reads++, read.length - 1)]);
    const answer = answers[path];
    if (answer) return answer();
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  return calls;
}
const posts = (calls: Call[]) => calls.filter((call) => call.method === "POST");

/** Коробка после доработки на доске: ждёт ОТК со своими штуками. */
const waitingBox = (id: string, available: number, taskId = "t831"): QcBoardGroup => ({ key: `box:${id}`, column: "waiting", kind: "batch", control: "", handed_at: hoursAgo(1), vswr: null, items: [],
  task: { id: taskId, number: "", project: "831К", item: "831К..КБ4", name: "", quantity: 50 }, box: { id, available, rework_of: ["Б-0047"] } as unknown as QcBoardGroup["box"] });
/** Доска к этим бракам: у каждого — его первая непроверенная коробка со всеми вернувшимися штуками. */
const boxesOf = (rejections: QcRejectionRow[]) => rejections.flatMap((one) => { const box = one.rework_boxes?.find((entry) => !entry.inspected); return box ? [waitingBox(box.id, one.pieces?.rechecking ?? 0)] : []; });
type TabProps = Partial<Omit<Parameters<typeof QcDefectsTab>[0], "rows">> & { groups?: QcBoardGroup[] };
function tab(rejections: QcRejectionRow[], { groups, projects = [project()], filter = "open", ...props }: TabProps = {}) {
  const handlers = { onChanged: vi.fn(), onDecide: vi.fn(), onOpenItem: vi.fn(), onOpenProject: vi.fn() };
  const view = render(<QcDefectsTab rows={defectRows([...boxesOf(rejections), ...(groups ?? [])], projects, rejections)} filter={filter} projects={projects} error="" canQuality canHandIn canDecide {...handlers} {...props} />);
  return { ...handlers, unmount: view.unmount };
}
const REWORK = "На доработке", BACK = "Вернулось, ждёт ОТК";
const line = (number: string, word: string) => screen.getByRole("row", { name: `${number.startsWith("Б-") ? "Брак " : ""}${number} · ${word}` });
/** Кнопки строки и пункты её «⋯» — всё, что с ней можно сделать. */
function offered(node: HTMLElement): string[] {
  const buttons = within(node).queryAllByRole("button");
  const menu = buttons.find((button) => button.getAttribute("aria-haspopup") === "menu");
  const own = buttons.filter((button) => button !== menu).map((button) => button.textContent ?? "");
  if (!menu) return own;
  fireEvent.click(menu);
  const items = within(screen.getByRole("menu")).getAllByRole("menuitem").map((item) => item.textContent ?? "");
  fireEvent.click(menu);
  return [...own, ...items];
}
/** Нажать действие строки, где бы оно ни стояло — кнопкой или в «⋯». */
function press(node: HTMLElement, label: string) {
  const button = within(node).queryByRole("button", { name: label });
  if (button) { fireEvent.click(button); return; }
  fireEvent.click(within(node).getByRole("button", { name: /^Ещё действия/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: label }));
}

afterEach(() => vi.restoreAllMocks());

it("gives every state of a box reject its own row with the pieces, the state and the next step; what is settled stands under «Решено»", () => {
  const scrapped = row({ id: "r44", defect_number: "Б-0044", rejected: 3, pieces: { ...ZERO, scrapped: 3 }, rework_boxes: [],
    decision: { id: "d44", disposition: "Списание", decided_by: "Петров И.", decided_at: hoursAgo(50), act_reference: "ОТК-12/12" } });
  const { unmount } = tab([scrapped, row()]);
  const table = screen.getByRole("table", { name: "Брак и доработка" });
  expect(within(table).getAllByRole("columnheader").map((th) => th.textContent)).toEqual(["Брак", "Откуда", "Проект", "КБ", "Изделие", "Шт", "Дефект",
    "Где и что именно", "Где сейчас", "Кто отметил", "Когда", "Следующий шаг"]);
  // Одно дело — одна строка: штука на доработке и штука, что вернулась, — две; списанные с ними не стоят.
  expect(within(table).getAllByRole("row").slice(1).map((tr) => tr.getAttribute("aria-label"))).toEqual([`Брак Б-0047 · ${BACK}`, `Брак Б-0047 · ${REWORK}`]);
  expect(within(line("Б-0047", REWORK)).getAllByRole("cell").slice(0, 10).map((td) => td.textContent)).toEqual(["Б-0047", "ОТК", "831К", "КБ4", "коробка 831К.КБ4-02", "1",
    "4.2.3 Обрыв жилы", "у разъёма X2", REWORK, "Соколова Е."]);
  // Кто отметил — кто забраковал; решение и его автор — у состояния и в окне «Изделия брака».
  expect(within(line("Б-0047", REWORK)).getByText(REWORK)).toHaveAttribute("title", expect.stringMatching(/^Решение: Доработка · ОТК-15\/12 · Петров И\. · /));
  unmount();
  tab([scrapped, row()], { filter: "closed" });
  expect(screen.getAllByRole("row").slice(1).map((tr) => tr.getAttribute("aria-label"))).toEqual(["Брак Б-0044 · Списано"]);
  expect(line("Б-0044", "Списано")).toHaveClass("quiet");
});

// Находка обхода 26.12: у списанного брака сдавать нечего. Кнопка «Сдать в ОТК» — только у штук на доработке.
it("offers no hand-in where nothing is on rework: neither scrapped by the decision nor the rest written off later", () => {
  const scrap = { id: "d", disposition: "Списание" as const, decided_by: "", decided_at: hoursAgo(5), act_reference: "А" };
  tab([row({ decision: scrap, pieces: { ...ZERO, scrapped: 2 }, rework_boxes: [] }), row({ id: "r48", defect_number: "Б-0048", pieces: { ...ZERO, scrapped: 2 }, rework_boxes: [] })], { filter: "closed" });
  expect(offered(line("Б-0047", "Списано"))).toEqual(["Исправить…"]);
  expect(offered(line("Б-0048", "Списано"))).toEqual(["Открыть"]);
});

it("reads an old answer without the T2 keys: КБ from the box item, missing counts as zero, no correction without a version", () => {
  const old: QcRejectionRow = { ...row(), pieces: { rework: 2 }, version: undefined, task_id: undefined, project: undefined, item_index: undefined, rework_boxes: undefined };
  const rows = reworkRows([old], [project()]);
  expect(rows).toHaveLength(1);
  expect(rows[0]).toMatchObject({ project: "831К", kb: "КБ4", batch: true, open: true });
  expect(pieceCounts(old)).toMatchObject({ rework: 2, rechecking: 0, accepted: 0, scrapped: 0 });
  expect(rowActions(rows[0], { canHandIn: true, canDecide: true })).toEqual({ handIn: true, scrap: true, cancel: false, replace: false });
  // Тот же номер КБ у двух проектов — проект не угадывается, а батч неизвестен (сдать можно — решит сервер).
  const twin = project({ key: "591К", project: "591К", kbs: [{ ...project().kbs[0], task_id: "t591", batch: false }] });
  expect(reworkRows([old], [project(), twin])[0]).toMatchObject({ project: "", kb: "КБ4", batch: null });
  // Брак без решения и без журнала (до 0269): все штуки ждут решения.
  expect(pieceCounts({ ...old, decision: null, pieces: undefined, rejected: 4 })).toMatchObject({ rework: 0, rechecking: 0, pending: 4 });
  // Решённый больше 7 дней назад и без долга — не на вкладке.
  const stale = { ...old, pieces: { scrapped: 2 }, decision: { ...old.decision!, decided_at: hoursAgo(24 * 9) } };
  expect(reworkRows([stale], [project()])).toEqual([]);
});

it("offers each action only to who may do it and only in the state the server accepts", () => {
  const all = { canHandIn: true, canDecide: true };
  expect(rowActions(entryOf(row()), all)).toEqual({ handIn: true, scrap: true, cancel: true, replace: true });
  // Монтажник («Задания» на правку): сдаёт и отменяет сдачу, решения не меняет.
  expect(rowActions(entryOf(row()), { canHandIn: true, canDecide: false })).toEqual({ handIn: true, scrap: false, cancel: true, replace: false });
  expect(rowActions(entryOf(row()), { canHandIn: false, canDecide: false })).toEqual({ handIn: false, scrap: false, cancel: false, replace: false });
  // КБ по изделиям — сдать по коробке сервер не даст (422): кнопки нет, списать и исправить можно.
  expect(rowActions(entryOf(row(), false), all)).toMatchObject({ handIn: false, scrap: true });
  // Коробку после доработки ОТК уже проверил — отменить сдачу нельзя.
  expect(rowActions(entryOf(row({ rework_boxes: [{ id: "bR", number: "R", inspected: true }] })), all).cancel).toBe(false);
  // Решение исправлено (уже не «Доработка») — отменить сдачу сервер не даст.
  const scrapDecision = { id: "d", disposition: "Списание" as const, decided_by: "", decided_at: hoursAgo(5), act_reference: "А" };
  expect(rowActions(entryOf(row({ decision: scrapDecision })), all).cancel).toBe(false);
  // КБ по изделиям (`by_items`) — никаких действий по коробке, решение в карточке изделия.
  const items = row({ by_items: true, pieces: { ...ZERO, rework: 2 } });
  expect(reworkRows([items], [project()])[0].batch).toBe(false);
  expect(rowActions(entryOf(items, false), all)).toEqual({ handIn: false, scrap: false, cancel: false, replace: false });
  // Ничего на доработке — ни сдать, ни списать.
  const none = row({ pieces: { ...ZERO, accepted: 1, rejected_again: 1 }, rework_boxes: [{ id: "bR", number: "R", inspected: true }] });
  expect(rowActions(entryOf(none), all)).toEqual({ handIn: false, scrap: false, cancel: false, replace: false });

  tab([row()], { canHandIn: true, canDecide: false, canQuality: false });
  expect(offered(line("Б-0047", REWORK))).toEqual(["Сдать в ОТК…"]);
  expect(offered(line("Б-0047", BACK))).toEqual(["Открыть", "Отменить сдачу…"]);   // проверяет коробку ОТК, не монтажник
});

it("offers only the corrections the T2 table allows and composes no refusal of its own", () => {
  const options = (value: QcRejectionRow) => replaceOptions(entryOf(value)).map((option) => option.disposition);
  expect(options(row())).toEqual(["Списание"]);   // одна уже сдана — «как есть» только пока все на доработке
  expect(replaceOptions(entryOf(row()))[0].hint).toBe("1 шт на доработке будут списаны; 1 шт, сданные после доработки, решит ОТК приёмкой их коробки");
  // Все на доработке — оба направления; код и класс дефекта, замер после доработки проверяет сервер.
  expect(options(row({ pieces: { ...ZERO, rework: 2 }, defect_character: "Обрыв", defect_description: "у разъёма" }))).toEqual(["Списание", "Использовать как есть"]);
  const scrap = { id: "d", disposition: "Списание" as const, decided_by: "", decided_at: hoursAgo(5), act_reference: "А" };
  expect(options(row({ decision: scrap, pieces: { ...ZERO, scrapped: 2 } }))).toEqual(["Доработка", "Использовать как есть"]);
  expect(options(row({ decision: scrap, pieces: { ...ZERO, scrapped: 1, conceded: 1 } }))).toEqual([]);
  const asIs = { ...scrap, disposition: "Использовать как есть" as const };
  expect(options(row({ decision: asIs, pieces: { ...ZERO, conceded: 2 } }))).toEqual([]);
  expect(rowActions(entryOf(row({ decision: asIs, pieces: { ...ZERO, conceded: 2 } })), { canHandIn: true, canDecide: true }).replace).toBe(false);
});

it("shows the server's refusal of «Использовать как есть» as it comes", async () => {
  const refusal = "«Использовать как есть» нельзя: у изделий FRX.831К.КБ4.17 нужен новый замер после доработки";
  serve([pieces([])], { "/api/production/qc/rejections/r47/replace-decision": () => json({ detail: refusal }, 409) });
  const { onChanged } = tab([row({ pieces: { ...ZERO, rework: 2 } })]);
  press(line("Б-0047", REWORK), "Исправить решение…");
  const dialog = await screen.findByRole("dialog", { name: "Исправить решение Б-0047" });
  fireEvent.click(within(dialog).getByRole("radio", { name: "Использовать как есть" }));
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-0047"), { target: { value: "Акт 1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на «Использовать как есть»" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(refusal);
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it("says «сплошной» in its own column only when some КБ is on full control, the whole sentence in the title", () => {
  const escalated = (vswr_mode: "sample" | "none") => project({ kbs: [{ ...project().kbs[0], escalated: true, vswr_mode }] });
  const shown = (projects: QcProject[]) => {
    const { unmount } = tab([row()], { projects });
    const header = screen.queryByRole("columnheader", { name: "Контроль" });
    const title = header ? within(line("Б-0047", REWORK)).getByText("сплошной").getAttribute("title") : null;
    unmount();
    return title;
  };
  expect(shown([escalated("sample")])).toBe("Контроль сплошной — замер каждой штуки: выборка ОТК не прошла");
  expect(shown([escalated("none")])).toBe("Контроль сплошной — проверка каждой штуки: выборка ОТК не прошла");
  expect(shown([project()])).toBeNull();
});

it("fills only the step of the one who looks at the board: checking what came back; the fitter's hand-in stays an outline", () => {
  tab([row()]);
  expect(within(line("Б-0047", BACK)).getByRole("button", { name: "Проверить 1 шт" }).className).toBe("primary small");
  expect(within(line("Б-0047", REWORK)).getByRole("button", { name: "Сдать в ОТК…" }).className).toBe("secondary small");
});

it("opens the box that came back in its project: the box by name, the project by its КБ", () => {
  const { onOpenProject } = tab([row()]);
  fireEvent.click(within(line("Б-0047", BACK)).getByRole("button", { name: "Проверить 1 шт" }));
  expect(onOpenProject).toHaveBeenCalledExactlyOnceWith(project(), undefined, "t831", { id: "bR", name: "831К.КБ4-03", missed: expect.stringContaining("831К.КБ4-03") });
});

it("keeps «Списать остаток» a quiet action: in «⋯» of the row, neither red nor primary in its window", async () => {
  serve([pieces([piece(17, "rework")])], {});
  tab([row()]);
  expect(offered(line("Б-0047", REWORK))).toEqual(["Сдать в ОТК…", "Списать остаток…", "Исправить решение…"]);
  press(line("Б-0047", REWORK), "Списать остаток…");
  expect((await screen.findByRole("button", { name: "Списать 1 шт" })).className).toBe("secondary small");
});

it("hands in fewer pieces than are on rework, picked from the list or scanned, with the version from the read", async () => {
  const calls = serve([pieces([piece(17, "rework"), piece(31, "rework"), piece(23, "rechecking", { rework_box: { id: "bR", code: "831К.КБ4-03", version: 1 } })], "v7")], {
    "/api/production/qc/rejections/r47/rework-hand-in": () => json({ box: { id: "bR2", code: "831К.КБ4-05", number: "5" }, serial_ids: ["s31"], handed: 1, rest: 1, version: "v8" }),
  });
  const { onChanged } = tab([row({ pieces: { ...ZERO, rework: 2, rechecking: 1 } })]);
  press(line("Б-0047", REWORK), "Сдать в ОТК…");
  const dialog = await screen.findByRole("dialog", { name: "Сдать после доработки Б-0047" });
  // Только штуки на доработке; сданная снова в списке не стоит.
  expect(await within(dialog).findByRole("checkbox", { name: "FRX.831К.КБ4.17" })).toBeInTheDocument();
  expect(within(dialog).queryByRole("checkbox", { name: "FRX.831К.КБ4.23" })).toBeNull();
  expect(within(dialog).getByRole("button", { name: "Сдать в ОТК" })).toBeDisabled();
  // Скан номера отмечает изделие; номер не с доработки — сказано словами, ничего не отмечено.
  const scan = within(dialog).getByLabelText("Скан номера изделия");
  fireEvent.change(scan, { target: { value: "FRX.831К.КБ4.23" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("«FRX.831К.КБ4.23» — не на доработке по браку Б-0047");
  fireEvent.change(scan, { target: { value: "frx.831к.кб4.31" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(within(dialog).getByRole("checkbox", { name: "FRX.831К.КБ4.31" })).toBeChecked();
  expect(within(dialog).getByRole("status")).toHaveTextContent("Сдаётся 1 из 2 шт — 1 шт останется на доработке");
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 1 шт в ОТК" }));
  await waitFor(() => expect(posts(calls)).toEqual([{ path: "/api/production/qc/rejections/r47/rework-hand-in", method: "POST",
    body: { numbers: ["FRX.831К.КБ4.31"], version: "v7" } }]));
  expect(await screen.findByText("Сдано после доработки 1 шт по браку Б-0047 в коробку 831К.КБ4-05 — ждёт ОТК; на доработке осталось 1 шт")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it("shows the server's 409 sentence in the window, rereads the pieces and refreshes the row", async () => {
  const calls = serve([pieces([piece(17, "rework"), piece(31, "rework")], "v1"), pieces([piece(17, "rework")], "v2")], {
    "/api/production/qc/rejections/r47/rework-hand-in": () => json({ detail: "Брак Б-0047 изменился после загрузки — обновите страницу" }, 409),
  });
  const { onChanged } = tab([row({ pieces: { ...ZERO, rework: 2 } })]);
  fireEvent.click(screen.getByRole("button", { name: "Сдать в ОТК…" }));
  const dialog = await screen.findByRole("dialog", { name: "Сдать после доработки Б-0047" });
  fireEvent.click(await within(dialog).findByRole("checkbox", { name: "Отметить все" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 2 шт в ОТК" }));
  expect(await within(dialog).findByText("Брак Б-0047 изменился после загрузки — обновите страницу")).toHaveClass("error-banner");
  expect(onChanged).toHaveBeenCalledTimes(1);
  // Изделия перечитаны: на доработке осталась одна — её версия уйдёт следующей командой.
  await waitFor(() => expect(within(dialog).queryByRole("checkbox", { name: "FRX.831К.КБ4.31" })).toBeNull());
  expect(calls.filter((call) => call.path.endsWith("/pieces"))).toHaveLength(2);
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

it("cancels a hand-in box by its own version with a reason, only for boxes ОТК has not inspected", async () => {
  const boxR = { id: "bR", code: "831К.КБ4-03", version: 2 };
  const calls = serve([pieces([piece(17, "rework"), piece(23, "rechecking", { rework_box: boxR }), piece(9, "accepted", { rework_box: { id: "bOld", code: "831К.КБ4-01", version: 3 } })], "v3")], {
    "/api/production/qc/rework-boxes/bR/cancel": () => json({ inspection_id: "r47", box_id: "bR", serial_ids: ["s23"], pieces: 1, version: "v4" }),
  });
  tab([row({ rework_boxes: [{ id: "bR", number: "3", code: "831К.КБ4-03", version: 1, inspected: false }, { id: "bOld", number: "1", code: "831К.КБ4-01", version: 3, inspected: true }] })]);
  press(line("Б-0047", BACK), "Отменить сдачу…");
  const dialog = await screen.findByRole("dialog", { name: "Отменить сдачу после доработки Б-0047" });
  const boxes = await within(dialog).findByRole("table", { name: "Коробки после доработки" });
  expect(within(boxes).getAllByRole("row")).toHaveLength(2);
  expect(within(boxes).getByText("831К.КБ4-03")).toBeInTheDocument();
  expect(within(boxes).getByText("FRX.831К.КБ4.23")).toBeInTheDocument();
  // Причина обязательна (сервер ответит 422 без неё) — без неё кнопка не нажимается.
  expect(within(boxes).getByRole("button", { name: "Отменить сдачу 1 шт" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Почему сдача отменяется"), { target: { value: " Сдал не те штуки " } });
  fireEvent.click(within(boxes).getByRole("button", { name: "Отменить сдачу 1 шт" }));
  // Версия — коробки R из свежего чтения брака (2), не строки доски (1).
  await waitFor(() => expect(posts(calls)).toEqual([{ path: "/api/production/qc/rework-boxes/bR/cancel", method: "POST",
    body: { version: 2, reason: "Сдал не те штуки" } }]));
  expect(await screen.findByText("Сдача коробки 831К.КБ4-03 отменена — 1 шт снова «На доработке» по браку Б-0047")).toBeInTheDocument();
});

it("corrects the decision with the act and the version, only the possible direction offered", async () => {
  const calls = serve([pieces([])], {
    "/api/production/qc/rejections/r47/replace-decision": () => json({ decision: { ...row().decision, disposition: "Списание" }, pieces: 1, box: null, version: "v2" }),
  });
  tab([row()]);
  press(line("Б-0047", REWORK), "Исправить решение…");
  const dialog = await screen.findByRole("dialog", { name: "Исправить решение Б-0047" });
  expect(within(dialog).getByText(/Сейчас:/)).toHaveTextContent("Сейчас: Доработка · акт ОТК-15/12 · Петров И.");
  expect(within(dialog).getByText(/^Забраковано/)).toHaveTextContent("Забраковано 2 шт: на доработке 1 · вернулось, ждёт ОТК 1");
  expect(within(dialog).queryByRole("radio", { name: "Доработка" })).toBeNull();
  expect(within(dialog).queryByRole("radio", { name: "Использовать как есть" })).toBeNull();   // одна уже сдана — сервер не даст
  fireEvent.click(within(dialog).getByRole("radio", { name: "Списание" }));
  expect(within(dialog).getByRole("button", { name: "Исправить на «Списание»" })).toBeDisabled();   // акт обязателен
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-0047"), { target: { value: " Акт ОТК-17/12 " } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на «Списание»" }));
  await waitFor(() => expect(posts(calls)).toEqual([{ path: "/api/production/qc/rejections/r47/replace-decision", method: "POST",
    body: { disposition: "Списание", act_reference: "Акт ОТК-17/12", version: "v1" } }]));
  expect(await screen.findByText("Решение по браку Б-0047 исправлено: Списание")).toBeInTheDocument();
});

it("keeps the window with the warning when the correction puts the КБ over its run, and takes the board's message only after it is read", async () => {
  const text = "По КБ4 теперь запущено 51 из 50 шт — на 1 больше тиража: замена уже запущена (ПЗ-0902)";
  const calls = serve([pieces([])], {
    "/api/production/qc/rejections/r47/replace-decision": () => json({ decision: { ...row().decision, disposition: "Доработка" }, pieces: 2, box: null, version: "v2",
      overrun: { launched: 51, written_off: 0, run: 50, over: 1, replacements: ["ПЗ-0902"], text } }),
  });
  const { onChanged } = tab([row({ pieces: { ...ZERO, scrapped: 2 }, rework_boxes: [], decision: { ...row().decision!, disposition: "Списание" } })], { filter: "closed" });
  press(line("Б-0047", "Списано"), "Исправить…");
  const dialog = await screen.findByRole("dialog", { name: "Исправить решение Б-0047" });
  fireEvent.click(within(dialog).getByRole("radio", { name: "Доработка" }));
  fireEvent.change(within(dialog).getByLabelText("Акт для Б-0047"), { target: { value: "Акт 2" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Исправить на «Доработка»" }));

  const warning = await within(dialog).findByText(text);
  expect(warning).toHaveFocus();   // не кнопка: Enter сканера предупреждение не закроет
  expect(within(dialog).getByText(/^Решение исправлено/)).toHaveTextContent("Решение исправлено: Доработка · акт Акт 2");
  expect(within(dialog).queryByRole("radio")).toBeNull();
  expect(posts(calls)).toHaveLength(1);
  expect(onChanged).toHaveBeenCalledTimes(1);   // решение записано — доска перечитана сразу
  fireEvent.click(within(dialog).getByRole("button", { name: "Понятно" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Решение по браку Б-0047 исправлено: Доработка")).toBeInTheDocument();
  expect(posts(calls)).toHaveLength(1);
});

it("writes off the rest of the rework with the count the person saw and the reason; a 422 stays in the window", async () => {
  let refuse = true;
  const calls = serve([pieces([piece(17, "rework"), piece(31, "rework")])], {
    "/api/production/qc/rejections/r47/scrap-rework-rest": () => (refuse
      ? json({ detail: "Списать остаток можно только у брака коробки с решением «Доработка»" }, 422) : json({ inspection_id: "r47", scrapped: 2 })),
  });
  const { onChanged } = tab([row({ pieces: { ...ZERO, rework: 2 } })]);
  press(line("Б-0047", REWORK), "Списать остаток…");
  const dialog = await screen.findByRole("dialog", { name: "Списать остаток доработки Б-0047" });
  expect(await within(dialog).findByText(/будут списаны/)).toHaveTextContent("На доработке 2 шт — будут списаны: FRX.831К.КБ4.17, FRX.831К.КБ4.31");
  expect(within(dialog).getByRole("button", { name: "Списать 2 шт" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Почему списывается"), { target: { value: "Изолятор треснул" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Списать 2 шт" }));
  expect(await within(dialog).findByText("Списать остаток можно только у брака коробки с решением «Доработка»")).toBeInTheDocument();
  expect(onChanged).toHaveBeenCalledTimes(1);
  refuse = false;
  fireEvent.click(within(dialog).getByRole("button", { name: "Списать 2 шт" }));
  expect(await screen.findByText("Списано с доработки 2 шт по браку Б-0047")).toBeInTheDocument();
  expect(posts(calls).map((call) => call.body)).toEqual([{ pieces: 2, reason: "Изолятор треснул" }, { pieces: 2, reason: "Изолятор треснул" }]);
});

it("opens the pieces of a reject by a row click with the shop's word for each state", async () => {
  serve([pieces([piece(7, "accepted", { closed_at: hoursAgo(2), closed_by: "Сидорова А.", rework_box: { id: "bR", code: "831К.КБ4-03", version: 2 } }),
    piece(9, "rejected_again"), piece(12, "rework"), piece(14, "conceded"), piece(15, "scrapped"), piece(16, "rechecking")])], {});
  tab([row()]);
  fireEvent.click(line("Б-0047", REWORK));
  const dialog = await screen.findByRole("dialog", { name: "Изделия брака Б-0047" });
  const table = await within(dialog).findByRole("table", { name: "Изделия брака" });
  expect(within(table).getAllByRole("row").slice(1).map((tr) => within(tr).getAllByRole("cell")[1].textContent)).toEqual([
    "Принято после доработки", "Снова брак", "На доработке", "Допущено по акту", "Списано", "Вернулось, ждёт ОТК"]);
  expect(within(table).getAllByRole("row")[1]).toHaveTextContent("831К.КБ4-03");
  expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Сидорова А.");
  // В таблице дефект — до трёх строк; здесь он весь, с числом и решением.
  expect(within(dialog).getByText("4.2.3 Обрыв жилы — у разъёма X2")).toBeInTheDocument();
  expect(within(dialog).getByText(/^Забраковано/)).toHaveTextContent("Забраковано 2 шт · Соколова Е.");
  expect(within(dialog).getByText(/^Решение:/)).toHaveTextContent("Решение: Доработка · акт ОТК-15/12 · Петров И.");
});

it("matches a scanned number whole, by its short form or by an unambiguous tail", () => {
  const list = [piece(1, "rework"), piece(11, "rework"), piece(17, "rework")];
  expect(matchPiece(list, " frx.831к.кб4.17 ")?.serial_id).toBe("s17");
  expect(matchPiece(list, ".КБ4.11")?.serial_id).toBe("s11");
  expect(matchPiece(list, "17")?.serial_id).toBe("s17");
  expect(matchPiece(list, "1")?.serial_id).toBe("s1");
  expect(matchPiece(list, "7")).toBeNull();
  expect(matchPiece(list, "")).toBeNull();
});

it("adds the «Брак и доработка» tab to the board with the count of its pieces and reloads the board after an action", async () => {
  const calls = serve([pieces([piece(17, "rework")])], {
    "/api/production/qc/rejections": () => json({ rejections: [row(), row({ id: "r50", defect_number: "Б-0050", decision: null, pieces: { ...ZERO, pending: 2 } })] }),
    "/api/production/qc/rejections/r47/scrap-rework-rest": () => json({ inspection_id: "r47", scrapped: 1 }),
  });
  const board: QcBoard = { groups: [], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [project()], today: { checked: 0, rejected: 0 } };
  const onChanged = vi.fn();
  render(<QcBoardView board={board} canQuality canDecide canHandIn onChanged={onChanged} onOpenTask={vi.fn()} onOpenProject={vi.fn()} onDecide={vi.fn()} />);
  const tabButton = screen.getByRole("tab", { name: /Брак и доработка/ });
  await waitFor(() => expect(tabButton).toHaveTextContent("Брак и доработка 2"));   // одна на доработке, одна вернулась
  expect(screen.getAllByRole("tab").map((node) => node.textContent?.replace(/\s*\d+$/, ""))).toEqual(["Проекты в ОТК", "Брак и доработка", "Принято за 7 дней"]);
  fireEvent.click(tabButton);
  press(line("Б-0047", REWORK), "Списать остаток…");
  const dialog = await screen.findByRole("dialog", { name: "Списать остаток доработки Б-0047" });
  await within(dialog).findByText(/будут списаны/);
  fireEvent.change(within(dialog).getByLabelText("Почему списывается"), { target: { value: "Брак не устраним" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Списать 1 шт" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  expect(calls[0]).toMatchObject({ path: "/api/production/qc/rejections", method: "GET" });
});

it("says where the decision lives for a КБ ОТК accepts by items and offers no box action there", () => {
  tab([row({ by_items: true, pieces: { ...ZERO, rework: 2 } })]);
  const rowNode = line("Б-0047", REWORK);
  expect(within(rowNode).queryAllByRole("button")).toEqual([]);
  expect(within(rowNode).getByText("решение по изделию — в карточке изделия")).toBeInTheDocument();
});

// Таблица «решение × состояние штуки → команды» (docs/architecture/production.md, шаг T2): строки брака предлагают ровно
// те команды, которые сервер примет в этом состоянии, — кнопкой или в «⋯» строки своего состояния.
it("offers on the rows of a reject exactly the commands the decision × piece-state table allows", () => {
  const decided = (disposition: "Доработка" | "Списание" | "Использовать как есть") =>
    ({ id: "d", disposition, decided_by: "Мастер", decided_at: hoursAgo(5), act_reference: "А-1" });
  const inspectedR = [{ id: "bR", number: "1", code: "R-1", version: 1, inspected: true }];
  const waitingR = [{ id: "bR", number: "1", code: "R-1", version: 1, inspected: false }];
  const SCRAPPED = "Списано";
  const cases: Array<[string, Partial<QcRejectionRow>, Record<string, string[]>, string[]]> = [
    ["Доработка: все на доработке", { decision: decided("Доработка"), pieces: { ...ZERO, rework: 2 }, rework_boxes: [] },
      { [REWORK]: ["Сдать в ОТК…", "Списать остаток…", "Исправить решение…"] }, ["Списание", "Использовать как есть"]],
    ["Доработка: одна на доработке, одна в R", { decision: decided("Доработка"), pieces: { ...ZERO, rework: 1, rechecking: 1 }, rework_boxes: waitingR },
      { [BACK]: ["Проверить 1 шт", "Отменить сдачу…"], [REWORK]: ["Сдать в ОТК…", "Списать остаток…", "Исправить решение…"] }, ["Списание"]],
    ["Доработка: обе в R", { decision: decided("Доработка"), pieces: { ...ZERO, rechecking: 2 }, rework_boxes: waitingR },
      { [BACK]: ["Проверить 2 шт", "Отменить сдачу…"] }, []],
    ["Доработка: принята и снова брак", { decision: decided("Доработка"), pieces: { ...ZERO, accepted: 1, rejected_again: 1 }, rework_boxes: inspectedR },
      { "Принято после доработки": ["Открыть"], "Снова брак": ["Открыть"] }, []],
    ["Списание: все списаны", { decision: decided("Списание"), pieces: { ...ZERO, scrapped: 2 }, rework_boxes: [] },
      { [SCRAPPED]: ["Исправить…"] }, ["Доработка", "Использовать как есть"]],
    ["Списание: одна в R после исправления", { decision: decided("Списание"), pieces: { ...ZERO, scrapped: 1, rechecking: 1 }, rework_boxes: waitingR },
      { [BACK]: ["Проверить 1 шт"], [SCRAPPED]: ["Открыть"] }, []],
    ["как есть шага T2: допущено коробкой", { decision: decided("Использовать как есть"), pieces: { ...ZERO, conceded: 2 }, rework_boxes: [] },
      { "Допущено по акту": ["Открыть"] }, []],
    ["как есть до шага T2", { decision: decided("Использовать как есть"), pieces: { ...ZERO, use_as_is: 2 }, rework_boxes: [] },
      { "Решено «как есть» до 22.12 — выбыло из КБ": ["Исправить…"] }, ["Доработка", "Списание"]],
    ["КБ по изделиям", { decision: decided("Доработка"), pieces: { ...ZERO, rework: 1, rechecking: 1 }, rework_boxes: waitingR, by_items: true },
      { [BACK]: [], [REWORK]: [] }, []],
  ];
  for (const [title, extra, expected, directions] of cases) {
    const value = row({ ...extra, id: title, defect_number: title });
    const found: Record<string, string[]> = {};
    for (const filter of ["open", "closed"] as DefectFilter[]) {
      const { unmount } = tab([value], { filter });
      for (const tr of screen.queryAllByRole("row", { name: new RegExp(`^Брак ${title.replace(/[().]/g, ".")} · `) })) found[tr.getAttribute("aria-label")!.split(" · ").at(-1)!] = offered(tr);
      unmount();
    }
    expect({ title, found }).toEqual({ title, found: expected });
    expect({ title, directions: replaceOptions(entryOf(value)).map((option) => option.disposition) }).toEqual({ title, directions });
  }
});

it("closes every window by «×» and reads the pieces only for the windows that list them", async () => {
  const calls = serve([pieces([piece(17, "rework"), piece(23, "rechecking", { rework_box: { id: "bR", code: "831К.КБ4-03", version: 1 } })])], {});
  tab([row()]);
  for (const [button, word, reads] of [["Исправить решение…", REWORK, 0], ["Сдать в ОТК…", REWORK, 1], ["Списать остаток…", REWORK, 2], ["Отменить сдачу…", BACK, 3]] as const) {
    press(line("Б-0047", word), button);
    const dialog = await screen.findByRole("dialog");
    expect(calls.filter((call) => call.path.endsWith("/pieces"))).toHaveLength(reads);
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  }
});

// Технический руководитель: «Планирование» на правку есть, «Задания» нет — номера он не прочитает, а списать вправе.
it("still writes off the rest when the numbers are not readable: the count comes from the board row", async () => {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push({ path, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return path.endsWith("/pieces") ? json({ detail: "Раздел «Задания» вам не открыт." }, 403) : json({ inspection_id: "r47", scrapped: 2 });
  });
  tab([row({ pieces: { ...ZERO, rework: 2 } })], { canHandIn: false });
  expect(offered(line("Б-0047", REWORK))).toEqual(["Открыть", "Списать остаток…", "Исправить решение…"]);
  press(line("Б-0047", REWORK), "Списать остаток…");
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByText("Раздел «Задания» вам не открыт.")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Почему списывается"), { target: { value: "Не чинится" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Списать 2 шт" }));
  await waitFor(() => expect(posts(calls).map((call) => call.body)).toEqual([{ pieces: 2, reason: "Не чинится" }]));
});

it("takes the box decision away for a КБ accepted by items", async () => {
  const undecided = (id: string, number: string, by_items: boolean) => row({ id, defect_number: number, by_items, decision: null, pieces: { ...ZERO, pending: 1 } });
  serve([], { "/api/production/qc/rejections": () => json({ rejections: [undecided("r60", "Б-0060", true), undecided("r61", "Б-0061", false)] }) });
  const group = (id: string, number: string): QcBoard["groups"][number] => ({ key: `inspection:${id}`, column: "rejected", kind: "box_reject", task: null, control: "",
    handed_at: null, items: [], vswr: null, rejection: { id, defect_number: number, rejected: 1, character: "Обрыв", description: "", box: "К-1" } });
  const board: QcBoard = { groups: [group("r60", "Б-0060"), group("r61", "Б-0061")], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [] };
  render(<QcBoardView board={board} canQuality canDecide onOpenTask={vi.fn()} onOpenProject={vi.fn()} onDecide={vi.fn()} />);
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  const items = line("Б-0060", "Брак — решение");
  expect(await within(items).findByText("решение по изделию — в карточке изделия")).toBeInTheDocument();
  expect(within(items).queryByRole("button")).toBeNull();
  expect(within(line("Б-0061", "Брак — решение")).getByRole("button", { name: "Решение…" })).toBeInTheDocument();
});

it("ticks a piece by a tap anywhere on its row, and a scan ticks it and scrolls it into view", async () => {
  const many = Array.from({ length: 40 }, (_, index) => piece(index + 1, "rework"));
  serve([pieces(many)], {});
  const scrolled: string[] = [];
  const scroll = vi.fn(function (this: HTMLElement) { scrolled.push(this.textContent ?? ""); });
  const before = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: scroll });
  try {
    tab([row({ pieces: { ...ZERO, rework: 40 } })]);
    fireEvent.click(screen.getByRole("button", { name: "Сдать в ОТК…" }));
    const dialog = await screen.findByRole("dialog");
    const box = await within(dialog).findByRole("checkbox", { name: "FRX.831К.КБ4.3" });
    const cells = within(box.closest("tr")!).getAllByRole("cell");
    fireEvent.click(cells[2]);   // по дате, не по галочке
    expect(box).toBeChecked();
    fireEvent.click(cells[0]);   // мимо галочки в её же ячейке — снова переключает
    expect(box).not.toBeChecked();
    fireEvent.click(box);        // сама галочка — один раз, не дважды
    expect(box).toBeChecked();
    const scan = within(dialog).getByLabelText("Скан номера изделия");
    fireEvent.change(scan, { target: { value: "FRX.831К.КБ4.38" } });
    fireEvent.keyDown(scan, { key: "Enter" });
    expect(within(dialog).getByRole("checkbox", { name: "FRX.831К.КБ4.38" })).toBeChecked();
    expect(scrolled.at(-1)).toContain("FRX.831К.КБ4.38");
  } finally {
    if (before) Object.defineProperty(Element.prototype, "scrollIntoView", before); else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  }
});

it("closes «Использовать как есть» in «Исправить решение» with the reason the server already gave", async () => {
  const refusal = "«Использовать как есть» по Б-0047 нельзя: 5.8.1 КСВН вне нормы — критический. СТО ФРАК-001-2026, п. 5.3.7: «Допускается». Решение — «Доработка» или «Списание»";
  const refused = (extra: Partial<QcRejectionRow> & { use_as_is_refusal?: string }) =>
    replaceOptions(entryOf(row({ pieces: { ...ZERO, rework: 2 }, ...extra }))).find((option) => option.disposition === "Использовать как есть")?.refused;
  expect(refused({ defect_character: "5.8.1 КСВН вне нормы", use_as_is_refusal: refusal })).toBe("Нельзя: 5.8.1 КСВН вне нормы — критический");
  expect(refused({ defect_character: "Царапина", defect_description: "", use_as_is_refusal: refusal })).toBe("Нельзя: нет кода дефекта СТО");
  expect(refused({ use_as_is_refusal: "" })).toBeUndefined();
  expect(refused({ defect_character: "Царапина", defect_description: "" })).toBeUndefined();   // старый ответ: вариант как прежде

  tab([row({ pieces: { ...ZERO, rework: 2 }, defect_character: "Царапина", defect_description: "", use_as_is_refusal: refusal } as Partial<QcRejectionRow>)]);
  press(line("Б-0047", REWORK), "Исправить решение…");
  const dialog = await screen.findByRole("dialog", { name: "Исправить решение Б-0047" });
  expect(within(dialog).getByRole("radio", { name: "Использовать как есть" })).toBeDisabled();
  expect(within(dialog).getByText("Нельзя: нет кода дефекта СТО")).toBeInTheDocument();
  expect(within(dialog).getByRole("radio", { name: "Списание" })).toBeEnabled();
});

const reworkGroup = (extra: Partial<QcBoardGroup["items"][number]> = {}): QcBoardGroup => ({ key: "t5:rework", column: "rework", kind: "items", control: "", handed_at: null, vswr: null,
  task: { id: "t5", number: "ПЗ-0500", project: "591К.3", item: "591К.3.КБ1", name: "Сборка", quantity: 7 },
  items: [{ serial_id: "s3", position: 3, serial_number: "ПЗ-0500-0003", factory_number: "FRX.591К.3.КБ1.3", short: ".КБ1.3", state: "rework", state_name: "На доработке", attempt: 1,
    version: 0, review_version: 1, reason: "", defect_number: null, defect_character: "", defect_description: "", decided_at: hoursAgo(3), inspector: "Лебедева М.", disposition: null,
    act_reference: "", disposed_by: "", disposed_at: null, defects: [{ code: "4.2.3", name: "Обрыв жилы", class: "Критический", location: "у разъёма X2" }], ...extra }] });
const itemsProject = (rework: number): QcProject => project({ key: "591К.3", project: "591К.3", counts: counts({ items: 7, rework }),
  kbs: [{ ...project().kbs[0], task_id: "t5", kb: "КБ1", item: "591К.3.КБ1", batch: false, counts: counts({ items: 7, rework }) }] });

const itemRow = () => line("FRX.591К.3.КБ1.3", REWORK);
it("lists an item in rework next to the boxes and opens its window by the row and by the button", () => {
  const { onOpenItem } = tab([row()], { projects: [project(), itemsProject(1)], groups: [reworkGroup()] });
  expect(screen.getAllByRole("row")).toHaveLength(4);   // шапка, две строки коробки, изделие
  expect(within(itemRow()).getAllByRole("cell").slice(0, 10).map((cell) => cell.textContent)).toEqual(
    ["—", "ОТК", "591К.3", "КБ1", "КБ1.3", "1", "4.2.3 Обрыв жилы", "у разъёма X2", REWORK, "Лебедева М."]);
  fireEvent.click(within(itemRow()).getByRole("button", { name: "Открыть" }));
  fireEvent.click(itemRow());
  fireEvent.keyDown(itemRow(), { key: "Enter" });
  expect(onOpenItem.mock.calls).toEqual([["t5", "s3"], ["t5", "s3"], ["t5", "s3"]]);
});

it("shows an item that came back with what the last attempt found, and one never reworked not at all", () => {
  const back = { defects: [{ code: null, name: "Царапина", class: null, location: "гайка" }], reason: "", defect_number: "Б-0070", defect_character: "", defect_description: "",
    inspector: "Лебедева М.", decided_at: hoursAgo(9), disposition: "Доработка" as const, act_reference: "акт 4", disposed_by: "Петров И.", disposed_at: hoursAgo(8) };
  const open = { state: "open" as const, attempt: 2, defects: [], inspector: "", decided_at: null };
  const group = (extra: Partial<QcBoardGroup["items"][number]>) => ({ ...reworkGroup(extra), column: "waiting" as const });
  const { onOpenItem, unmount } = tab([], { projects: [itemsProject(0)], groups: [group({ ...open, before_rework: back })] });
  const node = line("Б-0070", BACK);
  expect(within(node).getAllByRole("cell").slice(6, 10).map((cell) => cell.textContent)).toEqual(["Царапина", "гайка", BACK, "Лебедева М."]);
  fireEvent.click(within(node).getByRole("button", { name: "Проверить" }));
  expect(onOpenItem).toHaveBeenCalledExactlyOnceWith("t5", "s3");
  unmount();
  // Старый ответ без прошлой попытки: изделие названо, чем было плохо — неизвестно, «—».
  const old = tab([], { projects: [itemsProject(0)], groups: [group(open)] });
  expect(within(line("FRX.591К.3.КБ1.3", BACK)).getAllByRole("cell").slice(6, 8).map((cell) => cell.textContent)).toEqual(["—", "—"]);
  old.unmount();
  tab([], { projects: [itemsProject(0)], groups: [group({ state: "waiting", attempt: 1 })] });
  expect(screen.getByText("Брака и доработки нет")).toBeInTheDocument();
});

it("names the pieces the board counts on rework but does not list one by one, and counts no box piece twice", () => {
  const lines = (rejections: QcRejectionRow[] | null) => defectRows([reworkGroup()], [itemsProject(3)], rejections).filter((one) => one.state === "rework").map((one) => [one.kind, one.pieces]);
  expect(lines([])).toEqual([["item", 1], ["rest", 2]]);
  expect(lines([row({ task_id: "t5", pieces: { ...ZERO, rework: 2 } })])).toEqual([["item", 1], ["box", 2]]);
  // Брак коробок ещё не прочитан — счёт всё равно полный; старый ответ без задания у брака — чьи штуки, не узнать.
  expect(lines(null)).toEqual([["item", 1], ["rest", 2]]);
  expect(defectRows([reworkGroup()], [itemsProject(3)], [row({ task_id: undefined })]).some((one) => one.kind === "rest")).toBe(false);
  const { onOpenProject } = tab([], { projects: [itemsProject(3)], groups: [reworkGroup()] });
  fireEvent.click(within(line("591К.3 КБ1", REWORK)).getByRole("button", { name: "Открыть" }));
  expect(onOpenProject).toHaveBeenCalledExactlyOnceWith(itemsProject(3), undefined, "t5");
});

// Счёт отбора и строк — перебором; колонку доски с ним сверяет следующий тест на ответах сервера.
it("the counter of every filter equals the pieces of the rows it shows, over all mixes of boxes and items", () => {
  const item = (n: number, state: "rejected" | "rework" | "open") => ({ ...reworkGroup().items[0], serial_id: `s${n}`, factory_number: `FRX.591К.3.КБ1.${n}`, short: `.КБ1.${n}`, state,
    attempt: state === "open" ? 2 : 1 });
  let mixes = 0;
  for (let boxRework = 0; boxRework <= 2; boxRework += 1) for (let boxBack = 0; boxBack <= 2; boxBack += 1) for (let boxPending = 0; boxPending <= 2; boxPending += 1)
  for (let itemRework = 0; itemRework <= 2; itemRework += 1) for (let itemBack = 0; itemBack <= 1; itemBack += 1) for (let itemPending = 0; itemPending <= 1; itemPending += 1)
  for (let unnamed = 0; unnamed <= 1; unnamed += 1) for (const shop of [0, 3]) {
    mixes += 1;
    let n = 0;
    const of = (count: number, state: "rejected" | "rework" | "open") => Array.from({ length: count }, () => item(n += 1, state));
    const groups: QcBoardGroup[] = [waitingBox("bR", boxBack, "t5"), { ...reworkGroup(), items: [...of(itemRework, "rework"), ...of(itemBack, "open"), ...of(itemPending, "rejected")] }];
    if (boxPending) groups.push({ key: "inspection:r50", column: "rejected", kind: "box_reject", task: reworkGroup().task, control: "", handed_at: hoursAgo(1), items: [], vswr: null,
      rejection: { id: "r50", defect_number: "Б-0050", rejected: boxPending, character: "Обрыв", description: "", box: "К-5" } });
    if (shop) groups.push({ key: "defect:d1", column: "rejected", kind: "defect", task: reworkGroup().task, control: "", handed_at: hoursAgo(1), items: [], vswr: null,
      defect: { id: "d1", number: "Б-0051", version: 1, quantity: shop, character: "Повреждение", description: "", operator: "Волков П." } });
    const rejections = [row({ task_id: "t5", project: "591К.3", item_index: "КБ1", pieces: { ...ZERO, rework: boxRework, rechecking: boxBack, scrapped: 1 } }),
      row({ id: "r50", defect_number: "Б-0050", task_id: "t5", decision: null, rejected: boxPending, pieces: { ...ZERO, pending: boxPending } })];
    const columnRework = boxRework + itemRework + unnamed;
    const rows = defectRows(groups, [itemsProject(columnRework)], rejections);
    const expected: Record<DefectFilter, number> = { pending: boxPending + itemPending + shop, rework: columnRework, rechecking: boxBack + itemBack, closed: 1,
      open: boxPending + itemPending + shop + columnRework + boxBack + itemBack };
    const mix = { boxRework, boxBack, boxPending, itemRework, itemBack, itemPending, unnamed, shop };
    for (const filter of Object.keys(expected) as DefectFilter[]) expect({ mix, filter, pieces: defectPieces(rows, filter) }).toEqual({ mix, filter, pieces: expected[filter] });
    expect(new Set(rows.map((one) => one.key)).size).toBe(rows.length);
  }
  expect(mixes).toBe(3 ** 4 * 2 ** 4);
});

// Ответы сервера на каждую смесь (`backend/tests/production/test_qc_defects_table_cases.py`): колонку считает он, строки — таблица.
type Server = { groups: QcBoardGroup[]; projects: QcProject[] };
const served = cases.board as unknown as Server;
const servedRows = () => defectRows(served.groups, served.projects, cases.rejections as unknown as QcRejectionRow[], new Date(cases.now).getTime());
it("equals the board columns the server counted, for every mix it was driven through", () => {
  const rows = servedRows();
  const kbs = new Map(served.projects.flatMap((one) => one.kbs.map((kb) => [kb.task_id, kb] as const)));
  let compared = 0;
  for (const { id, name, on_board } of cases.tasks) {
    const own = rows.filter((one) => one.taskId === id);
    const sum = (test: (one: (typeof own)[number]) => boolean) => own.reduce((total, one) => total + (test(one) ? one.pieces : 0), 0);
    const kb = kbs.get(id);
    expect({ name, on_board }).toEqual({ name, on_board: Boolean(kb) });
    if (/отменено/.test(name)) {   // остаётся только брак без решения — и каждая его строка говорит, почему её нет в колонках
      expect({ name, on_board, states: own.map((one) => one.state).filter((state) => state !== "pending"), marked: own.every((one) => one.cancelled) }).toEqual({ name, on_board: false, states: [], marked: true });
      continue;
    }
    if (!kb) {   // всё решено, ОТК здесь делать нечего: проекта на доске нет — и открытых строк тоже
      expect({ name, open: defectPieces(own, "open") }).toEqual({ name, open: 0 });
      continue;
    }
    compared += 1;
    expect({ name, rework: sum((one) => one.state === "rework"), rejected: sum((one) => one.state === "pending" && one.kind !== "shop"), shop: sum((one) => one.kind === "shop") })
      .toEqual({ name, rework: kb.counts.rework, rejected: kb.counts.rejected, shop: kb.shop });
    expect({ name, rest: own.some((one) => one.kind === "rest"), cancelled: own.some((one) => one.cancelled) }).toEqual({ name, rest: false, cancelled: false });
  }
  expect(compared).toBeGreaterThan(20);
  const column = (key: "rework") => served.projects.reduce((total, one) => total + one.counts[key], 0);
  expect(defectPieces(rows, "rework")).toBe(column("rework"));
  // «Брак — решение» больше колонок ровно на брак отменённых заданий.
  const cancelledPieces = rows.filter((one) => one.cancelled).reduce((total, one) => total + one.pieces, 0);
  expect(cancelledPieces).toBeGreaterThan(0);
  expect(defectPieces(rows, "pending") - cancelledPieces).toBe(served.projects.reduce((total, one) => total + one.counts.rejected + (one.shop ?? one.kbs.reduce((shop, kb) => shop + (kb.shop ?? 0), 0)), 0));
  // Вернувшиеся двумя коробками — две строки, у каждой штуки своей коробки.
  const twice = cases.tasks.find((one) => one.name === "коробки: вернулись двумя коробками")!.id;
  expect(rows.filter((one) => one.taskId === twice).map((one) => [one.state, one.pieces, Boolean(one.waitingBox)])).toEqual([["rechecking", 1, true], ["rechecking", 1, true]]);
  // Коробка и изделия одного задания: свои строки у обоих, в колонках КБ они сложены (сверено выше).
  const together = cases.tasks.filter((one) => one.name.startsWith("вместе") && one.on_board).map((one) => new Set(rows.filter((found) => found.taskId === one.id).map((found) => found.kind)));
  expect(together).toHaveLength(9);
  expect(together.every((kinds) => kinds.has("box") && kinds.has("item"))).toBe(true);
  // Коробка решена по изделиям: в списке браков она есть (`by_items`), а строки — сами изделия, каждое один раз.
  const byItems = cases.rejections.filter((one) => one.by_items);
  expect(byItems).toHaveLength(1);
  expect(byItems[0].pieces.scrapped).toBe(2);
  expect(rows.filter((one) => one.taskId === byItems[0].task_id).map((one) => [one.kind, one.state, one.pieces])).toEqual([["item", "scrapped", 1], ["item", "scrapped", 1]]);
  // Списанные изделия — под «Решено», каждое один раз.
  const items = cases.tasks.find((one) => one.name === "изделия: списано + списано")!.id;
  expect(rows.filter((one) => one.taskId === items).map((one) => [one.kind, one.state])).toEqual([["item", "scrapped"], ["item", "scrapped"]]);
});

it("says «задание отменено» in the row of an undecided reject of a cancelled job and still lets the master decide it", () => {
  const cancelled = served.groups.filter((group) => group.task?.cancelled);
  const { onDecide } = tab([], { groups: cancelled.filter((group) => group.kind === "defect"), projects: [] });
  const [node] = screen.getAllByRole("row").slice(1);
  expect(within(node).getByText("задание отменено")).toBeInTheDocument();
  fireEvent.click(within(node).getByRole("button", { name: "Решение…" }));
  expect(onDecide).toHaveBeenCalledTimes(1);
});

it("counts on «Проверить N шт» the pieces of the box it opens, one row per box", () => {
  const two = row({ pieces: { ...ZERO, rechecking: 3 }, rework_boxes: [{ id: "bA", number: "1", code: "R-1", version: 1, inspected: false }, { id: "bB", number: "2", code: "R-2", version: 1, inspected: false }] });
  const onOpenProject = vi.fn();
  render(<QcDefectsTab rows={defectRows([waitingBox("bA", 2), waitingBox("bB", 1)], [project()], [two])} filter="open" projects={[project()]} error="" canQuality canHandIn canDecide
    onChanged={vi.fn()} onDecide={vi.fn()} onOpenItem={vi.fn()} onOpenProject={onOpenProject} />);
  fireEvent.click(screen.getByRole("button", { name: "Проверить 2 шт" }));
  fireEvent.click(screen.getByRole("button", { name: "Проверить 1 шт" }));
  expect(onOpenProject.mock.calls.map((call) => call[3].name)).toEqual(["R-1", "R-2"]);
});

it("keeps the decided items of the last week under «Решено» with who marked the reject and the decision", () => {
  const decided = (state: "scrapped" | "accepted", disposition: "Списание" | "Использовать как есть", hours: number) => ({ ...reworkGroup({ state, disposition, disposed_by: "Петров И.", disposed_at: hoursAgo(hours), act_reference: "акт 4", defect_number: "Б-0070" }), column: "accepted" as const });
  const { unmount } = tab([], { projects: [itemsProject(0)], groups: [decided("scrapped", "Списание", 5)], filter: "closed" });
  expect(within(line("Б-0070", "Списано")).getAllByRole("cell")[9]).toHaveTextContent("Лебедева М.");
  expect(within(line("Б-0070", "Списано")).getByText("Списано")).toHaveAttribute("title", expect.stringContaining("Петров И."));
  unmount();
  const asIs = tab([], { projects: [itemsProject(0)], groups: [decided("accepted", "Использовать как есть", 5)], filter: "closed" });
  expect(line("Б-0070", "Допущено по акту")).toBeInTheDocument();
  asIs.unmount();
  tab([], { projects: [itemsProject(0)], groups: [decided("scrapped", "Списание", 24 * 9)], filter: "closed" });
  expect(screen.getByText("За 7 дней решений по браку ОТК нет")).toBeInTheDocument();
});

it("prints on the board the same number in the tab, in the filter, in the column of projects and in the rows", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ rejections: [row({ pieces: { ...ZERO, rework: 2, rechecking: 1 } })] }));
  const kb4 = project({ counts: counts({ items: 50, rework: 2, waiting: 1 }), kbs: [{ ...project().kbs[0], counts: counts({ items: 50, rework: 2, waiting: 1 }) }] });
  const board: QcBoard = { groups: [waitingBox("bR", 1), reworkGroup()], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [kb4, itemsProject(3)] };
  render(<QcBoardView board={board} canQuality canDecide canHandIn onOpenTask={vi.fn()} onOpenProject={vi.fn()} onDecide={vi.fn()} />);
  const column = ["831К", "591К.3"].reduce((sum, name) => sum + Number(within(screen.getByRole("row", { name })).getAllByRole("cell")[6].textContent), 0);
  expect(column).toBe(5);
  const tabButton = screen.getByRole("tab", { name: /Брак и доработка/ });
  await waitFor(() => expect(tabButton).toHaveTextContent("Брак и доработка 6"));
  fireEvent.click(tabButton);
  const chip = screen.getByRole("button", { name: /^На доработке/ });
  expect(chip).toHaveTextContent("На доработке 5");
  fireEvent.click(chip);
  expect(chip).toHaveAttribute("aria-pressed", "true");
  const shown = screen.getAllByRole("row").slice(1).map((tr) => within(tr).getAllByRole("cell"));
  expect(shown.map((cells) => cells[8].textContent)).toEqual([REWORK, REWORK, REWORK]);
  expect(shown.reduce((sum, cells) => sum + Number(cells[5].textContent), 0)).toBe(5);
});

it("says what each empty filter means and what the table waits for", () => {
  const words = (filter: DefectFilter) => { const { unmount } = tab([], { projects: [], filter }); const text = screen.getAllByRole("row")[1].textContent; unmount(); return text; };
  expect(words("open")).toMatch(/^Брака и доработки нет/);
  expect(words("pending")).toBe("Брака на решение нет");
  expect(words("rework")).toBe("На доработке ничего нет");
  expect(words("rechecking")).toBe("С доработки ничего не вернулось");
  tab([], { projects: [], loading: true });
  expect(screen.getByText("Загрузка…")).toBeInTheDocument();
  expect(screen.queryByText(/Брака и доработки нет/)).toBeNull();
});

it("says the box rejects are not read and still shows the items and the count", () => {
  tab([], { projects: [itemsProject(3)], groups: [reworkGroup()], error: "Нет связи с ERP" });
  expect(screen.getByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(screen.getAllByRole("row")).toHaveLength(3);   // шапка, названное изделие и остаток со счётом
  expect(screen.queryByText("Брака и доработки нет")).not.toBeInTheDocument();
});

it("shortens the box code by the project and the КБ of its own columns and keeps the whole code in the hint", () => {
  tab([row({ box_code: "831К·КБ4·26.12·С01·3", pieces: { ...ZERO, rework: 1 }, rework_boxes: [] })]);
  const box = within(line("Б-0047", REWORK)).getByText("коробка 26.12·С01·3");
  expect(box).toHaveAttribute("title", "коробка 831К·КБ4·26.12·С01·3");
});
