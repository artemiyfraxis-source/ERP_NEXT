import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PinoutTable } from "./PinoutTable";
import type { PinConn, PinRow } from "./tcGenPinTable";

/* e1/d2 (17.12): у разъёма не из базы — число контактов (подсказка по названию видна как подсказка) и «Контакты по порядку». */
const conn = (patch: Partial<PinConn>): PinConn => ({ id: "a1", key: "А1", side: "A", designation: "X5", conn: "2РМ24КПН19Г1В1", count: 19, countFrom: "name", own: "", used: 0, ...patch });
const row = (n: number): PinRow => ({ key: `0.${n}`, idx: 0, unit: n, num: `1.${n + 1}`, name: "МГТФ 0,5", colorName: "", color: null, stripe: null, length: 0, first: n === 0,
  cells: { A: { side: "A", value: "", extra: [], text: "—" }, B: { side: "B", value: "", extra: [], text: "—" } }, problems: [] });
const props = (conns: PinConn[], extra: Record<string, unknown> = {}) => ({
  summary: "", rows: Array.from({ length: 24 }, (_, n) => row(n)), conns, units: [], splices: [], spliceIds: [], sleeve: null, methodControl: null,
  onEnd: vi.fn(), onLength: vi.fn(), onLabel: vi.fn(), onSplit: vi.fn(), onRemoveSplice: vi.fn(), onRenameSplice: vi.fn(), ...extra,
});

it("shows where the count comes from and offers every contact of a connector that is not in the base", () => {
  const onPinCount = vi.fn();
  const { rerender } = render(<PinoutTable {...props([conn({})], { onPinCount, onQuickPins: vi.fn() })} />);
  expect(screen.getByText("19 — по названию, проверьте")).toHaveClass("tone-warn");
  expect(screen.getByLabelText("Контактов в разъёме X5")).toHaveAttribute("placeholder", "19");
  expect(screen.getAllByRole("option", { name: /^X5 · контакт \d+$/ }).length).toBe(19 * 24);
  fireEvent.change(screen.getByLabelText("Контактов в разъёме X5"), { target: { value: "50" } });
  expect(onPinCount).toHaveBeenCalledWith("a1", "50");
  // Число не известно: список — по строке на жилу, а не «контакт 1» (было до 17.12).
  rerender(<PinoutTable {...props([conn({ count: 0, countFrom: "", conn: "Banana" })], { onPinCount, onQuickPins: vi.fn() })} />);
  expect(screen.getByText("число контактов не известно")).toHaveClass("tone-warn");
  expect(screen.getAllByLabelText("Конец А провода № 1.1")[0].querySelectorAll("option[value^='pin:a1:']").length).toBe(25);
});

it("«Расставить» sends the line and shows the result; a pasted two-column table goes at once", () => {
  const onQuickPins = vi.fn().mockReturnValue({ note: "Расставлено 19: № 1.1…1.19 → контакты 1…19", error: false });
  render(<PinoutTable {...props([conn({})], { onPinCount: vi.fn(), onQuickPins })} />);
  const input = screen.getByLabelText("Контакты по порядку X5");
  fireEvent.change(input, { target: { value: "1-19" } });
  fireEvent.click(screen.getByRole("button", { name: "Расставить" }));
  expect(onQuickPins).toHaveBeenCalledWith("a1", "1-19", false);
  expect(screen.getByText("Расставлено 19: № 1.1…1.19 → контакты 1…19")).toHaveClass("tone-ok");
  fireEvent.paste(input, { clipboardData: { getData: () => "1\t2\n2\t5" } });
  expect(onQuickPins).toHaveBeenLastCalledWith("a1", "1\t2\n2\t5", false);
});
