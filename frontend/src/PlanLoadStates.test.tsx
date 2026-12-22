import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MachineLoadGrid } from "./MachineLoad";
import { MachineSpeedReport } from "./MachineSpeedReport";
import { ProductionNormFact } from "./ProductionNormFact";

/* «Повторить» у отчётов «Производственного плана»: отказ чтения — текст и кнопка, нажатие читает ещё раз. */

afterEach(() => vi.restoreAllMocks());

it.each([
  ["Норма и факт", () => <ProductionNormFact />, "/api/production/norm-fact"],
  ["Станки", () => <MachineSpeedReport />, "/api/production/machine-speed"],
  ["Загрузка станков", () => <MachineLoadGrid holidays={[]} />, "/api/production/machine-load"],
])("«%s»: a failed load offers «Повторить», which reads again", async (_name, screenOf, path) => {
  const asked: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    asked.push(String(input));
    throw new TypeError("Failed to fetch");
  });
  render(screenOf());
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с ERP");
  const before = asked.filter((url) => url.startsWith(path)).length;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByRole("button", { name: "Повторить" })).toBeInTheDocument();
  expect(asked.filter((url) => url.startsWith(path)).length).toBe(before + 1);
});
