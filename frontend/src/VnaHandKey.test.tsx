import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { HandKey } from "./VnaHandKey";

/** Нажатие клавиши в этот миг, мс; false — окно отменило его действие. */
function press(key: string, at: number, type: "keyDown" | "keyUp" = "keyDown", extra: object = {}): boolean {
  const button = screen.getByRole("button"), event = createEvent[type](button, { key, ...extra });
  Object.defineProperty(event, "timeStamp", { value: at });
  return fireEvent(button, event);
}

it("the end of a scan is not a press, whichever key it is; Enter and the space of a hand are", () => {
  const said = vi.fn();
  render(<HandKey className="primary" disabled={false} onPress={said}>Снято — к изделиям</HandKey>);
  expect([press("Enter", 10), press(" ", 2000), press(" ", 2050, "keyUp")]).toEqual([true, true, true]);
  let at = 10_000;
  for (const end of ["Enter", "Tab", " "]) {
    for (const sign of "N8B140") press(sign, at += 15);
    expect(press(end, at += 15)).toBe(false);
    expect(press(end, at += 15, "keyUp")).toBe(end !== " ");   // кнопку пробел нажимает, когда его отпускают
    expect(press("Enter", at += 40)).toBe(false);   // второй конец того же скана
    at += 5000;
  }
  for (const sign of "N8B140") press(sign, at += 15);
  expect(press("Enter", at += 700)).toBe(false);   // Enter радиосканера отстаёт
  expect(press("Enter", at += 5000)).toBe(true);
  expect(press("Enter", at += 30, "keyDown", { repeat: true })).toBe(false);   // удержанная клавиша не повторяет
  expect(said).not.toHaveBeenCalled();
});

it("a press lets the focus go: the Enter of the next scan is not for this key", () => {
  const said = vi.fn();
  render(<HandKey className="primary" disabled={false} onPress={said}>Снято — к изделиям</HandKey>);
  const button = screen.getByRole("button");
  button.focus();
  fireEvent.click(button);
  expect(said).toHaveBeenCalledOnce();
  expect(document.activeElement).not.toBe(button);
});
