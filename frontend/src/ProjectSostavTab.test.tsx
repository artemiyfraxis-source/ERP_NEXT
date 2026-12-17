import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { kitsetsApi, type KitsetAssembly, type KitsetCard } from "./api";
import { LAST_KB_HINT, SostavTab } from "./ProjectSostavTab";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const assembly = (index: string, patch: Partial<KitsetAssembly> = {}): KitsetAssembly => ({
  index, name: `Жгут ${index}`, run: 5, components: [], kd: [], techcard: null, stage: null, ...patch,
} as unknown as KitsetAssembly);
const card = (assemblies: KitsetAssembly[]): KitsetCard => ({
  project: "713К.4", customer: "", calc_source: "", updated_at: "", updated_by: "", version: 3, status: "Новый", blocker: "",
  stages: ["Новый"], review_values: [], assemblies,
});
const show = (assemblies: KitsetAssembly[], reload = vi.fn(async () => undefined)) => render(<SostavTab card={card(assemblies)} canEdit reload={reload}
  setNote={vi.fn()} setError={vi.fn()} setWarning={vi.fn()} openGen={vi.fn()} openTc={vi.fn()} openDrawing={vi.fn()} />);

it("the last live КБ cannot be taken off the order: the button is disabled with the hint (PRJ-12)", () => {
  show([assembly("КБ1")]);
  const button = screen.getByRole("button", { name: "Снять КБ1 с заказа" });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute("title", LAST_KB_HINT);
});

it("with two live КБ both can be taken off; an excluded one leaves the other as the last", () => {
  const { unmount } = show([assembly("КБ1"), assembly("КБ2")]);
  expect(screen.getByRole("button", { name: "Снять КБ1 с заказа" })).toBeEnabled();
  unmount();
  show([assembly("КБ1"), assembly("КБ2", { excluded: { who: "A", at: "2026-12-01T10:00:00", reason: "x" } })]);
  expect(screen.getByRole("button", { name: "Снять КБ1 с заказа" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Вернуть КБ2 в заказ" })).toBeEnabled();
});

it("unlinking a КД asks in an ERP window, not window.confirm, and only then deletes (PRJ-13)", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const remove = vi.spyOn(kitsetsApi, "removeDocument").mockResolvedValue({ res: { deleted: 1 } });
  const reload = vi.fn(async () => undefined);
  show([assembly("КБ1", { kd: [{ id: "d1", name: "КБ1 — чертёж.pdf", kind: "drawing", stored: true, url: "" }] as unknown as KitsetAssembly["kd"] })], reload);
  fireEvent.click(screen.getByTitle("Отвязать"));
  expect(screen.getByRole("dialog", { name: "Отвязать КД от КБ1" })).toBeInTheDocument();
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отвязать КД" }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("713К.4", "d1"));
  expect(confirm).not.toHaveBeenCalled();
  await waitFor(() => expect(reload).toHaveBeenCalled());
});
