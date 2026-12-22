import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { MarkTable } from "./GenMarkTable";
import { newMarkRow, type MarkRow } from "./tcGenMarks";

it("«Вид / материал» — выбор Термотрубка / Хлястик; старое сохранённое значение остаётся в списке строки как есть", () => {
  render(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={() => undefined} targets={[]} kitMarks={[]} comps={[]} mats={[]}
    rows={[newMarkRow({ text: "X1", material: "Термотрубка" }), newMarkRow({ text: "X2", material: "Маркировка" })]} />);

  const fresh = screen.getByLabelText("Материал 1") as HTMLSelectElement;
  expect(within(fresh).getAllByRole("option").map((option) => option.textContent)).toEqual(["Термотрубка", "Хлястик"]);
  const legacy = screen.getByLabelText("Материал 2") as HTMLSelectElement;
  expect(legacy).toHaveValue("Маркировка");
  expect(within(legacy).getAllByRole("option").map((option) => option.textContent)).toEqual(["Термотрубка", "Хлястик", "Маркировка"]);
});

it("маркировочная позиция состава предлагается после Термотрубки и Хлястика и подставляется в новую метку", () => {
  let rows = [newMarkRow({ text: "X1", material: "Бирка TMS" })];
  const { rerender } = render(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[{ art: "Бирка TMS" }]} comps={[{ art: "Бирка TMS" }]} mats={[]} rows={rows} />);
  expect(within(screen.getByLabelText("Материал 1")).getAllByRole("option").map((o) => o.textContent)).toEqual(["Термотрубка", "Хлястик", "Бирка TMS"]);
  fireEvent.click(screen.getByRole("button", { name: "+ Метка" }));
  expect(rows[1].material).toBe("Бирка TMS");
  rerender(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[]} comps={[]} mats={[]} rows={[]} />);
  fireEvent.click(screen.getByRole("button", { name: "+ Метка" }));
  expect(rows[0].material).toBe("Термотрубка");
});

it("10.12: позиция «Маркировка ‹A6› 4/2мм» не материал; ветвь ставит «От корпуса, мм»; «Чем печатаем» и строка «что будет»", () => {
  const kit = { art: 'Маркировка "A6" 4/2мм', name: 'Маркировка "A6" 4/2мм' };
  const mats = [{ name: "ТУТ(HF) 4/2 белая", group: "ТУТ", unit: "м" }, { name: "ТУТ 8/4 белая", group: "ТУТ", unit: "м" }];
  let rows = [newMarkRow({ text: "A6", material: "ТУТ(HF) 4/2 белая", kit: kit.art, place: "conn" })];
  let printer = "tube";
  const props = { enabled: true, onEnabled: () => undefined, hint: "", targets: ["Ветвь A6 (SMR-04V-B)"], kitMarks: [kit], comps: [kit], mats,
    onPrinter: (next: string) => { printer = next; }, plan: { line: "1 метка · печать: Портативный принтер TP80E · надеть до монтажа разъёмов · усадка", where: "задание в очереди принтера" } };
  const { rerender } = render(<MarkTable {...props} printer="tube" rows={rows} onChange={(next) => { rows = next; }} />);
  const material = screen.getByLabelText("Материал 1") as HTMLSelectElement;
  // Ревью 10.12: материал коротко, полное наименование — значение и подсказка.
  expect(within(material).getAllByRole("option").map((o) => o.textContent)).toEqual(["Термотрубка", "Хлястик", "ТУТ 4/2 бел."]);
  expect(within(material).getAllByRole("option").map((o) => (o as HTMLOptionElement).value)).toEqual(["Термотрубка", "Хлястик", "ТУТ(HF) 4/2 белая"]);
  expect(material).toHaveAttribute("title", `ТУТ(HF) 4/2 белая — расходует позицию состава ${kit.art}`);
  expect(screen.queryByText("нет в справочнике")).toBeNull();
  fireEvent.change(screen.getByLabelText("Что маркируем 1"), { target: { value: "Ветвь A6 (SMR-04V-B)" } });
  expect(rows[0]).toMatchObject({ target: "Ветвь A6 (SMR-04V-B)", place: "body" });
  rerender(<MarkTable {...props} printer="tube" rows={rows} onChange={(next) => { rows = next; }} />);
  fireEvent.change(screen.getByLabelText("Расстояние от корпуса 1"), { target: { value: "20" } });
  expect(rows[0].mm).toBe("20");
  fireEvent.change(screen.getByLabelText("Чем печатаем метки"), { target: { value: "portable" } });
  expect(printer).toBe("portable");
  expect(screen.getByRole("status")).toHaveTextContent("1 метка · печать: Портативный принтер TP80E · надеть до монтажа разъёмов · усадка");
});

