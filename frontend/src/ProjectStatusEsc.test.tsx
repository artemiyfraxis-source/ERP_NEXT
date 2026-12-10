import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ProjectStatus } from "./ProjectStatus";

function openBlockerForm() {
  render(<ProjectStatus project="709К.1" status="Новый" blocker="" canEdit onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "СТОП" }));
  return screen.getByLabelText("Причина СТОП");
}

it("asks before Esc or a click outside throws away a typed blocker reason", () => {
  const reason = openBlockerForm();
  fireEvent.change(reason, { target: { value: "нет разъёмов" } });
  fireEvent.keyDown(reason, { key: "Escape" });
  expect(screen.getByRole("menu")).toBeInTheDocument();
  expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
  expect(screen.getByLabelText("Причина СТОП")).toHaveValue("нет разъёмов");
  fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
  expect(screen.queryByText(/Закрыть без сохранения\?/)).toBeNull();
  fireEvent.mouseDown(document.body);
  expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
  expect(screen.queryByRole("menu")).toBeNull();
});

it("closes the menu at once on Esc when no reason is typed", () => {
  const reason = openBlockerForm();
  fireEvent.keyDown(reason, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
});
