import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReworkRows } from "./PfTaskBlocks";
import type { QcRejectionPiece, QcRejectionPieces } from "./qualityApi";

/* Доработка от ОТК в «Моих заданиях» (шаг T3 22.12): брак коробки — строка на Б-номер, сдают номерами, отменяет сдавший. */

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const piece = (n: number, state: QcRejectionPiece["state"], rework_box: QcRejectionPiece["rework_box"] = null): QcRejectionPiece => ({
  serial_id: `s${n}`, position: n, number: `FRX.831К.КБ4.${n}`, short: `.КБ4.${n}`, state, released_at: "2026-12-22T09:00:00+03:00", closed_at: null, closed_by: null, rework_box });
const reject = (list: QcRejectionPiece[], disposition: "Доработка" | "Списание" = "Доработка"): QcRejectionPieces => ({
  inspection_id: "r47", defect_number: "Б-0047", box: "831К.КБ4-02", rejected: list.length, version: "v5", counts: {}, pieces: list,
  decision: { id: "d", disposition, decided_by: "Мастер", decided_at: "2026-12-22T09:00:00+03:00", act_reference: "А-1" },
  task: { id: "t1", number: "ПЗ-0831", project: "831К", item: "831К..КБ4", name: "Кабельная сборка", quantity: 50 } });
const listed = { items: [], box_rework: [{ inspection_id: "r47", defect_number: "Б-0047", reason: "у разъёма X2", version: "v5", items: [] }] };

function serve(rework: unknown, read: () => QcRejectionPieces, answer: () => Response = () => json({})) {
  const posts: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") { posts.push({ path, body: init.body ? JSON.parse(String(init.body)) : undefined }); return answer(); }
    return path.endsWith("/pieces") ? json(read()) : json(rework);
  });
  return posts;
}
afterEach(() => vi.restoreAllMocks());

it("hands box rework in from the fitter's card: a row per reject, counts, the server's refusal in the window", async () => {
  const boxR = { id: "bR", code: "831К.КБ4-03", version: 1 };
  let refuse = true;
  const posts = serve(listed, () => reject([piece(17, "rework"), piece(23, "rechecking", boxR)]), () => refuse
    ? json({ detail: "Сдать после доработки может участник задания, мастер или администратор" }, 403)
    : json({ box: { id: "bR2", code: "831К.КБ4-04" }, serial_ids: ["s17"], handed: 1, rest: 0, version: "v6" }));
  render(<ReworkRows taskId="t1" operationId="o1" />);
  const row = await screen.findByRole("row", { name: "Брак Б-0047" });
  expect(within(row).getAllByRole("cell").map((cell) => cell.textContent?.replace(/^.*…/, "").trim())).toEqual(["Б-0047", "831К", "КБ4", "1", "1"]);
  fireEvent.click(within(row).getByRole("button", { name: "Сдать после доработки…" }));
  const dialog = await screen.findByRole("dialog", { name: "Сдать после доработки Б-0047" });
  fireEvent.click(await within(dialog).findByRole("checkbox", { name: "FRX.831К.КБ4.17" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 1 шт в ОТК" }));
  expect(await within(dialog).findByText("Сдать после доработки может участник задания, мастер или администратор")).toBeInTheDocument();
  refuse = false;
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать 1 шт в ОТК" }));
  expect(await screen.findByText(/Сдано после доработки 1 шт по браку Б-0047 в коробку 831К\.КБ4-04 — ждёт ОТК/)).toBeInTheDocument();
  expect(posts[1]).toEqual({ path: "/api/production/qc/rejections/r47/rework-hand-in", body: { numbers: ["FRX.831К.КБ4.17"], version: "v5" } });
});

it("lets the fitter cancel only while the decision is «Доработка» and a box waits for ОТК", async () => {
  const boxR = { id: "bR", code: "831К.КБ4-03", version: 4 };
  const posts = serve(listed, () => reject([piece(23, "rechecking", boxR)]), () => json({ inspection_id: "r47", box_id: "bR", serial_ids: ["s23"], pieces: 1, version: "v6" }));
  const { unmount } = render(<ReworkRows taskId="t1" operationId="o1" />);
  const row = await screen.findByRole("row", { name: "Брак Б-0047" });
  expect(within(row).getAllByRole("button").map((node) => node.textContent)).toEqual(["Отменить сдачу…"]);
  fireEvent.click(within(row).getByRole("button", { name: "Отменить сдачу…" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(await within(dialog).findByLabelText("Почему сдача отменяется"), { target: { value: "Не та штука" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить сдачу 1 шт" }));
  await waitFor(() => expect(posts).toEqual([{ path: "/api/production/qc/rework-boxes/bR/cancel", body: { version: 4, reason: "Не та штука" } }]));
  unmount();
  vi.restoreAllMocks();
  serve(listed, () => reject([piece(23, "rechecking", boxR)], "Списание"));
  render(<ReworkRows taskId="t1" operationId="o1" />);
  expect(within(await screen.findByRole("row", { name: "Брак Б-0047" })).queryAllByRole("button")).toEqual([]);
});

it("keeps the single-item rework row and tolerates an old answer without box_rework", async () => {
  serve({ items: [{ serial_id: "s1", short: ".КБ4.1", number: "FRX.831К.КБ4.1", reason: "Скол", attempt: 1 }] }, () => reject([]));
  render(<ReworkRows taskId="t1" operationId="o1" />);
  expect(await screen.findByRole("button", { name: "Сдать после доработки FRX.831К.КБ4.1" })).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});
