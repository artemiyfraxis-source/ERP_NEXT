import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { expect, it } from "vitest";
import { CablePicker, ConnectorPicker, ListPicker } from "./VnaPickers";
import type { AdhocChoices } from "./vnaBenchApi";

/* «Своя сборка» (владелец 02.12.2026): тип кабеля → изготовитель, серия → артикул; всплывающий список с поиском и
   клавиатурой; первая строка второго шага — «изготовитель неизвестен — общий стандарт». */

const connector = (article: string, series: string, extra: Partial<AdhocChoices["connectors"][number]> = {}) => ({
  article, name: "", series, gender: "вилка", angle: "прямой", mount: "на кабель", maker: "LenoRF", wires: [],
  cable_types: [] as string[], generic: false, vswr_text: "1,2", vswr: 1.2, max_ghz: 6, ...extra,
});
const CHOICES: AdhocChoices = {
  connectors: [
    connector("SMA-male (общий стандарт)", "SMA", { maker: "общий стандарт", generic: true, vswr_text: "" }),
    connector("SMA-C174P", "SMA", { cable_types: ["RG-174"] }),
    connector("SMA-C58P", "SMA", { cable_types: ["RG-58"], maker: "RUICHI" }),
    connector("SMA-C58P R/A", "SMA", { cable_types: ["RG-58"], angle: "угловой" }),
    connector("SMA-C58F", "SMA", { cable_types: ["RG-58"], gender: "розетка" }),
    connector("N-111L", "N", { cable_types: ["RG-174", "RG-316"] }),
  ],
  cables: [],
  cable_types: [
    { type: "RG-58", generic: "RG-58", cards: [{ name: "RG-58 C/U", maker: "Baltic Signal", article: "BS1889" }] },
    { type: "RG-141", generic: null, cards: [] },
  ],
};

function Connector({ cableType }: { cableType: string }) {
  const [article, setArticle] = useState("");
  return <><ConnectorPicker side="А" choices={CHOICES} article={article} cableType={cableType} onArticle={setArticle} disabled={false} />
    <output>{article}</output></>;
}

function openList(name: RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
  return screen.getByRole("listbox");
}

it("goes series → article: the generic card first, the connectors for the chosen cable next, the others below a divider", () => {
  render(<Connector cableType="RG-58" />);
  expect(screen.getByRole("button", { name: /^Разъём А/ })).toBeDisabled();   // сначала серия
  fireEvent.mouseDown(within(openList(/^Серия разъёма А/)).getByRole("option", { name: "SMA" }));
  const rows = within(openList(/^Разъём А/)).getAllByRole("option")
    .map((row) => [...row.querySelectorAll(":scope > span")].map((cell) => cell.textContent));
  expect(rows[0][1]).toBe("Изготовитель неизвестен — общий стандарт");
  expect(rows.slice(1).map((cells) => cells[1])).toEqual(["SMA-C58F", "SMA-C58P", "SMA-C58P R/A", "SMA-C174P"]);
  expect(screen.getByText("Под RG-58")).toBeInTheDocument();
  expect(screen.getByText("Под другой кабель")).toBeInTheDocument();
  expect(rows[1]).toEqual(["розетка, прямой, на кабель", "SMA-C58F", "LenoRF", "RG-58"]);   // тип · артикул · изготовитель · кабель
});

it("preselects the article when one connector of the series fits the cable", () => {
  render(<Connector cableType="RG-316" />);
  fireEvent.mouseDown(within(openList(/^Серия разъёма А/)).getByRole("option", { name: "N" }));
  expect(screen.getByText("N-111L", { selector: "output" })).toBeInTheDocument();
});

it("is driven from the keyboard: type to search, arrows to move, Enter to pick, Esc to close", () => {
  render(<Connector cableType="RG-58" />);
  const series = screen.getByRole("button", { name: /^Серия разъёма А/ });
  fireEvent.keyDown(series, { key: "ArrowDown" });
  const search = screen.getByRole("combobox", { name: "Серия разъёма А: поиск" });
  fireEvent.keyDown(search, { key: "ArrowDown" });   // SMA is the 2nd series: N, SMA
  fireEvent.keyDown(search, { key: "Enter" });
  expect(screen.getByRole("button", { name: /^Серия разъёма А: SMA/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Разъём А/ }));
  const articles = screen.getByRole("combobox", { name: "Разъём А: поиск" });
  fireEvent.change(articles, { target: { value: "r/a" } });
  expect(within(screen.getByRole("listbox")).getAllByRole("option")).toHaveLength(1);
  fireEvent.keyDown(articles, { key: "Enter" });
  expect(screen.getByText("SMA-C58P R/A", { selector: "output" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Разъём А/ }));
  fireEvent.keyDown(screen.getByRole("combobox", { name: "Разъём А: поиск" }), { key: "Escape" });
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
});

it("goes cable type → maker: the type's general standard first; a type without cards is taken by itself", () => {
  function Cable() {
    const [cable, setCable] = useState("");
    return <><CablePicker choices={CHOICES} cable={cable} onCable={setCable} disabled={false} /><output>{cable}</output></>;
  }
  render(<Cable />);
  fireEvent.mouseDown(within(openList(/^Тип кабеля/)).getByRole("option", { name: /^RG-58/ }));
  const rows = within(openList(/^Изготовитель кабеля/)).getAllByRole("option").map((row) => row.textContent);
  expect(rows).toEqual(["Изготовитель неизвестен — общий стандарт RG-58", "Baltic SignalBS1889"]);
  fireEvent.mouseDown(within(screen.getByRole("listbox")).getAllByRole("option")[1]);
  expect(screen.getByText("RG-58 C/U", { selector: "output" })).toBeInTheDocument();
  fireEvent.mouseDown(within(openList(/^Тип кабеля/)).getByRole("option", { name: /^RG-141/ }));
  expect(screen.getByText("RG-141", { selector: "output" })).toBeInTheDocument();   // one option — chosen by itself
});

it("closes the list on a click outside and shows «ничего не найдено» for an unknown search", () => {
  render(<ListPicker label="Список" value="" placeholder="выбор" onPick={() => undefined}
    options={[{ key: "a", cells: ["А"], search: "а" }]} />);
  fireEvent.click(screen.getByRole("button", { name: /^Список/ }));
  fireEvent.change(screen.getByRole("combobox", { name: "Список: поиск" }), { target: { value: "zzz" } });
  expect(screen.getByText("Ничего не найдено — измените поиск")).toBeInTheDocument();
  fireEvent.mouseDown(document.body);
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
});
