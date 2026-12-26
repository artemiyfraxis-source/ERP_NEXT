import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CrimpCell, cleanCrimpValue, crimpText, parseCrimp } from "./CrimpCell";

const rows = () => Array.from(document.querySelectorAll(".crimp-row")).map((row) => row.textContent);
const cells = () => Array.from(document.querySelectorAll<HTMLElement>(".crimp-val"));

describe("CrimpCell", () => {
  it("writes the AWG once and lines the three values up per AWG", () => {
    render(<CrimpCell values={{ conductor: "30 AWG: 0,52–0,56; 28 AWG: 0,52–0,58", insulation: "28 AWG: 1,30–1,45", pull: "30 AWG: 5,9; 28 AWG: 10" }} />);
    expect(rows()).toEqual(["30 AWG0,52–0,56—5,9 Н", "28 AWG0,52–0,581,30–1,4510 Н"]);
  });

  it("keeps three value columns and a blank AWG track for a plain value", () => {
    render(<CrimpCell values={{ conductor: "0,85–0,90", pull: "9,8–19,6" }} />);
    expect(rows()).toEqual(["0,85–0,90—9,8–19,6 Н"]);
    expect(document.querySelector(".crimp-awg")).toBeNull();
    expect(document.querySelectorAll(".crimp-row > *")).toHaveLength(4);
  });

  it("applies a value without an AWG to every AWG row instead of a separate row", () => {
    render(<CrimpCell values={{ conductor: "30 AWG: 0,52–0,56; 28 AWG: 0,52–0,58", pull: "9,8–19,6" }} />);
    expect(rows()).toEqual(["30 AWG0,52–0,56—9,8–19,6 Н", "28 AWG0,52–0,58—9,8–19,6 Н"]);
  });

  it("shows a dash in its own column for a missing value, a dash in the sheet included", () => {
    render(<CrimpCell values={{ conductor: "30 AWG: 0,52–0,56", pull: "—" }} />);
    expect(rows()).toEqual(["30 AWG0,52–0,56——"]);
    expect(cells().map((cell) => cell.className)).toEqual(["crimp-val", "crimp-val crimp-none", "crimp-val crimp-none"]);
    expect(cells()[1].title).toBe("Высота обжима по изоляции, мм");
  });

  it("shows a single dash when there is no crimp data at all", () => {
    const { container } = render(<CrimpCell values={{ conductor: "", insulation: "", pull: " " }} />);
    expect(container.textContent).toBe("—");
  });

  it("shows the clean number or range of legacy text and keeps the original in the tooltip", () => {
    render(<CrimpCell values={{
      conductor: "26 AWG: 1,55 (UL1061) / 1,65 (UL1007)",
      insulation: "26 AWG: 2,80–3,35 (справочно, зависит от профиля вставки A/B/C)",
      pull: "26 AWG: см. чертёж",
    }} />);
    expect(rows()).toEqual(["26 AWG1,55–1,652,80–3,35—"]);
    expect(cells()[0].title).toBe("Высота обжима по жиле, мм: 1,55 (UL1061) / 1,65 (UL1007)");
    expect(cells()[1].title).toContain("2,80–3,35 (справочно, зависит от профиля вставки A/B/C)");
    expect(cells()[2].title).toBe("Усилие отрыва, Н: см. чертёж");
  });

  it("names the column and the value in the tooltip of a clean value, only the column for a missing one", () => {
    render(<CrimpCell values={{ conductor: "0,85", pull: "54" }} />);
    expect(cells().map((cell) => cell.title)).toEqual(["Высота обжима по жиле, мм: 0,85", "Высота обжима по изоляции, мм", "Усилие отрыва, Н: 54"]);
  });

  it("does not split on a semicolon inside parentheses", () => {
    expect([...parseCrimp("28 AWG: 0,52 (справочно; профиль A); 26 AWG: 0,60").entries()]).toEqual([["28 AWG", "0,52 (справочно; профиль A)"], ["26 AWG", "0,60"]]);
  });

  it("parses AWG ranges and sections and joins the original text for search", () => {
    expect([...parseCrimp("28–24 AWG: 0,55–0,70; 0,5 мм2: 1,07–1,17").entries()]).toEqual([["28–24 AWG", "0,55–0,70"], ["0,5 мм2", "1,07–1,17"]]);
    expect(crimpText({ conductor: "0,85", insulation: "1,55 (UL1061)", pull: "54" })).toBe("0,85 | 1,55 (UL1061) | 54");
  });
});

