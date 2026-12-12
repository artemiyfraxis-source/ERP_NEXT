import { describe, expect, it } from "vitest";
import { etkFigure } from "./etkDraw";
import { figHousing } from "./etkFigFixtures";
import { etkOpShortLabel, etkShortSteps } from "./etkSheetModel";
import { netLabel } from "./etkFigKit";

const words = (svg: string) => [...svg.matchAll(/<text[^>]*>([^<]*)(?:<tspan[^>]*>([^<]*)<\/tspan>)?<\/text>/g)].map((m) => `${m[1]}${m[2] ?? ""}`);

describe("шаг «Гнёзда» с цепями", () => {
  const op = (nets: Array<string | undefined>) => ({ type: "insTerm", connector_article: "DS-04", fields: { wires: [{ name: "Шнур SRV-4", art: "Шнур SRV-4", pins: [2, 3, 4], coreColors: ["белый", "белый", "белый"], ...(nets.length ? { coreNets: nets } : {}) }] } });

  it("цвет · цепь у каждой жилы; жила без цепи — только цвет", () => {
    const steps = etkShortSteps(op(["RF.U0V", "", "RF.UTX"])).steps.map((step) => step.text);
    expect(steps).toContain("Гнёзда: 2 — белый · RF.U0V, 3 — белый, 4 — белый · RF.UTX");
  });

  it("цепей нет — строка прежняя", () => {
    expect(etkShortSteps(op([])).steps.map((step) => step.text)).toContain("Гнёзда: 2 — белый, 3 — белый, 4 — белый");
  });
});

describe("подпись жилы на рисунке колодки", () => {
  const name = "Жгут с розеткой из состава модема с очень длинным названием";
  it("короткая подпись — целиком, цепь жирная", () => {
    const svg = netLabel(0, 0, "Шнур", ", белый", "RF.U0V", 300);
    expect(svg).not.toContain("textLength");
    expect(svg).toContain('<tspan font-weight="700"');
    expect(words(svg)).toEqual(["Шнур, белый · RF.U0V"]);
  });

  it("длинное имя сокращается многоточием, цвет и цепь целы, шрифт не сжат", () => {
    const svg = netLabel(0, 0, name, ", белый", "RF.U0V", 360);
    const [label] = words(svg);
    expect(label).toMatch(/^Жгут.*…, белый · RF\.U0V$/);
    expect(label.length).toBeLessThan(name.length);
    expect(svg).not.toContain("textLength");
  });

  it("в рисунке колодки: у занятого гнезда цепь жирная, цепь отдельным жирным фрагментом", () => {
    const op = figHousing() as Record<string, any>;
    const wires = (op.fields as { wires: Array<Record<string, unknown>> }).wires.map((wire, at) => ({ ...wire, name: name, art: name, ...(at === 0 ? { coreNets: ["RF.U0V"], coreColors: ["белый"] } : {}) }));
    const svg = etkFigure({ ...op, fields: { ...op.fields, wires } } as never);
    expect(svg).toContain(">RF.U0V</tspan>");
  });
});

describe("короткое имя операции с перечнем", () => {
  const full = "Надеть трубки: маркировка «ETH / 34:225»; маркировка «FRX.663К.2.КБ18.{№} / UART»; ТУТ 1,0/0,5мм, черная на жгут — 4 шт";
  it("повторы считаются, размер остаётся, без висящих знаков", () => {
    expect(etkOpShortLabel(full)).toBe("Надеть трубки: маркировка ×2, ТУТ 1,0/0,5 мм");
  });
  it("разные виды без повторов", () => {
    expect(etkOpShortLabel("Надеть трубки: маркировка «A»; ТУТ 3,0/1,5мм, красная — 2 шт")).toBe("Надеть трубки: маркировка, ТУТ 3,0/1,5 мм");
  });
  it("остальные метки с кавычками без мусора", () => {
    for (const label of ["Надеть метку «A6» на Ветвь A6, 30 мм от колодки", "Напечатать «USB.PWR» — 1 шт на изделие", "Печать маркировки «X» Ø 6 × 15 мм; «Y» Ø 6 × 30 мм"]) {
      expect(etkOpShortLabel(label)).not.toMatch(/[;,/:]\s*(?:[;,/]|$)|\s{2}|«|»/);
    }
  });
});
