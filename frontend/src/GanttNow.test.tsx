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

it("scales the bars, the «сейчас» line and the day by the shift of the calendar", () => {
  const shift = { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]] as [string, string][], effective_hours: "7" };
  const early = { key: "a", label: "Волков", bars: [
    { start: "2026-12-14T07:00:00", finish: "2026-12-14T09:00:00", title: "раннее" }, { start: "2026-12-15T07:00:00", finish: "2026-12-15T15:30:00", title: "весь день" }] };
  render(<Gantt rows={[early]} labelHead="Люди" days={7} week={0} shift={shift} now={new Date("2026-12-17T11:15:00+01:00")} />);
  const percent = (title: string) => Number(/([\d.]+)%\)?$/.exec(screen.getByTitle(title).style.width)?.[1]);
  expect(percent("раннее")).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
  expect(percent("весь день")).toBeCloseTo(100 / 7, 2);
  expect(parseFloat(screen.getByTitle("раннее").style.left)).toBe(0);
  expect(parseFloat(screen.getByTestId("gantt-now").style.left)).toBeCloseTo((3.5 / 7) * 100, 2);
});

it("draws no line when the shown week is another one", () => {
  render(<Gantt rows={[row]} labelHead="Люди" days={7} week={1} now={new Date("2026-12-17T14:20:00+01:00")} />);
  expect(screen.queryByTestId("gantt-now")).toBeNull();
});
