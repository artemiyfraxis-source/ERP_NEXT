import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EtkSheet } from "./ProjectEtk";
import type { Principal, ProjectTechcard } from "./api";
import { formatServerDateTime } from "./serverTime";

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

it("opens «Править операцию» in place of the sheet, titled by the Russian name, the card code only in the tooltip", async () => {
  mockApi();
  render(<EtkSheet card={issued} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  const win = screen.getByRole("region", { name: "Правка операции 1 «Резка»" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "Печать ▾" })).toBeNull();  // the rest of the sheet is hidden meanwhile
  expect(within(win).getByText("614К.1 · КБ2 · ревизия 1")).toBeInTheDocument();
  expect(win).not.toHaveTextContent("CUT_WIRE_auto");
  expect(within(win).getByRole("heading", { level: 2 })).toHaveAttribute("title", "Карта операции CUT_WIRE_auto");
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
  expect(screen.queryByRole("region", { name: /^Правка операции/ })).not.toBeInTheDocument();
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
  const win = screen.getByRole("region", { name: "Правка операции 1 «Резка»" });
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
  expect(screen.getByRole("button", { name: "Выпустить ЭТК" })).toBeDisabled();
});

const NORM = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SXH-001T-P0.6 для провода 0.5";
const TIME = "Операция 1 (Резка): не задана норма времени";

it("«Выпустить ЭТК» of a draft with open warnings asks in the generator's window and issues with one reason", async () => {
  const draft: ProjectTechcard = { ...issued, status: "Черновик", revision: 0, issued_at: null, document: {
    ...issued.document, warnings: [NORM, TIME], accepted_warnings: [{ key: TIME, text: TIME, reason: "так", by: "Анна", at: "" }],
  } };
  let sent: Record<string, unknown> | null = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/issue")) { sent = JSON.parse(String(init?.body)); return json({ ...draft, status: "Выдана", revision: 1 }); }
    return json({ items: [] });
  });
  const onChange = vi.fn();
  render(<EtkSheet card={draft} principal={technologist} onChange={onChange} />);
  fireEvent.click(await screen.findByRole("button", { name: "Выпустить ЭТК" }));

  const win = screen.getByRole("dialog");
  expect(within(win).getByRole("heading", { name: "Выпустить ЭТК с 1 предупреждением?" })).toBeInTheDocument();
  expect(within(win).getByText(/Нет нормы обжима\./)).toBeInTheDocument();
  expect(within(win).queryByText(/не задана норма времени/)).toBeNull();  // принято раньше — не спрашивается
  const go = within(win).getByRole("button", { name: "Выпустить с 1 предупреждением" });
  expect(go).toBeDisabled();
  expect(sent).toBeNull();
  fireEvent.change(within(win).getByRole("textbox"), { target: { value: "норма будет позже" } });
  fireEvent.click(go);

  await waitFor(() => expect(onChange).toHaveBeenCalled());
  expect(sent).toEqual({ version: draft.version, accepted_warnings: [{ key: NORM.replace(/\s+/g, " "), text: expect.stringContaining("Нет нормы обжима"), reason: "норма будет позже" }] });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("an issued card with a warning nobody accepted says so on the sheet", async () => {
  mockApi();
  render(<EtkSheet card={{ ...issued, document: { ...issued.document, warnings: [NORM] } }} principal={technologist} onChange={vi.fn()} />);
  const note = await screen.findByText("Есть непринятые предупреждения: 1.");
  expect(note.closest(".etk-open-warnings")).toHaveTextContent("Нет нормы обжима");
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

const sized: ProjectTechcard = { ...issued, document: { ...issued.document, operations: [{
  ...(issued.document!.operations as Array<Record<string, unknown>>)[0], type: "cutWireStrip",
  fields: { strip: { a: true, b: false, lenA: "5.5", lenB: "" } },
}] } };

it("a strip size equal by value («5,50» over «5,5») is no unsaved input; «Изменений нет» resets the fields", async () => {
  const onDirtyChange = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/sizes") && init?.method === "PATCH") return json(sized);  // the server: nothing changed
    return json({ items: [] });
  });
  render(<EtkSheet card={sized} principal={technologist} onChange={vi.fn()} onDirtyChange={onDirtyChange} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Полный по СТО" }));
  const field = await screen.findByLabelText("Зачистка начала (сторона А), мм");
  fireEvent.change(field, { target: { value: "5,50" } });
  expect(onDirtyChange).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Сохранить размеры — ревизия 2" })).toBeDisabled();

  fireEvent.change(field, { target: { value: "6" } });
  expect(onDirtyChange).toHaveBeenLastCalledWith(true);
  fireEvent.change(field, { target: { value: "5,5" } });
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
});

it("a size refusal that names the field goes under that field", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/sizes") && init?.method === "PATCH") return json({ detail: "Зачистка начала (сторона А): число с точностью 0,01 мм" }, 422);
    return json({ items: [] });
  });
  render(<EtkSheet card={sized} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Полный по СТО" }));
  const field = await screen.findByLabelText("Зачистка начала (сторона А), мм");
  fireEvent.change(field, { target: { value: "7" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить размеры — ревизия 2" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/^число с точностью 0,01 мм$/);
  expect(field).toHaveAttribute("aria-invalid", "true");
});

it("«в шаблон» with the text unchanged: the template is saved, the ETK says no revision was made", async () => {
  const edited: ProjectTechcard = { ...issued, manual_operation_keys: ["CUT_WIRE_auto::1::"], document: { ...issued.document, operations: [{
    ...(issued.document!.operations as Array<Record<string, unknown>>)[0], template_id: "cut-wire", card_source: "edited",
    edited: { at: "09.12.2026 10:00", by: "Орлова" },
  }] } };
  let sent: { to_template?: boolean } | null = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.includes("/operations/") && init?.method === "PUT") { sent = JSON.parse(String(init.body)); return json(edited); }
    return json({ items: [] });
  });
  const onChange = vi.fn();
  render(<EtkSheet card={edited} principal={technologist} onChange={onChange} />);
  fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /Сохранить также в шаблон/ }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить в шаблон" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Подтверждение сохранения" })).getByRole("button", { name: "Сохранить в шаблон" }));
  expect(await screen.findByText("Шаблон операции сохранён · в ЭТК изменений нет, ревизия не создана")).toBeInTheDocument();
  expect(sent!.to_template).toBe(true);
  expect(onChange).not.toHaveBeenCalled();
});

