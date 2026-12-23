import { createEvent, fireEvent, render } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SCAN_MAX_GAP_MS, SCAN_MAX_LENGTH, SCAN_MIN_LENGTH, SCAN_PAUSE_MS } from "./scanKeys";
import { scanText, useVnaScan } from "./vnaScan";

function Probe({ onScan, windowRef }: { onScan: (text: string, raw: string) => void; windowRef?: React.RefObject<HTMLElement | null> }) {
  useVnaScan({ onScan, windowRef });
  return <div><input aria-label="поле" /><textarea aria-label="заметка" /><div ref={windowRef as React.RefObject<HTMLDivElement>} data-testid="bench" /></div>;
}

/** Клавиша через `gap` мс после прежней: время — её собственное, как у браузера. */
let clock = 10_000;
function press(key: string, gap: number, target: Element | Window = window) {
  clock += gap;
  const event = createEvent.keyDown(target, { key });
  Object.defineProperty(event, "timeStamp", { value: clock });
  return fireEvent(target, event);
}
function type(text: string, gap = 10, target: Element | Window = window) {
  for (const key of [...text]) press(key, gap, target);
}
const enter = (target: Element | Window = window, gap = 10) => press("Enter", gap, target);

afterEach(() => { clock += 5000; document.body.innerHTML = ""; });

describe("useVnaScan", () => {
  it("принимает быструю очередь клавиш с Enter как скан и отдаёт обрезанный текст", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type(" FRX.831K.KB2.3 ");
    enter();
    type("FRX 831K 2.3");   // пробел внутри кода его не кончает
    enter();
    expect(onScan.mock.calls).toEqual([["FRX.831K.KB2.3", "FRX.831K.KB2.3"], ["FRX 831K 2.3", "FRX 831K 2.3"]]);
  });

  it("обычный набор (клавиши реже порога) — не скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("FRX.831", SCAN_MAX_GAP_MS + 30);
    enter();
    expect(onScan).not.toHaveBeenCalled();
  });

  it("Enter радиосканера отстаёт от кода — скан тот же; позже секунды он уже не его", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("FRX.831");
    enter(window, SCAN_PAUSE_MS + 10);
    expect(onScan).not.toHaveBeenCalled();
    type("FRX.832");
    enter(window, 400);
    enter(window, 400);   // и человек, нажавший Enter следом, второй раз его не открывает
    type("FRX.833");
    press("Tab", 10);     // сканер, который кончает код клавишей Tab
    expect(onScan.mock.calls.map((call) => call[0])).toEqual(["FRX.832", "FRX.833"]);
  });

  it("слишком длинная очередь — залипшая клавиша, а не скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    type("5".repeat(SCAN_MAX_LENGTH + 1));
    enter();
    expect(onScan).not.toHaveBeenCalled();
    type("5".repeat(SCAN_MAX_LENGTH));
    enter();
    expect(onScan).toHaveBeenCalledTimes(1);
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
    const plain = press("a", 10);
    type("FRX.831K");
    expect(plain && enter()).toBe(true);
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
    type("CI.042", 5);
    enter();
    expect(onScan.mock.calls.map((call) => call[0])).toEqual(["FRX.831K.KB2.3", "CI.042"]);
  });

  it("Shift перед заглавной буквой не рвёт скан", () => {
    const onScan = vi.fn();
    render(<Probe onScan={onScan} />);
    for (const key of [..."FRX.1"]) { press("Shift", 8); press(key, 8); }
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
