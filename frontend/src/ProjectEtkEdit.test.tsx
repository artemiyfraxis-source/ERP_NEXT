import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EtkSheet } from "./ProjectEtk";
import type { Principal, ProjectTechcard } from "./api";

/* ЭТК: правка операции окном, ревизия только по правке, журнал без 403 у монтажника (обход 08.12, TC-ETK). */

const technologist: Principal = {
  user: { id: "30000000-0000-0000-0000-000000000001", email: "t@example.test", name: "Орлова", department: "ТО" },
  roles: ["tech_lead"], access_level: "tech_lead",
  permissions: { techcards: "edit", erptctpl: "edit" },
};
const fitter: Principal = {
  user: { id: "30000000-0000-0000-0000-000000000002", email: "f@example.test", name: "Волков", department: "Цех" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "view" },
};

const issued: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000001", version: 4, project: "614К.1", item_index: "КБ2", product_name: "Жгут",
  source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
  created_at: "2026-12-01T10:00:00+03:00", updated_at: "2026-12-01T10:00:00+03:00", issued_at: "2026-12-01T10:00:00+03:00",
  document: {
    kit: { project: "614К.1", index: "КБ2", name: "Жгут" },
    operations: [{
      position: 1, code: "CUT_WIRE_auto", side: "", connector: "1", type: "cutWire", title: "Резка",
      card: { name: "Резка", safety: "", defects: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "-" }], tooling: [] },
    }],
    warnings: [],
  },
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

function mockApi(put?: (body: { version: number; operation: Record<string, unknown> }) => Response) {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.endsWith("/revisions")) return json({ items: [] });
    if (path.endsWith("/sketches")) return json({ items: [] });
    if (path.includes("/operations/") && init?.method === "PUT" && put) return put(JSON.parse(String(init.body)));
    return json({ items: [] });
  });
  return calls;
}

it("opens «Править операцию» in a window titled by the Russian name, without the positional « — 1»", async () => {
  mockApi();
  render(<EtkSheet card={issued} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  const win = screen.getByRole("dialog", { name: "Правка операции 1 «Резка»" });
  expect(within(win).getByRole("button", { name: "Сохранить ревизию 2" })).toBeDisabled();
  expect(within(win).getByText("Изменений нет")).toBeInTheDocument();
  expect(within(win).queryByText(/Резка — 1/)).not.toBeInTheDocument();
});

it("an untouched operation sends nothing, and a server «no change» says so instead of a new revision", async () => {
  const onChange = vi.fn();
  const calls = mockApi(() => json(issued));
  render(<EtkSheet card={issued} principal={technologist} onChange={onChange} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  fireEvent.keyDown(screen.getByLabelText("Шаг 1"), { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(calls.some((call) => call.startsWith("PUT"))).toBe(false);

  // the form saw a change the server's normalization does not (same version back): «Изменений нет», no revision
  fireEvent.click(screen.getByRole("button", { name: "Править операцию" }));
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод." } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить ревизию 2" }));
  expect(await screen.findByText("Изменений нет — ревизия не создана")).toBeInTheDocument();
  expect(onChange).not.toHaveBeenCalled();
});

it("a refused save keeps the window and the typed text with the server's reason", async () => {
  mockApi(() => json({ detail: "ЭТК 614К.1 КБ2 изменилась после того, как вы открыли форму: сейчас ревизия 2 (Орлова, 10.12.2026 09:15). Ваши правки не сохранены — перенесите их в свежую ЭТК." }, 422));
  render(<EtkSheet card={issued} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить ревизию 2" }));
  const win = screen.getByRole("dialog", { name: "Правка операции 1 «Резка»" });
  expect(await within(win).findByRole("alert")).toHaveTextContent("сейчас ревизия 2 (Орлова");
  expect(within(win).getByLabelText("Шаг 1")).toHaveValue("Отрезать провод по КД");
});

it("an operator's ETK never asks for the revision journal (no 403 on every open)", async () => {
  const calls = mockApi();
  render(<EtkSheet card={issued} principal={fitter} onChange={vi.fn()} task focus={{ position: 1, code: "CUT_WIRE_auto" }}
    sketchSource={{ list: async () => ({ items: [] }), url: () => "" }} />);
  expect(await screen.findByText("Отрезать провод")).toBeInTheDocument();
  await waitFor(() => expect(calls.length).toBeGreaterThanOrEqual(0));
  expect(calls.filter((call) => call.includes("/api/techcards/projects/"))).toEqual([]);
});

it("a draft whose project is gone cannot be issued and says why at the top", async () => {
  const draft: ProjectTechcard = { ...issued, status: "Черновик", revision: 0, issued_at: null };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/api/techcards/kitsets/")) return json({ detail: { message: "Карточка набора «614К.1» не найдена", gone: true } }, 404);
    return json({ items: [] });
  });
  render(<EtkSheet card={draft} principal={technologist} onChange={vi.fn()} />);
  expect(await screen.findByText(/Проект 614К\.1 удалён — черновик ЭТК КБ2 можно только посмотреть/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Выдать ЭТК" })).toBeDisabled();
});

it("reports typed-but-unsaved input to the page that holds the sheet (onDirtyChange) and clears it on cancel", async () => {
  mockApi();
  const onDirtyChange = vi.fn();
  render(<EtkSheet card={issued} principal={technologist} onChange={vi.fn()} onDirtyChange={onDirtyChange} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  expect(onDirtyChange).not.toHaveBeenCalled();  // an open form without input is not unsaved work
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  expect(onDirtyChange).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.click(screen.getByRole("button", { name: "Выйти без сохранения" }));
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  expect(onDirtyChange).toHaveBeenCalledTimes(2);
});
