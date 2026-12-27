import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { kitsetsApi, type KitsetAssembly, type KitsetCard } from "./api";
import { KbTable, LAST_KB_HINT } from "./ProjectSostavTab";

/** Пункт «⋯» строки КБ. */
const action = (index: string, name: string | RegExp) => {
  if (!screen.queryByRole("menu", { name: `Действия с ${index}` })) fireEvent.click(screen.getByRole("button", { name: `Действия с ${index}` }));
  return screen.getByRole("menuitem", { name });
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const assembly = (index: string, patch: Partial<KitsetAssembly> = {}): KitsetAssembly => ({
  index, name: `Жгут ${index}`, run: 5, components: [], kd: [], techcard: null, stage: null, ...patch,
} as unknown as KitsetAssembly);
const card = (assemblies: KitsetAssembly[]): KitsetCard => ({
  project: "713К.4", customer: "", calc_source: "", updated_at: "", updated_by: "", version: 3, status: "Новый", blocker: "",
  stages: ["Новый"], review_values: [], assemblies,
});
const show = (assemblies: KitsetAssembly[], reload = vi.fn(async () => undefined)) => render(<KbTable card={card(assemblies)} now={null} canEdit canGen reload={reload} toShipment={() => vi.fn()}
  setNote={vi.fn()} setError={vi.fn()} setWarning={vi.fn()} openGen={vi.fn()} openTc={vi.fn()} openDrawing={vi.fn()} />);

it("the last live КБ cannot be taken off the order: the button is disabled with the hint (PRJ-12)", () => {
  show([assembly("КБ1")]);
  // Серый пункт: на планшете наведения нет, причину показывает окно по нажатию, а не подсказка.
  const item = action("КБ1", "Снять с заказа…");
  expect(item.querySelector(".muted")).not.toBeNull();
  fireEvent.click(item);
  expect(screen.getByRole("dialog", { name: "Эту КБ снять нельзя" })).toHaveTextContent(LAST_KB_HINT);
  expect(screen.queryByRole("dialog", { name: /Снять КБ1 с заказа/ })).toBeNull();
});

it("with two live КБ both can be taken off; an excluded one leaves the other as the last", () => {
  const { unmount } = show([assembly("КБ1"), assembly("КБ2")]);
  fireEvent.click(action("КБ1", "Снять с заказа…"));
  expect(screen.getByRole("dialog", { name: "Снять с заказа КБ1" })).toBeTruthy();
  unmount();
  show([assembly("КБ1"), assembly("КБ2", { excluded: { who: "A", at: "2026-12-01T10:00:00", reason: "x" } })]);
  fireEvent.click(action("КБ1", "Снять с заказа…"));
  expect(screen.getByRole("dialog", { name: "Эту КБ снять нельзя" })).toBeTruthy();
  expect(action("КБ2", "Вернуть в заказ…")).toBeTruthy();
  expect(screen.getByRole("menu", { name: "Действия с КБ2" }).querySelectorAll("button")).toHaveLength(1);
});

it("unlinking a КД asks in an ERP window, not window.confirm, and only then deletes (PRJ-13)", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const remove = vi.spyOn(kitsetsApi, "removeDocument").mockResolvedValue({ res: { deleted: 1 } });
  const reload = vi.fn(async () => undefined);
  show([assembly("КБ1", { kd: [{ id: "d1", name: "КБ1 — чертёж.pdf", kind: "drawing", stored: true, url: "" }] as unknown as KitsetAssembly["kd"] })], reload);
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 1\sфайл/ }));
  fireEvent.click(screen.getByRole("button", { name: "Отвязать КД чертёж.pdf" }));
  // Окно называет файл: у КБ их бывает несколько.
  expect(screen.getByRole("dialog", { name: "Отвязать «чертёж.pdf» от КБ1" })).toHaveTextContent("«чертёж.pdf»");
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отвязать КД" }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("713К.4", "d1"));
  expect(confirm).not.toHaveBeenCalled();
  await waitFor(() => expect(reload).toHaveBeenCalled());
});

const docs = (names: string[]) => names.map((name, i) => ({ id: `d${i}`, name: `КБ1 — ${name}`, kind: "drawing", stored: true, url: "", uploaded_at: "2026-12-10T10:00:00" })) as unknown as KitsetAssembly["kd"];

it("КД in a row is one counter; the file list, «＋ файл» and «Создать в редакторе» live in a window (PRJ-18)", () => {
  show([assembly("КБ1", { kd: docs(["a.pdf", "b.pdf", "c.pdf", "d.pdf"]) }), assembly("КБ2")]);
  expect(screen.queryByRole("link", { name: "a.pdf" })).toBeNull();
  expect(screen.queryByText("Создать в редакторе")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 4\sфайла/ }));
  const window = screen.getByRole("dialog", { name: "КД КБ1" });
  expect(window).toHaveTextContent(/КД КБ1 — 4\sфайла/);
  expect(screen.getByRole("link", { name: "a.pdf" })).toHaveClass("kd-link");
  expect(screen.getByRole("button", { name: "＋ файл" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Создать в редакторе" })).toBeInTheDocument();
});

it("a КБ without КД offers «Добавить» that opens the empty list window", () => {
  show([assembly("КБ1"), assembly("КБ2")]);
  fireEvent.click(screen.getAllByRole("button", { name: "Добавить КД КБ1" })[0]);
  expect(screen.getByRole("dialog", { name: "КД КБ1" })).toHaveTextContent("файлов нет");
});
