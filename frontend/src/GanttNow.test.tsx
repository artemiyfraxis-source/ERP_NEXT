import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Gantt } from "./Gantt";

const row = { key: "a", label: "Волков", bars: [{ start: "2026-12-17T09:00:00", finish: "2026-12-17T17:30:00", text: "ПЗ-1" }] };

it("puts the «сейчас» line at the clock time inside the day, in the scale of the bars", () => {
  // Четверг 17.12, 14:20: день на шкале 9:00–17:30 → (14:20 − 9:00) / 8,5 ч = 0,627 дня от начала четверга; неделя из 7 дней.
  render(<Gantt rows={[row]} labelHead="Люди" days={7} week={0} now={new Date("2026-12-17T14:20:00+01:00")} />);
  const line = screen.getByTestId("gantt-now");
  expect(parseFloat(line.style.left)).toBeCloseTo(((3 + (14 * 60 + 20 - 540) / 510) / 7) * 100, 2);
  expect(line.title).toBe("Сейчас 14:20");
});

it("draws no line when the shown week is another one", () => {
  render(<Gantt rows={[row]} labelHead="Люди" days={7} week={1} now={new Date("2026-12-17T14:20:00+01:00")} />);
  expect(screen.queryByTestId("gantt-now")).toBeNull();
});