it("длинная надпись целиком в поле «Надпись», правка уходит в строку, Enter не ломает значение", () => {
  const long = 'Кабель USB "Сибирь" ТСЦМ.685621.012 для подключения блока питания к модулю управления, длина 1500 мм';
  let rows = [newMarkRow({ text: long })];
  render(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[]} comps={[]} mats={[]} rows={rows} />);
  const box = screen.getByLabelText("Надпись 1") as HTMLTextAreaElement;
  expect(box.tagName).toBe("TEXTAREA");
  expect(box.value).toBe(long);
  fireEvent.change(box, { target: { value: `${long}, версия 3` } });
  expect(rows[0].text).toBe(`${long}, версия 3`);
  expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(false);
});

it("«Длина, мм» есть только у строк-трубок; запятая принимается и правка уходит в строку", () => {
  let rows = [newMarkRow({ text: "X1", material: "Термотрубка" }), newMarkRow({ text: "X2", material: "Хлястик" })];
  render(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[]} comps={[]} mats={[]} rows={rows} />);
  expect(screen.queryByLabelText("Длина трубки 2")).toBeNull();
  fireEvent.change(screen.getByLabelText("Длина трубки 1"), { target: { value: "25,5" } });
  expect(rows[0].len).toBe("25,5");
});

