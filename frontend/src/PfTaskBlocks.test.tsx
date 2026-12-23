import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MyRework } from "./PfTaskBlocks";
import type { QcBoxRework, QcRejectionPiece, QcRejectionPieces } from "./qualityApi";

/* Доработка от ОТК в «Моих заданиях» (шаг T3 22.12): брак коробки — строка на Б-номер, сдают номерами,
   отменяет сдавший; изделие сдают по одному. Блок вверху очереди, одно чтение. */

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const piece = (n: number, state: QcRejectionPiece["state"], rework_box: QcRejectionPiece["rework_box"] = null): QcRejectionPiece => ({
  serial_id: `s${n}`, position: n, number: `FRX.831К.КБ4.${n}`, short: `.КБ4.${n}`, state, released_at: "2026-12-22T07:00:00+01:00", closed_at: null, closed_by: null, rework_box });
const reject = (list: QcRejectionPiece[], disposition: "Доработка" | "Списание" = "Доработка"): QcRejectionPieces => ({
  inspection_id: "r47", defect_number: "Б-0047", box: "831К.КБ4-02", rejected: list.length, version: "v5", counts: {}, pieces: list,
  decision: { id: "d", disposition, decided_by: "Мастер", decided_at: "2026-12-22T07:00:00+01:00", act_reference: "А-1" },
  task: { id: "t1", number: "ПЗ-0831", project: "831К", item: "831К..КБ4", name: "Кабельная сборка", quantity: 50 } });
/** Строка брака в ответе «Моих заданий» — форма шага T2. */
const listed = (extra: Partial<QcBoxRework> = {}): QcBoxRework => ({ inspection_id: "r47", defect_number: "Б-0047", reason: "у разъёма X2", version: "v5", items: [],
  task_id: "t1", project: "831К", item_index: "КБ4", by_items: false, decision: reject([]).decision, pieces: { rework: 1, rechecking: 1 },
  rework_boxes: [{ id: "bR", number: "000003-1", code: "831К.КБ4-03", version: 4, inspected: false }], ...extra });
const single = { serial_id: "s1", short: ".КБ3.1", number: "FRX.713К.КБ3.1", reason: "Скол", attempt: 1, project: "713К", item_index: "КБ3" };

function serve(rework: () => unknown, read: () => QcRejectionPieces = () => reject([]), answer: () => Response = () => json({})) {
  const calls: Array<{ path: string; body?: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (init?.method === "POST") return answer();
    if (path.endsWith("/pieces")) return json(read());
    const value = rework();
    return value instanceof Response ? value : json(value);
  });
  return calls;
}
const REWORK = "/api/production/qc/rework";
const posts = (calls: Array<{ path: string; body?: unknown }>) => calls.filter((call) => call.body !== undefined);
afterEach(() => vi.restoreAllMocks());

it("shows one row per position — a box reject and a single item — each value in its own column, by one read", async () => {
  const calls = serve(() => ({ items: [single], box_rework: [listed({ pieces: { rework: 2, rechecking: 1 } })] }));
  render(<MyRework refresh={1} />);
  expect(await screen.findByRole("heading", { name: "На доработке · 3 шт" })).toBeInTheDocument();
  expect(screen.getAllByRole("columnheader").map((node) => node.textContent)).toEqual(["Проект", "КБ", "Брак", "Изделие", "Что доработать", "На доработке", "Ждёт ОТК"]);
  const texts = (name: string) => within(screen.getByRole("row", { name })).getAllByRole("cell").map((node) => node.textContent?.replace(/\u00a0/g, " "));
  expect(texts("Брак Б-0047")).toEqual(["831К", "КБ4", "Б-0047", "—", "у разъёма X2", "2 штСдать после доработки…", "1 штОтменить сдачу…"]);
  expect(texts("Изделие FRX.713К.КБ3.1")).toEqual(["713К", "КБ3", "—", "FRX.713К.КБ3.1", "Скол", "1 штСдать после доработки", "—"]);
  expect(calls.map((call) => call.path)).toEqual([REWORK]);
});

it("offers the actions of each state: handed in whole — cancel only; under «Списание» and by items — none; viewing — none", async () => {
  const buttons = async (entry: QcBoxRework, readOnly = false) => {
    serve(() => ({ items: [], box_rework: [entry] }));
    const { unmount } = render(<MyRework refresh={1} readOnly={readOnly} />);
    const names = within(await screen.findByRole("row", { name: "Брак Б-0047" })).queryAllByRole("button").map((node) => node.textContent);
    const title = screen.getByRole("heading").textContent;
    unmount();
    vi.restoreAllMocks();
    return [title, names];
  };
  const handed = { pieces: { rework: 0, rechecking: 3 } };
  expect(await buttons(listed({ pieces: { rework: 3 }, rework_boxes: [] }))).toEqual(["На доработке · 3 шт", ["Сдать после доработки…"]]);
  expect(await buttons(listed(handed))).toEqual(["После доработки — ждёт ОТК · 3 шт", ["Отменить сдачу…"]]);
  expect(await buttons(listed({ ...handed, decision: reject([], "Списание").decision }))).toEqual(["После доработки — ждёт ОТК · 3 шт", []]);
  expect(await buttons(listed({ by_items: true }))).toEqual(["На доработке · 1 шт", []]);
  expect(await buttons(listed(), true)).toEqual(["На доработке · 1 шт", []]);
});

