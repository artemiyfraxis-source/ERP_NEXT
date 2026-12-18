import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { MarkTable } from "./GenMarkTable";
import { PinoutTable } from "./PinoutTable";
import { newMarkRow } from "./tcGenMarks";
import type { PinConn, PinRow } from "./tcGenPinTable";

/* Большая карта (80 разъёмов, 78 проводов — как у жгута на 79 разъёмов): одна правка не должна заново считать и рисовать всё.
   Данные синтетические. Раньше правка поля занимала секунды: короткие имена материалов считались строки × материалы² на каждую
   отрисовку, а в каждом из 156 полей выбора конца лежали списки контактов всех разъёмов. */

const COUNT = 80;
const mats = Array.from({ length: 40 }, (_, i) => ({ name: `ТУТ(HF) ${i + 2}/1 белая`, group: "ТУТ", unit: "м" }));


it("таблица меток на 80 строк: правка одной строки не пересчитывает списки материалов у остальных 79", () => {
  // Список справочника читается при расчёте списка материалов строки: по числу его чтений видно, сколько строк пересчитано.
  const reads = vi.fn();
  const watched = mats.map((mat) => mat);
  const filter = watched.filter.bind(watched);
  (watched as unknown as { filter: unknown }).filter = (...args: Parameters<typeof filter>) => { reads(); return filter(...args); };
  const rows = Array.from({ length: COUNT }, (_, i) => newMarkRow({ text: `X${i + 1}`, material: "ТУТ(HF) 4/1 белая", place: "conn" }));
  const props = { enabled: true, onEnabled: () => undefined, hint: "", targets: [], kitMarks: [], comps: [], mats: watched };
  const { rerender } = render(<MarkTable {...props} rows={rows} onChange={() => undefined} />);
  expect(reads.mock.calls.length).toBe(COUNT * 2);
  reads.mockClear();
  const next = rows.map((row, i) => (i === 7 ? { ...row, text: "X8!" } : row));
  rerender(<MarkTable {...props} rows={next} onChange={() => undefined} />);
  expect(reads.mock.calls.length).toBe(2);
  expect((screen.getByLabelText("Надпись 8") as HTMLTextAreaElement).value).toBe("X8!");
});

const conn = (n: number): PinConn => ({ id: `c${n}`, key: `X${n}`, side: n === 1 ? "A" : "B", designation: `X${n}`, conn: "Колодка", count: n === 1 ? 78 : 1, countFrom: "base", own: "", used: 0 });
const row = (n: number, a: string, b: string): PinRow => ({ key: `0.${n}`, idx: 0, unit: n, num: `1.${n + 1}`, name: "МГТФ 0,5", colorName: "", color: null, stripe: null, length: 0, first: n === 0,
  cells: { A: { side: "A", value: a, extra: [], text: "—" }, B: { side: "B", value: b, extra: [], text: "—" } }, problems: [] });
const bigProps = (onEnd = vi.fn()) => ({
  summary: "", rows: Array.from({ length: COUNT - 2 }, (_, n) => row(n, `pin:c1:${n + 1}`, `pin:c${n + 3}:1`)),
  conns: Array.from({ length: COUNT }, (_, n) => conn(n + 1)), units: [], splices: [], spliceIds: [{ id: "s1", label: "С1" }], sleeve: null, methodControl: null,
  onEnd, onLength: vi.fn(), onLabel: vi.fn(), onSplit: vi.fn(), onRemoveSplice: vi.fn(), onRenameSplice: vi.fn(),
});

it("распиновка на 80 разъёмов: полный список контактов — только у поля под рукой, выбранное значение видно у всех", () => {
  const onEnd = vi.fn();
  const { container } = render(<PinoutTable {...bigProps(onEnd)} />);
  // Было бы 156 полей × (78 + 79 контактов) ≈ 24 000 вариантов в странице.
  expect(container.querySelectorAll("option").length).toBeLessThan(2500);
  const field = screen.getByLabelText("Конец А провода № 1.5") as HTMLSelectElement;
  expect(field).toHaveValue("pin:c1:5");
  expect(field.options[field.selectedIndex].textContent).toBe("X1 · контакт 5");
  expect(screen.getByLabelText("Конец В провода № 1.5")).toHaveValue("pin:c7:1");
  expect(field.querySelectorAll("option").length).toBeLessThan(10);
  fireEvent.pointerEnter(field);
  expect(field.querySelectorAll("option").length).toBeGreaterThan(70);
  fireEvent.change(field, { target: { value: "pin:c1:9" } });
  expect(onEnd).toHaveBeenCalledWith(expect.objectContaining({ num: "1.5" }), "A", "pin:c1:9");
  expect(container.querySelectorAll("option").length).toBeLessThan(3500);
});

it("распиновка на малую форму — списки полные сразу, как раньше", () => {
  const props = bigProps();
  render(<PinoutTable {...props} rows={props.rows.slice(0, 3)} conns={props.conns.slice(0, 4)} />);
  const field = screen.getByLabelText("Конец А провода № 1.1") as HTMLSelectElement;
  expect(field.querySelectorAll("option[value^='pin:c1:']").length).toBe(78 + 1);
});

const opts = (label: string) => screen.getByLabelText(label).querySelectorAll("option").length;

it("распиновка: поле с фокусом остаётся с полным списком, пока мышь задевает соседние", () => {
  render(<PinoutTable {...bigProps()} />);
  const a = screen.getByLabelText("Конец А провода № 1.5");
  const b = screen.getByLabelText("Конец А провода № 1.6");
  fireEvent.focus(a);
  expect(opts("Конец А провода № 1.5")).toBeGreaterThan(70);
  fireEvent.pointerEnter(b);
  expect(opts("Конец А провода № 1.6")).toBeGreaterThan(70);
  expect(opts("Конец А провода № 1.5")).toBeGreaterThan(70);
  fireEvent.pointerLeave(b);
  expect(opts("Конец А провода № 1.6")).toBeLessThan(10);
  expect(opts("Конец А провода № 1.5")).toBeGreaterThan(70);
  fireEvent.blur(a);
  expect(opts("Конец А провода № 1.5")).toBeLessThan(10);
});

it("распиновка: при касании список не сворачивается на pointerleave, только на потере фокуса (на живом планшете — проверить руками)", () => {
  render(<PinoutTable {...bigProps()} />);
  const field = screen.getByLabelText("Конец А провода № 1.7");
  fireEvent.pointerDown(field);
  expect(opts("Конец А провода № 1.7")).toBeGreaterThan(70);
  const leave = createEvent.pointerLeave(field);
  Object.defineProperty(leave, "pointerType", { value: "touch" });
  fireEvent(field, leave);
  expect(opts("Конец А провода № 1.7")).toBeGreaterThan(70);
  fireEvent.focus(field);
  fireEvent.blur(field);
  expect(opts("Конец А провода № 1.7")).toBeLessThan(10);
});
