import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { VnaMethodText } from "./VnaMethod";

it("follows СТО ФРАК-002-2026 ред. 3: АКМ may be unplugged, uncorrected adapters, СИ norm order, no 10 МГц floor", () => {
  const { container } = render(<VnaMethodText />);
  const text = container.textContent ?? "";
  // 11.5.1: the АКМ may be disconnected after acceptance; the VNA temperature (or its loss) voids the calibration.
  expect(text).toContain("После приёмки калибровки АКМ можно отключить");
  expect(text).toContain("температура ВАЦ ушла больше чем на ±1 °C или не читается");
  expect(text).not.toMatch(/АКМ отключён/);
  // 12.5.4: no valid file, but a register adapter with a .s2p or a VSWR norm — measured through it, U widened by ΔU.
  expect(text).toContain("без поправки, U расширяется на ΔU");
  expect(text).not.toMatch(/без годного файла замер закрыт/);
  // 13.1.2: maker → connector-type standard → MIL-PRF-55339 → «норма не установлена».
  expect(text).toMatch(/изготовителя, иначе стандарта на тип соединителя \(ГОСТ\/ОСТ\/ТУ, IEC 61169, ESCC 3402\), иначе MIL-PRF-55339/);
  expect(text).toContain("«норма не установлена»");
  // Р-3 / Р-4, прил. А.2: the grid covers the whole band; more points than the VNA gives — its maximum with a note.
  expect(text).toContain("сетка покрывает всю полосу нормы");
  expect(text).toContain("замер идёт на максимуме ВАЦ");
  expect(text).not.toMatch(/от 10 МГц|10 МГц/);
  expect(screen.getAllByText(/^СТО (разд\.|п\.)/).length).toBeGreaterThanOrEqual(9);
});