it("«№ изделия» встаёт в надпись у курсора, «Цифр» меняет разрядность, под полем — пример номеров", () => {
  let rows = [newMarkRow({ text: "КБ1- изм.2", material: "Хлястик" }), newMarkRow({ text: "X1", material: "Термотрубка" })];
  const props = { enabled: true, onEnabled: () => undefined, hint: "", targets: [], kitMarks: [], comps: [], mats: [] };
  const { rerender } = render(<MarkTable {...props} rows={rows} onChange={(next) => { rows = next; }} />);
  expect(screen.queryByLabelText("Цифр в номере 1")).toBeNull();

  const box = screen.getByLabelText("Надпись 1") as HTMLTextAreaElement;
  box.setSelectionRange(4, 4);
  fireEvent.select(box);
  fireEvent.click(screen.getByRole("button", { name: "Вставить № изделия в надпись 1" }));
  expect(rows[0].text).toBe("КБ1-{№} изм.2");
  expect(rows[1].text).toBe("X1");

  rerender(<MarkTable {...props} rows={rows} onChange={(next) => { rows = next; }} />);
  const width = screen.getByLabelText("Цифр в номере 1") as HTMLSelectElement;
  expect(within(width).getAllByRole("option").map((option) => option.textContent)).toEqual(["без нулей, 1", "2 цифры, 01", "3 цифры, 001", "4 цифры, 0001"]);
  expect(screen.getByText("КБ1-1 изм.2, КБ1-2 изм.2 …")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Вставить № изделия в надпись 1" })).toBeNull();
  fireEvent.change(width, { target: { value: "3" } });
  expect(rows[0].text).toBe("КБ1-{№:3} изм.2");

  rerender(<MarkTable {...props} rows={rows} onChange={(next) => { rows = next; }} />);
  expect(screen.getByText("КБ1-001 изм.2, КБ1-002 изм.2 …")).toBeInTheDocument();
  // Строка без курсора в поле — номер в конец надписи.
  fireEvent.click(screen.getByRole("button", { name: "Вставить № изделия в надпись 2" }));
  expect(rows[1].text).toBe("X1{№}");
});

it("ревью 10.12: одна строка — одно значение в ячейке; «Где» коротко; надпись длиннее трубки — предупреждение и «Поставить N мм»", () => {
  let rows = [newMarkRow({ target: "Ветвь X1 (SMR-02V-B)", text: "XP1/XS2/XS3", material: "ТУТ(HF) 4/2 белая", place: "body", mm: "20", len: "15" }),
    newMarkRow({ text: "A6", material: "ТУТ(HF) 4/2 белая", place: "kd", len: "15" })];
  const mats = [{ name: "ТУТ(HF) 4/2 белая", group: "ТУТ", unit: "м" }, { name: "ТУТ 4/2 белая", group: "ТУТ", unit: "м" }];
  render(<MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[]} comps={[]} mats={mats} rows={rows} />);
  // Два материала с одним коротким именем различаются исполнением.
  expect(within(screen.getByLabelText("Материал 1")).getAllByRole("option").map((o) => o.textContent)).toContain("ТУТ(HF) 4/2 бел.");
  expect(within(screen.getByLabelText("Где 1")).getAllByRole("option").map((o) => o.textContent)).toEqual(
    ["у разъёма", "от корп.", "концы", "от конца", "по чертежу", "изделие", "своё"]);
  expect(screen.getByLabelText("Где 1")).toHaveAttribute("title", "От корпуса, мм");
  expect(document.querySelector(".gen-marks-matname")).toBeNull();
  expect(screen.getByLabelText("Длина трубки 1")).toHaveClass("is-warn");
  expect(screen.getByLabelText("Длина трубки 2")).not.toHaveClass("is-warn");
  expect(screen.getByText("Метка 1: надпись «XP1/XS2/XS3» не помещается на 15 мм — нужно 20 мм")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Поставить 20 мм" }));
  expect(rows[0].len).toBe("20");
});

it("флажки печатает маркиратор карты операции: «Чем печатаем» называет его, а не принтер трубок", () => {
  const props = { enabled: true, onEnabled: () => undefined, hint: "", onChange: () => undefined, targets: [], kitMarks: [], comps: [], mats: [], rows: [newMarkRow({ text: "X1", material: "Хлястик" })],
    printer: "portable" as const, onPrinter: () => undefined };
  const { rerender } = render(<MarkTable {...props} plan={{ line: "1 метка · печать: маркиратор флажков ZCUT-RT430", where: "" }} />);
  expect(screen.queryByLabelText("Чем печатаем метки")).toBeNull();
  expect(screen.getByText("маркиратор флажков ZCUT-RT430", { selector: "b" })).toBeTruthy();
  rerender(<MarkTable {...props} plan={{ line: "1 метка · печать: портативный принтер TP80E", where: "" }} />);
  expect(screen.getByLabelText("Чем печатаем метки")).toBeTruthy();
});

it("правленое руками уходит из памяти о строке до перевода карты (`old`), остальное в ней остаётся", () => {
  const old = { target: "Разъём В1", text: "В1" };
  let rows: MarkRow[] = [{ ...newMarkRow({ target: "Разъём Б1", text: "Б1", qty: "1" }), old }];
  const table = () => <MarkTable enabled onEnabled={() => undefined} hint="" onChange={(next) => { rows = next; }} targets={[]} kitMarks={[]} comps={[]} mats={[]} rows={rows} />;
  const { rerender } = render(table());
  fireEvent.change(screen.getByLabelText("На изделие 1"), { target: { value: "2" } });
  expect(rows[0]).toMatchObject({ qty: "2", old });
  rerender(table());
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "Насос" } });
  expect(rows[0]).toMatchObject({ target: "Разъём Б1", text: "Насос", qty: "2" });
  expect(rows[0].old).toEqual({ target: "Разъём В1" });
  rerender(table());
  fireEvent.change(screen.getByLabelText("Что маркируем 1"), { target: { value: "Ветвь Б1" } });
  expect(rows[0]).toMatchObject({ target: "Ветвь Б1", text: "Насос" });
  expect(rows[0]).not.toHaveProperty("old");
});
