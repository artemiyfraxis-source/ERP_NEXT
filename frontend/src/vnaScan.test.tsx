import { act, fireEvent, render } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SCAN_MAX_GAP_MS, SCAN_MIN_LENGTH, scanText, useVnaScan } from "./vnaScan";

function Probe({ onScan, windowRef }: { onScan: (text: string, raw: string) => void; windowRef?: React.RefObject<HTMLElement | null> }) {
  useVnaScan({ onScan, windowRef });
  return <div><input aria-label="поле" /><textarea aria-label="заметка" /><div ref={windowRef as React.RefObject<HTMLDivElement>} data-testid="bench" /></div>;
}

/** Набор текста: каждая клавиша через `gap` мс; возвращает событие последней клавиши. */
function type(text: string, gap = 10, target: Element | Window = window) {
  for (const key of [...text]) {
    fireEvent.keyDown(target, { key });
    act(() => { vi.advanceTimersByTime(gap); });
  }
}
const enter = (target: Element | Window = window) => fireEvent.keyDown(target, { key: "Enter" });

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); document.body.innerHTML = ""; });

describe("useVnaScan", () => {
  it("принимает быструю очередь клавиш с Enter как скан и отдаёт обрезанный текст", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type(" FRX.831K.KB2.3 ");
    enter();
    expect(onScan).toHaveBeenCalledWith("FRX.831K.KB2.3", "FRX.831K.KB2.3");
  });

  it("обычный набор (клавиши реже порога) — не скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("FRX.831", SCAN_MAX_GAP_MS + 30);
    enter();
    expect(onScan).not.toHaveBeenCalled();
  });

  it("медленный Enter после быстрого набора — не скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("FRX.831");
    act(() => { vi.advanceTimersByTime(SCAN_MAX_GAP_MS + 10); });
    enter();
    expect(onScan).not.toHaveBeenCalled();
  });

  it("одинокий Enter и короткая очередь — не скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    enter();
    type("A".repeat(SCAN_MIN_LENGTH - 1));
    enter();
    expect(onScan).not.toHaveBeenCalled();
  });

  it("сфокусированное поле ввода (input, textarea) не отдаёт скан и не теряет клавиш", () => {
    const onScan = vi.fn();
    const { getByLabelText } = render(<Probe onScan={onScan} />);
    for (const label of ["поле", "заметка"]) {
      const field = getByLabelText(label) as HTMLElement;
      field.focus();
      type("FRX.831K.KB2.3", 10, field);
      enter(field);
    }
    expect(onScan).not.toHaveBeenCalled();
  });

  it("не отменяет клавиши: ни обычные, ни скан", () => {
    render(<Probe onScan={vi.fn()} />);
    const plain = fireEvent.keyDown(window, { key: "a", cancelable: true });
    type("FRX.831K");
    const last = fireEvent.keyDown(window, { key: "Enter", cancelable: true });
    expect(plain && last).toBe(true);
  });

  it("этикетка, набранная сканером при русской раскладке, узнаётся", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("АКЧю831ЛюЛИ2ю3");
    enter();
    expect(onScan).toHaveBeenCalledWith("FRX.831K.KB2.3", "АКЧю831ЛюЛИ2ю3");
  });

  it("настоящая русская этикетка с точкой не переводится", () => {
    expect(scanText("СИ.042")).toBe("СИ.042");
    expect(scanText("FRX.831К.КБ2.3")).toBe("FRX.831К.КБ2.3");
    expect(scanText("ЗЗЬю26ю000013")).toBe("PPM.26.000013");
  });

  it("два скана подряд — два вызова, пауза между ними не мешает", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("FRX.831K.KB2.3");
    enter();
    type("СИ.042".replace("СИ", "CI"), 5);
    enter();
    expect(onScan.mock.calls.map((call) => call[0])).toEqual(["FRX.831K.KB2.3", "CI.042"]);
  });

  it("Shift перед заглавной буквой не рвёт скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    for (const key of [..."FRX.1"]) {
      fireEvent.keyDown(window, { key: "Shift" });
      fireEvent.keyDown(window, { key });
      act(() => { vi.advanceTimersByTime(8); });
    }
    enter();
    expect(onScan).toHaveBeenCalledWith("FRX.1", "FRX.1");
  });

  it("не слушает, пока поверх стенда другое окно, и слушает, когда окно — его собственное", () => {
    const onScan = vi.fn();
    const windowRef = createRef<HTMLElement>();
    render(<Probe onScan={onScan} windowRef={windowRef} />);
    const own = document.createElement("div");
    own.setAttribute("data-page-window", "");
    document.body.appendChild(own);
    own.appendChild(windowRef.current as HTMLElement);
    type("FRX.831K");
    enter();
    expect(onScan).toHaveBeenCalledTimes(1);
    const other = document.createElement("div");
    other.setAttribute("data-page-window", "");
    document.body.appendChild(other);
    type("FRX.832K");
    enter();
    expect(onScan).toHaveBeenCalledTimes(1);
    other.hidden = true;
    type("FRX.833K");
    enter();
    expect(onScan).toHaveBeenCalledTimes(2);
  });
});
