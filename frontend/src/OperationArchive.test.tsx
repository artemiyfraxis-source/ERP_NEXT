import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OperationArchiveDialog, archiveUsageText } from "./OperationArchiveDialog";
import { TechcardsPage } from "./TechcardsPage";
import type { Principal } from "./api";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

const principal: Principal = {
  user: { id: "u1", email: "t@example.test", name: "Технолог", department: "Производство" },
  roles: ["tech_lead"], access_level: "tech_lead",
  permissions: { techcards: "edit", erptctpl: "edit", erpref: "edit", tcgen: "edit" },
};
const row = (code: string, extra: Record<string, unknown> = {}) => ({ id: `r-${code}`, tab: "op", display_text: code, source_sheet: "БД.ОП",
  fields: { opNumber: code, opName: `Операция ${code}`, "Номер": code, "Название": `Операция ${code}` }, ...extra });
const card = (code: string, extra: Record<string, unknown> = {}) => ({ id: `t-${code}`, code, title: `${code} | Операция ${code}`, name: `Операция ${code}`,
  category: "Сборка", steps: 1, tooling: 0, controls: 0, norms: null, norms_known: true, version: "v1", archived: false, archive_reason: "", ...extra });
const usage = { code: "OLD_OP", name: "Операция OLD_OP", has_row: true, has_template: true, archived: false, reason: "", issued: 2, drafts: 1, restricted: false,
  cards: [{ card_id: "c1", project: "P-1", item_index: "КБ1", product_name: "Жгут", status: "Выдана", revision: 2, operations: 1 }] };

function stubPage(calls: string[]) {
  let archived = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.startsWith("/api/techcards/templates/t-OLD_OP/usage")) return json({ template: {}, cards: [], cards_count: 0, restricted: false });
    if (path.startsWith("/api/techcards/templates/t-OLD_OP") && !init?.method) return json({ ...card("OLD_OP", { archived, archive_reason: archived ? "дубль" : "" }), document: { steps: [], tooling: [], safety: "", defects: "", code: "OLD_OP", name: "Операция OLD_OP" }, raw_rows: [] });
    if (path.startsWith("/api/techcards/templates")) {
      const all = path.includes("include_archived=true");
      return json({ metadata: null, items: [card("KEEP"), ...(archived && !all ? [] : [card("OLD_OP", { archived, archive_reason: archived ? "дубль" : "" })])] });
    }
    if (path.startsWith("/api/references/tech-operations?")) {
      const all = path.includes("include_archived=true");
      return json({ metadata: null, records: [row("KEEP"), ...(archived && !all ? [] : [row("OLD_OP", archived ? { archived: true, archive_reason: "дубль" } : {})])] });
    }
    if (path.startsWith("/api/techcards/operations/archive-usage")) return json({ ...usage, archived });
    if (path === "/api/techcards/operations/archive" && init?.method === "POST") { archived = true; return json({ code: "OLD_OP", archived: true, reason: "дубль" }); }
    throw new Error(`Unexpected request: ${init?.method ?? "GET"} ${path}`);
  });
}

it("says where the operation is used in one phrase", () => {
  expect(archiveUsageText(usage)).toBe("Используется в 2 выданных ЭТК и 1 черновике ЭТК.");
  expect(archiveUsageText({ ...usage, issued: 0, drafts: 0 })).toBe("Ни одна ЭТК её не использует.");
  expect(archiveUsageText({ ...usage, issued: 1, drafts: 0 })).toBe("Используется в 1 выданной ЭТК.");
});

it("shows the usage before the confirmation and sends the reason", async () => {
  const bodies: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.startsWith("/api/techcards/operations/archive-usage")) return json(usage);
    if (path === "/api/techcards/operations/archive") { bodies.push(JSON.parse(String(init?.body))); return json({ code: "OLD_OP", archived: true, reason: "дубль" }); }
    throw new Error(`Unexpected request: ${path}`);
  });
  const done = vi.fn();
  render(<OperationArchiveDialog code="OLD_OP" name="Операция OLD_OP" archived={false} onClose={() => undefined} onDone={done} />);
  expect(await screen.findByText("Используется в 2 выданных ЭТК и 1 черновике ЭТК.")).toBeInTheDocument();
  expect(screen.getByText("P-1")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Причина"), { target: { value: " дубль " } });
  fireEvent.click(screen.getByRole("button", { name: "В архив" }));
  await waitFor(() => expect(done).toHaveBeenCalledWith({ code: "OLD_OP", archived: true }));
  expect(bodies).toEqual([{ code: "OLD_OP", reason: "дубль" }]);
});

