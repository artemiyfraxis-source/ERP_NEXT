import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { TransferChoice } from "./machineControlApi";
import { Ob019Queue, stripText } from "./Ob019Queue";

it("words the ETK strip the server sends as text, with a comma or a number too", () => {
  expect(stripText({ strip_front_mm: "5", strip_back_mm: "6.5" })).toBe("5 / 6,5 мм");
  expect(stripText({ strip_front_mm: "5,25", strip_back_mm: null })).toBe("5,25 / — мм");
  expect(stripText({ strip_front_mm: 4 as unknown as string, strip_back_mm: "" })).toBe("4 / — мм");
  expect(stripText({})).toBe("—");
});

it("a finished job («12 из 12») cannot be picked again and says «сделано»; one cut in part stays open", () => {
  const row = (key: string, number: string, done: number | null): TransferChoice => ({ key, group_id: key, number, project: "708К.",
    wire: "ПВАМ 0,35", length_mm: "325", quantity: "12", done, marking_mode: "none", marking_text: null, strip_front_mm: "5", strip_back_mm: "5" });
  const pick = vi.fn();
  render(<Ob019Queue choices={[row("a", "ГР-0007", 12), row("b", "ГР-0008", 5), row("c", "ГР-0009", null)]} choice="" onPick={pick} disabled={false} />);
  const done = screen.getByRole("radio", { name: /ГР-0007/ });
  expect(done).toBeDisabled();
  expect(done).toHaveAccessibleName(/сделано$/);
  expect(done.closest("label")).toHaveTextContent("12 из 12 шт · сделано");
  fireEvent.click(done);
  expect(pick).not.toHaveBeenCalled();
  expect(screen.getByRole("radio", { name: /ГР-0008/ })).toBeEnabled();
  expect(screen.getByRole("radio", { name: /ГР-0009/ })).toBeEnabled();  // count unknown: not called finished
  fireEvent.click(screen.getByRole("radio", { name: /ГР-0008/ }));
  expect(pick).toHaveBeenCalledWith("b");
});

it("an unknown machine count reads «сделано N + ?» / «?», a frozen continuation gets its own line", () => {
  const row = (key: string, number: string, extra: Partial<TransferChoice>): TransferChoice => ({ key, group_id: key, number, project: "708К.",
    wire: "ПВАМ 0,35", length_mm: "325", quantity: "12", done: 0, marking_mode: "none", marking_text: null, strip_front_mm: "5", strip_back_mm: "5", ...extra });
  render(<Ob019Queue choices={[row("a", "ГР-0007", { done: 5, done_unknown: true }), row("b", "ГР-0008", { done: 0, done_unknown: true }),
    row("c", "ГР-0009", { done: 3, frozen: 4 })]} choice="" onPick={() => {}} disabled={false} />);
  expect(screen.getByRole("radio", { name: /ГР-0007/ }).closest("label")).toHaveTextContent("5 + ? из 12 шт");
  expect(screen.getByRole("radio", { name: /ГР-0008/ }).closest("label")).toHaveTextContent("? из 12 шт");
  expect(screen.getByRole("radio", { name: /ГР-0009/ }).closest("label")).toHaveTextContent("часть прогона без счёта станка — 4 шт зафиксировано");
  expect(screen.getByRole("radio", { name: /ГР-0007/ }).closest("label")).not.toHaveTextContent("зафиксировано");
});
