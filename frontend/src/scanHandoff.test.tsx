import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CardMenu } from "./IntakeBoardView";
import { PageWindow } from "./PageWindow";
import { passScan, useScanAnywhere } from "./scanHandoff";
import { SCAN_TAIL_MS } from "./scanKeys";

/* Отданный скан живёт до SCAN_TAIL_MS после конца. Не стало того, кому его отдали, — не остаётся ни таймера, ни слушателя:
   28.12.2026 таймер хвоста срабатывал после конца теста, когда `window` уже нет, и ронял чужой прогон CI. */

const CODE = "FRX.26.0000012";
const MENU = [{ label: "Отгрузить без УПД…", run: () => undefined }];
const sent = vi.fn();
let listening: Set<unknown>;
let waiting: Set<unknown>;

beforeEach(() => {
  vi.useFakeTimers(); sent.mockClear();
  // Ждущие таймеры самого scanHandoff.ts: общий счёт включает и чужие — очередь React, `selectionchange` jsdom.
  waiting = new Set();
  const later = window.setTimeout, forget = window.clearTimeout;
  vi.spyOn(window, "setTimeout").mockImplementation(((run: () => void, delay?: number) => { const id: unknown = later(() => { waiting.delete(id); run(); }, delay); if (new Error().stack?.split("\n").slice(0, 4).join().includes("scanHandoff.ts")) waiting.add(id); return id; }) as typeof window.setTimeout);
  vi.spyOn(window, "clearTimeout").mockImplementation((id) => { waiting.delete(id); forget(id); });
  // Слушатели клавиш на странице: сколько их осталось после того, как хозяина не стало.
  listening = new Set();
  const add = window.addEventListener.bind(window), remove = window.removeEventListener.bind(window);
  vi.spyOn(window, "addEventListener").mockImplementation((type: string, run: unknown, ...rest: unknown[]) => { if (type === "keydown") listening.add(run); (add as (...args: unknown[]) => void)(type, run, ...rest); });
  vi.spyOn(window, "removeEventListener").mockImplementation((type: string, run: unknown, ...rest: unknown[]) => { if (type === "keydown") listening.delete(run); (remove as (...args: unknown[]) => void)(type, run, ...rest); });
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

const Field = () => <form onSubmit={(event) => { event.preventDefault(); sent((event.currentTarget.elements[0] as HTMLInputElement).value); }}><input data-scan-field="" aria-label="Скан" /></form>;
function Board({ menu = true }: { menu?: boolean }) {
  useScanAnywhere(() => undefined, true);
  return <><Field />{menu && <CardMenu label="963К.1" items={MENU} />}</>;
}
const press = (key: string) => fireEvent.keyDown(document.activeElement ?? document.body, { key });
const scanInMenu = () => { fireEvent.click(screen.getByRole("button", { name: /Ещё действия/ })); for (const key of [...CODE, "Enter"]) press(key); };
const wait = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

it("раздел ушёл сразу после скана: ни отправки формы, ни таймера, ни слушателя", () => {
  const view = render(<Board />);
  scanInMenu();
  expect(waiting.size).toBe(2);  // хвост и отправка формы
  view.unmount();
  expect(waiting.size).toBe(0);
  expect(listening.size).toBe(0);
  expect(() => wait(SCAN_TAIL_MS * 2)).not.toThrow();
  expect(sent).not.toHaveBeenCalled();
});

it("окно закрылось сразу после скана — то же; в окне без поля хозяин — само окно", () => {
  for (const field of [true, false]) {
    const view = render(<PageWindow label="Окно" close={() => undefined}>{field && <form><input data-kit-scan="" aria-label="Скан" /></form>}<CardMenu label="963К.1" items={MENU} /></PageWindow>);
    const before = listening.size;
    scanInMenu();
    expect(listening.size).toBe(before + 1);
    view.unmount();
    expect(waiting.size).toBe(0);
    expect(listening.size).toBe(0);
  }
});

it("скан убрал карточку, с меню которой его отдали: поле на месте — скан отправлен, второй конец сканера ничего не нажимает", () => {
  let drop = () => undefined as void;
  function Page() {
    const [menu, setMenu] = useState(true);
    drop = () => setMenu(false);
    return <Board menu={menu} />;
  }
  render(<Page />);
  scanInMenu();
  act(() => drop());
  expect(screen.queryByRole("button", { name: /Ещё действия/ })).toBeNull();
  expect(screen.getByLabelText("Скан")).toHaveFocus();
  expect(press("Tab")).toBe(false);
  wait(SCAN_TAIL_MS);
  expect(sent).toHaveBeenCalledExactlyOnceWith(CODE);
  expect(waiting.size).toBe(0);
});

it("хвост не убрали, а глобального window уже нет: срок наступил — ничего не падает", () => {
  // Скан отдан мимо React: размонтирования, которое сняло бы таймер, нет.
  const button = document.body.appendChild(document.createElement("button"));
  passScan(button, CODE);
  expect(listening.size).toBe(1);
  const page = window;
  vi.stubGlobal("window", undefined);
  try { expect(() => vi.advanceTimersByTime(SCAN_TAIL_MS)).not.toThrow(); }
  finally { vi.unstubAllGlobals(); }
  expect(window).toBe(page);
  expect(listening.size).toBe(0);
  button.remove();
});