// ── L07 (обход 21.12) ──

const cutKd: ProjectTechcard = { ...issued, document: { ...issued.document, operations: [{
  ...(issued.document!.operations as Array<Record<string, unknown>>)[0], type: "cutWireStrip",
  fields: { lengthKd: "255.5мм", strip: { a: true, b: true, lenA: "5", lenB: "4" } },
}] } };

it("TC-02: a strip of 0 or longer than the wire is refused before sending, with the range; the length reads with a comma", async () => {
  const calls = mockApi();
  render(<EtkSheet card={cutKd} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Полный по СТО" }));
  const field = await screen.findByLabelText("Зачистка начала (сторона А), мм");
  const save = screen.getByRole("button", { name: "Сохранить размеры — ревизия 2" });
  fireEvent.change(field, { target: { value: "300" } });
  expect(screen.getByRole("alert")).toHaveTextContent("от 0,01 до 251,49 мм — длина реза 255,5 мм, другой конец — 4 мм");
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(save).toBeDisabled();
  fireEvent.change(field, { target: { value: "0" } });
  expect(save).toBeDisabled();
  fireEvent.change(field, { target: { value: "6" } });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(save).toBeEnabled();
  expect(calls.some((call) => call.startsWith("PATCH"))).toBe(false);
  expect(screen.getAllByText("255,5 мм").length).toBeGreaterThan(0);  // TC-10
  expect(screen.queryByText(/255\.5/)).toBeNull();
});

const WIRE = "• «Провод НВ4 0,5 мм²» (0.5 мм²) вне диапазона терминала A «Клемма JST SXH-001T-P0.6» (0.08–0.35 мм²)";
const NO_CARD = "Операция без карточки: «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — заведите карточку операции (принятием не снимается)";
const draftOf = (warnings: string[]): ProjectTechcard => ({ ...issued, status: "Черновик", revision: 0, issued_at: null, document: { ...issued.document, warnings } });

it("TC-01: the sheet's issue window asks for the generator screen's checks too, by the same titles", async () => {
  mockApi();
  render(<EtkSheet card={draftOf([NORM, WIRE])} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Выпустить ЭТК" }));
  const win = screen.getByRole("dialog");
  expect(within(win).getByRole("heading", { name: "Выпустить ЭТК с 2 предупреждениями?" })).toBeInTheDocument();
  expect(within(win).getByText(/Провод не подходит к контакту\./)).toBeInTheDocument();
  expect(win).toHaveTextContent("терминала А «Клемма JST SXH-001T-P0.6» (0,08–0,35 мм²)");
});

it("Missed: an operation left out for want of a card closes the sheet's issue, no acceptance window", async () => {
  mockApi();
  render(<EtkSheet card={draftOf([NO_CARD])} principal={technologist} onChange={vi.fn()} />);
  const button = await screen.findByRole("button", { name: "Выпустить ЭТК" });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute("title", "Выпуск закрыт: «Пайка разъёма А1 — XHP-4» не войдёт в ЭТК — заведите карточку операции");
});

it("TC-04: «правлена» shows the stored server time by the viewer's clock, as the journal does", async () => {
  mockApi();
  const edited = { ...issued, document: { ...issued.document, operations: [{
    ...(issued.document!.operations as Array<Record<string, unknown>>)[0], edited: { at: "21.12.2026 15:25", by: "Орлова" } }] } };
  render(<EtkSheet card={edited} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Полный по СТО" }));
  expect(await screen.findByText(new RegExp(`правлена ${formatServerDateTime("2026-12-21T15:25:00+03:00")} · Орлова`))).toBeInTheDocument();
});

it("TC-13: «ПФ не настроены» is said in the card window too; «Настроить ПФ» opens the scheme for editing", async () => {
  mockApi();
  const derived = { ...issued, document: { ...issued.document, route: { source: "derived", blocks: [{ key: "pf1", name: "Провода нарезаны", ops: [1], final: true }], edges: [] } } };
  render(<EtkSheet card={derived} principal={technologist} onChange={vi.fn()} compactHead />);
  const note = await screen.findByText(/ПФ не настроены — разложите операции по ПФ/);
  fireEvent.click(within(note.closest(".etk-pf-pending") as HTMLElement).getByRole("button", { name: "Настроить ПФ" }));
  expect(await screen.findByRole("tab", { name: /Схема ПФ/, selected: true })).toBeInTheDocument();
  // …и сразу в правке схемы, без второго нажатия «Править схему».
  expect(await screen.findByRole("region", { name: "Правка схемы ПФ" })).toBeInTheDocument();
});

it("TC-15: the «Комплект ТД (ЕСТД)» tab shows no ETK sheet prints in the footer", async () => {
  mockApi();
  render(<EtkSheet card={issued} principal={{ ...technologist, permissions: { ...technologist.permissions, print: "edit" } }} onChange={vi.fn()} compactHead />);
  expect(await screen.findByRole("button", { name: "Листы всех операций" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: /Комплект ТД/ }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Листы всех операций" })).toBeNull());
  expect(screen.queryByRole("button", { name: "Печать комплекта" })).toBeNull();
});

it("review #1544: an old card with one end 0 or the whole length lets the other end be corrected", async () => {
  const legacy: ProjectTechcard = { ...issued, document: { ...issued.document, operations: [{
    ...(issued.document!.operations as Array<Record<string, unknown>>)[0], type: "cutWireStrip",
    fields: { lengthKd: "255.5мм", strip: { a: true, b: true, lenA: "255.5", lenB: "4" } },
  }] } };
  mockApi();
  render(<EtkSheet card={legacy} principal={technologist} onChange={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Полный по СТО" }));
  const back = await screen.findByLabelText("Зачистка конца (сторона Б), мм");
  fireEvent.change(back, { target: { value: "5" } });
  expect(screen.queryByRole("alert")).toBeNull();  // the stored 255,5 of side А is not edited — it bounds nothing
  expect(screen.getByRole("button", { name: "Сохранить размеры — ревизия 2" })).toBeEnabled();
  fireEvent.change(back, { target: { value: "300" } });
  expect(screen.getByRole("alert")).toHaveTextContent("от 0,01 до 255,49 мм — длина реза 255,5 мм");
});
