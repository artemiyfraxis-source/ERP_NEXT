import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { NumGuard, NumInput, NumNeed, UnitInput, numberInputError, type NumFieldError } from "./GenControls";
import { parseNumberInput_ } from "./tcGenLogic";

// Обход 08.12 (TC-GEN): браузерное поле числа с английским интерфейсом выкидывало запятую — «150,5» становилось 1505.

afterEach(cleanup);

/** Поле над строкой формы (как sharedLengthText). */
function TextField({ guard, start = "" }: { guard?: Map<string, NumFieldError>; start?: string }) {
  const [text, setText] = useState(start);
  return <NumGuard.Provider value={guard ?? null}>
    <NumInput unit="мм" aria-label="Длина по чертежу" value={text} onChange={(event) => setText(event.target.value)} />
    <output data-testid="state">{text}</output>
  </NumGuard.Provider>;
}

/** Поле над числом формы (как длина строки «Кабели»): в форме хранится уже число. */
function NumberField({ guard }: { guard?: Map<string, NumFieldError> }) {
  const [length, setLength] = useState(0);
  return <NumGuard.Provider value={guard ?? null}>
    <UnitInput unit="мм" aria-label="Длина кабеля 1" type="number" min={1} value={length || ""}
      onChange={(event) => setLength(parseNumberInput_(event.target.value).value || 0)} />
    <output data-testid="state">{String(length)}</output>
  </NumGuard.Provider>;
}

const type = (input: HTMLElement, text: string) => {
  fireEvent.focus(input);
  for (let i = 1; i <= text.length; i++) fireEvent.change(input, { target: { value: text.slice(0, i) } });
};

it("is a text field with a decimal keyboard, never a browser number field", () => {
  render(<TextField />);
  const input = screen.getByLabelText("Длина по чертежу");
  expect(input).toHaveAttribute("type", "text");
  expect(input).toHaveAttribute("inputmode", "decimal");
});

it("«150,5» typed key by key stays 150,5 in a number-backed field (the comma is not eaten after «150,»)", () => {
  render(<NumberField />);
  const input = screen.getByLabelText("Длина кабеля 1");
  expect(input).toHaveAttribute("type", "text");
  type(input, "150,5");
  expect(input).toHaveValue("150,5");
  expect(screen.getByTestId("state")).toHaveTextContent("150.5");
  fireEvent.blur(input);
  expect(input).toHaveValue("150,5");
  expect(input).not.toHaveAttribute("aria-invalid");
});

it("a broken number is shown at the field after leaving it and registered for «Создать»", () => {
  const guard = new Map<string, NumFieldError>();
  render(<TextField guard={guard} />);
  const input = screen.getByLabelText("Длина по чертежу");
  type(input, "150,5,");
  // Пока набирает — без красного.
  expect(input).not.toHaveAttribute("aria-invalid");
  fireEvent.blur(input);
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("alert")).toHaveTextContent("«150,5,» — не число: введите число, например 150,5");
  expect([...guard.values()].map((item) => [item.label, item.error])).toEqual([["Длина по чертежу", "«150,5,» — не число: введите число, например 150,5"]]);
  // Фокус от «Создать» — подсказка остаётся, пока поле не правили.
  fireEvent.focus(input);
  expect(screen.getByRole("alert")).toBeTruthy();
  fireEvent.change(input, { target: { value: "150,5" } });
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.blur(input);
  expect(guard.size).toBe(0);
});

it("a broken number in a number-backed field stays visible and blocking (no silent 15 from «15,0,5»)", () => {
  const guard = new Map<string, NumFieldError>();
  render(<NumberField guard={guard} />);
  const input = screen.getByLabelText("Длина кабеля 1");
  type(input, "15,0,5");
  fireEvent.blur(input);
  expect(input).toHaveValue("15,0,5");
  expect(screen.getByTestId("state")).toHaveTextContent("0");
  expect(guard.size).toBe(1);
});

it("thousands spaces are removed when leaving the field: «1 000,5» → «1000,5»", () => {
  render(<TextField />);
  const input = screen.getByLabelText("Длина по чертежу");
  type(input, "1 000,5");
  fireEvent.blur(input);
  expect(screen.getByTestId("state")).toHaveTextContent("1000,5");
  expect(input).toHaveValue("1000,5");
});

it("a dot number from the base shows with the Russian comma («3.50» → «3,50»)", () => {
  render(<TextField start="3.50" />);
  expect(screen.getByLabelText("Длина по чертежу")).toHaveValue("3,50");
});

it("the field «Создать» pointed at is red while empty", () => {
  render(<NumNeed.Provider value="Длина по чертежу"><TextField /></NumNeed.Provider>);
  expect(screen.getByLabelText("Длина по чертежу")).toHaveAttribute("aria-invalid", "true");
});

it("integer fields refuse fractions and values under the minimum; decimal fields keep their bounds too", () => {
  expect(numberInputError("2,5", { integer: true, min: 1 })).toBe("«2,5» — введите целое число");
  expect(numberInputError("1", { integer: true, min: 2 })).toBe("«1» — не меньше 2");
  expect(numberInputError("3", { integer: true, min: 2 })).toBe("");
  expect(numberInputError("2,5")).toBe("");
  expect(numberInputError("0,005", { min: 0.01 })).toBe("«0,005» — не меньше 0,01");
  expect(numberInputError("12", { max: 10 })).toBe("«12» — не больше 10");
});

it("a cut length is 1 mm … 50 m, and «1,000» is asked back instead of becoming 1 mm", () => {
  expect(numberInputError("0,5", { length: true })).toBe("«0,5» — не меньше 1");
  expect(numberInputError("100000", { length: true })).toBe("«100000» — не больше 50000");
  expect(numberInputError("50000", { length: true })).toBe("");
  expect(numberInputError("1,000", { length: true })).toBe("Уточните длину: 1 мм или 1000 мм — введите без разделителя тысяч");
  expect(numberInputError("150,500", { length: true })).toBe("Уточните длину: 150,5 мм или 150500 мм — введите без разделителя тысяч");
  expect(numberInputError("1,000")).toBe("");
  expect(numberInputError("1000", { length: true })).toBe("");
  expect(numberInputError("1 000", { length: true })).toBe("");
});

it("a length field shows the ambiguity at the field and links the hint to the input", () => {
  const guard = new Map<string, NumFieldError>();
  function LengthField() {
    const [text, setText] = useState("");
    return <NumGuard.Provider value={guard}><NumInput unit="мм" length aria-label="Длина по чертежу" value={text} onChange={(event) => setText(event.target.value)} /></NumGuard.Provider>;
  }
  render(<LengthField />);
  const input = screen.getByLabelText("Длина по чертежу");
  type(input, "1,000");
  fireEvent.blur(input);
  expect(input).toHaveAttribute("aria-invalid", "true");
  const hint = screen.getByRole("alert");
  expect(hint).toHaveTextContent("Уточните длину: 1 мм или 1000 мм");
  expect(input).toHaveAttribute("aria-describedby", hint.id);
  expect([...guard.values()][0].error).toContain("Уточните длину");
});