describe("a section written in another way", () => {
  it("gives the entry its row: the number of the label is never a height", () => {
    render(<CrimpCell values={{ conductor: "18 AWG (0,75 мм²): 1,14 ± 0,05; 17 AWG (1,0 мм²): 1,22 ± 0,05", insulation: "18 AWG: 3,75 (реф.)", pull: "" }} />);
    expect(rows()).toEqual(["18 AWG1,14 ± 0,053,75—", "17 AWG1,22 ± 0,05——"]);
    expect(cells()[0].title).toBe("Высота обжима по жиле, мм: 1,14 ± 0,05 (0,75 мм²)");
  });

  it.each([
    ["AWG 16 (TXL): 1,29–1,39", "16 AWG", "1,29–1,39 (TXL)", "1,29–1,39"],
    ["1,50 мм2 (FLU): 1,39–1,49", "1,50 мм2", "1,39–1,49 (FLU)", "1,39–1,49"],
    ["22+22 AWG: 1,00–1,10", "22+22 AWG", "1,00–1,10", "1,00–1,10"],
    ["сдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05", "сдвоенный провод 0,5+0,5 мм²", "1,45 ± 0,05", "1,45 ± 0,05"],
    ["2 провода 22 AWG: 1,10", "2 провода 22 AWG", "1,10", "1,10"],  // не строка одного провода 22 AWG
  ])("%s", (text, key, value, shown) => {
    expect([...parseCrimp(text).entries()]).toEqual([[key, value]]);
    expect(cleanCrimpValue(value)).toBe(shown);
  });

  it("keeps two values of one gauge apart by what its label says in brackets", () => {
    expect([...parseCrimp("18 AWG (0,75 мм²): 1,00 ± 0,05; 18 AWG (0,85 мм²): 1,05 ± 0,05; 16 AWG (1,25 мм²): 1,20 ± 0,05").entries()]).toEqual([
      ["18 AWG", "1,00 ± 0,05 (0,75 мм²)"], ["18 AWG (0,85 мм²)", "1,05 ± 0,05"], ["16 AWG", "1,20 ± 0,05 (1,25 мм²)"]]);
  });

  it.each([
    ["18 AWG (0,75 мм²): 1,00 ± 0,05; 18 AWG (0,85 мм²): 1,05 ± 0,05; 16 AWG: 1,20 ± 0,05", ["18 AWG", "0,85 мм²", "16 AWG"], "18 AWG (0,85 мм²)"],
    ["17 AWG: 1,45 ± 0,05; сдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05; сдвоенный провод 1,0+0,5 мм²: 1,52 ± 0,05", ["17 AWG", "0,5+0,5 мм²", "1,0+0,5 мм²"],
      "сдвоенный провод 0,5+0,5 мм²"],
    ["22+22 AWG: 1,00–1,10; 22+20 AWG: 1,05–1,15", ["22+22 AWG", "22+20 AWG"], "22+20 AWG"],
    ["22 AWG: 0,99 ± 0,05; 18 AWG: 1,34 ± 0,05 (2 провода)", ["22 AWG", "2×18 AWG"], "18 AWG (2 провода)"],
    ["22 AWG: 1,05; 2 провода 22 AWG: 1,10", ["22 AWG", "2×22 AWG"], "2 провода 22 AWG"],
    ["22 AWG: 1,05; 20 AWG: 1,10 провод UL1007", ["22 AWG", "20 AWG"], "20 AWG"]])("says in the narrow column which wire the row is for: %s", (text, labels, whole) => {
    render(<CrimpCell values={{ conductor: text }} />);
    const shown = Array.from(document.querySelectorAll<HTMLElement>(".crimp-awg"));
    expect(shown.map((label) => label.textContent)).toEqual(labels);
    expect(shown[1].title).toBe(whole); // as it is written
  });

  it("never makes one range of the height of one wire and the height of two", () => {
    render(<CrimpCell values={{ conductor: "22 AWG: 1,05; 22 AWG: 1,10 (2 провода)", insulation: "22 AWG: 1,60", pull: "" }} />);
    expect(rows()).toEqual(["22 AWG1,051,60—", "2×22 AWG1,10——"]); // and the insulation height stays with the one wire
    expect(cells()[3].title).toBe("Высота обжима по жиле, мм: 1,10 (2 провода)");
  });

  it("puts the unit after a pull force only, not after a text", () => {
    render(<CrimpCell values={{ conductor: "0,85", pull: "по образцу 5 шт" }} />);
    expect(rows()).toEqual(["0,85—по образцу 5 шт"]);
  });
});

describe("cleanCrimpValue", () => {
  it.each([
    ["0,90 ± 0,05", "0,90 ± 0,05"],  // допуск — не диапазон
    ["3.7 ±0.1", "3,7 ± 0,1"],
    ["1,14 ± 0,05 (0,75 мм²)", "1,14 ± 0,05"],
    ["1,14±0,05 / 1,22", "1,14 ± 0,05 / 1,22"],
    ["1,13–1,23 (текущий) / 1,10–1,20 (SMBT)", "1,10–1,23"],
    ["макс. 2,2", "2,2"],
    ["1,85 (Max)", "1,85"],
    ["single-wire-seal 964971-1, insulation-Ø 1,2–1,6 мм", "single-wire-seal 964971-1, insulation-Ø 1,2–1,6 мм"],
    ["18 AWG: 1,14", "18 AWG: 1,14"],
    ["0,65", "0,65"],
    ["0,65–0,70", "0,65–0,70"],
    ["0.65-0.70", "0,65–0,70"],
    ["2,80 / 2,85 / 3,35", "2,80–3,35"],
    ["2,80–3,35 (справочно, зависит от профиля вставки A/B/C)", "2,80–3,35"],
    ["1,55 (UL1061) / 1,65 (UL1007)", "1,55–1,65"],
    ["UL1007 1,65", "1,65"],
    ["3,35 / 2,80", "2,80–3,35"],
    ["≥ 30 Н", "30"],
    ["0,85 мм", "0,85"],
    ["1,10 / 1,10", "1,10"],
    ["см. чертёж", ""],
    ["(справочно 2,5)", ""],
    ["1–2–3", "1–2–3"],
  ])("%s → %s", (raw, clean) => {
    expect(cleanCrimpValue(raw)).toBe(clean);
  });

  it("reads a cell of any length at once", () => {
    for (const text of ["а.".repeat(5000) + "х", "1".repeat(10_000) + "х", "1–".repeat(5000), "AWG ".repeat(2000), " ".repeat(10_000) + "5 х"]) {
      const started = performance.now();
      cleanCrimpValue(text);
      parseCrimp(text);
      expect(performance.now() - started, text.slice(0, 10)).toBeLessThan(1000);
    }
  });
});
