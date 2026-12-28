import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useOwnTimers } from "./ownTimers";
import { PageWindow } from "./PageWindow";

/* Отложенное живёт не дольше того, кто отложил: окно закрыли или с экрана ушли — ничего не срабатывает. */

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });
const later = () => act(() => { vi.advanceTimersByTime(1000); });

it("кадр и таймер экрана: на месте — срабатывают по разу, ушли — ни разу", () => {
  const run = vi.fn();
  function Screen() {
    const timers = useOwnTimers();
    return <button onClick={() => { timers.frame(() => run("кадр")); timers.soon(() => run("сразу")); }}>Нажать</button>;
  }
  const view = render(<Screen />);
  fireEvent.click(screen.getByRole("button"));
  later(); later();
  expect(run.mock.calls.flat().sort()).toEqual(["кадр", "сразу"]);
  run.mockClear();
  fireEvent.click(screen.getByRole("button"));
  view.unmount();
  later();
  expect(run).not.toHaveBeenCalled();
});

function Two() {
  const [covered, setCovered] = useState(false);
  return <PageWindow label="Окно" close={() => undefined} hidden={covered}>
    <button onClick={() => setCovered(true)}>Действие</button><i data-testid="back" onClick={() => setCovered(false)} /></PageWindow>;
}
/** Окно спрятали с фокусом на кнопке и вернули: фокус на кнопку оно ставит чуть позже. */
const coverAndBack = () => {
  const button = screen.getByText("Действие");
  act(() => button.focus());
  fireEvent.click(button);
  act(() => button.blur());
  fireEvent.click(screen.getByTestId("back"));
  return button;
};

it("PageWindow: окно вернулось на экран — фокус на кнопке, с которой ушли", () => {
  render(<Two />);
  const button = coverAndBack();
  expect(button).not.toHaveFocus();
  later();
  expect(button).toHaveFocus();
});

it("PageWindow: закрыли сразу после возврата — фокус никто не трогает, и документа отложенное не читает", () => {
  const view = render(<Two />);
  const button = coverAndBack();
  const focus = vi.spyOn(button, "focus");
  view.unmount();
  const active = vi.spyOn(document, "activeElement", "get");
  vi.advanceTimersByTime(1000);
  expect(active).not.toHaveBeenCalled();
  expect(focus).not.toHaveBeenCalled();
});