it("hands box pieces in by numbers in the board's window; the server's refusal stays there, the block is read again", async () => {
  let refuse = true;
  let owed = 1;
  const calls = serve(() => ({ items: [], box_rework: [listed({ pieces: { rework: owed, rechecking: 1 } })] }),
    () => reject([piece(17, "rework"), piece(23, "rechecking", { id: "bR", code: "831К.КБ4-03", version: 4 })]), () => refuse
      ? json({ detail: "Сдать после доработки может участник задания, мастер или администратор" }, 403)
      : json({ box: { id: "bR2", code: "831К.КБ4-04" }, serial_ids: ["s17"], handed: 1, rest: 0, version: "v6" }));
  render(<MyRework refresh={1} />);
  fireEvent.click(await screen.findByRole("button", { name: "Сдать после доработки…" }));
  const dialog = await screen.findByRole("dialog", { name: "Сдать после доработки Б-0047" });
  fireEvent.click(await within(dialog).findByRole("checkbox", { name: "FRX.831К.КБ4.17" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 1 шт в ОТК" }));
  expect(await within(dialog).findByText("Сдать после доработки может участник задания, мастер или администратор")).toBeInTheDocument();
  refuse = false;
  owed = 0;
  fireEvent.click(await within(dialog).findByRole("button", { name: "Сдать 1 шт в ОТК" }));
  expect(await screen.findByText(/Сдано после доработки 1 шт по браку Б-0047 в коробку 831К\.КБ4-04 — ждёт ОТК/)).toBeInTheDocument();
  expect(await screen.findByRole("heading", { name: "После доработки — ждёт ОТК · 1 шт" })).toBeInTheDocument();
  expect(posts(calls).at(-1)).toEqual({ path: "/api/production/qc/rejections/r47/rework-hand-in", body: { numbers: ["FRX.831К.КБ4.17"], version: "v5" } });
});

it("cancels the hand-in with a reason and the box's version", async () => {
  const calls = serve(() => ({ items: [], box_rework: [listed({ pieces: { rechecking: 1 } })] }), () => reject([piece(23, "rechecking", { id: "bR", code: "831К.КБ4-03", version: 4 })]),
    () => json({ inspection_id: "r47", box_id: "bR", serial_ids: ["s23"], pieces: 1, version: "v6" }));
  render(<MyRework refresh={1} />);
  fireEvent.click(await screen.findByRole("button", { name: "Отменить сдачу…" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(await within(dialog).findByLabelText("Почему сдача отменяется"), { target: { value: "Не та штука" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить сдачу 1 шт" }));
  await waitFor(() => expect(posts(calls)).toEqual([{ path: "/api/production/qc/rework-boxes/bR/cancel", body: { version: 4, reason: "Не та штука" } }]));
});

it("hands a single item in by its own route and says so", async () => {
  let items = [single];
  const calls = serve(() => ({ items }), undefined, () => { items = []; return json({ serial_id: "s1", status: "В работе", attempt: 2 }); });
  render(<MyRework refresh={1} />);
  expect(await screen.findByRole("heading", { name: "На доработке · 1 шт" })).toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Брак" })).toBeNull();   // только изделия — колонок брака коробки нет
  fireEvent.click(screen.getByRole("button", { name: "Сдать после доработки FRX.713К.КБ3.1" }));
  expect(await screen.findByText("Изделие FRX.713К.КБ3.1 сдано после доработки — ждёт ОТК")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("table")).toBeNull());
  expect(calls.map((call) => call.path)).toEqual([REWORK, "/api/production/my/serials/s1/rework-done", REWORK]);
});

it("is absent when nothing is owed, on a server that still wants a task (422), and names any other failure", async () => {
  const calls = serve(() => ({ items: [], box_rework: [] }));
  const first = render(<MyRework refresh={1} />);
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(first.container).toBeEmptyDOMElement();
  first.rerender(<MyRework refresh={2} />);   // очередь перечитана — блок спрашивает ещё раз
  await waitFor(() => expect(calls).toHaveLength(2));
  first.unmount();
  vi.restoreAllMocks();
  const old = serve(() => json({ detail: [{ msg: "Field required" }] }, 422));
  const second = render(<MyRework refresh={1} />);
  await waitFor(() => expect(old).toHaveLength(1));
  expect(second.container).toBeEmptyDOMElement();
  second.unmount();
  vi.restoreAllMocks();
  serve(() => json({ detail: "Сервер не ответил" }, 409));
  render(<MyRework refresh={1} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Сервер не ответил");
});