it("keeps the window and shows the server text when the state changed meanwhile (409)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/techcards/operations/archive-usage")) return json(usage);
    return json({ detail: "Операция «OLD_OP» уже в архиве — список устарел, обновите его" }, 409);
  });
  const done = vi.fn();
  render(<OperationArchiveDialog code="OLD_OP" name="" archived={false} onClose={() => undefined} onDone={done} />);
  await screen.findByText("P-1");
  fireEvent.click(screen.getByRole("button", { name: "В архив" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("уже в архиве");
  expect(done).not.toHaveBeenCalled();
});

it("restore shows the old reason and asks nothing", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...usage, archived: true, reason: "дубль", issued: 0, drafts: 0, cards: [] }));
  render(<OperationArchiveDialog code="OLD_OP" name="" archived onClose={() => undefined} onDone={() => undefined} />);
  expect(await screen.findByText("Причина архива: дубль")).toBeInTheDocument();
  expect(screen.queryByLabelText("Причина")).toBeNull();
  expect(screen.getByRole("button", { name: "Вернуть из архива" })).toBeEnabled();
});

it("hides an archived operation by default, shows it marked with «Показать архив»", async () => {
  const calls: string[] = [];
  stubPage(calls);
  render(<TechcardsPage principal={principal} view="templates" />);
  await screen.findByText("KEEP");
  // archive an operation through its card window
  fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: OLD_OP" }));
  fireEvent.click(await screen.findByRole("button", { name: "В архив" }));
  const dialog = await screen.findByRole("dialog", { name: "В архив: OLD_OP" });
  await within(dialog).findByText("P-1");
  fireEvent.click(within(dialog).getByRole("button", { name: "В архив" }));
  await waitFor(() => expect(screen.queryByText("OLD_OP")).toBeNull());
  expect(screen.getByText("KEEP")).toBeInTheDocument();
  expect(calls.filter((call) => call.includes("include_archived"))).toEqual([]);
  fireEvent.click(screen.getByLabelText("Показать архив"));
  expect(await screen.findByText("OLD_OP")).toBeInTheDocument();
  expect(document.querySelector(".status-chip")).toHaveTextContent("в архиве");
  expect(calls.some((call) => call === "GET /api/techcards/templates?include_archived=true")).toBe(true);
  expect(calls.some((call) => call.startsWith("GET /api/references/tech-operations?") && call.includes("include_archived=true"))).toBe(true);
});

it("offers the archive switch and the action only with both rights", async () => {
  stubPage([]);
  render(<TechcardsPage principal={{ ...principal, permissions: { ...principal.permissions, erpref: "view" } }} view="templates" />);
  await screen.findByText("KEEP");
  expect(screen.queryByLabelText("Показать архив")).toBeNull();
  expect(screen.queryByRole("checkbox", { name: "Выбрать: OLD_OP" })).toBeNull();
  expect(screen.queryByRole("button", { name: "В архив" })).toBeNull();
});

it("tells the header counter how many rows the table shows in both switch positions", async () => {
  const calls: string[] = [];
  stubPage(calls);
  const counts: number[] = [];
  render(<TechcardsPage principal={principal} view="templates" embedded onCount={(n) => counts.push(n)} />);
  await screen.findByText("KEEP");
  fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: OLD_OP" }));
  fireEvent.click(await screen.findByRole("button", { name: "В архив" }));
  const dialog = await screen.findByRole("dialog", { name: "В архив: OLD_OP" });
  await within(dialog).findByText("P-1");
  fireEvent.click(within(dialog).getByRole("button", { name: "В архив" }));
  await waitFor(() => expect(screen.queryByText("OLD_OP")).toBeNull());
  // Счётчик шапки приходит отдельным проходом после перерисовки таблицы: ждём его, а не читаем сразу.
  await waitFor(() => expect(counts.at(-1)).toBe(1));
  fireEvent.click(screen.getByLabelText("Показать архив"));
  await screen.findByText("OLD_OP");
  await waitFor(() => expect(counts.at(-1)).toBe(2));
  expect(screen.getByText("Причина архива")).toBeInTheDocument();
});
