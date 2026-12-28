import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { EtkSheetFooter } from "./EtkSheetShell";
import { EtkSheet } from "./ProjectEtk";
import { etkParams } from "./etkDraw";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkSheetModeKey } from "./etkSheetMode";
import { etkOpShortLabels } from "./etkSheetModel";
import { etkHeadChips, etkNumbersEnd, etkResultQty, etkStationNumbers, type HeadChip } from "./etkStationData";
import { buildPrintDocumentHtml } from "./print";
import { countLabel } from "./format";
import coaxFixture from "./__fixtures__/coaxSerialEtk.json";
import smaFixture from "./fixtures/coaxSmaRg316Rev1.json";
import wireFixture from "./fixtures/ds1071OpenEndKb2.json";
// Собран сборщиком без справочника норм (норм обжима нет — чипы опасности); вне общих фикстур листа, где такой документ не встречается.
import harnessFixture from "./test/etk713k4Built.json";

/* Лист ЭТК у станка (ETK-MACHINE, 22.12.2026): числа операции чипами в шапке — из тех же строк, что таблица «Числа этого
   изделия»; блоки по порядку СТО; «Пересобрать» не рядом с печатью; непринятые предупреждения строкой. Буква конца — как
   была (её замена — отдельный PR, правила генератора 7). Выданные документы не меняются. */

type Row = Record<string, unknown>;

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

const docOf = (fixture: unknown) => (((fixture as Row).document ?? fixture) as Row);
const FIXTURES = [["716К coaxSerialEtk", docOf(coaxFixture)], ["коаксиал SMA RG316", docOf(smaFixture)], ["ds1071 открытый конец", docOf(wireFixture)],
  ["713К.4 жгут, собран сборщиком", docOf(harnessFixture)]] as const;
const ops = (doc: Row) => doc.operations as Row[];

const card = (document: Row, status = "Выдана") => ({ id: "c1", version: 3, project: "999К.9", item_index: "КБ1", product_name: "Демо", status, revision: 2,
  issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document }) as unknown as ProjectTechcard;
const user = (techcards: string): Principal => ({ user: { id: `u-${techcards}`, email: "t@x.ru", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards } } as Principal);
const quietFetch = () => vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
  new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));

/** Обжим при резке, как у 713К.4 «Резка с обжимом А и В»: свои контакты и нормы у каждого конца. */
const crimp = (fields: Row, extra: Row = {}): Row => ({
  position: 1, type: "cutWireCrimp", code: "CUT_WIRE+2crimp", side: "A", fields, card: { name: "Автомат резка + опрессовка", steps: [] },
  result: [{ name: "НВ4 0,2 белый 320мм", norm: "500", unit: "Шт." }, { name: "НВ4 0,2 зеленый 320мм", norm: "500", unit: "Шт." },
    { name: "НВ4 0,2 желтый 320мм", norm: "500", unit: "Шт." }], ...extra,
});
const bothEnds = crimp({
  lengthKd: "320", cutTolerance: "3", strip: { a: true, b: true, lenA: "2,5", lenB: "3,2" },
  crimpEnds: [
    { ends: ["A"], art: "SYM-001T-P0.6", section: "24 AWG", applicator: "A7", crimpHeight: "0,85–0,95", pullForce: "29,4", strip: "2,5" },
    { ends: ["B"], art: "T-DS1071-SC600", section: "24 AWG", applicator: "A14", crimpHeight: "0,68–0,73", pullForce: "29,4", strip: "3,2" },
  ],
});
const flat = (operation: Row) => etkHeadChips(operation).map((group) => [group.end, group.chips.map((chip) => `${chip.label}: ${chip.value}`)]);

/** Чип совпадает со строкой таблицы чисел той же величины и того же конца: то же значение (без пометки «расчётная»). */
function inTable(operation: Row, end: string, chip: HeadChip): boolean {
  const rows = etkStationNumbers(operation).rows;
  return rows.some((row) => {
    const label = row.what.toLowerCase().replace(/\s*\((l\d)\)$/i, " $1");
    if (!chip.label.startsWith(label)) return false;
    const ends = end === "А и В" ? ["А и В"] : end ? [end, "А и В"] : [""];
    const rowEnd = row.where.split(", ")[0];
    const sameEnd = end ? ends.includes(rowEnd) : !/^(?:А|В|А и В)$/.test(rowEnd);
    return sameEnd && (chip.gap ? row.kind === "gap" : row.value.replace(/\s*\(расчётная[^)]*\)\s*$/, "").trim() === chip.value);
  });
}

describe("числа операции в шапке — те же, что в таблице", () => {
  it.each(FIXTURES)("%s: каждый чип числа — строка таблицы того же конца с тем же значением", (_name, doc) => {
    let seen = 0;
    ops(doc).forEach((operation, index) => etkHeadChips(operation).forEach((group) => group.chips.forEach((chip) => {
      expect(chip.value.trim(), `операция ${index + 1}`).not.toBe("");
      expect(`${chip.label} ${chip.value}`, `операция ${index + 1}`).not.toMatch(/undefined|null|NaN|^—$/);
      if (/на партию|жало|температура|допуск|нагрев|лужение/.test(chip.label)) return;
      seen += 1;
      expect(inTable(operation, group.end, chip), `операция ${index + 1}: ${group.end} ${chip.label} ${chip.value}`).toBe(true);
    })));
    expect(seen).toBeGreaterThan(0);
  });

  it("обжим двух концов: по концам А и В, одинаковое — у обоих; длина реза и штуки на партию — общие", () => {
    const length = etkStationNumbers(bothEnds).rows.find((row) => row.what === "Длина реза")?.value;
    expect(flat(bothEnds)).toEqual([
      ["А", ["аппликатор: A7", "высота обжима: 0,85–0,95 мм", "отрыв: ≥ 29,4 Н", "зачистка: 2,5 ±1 мм"]],
      ["В", ["аппликатор: A14", "высота обжима: 0,68–0,73 мм", "отрыв: ≥ 29,4 Н", "зачистка: 3,2 ±1 мм"]],
      ["", [`длина реза: ${length}`, `шт на партию: ${countLabel(3, ["провод", "провода", "проводов"])} × 500`]],
    ]);
    // Подпись конца — та же функция, что у таблицы: чип и строка таблицы называют конец одинаково.
    expect(etkStationNumbers(bothEnds).rows.find((row) => row.what === "Аппликатор" && row.value === "A14")?.where).toBe(etkNumbersEnd("B"));
  });

  it("концы во всём одинаковы — одна группа «А и В»", () => {
    const same = crimp({ crimpEnds: [{ ends: ["A", "B"], art: "T-1", applicator: "A9", crimpHeight: "0,9", pullForce: "20", strip: "3" }], strip: { a: true, b: true, lenA: "3", lenB: "3" } }, { result: [] });
    expect(etkHeadChips(same).map((group) => group.end)).toEqual(["А и В"]);
  });

  it("величины, без которой операцию не сделать, нет в карте — чип опасности, а не пустое место", () => {
    const gaps = crimp({ crimpEnds: [{ ends: ["A"], art: "T-1", applicator: "A3", crimpHeight: "", pullForce: "", strip: "" }], lengthKd: "" }, { result: [] });
    const chips = etkHeadChips(gaps).flatMap((group) => group.chips);
    expect(chips.filter((chip) => chip.gap).map((chip) => `${chip.label}: ${chip.value}`)).toEqual(expect.arrayContaining(["высота обжима: нет в карте", "отрыв: нет в карте"]));
    expect(chips.find((chip) => chip.label === "аппликатор")).toMatchObject({ value: "A3", gap: false });
    const { container } = render(<EtkOperationStation operation={gaps} allOps={[gaps]} number={1} total={1} />);
    expect(container.querySelectorAll(".etk-st-head .etk-st-chip-gap").length).toBeGreaterThanOrEqual(2);
  });

  it("два контакта одного сечения на одном конце — чипы подписаны контактом", () => {
    const twin = crimp({ crimpEnds: [
      { ends: ["A"], art: "SYM-001T-P0.6", section: "24 AWG", applicator: "A7", crimpHeight: "0,85–0,95", pullForce: "29,4", strip: "2,5" },
      { ends: ["A"], art: "SHF-001T-0.8BS", section: "24 AWG", applicator: "A5", crimpHeight: "0,65–0,75", pullForce: "14,7", strip: "2,5" },
    ], strip: { a: true, b: false, lenA: "2,5", lenB: "" } }, { result: [] });
    const end = etkHeadChips(twin).find((group) => group.end === "А")?.chips.map((chip) => `${chip.label}: ${chip.value}`) ?? [];
    expect(end).toEqual(expect.arrayContaining(["высота обжима SYM-001T-P0.6: 0,85–0,95 мм", "высота обжима SHF-001T-0.8BS: 0,65–0,75 мм",
      "аппликатор SYM-001T-P0.6: A7", "аппликатор SHF-001T-0.8BS: A5"]));
    expect(end.some((text) => /24 AWG/.test(text))).toBe(false);
  });

  it("у контактов одного конца разные длины зачистки — чипа зачистки нет, длины остаются в таблице", () => {
    const mixed = crimp({ crimpEnds: [
      { ends: ["A"], art: "SYM-001T-P0.6", section: "0,12 мм² (26 AWG)", crimpHeight: "0,80–0,90", pullForce: "15", strip: "2,5" },
      { ends: ["A"], art: "SYM-001T-P0.6", section: "0,5 мм² (20 AWG)", crimpHeight: "0,99–1,10", pullForce: "30", strip: "3,5" },
    ], strip: { a: true, b: false, lenA: "", lenB: "" } }, { result: [] });
    const chips = etkHeadChips(mixed).flatMap((group) => group.chips.filter((chip) => !chip.gap).map((chip) => chip.label));
    expect(chips.some((label) => label.startsWith("зачистка"))).toBe(false);
    expect(etkStationNumbers(mixed).rows.some((row) => row.what === "Зачистка" && row.where === "А")).toBe(true);
    expect(chips).toEqual(expect.arrayContaining(["высота обжима 0,12 мм² (26 AWG)", "высота обжима 0,5 мм² (20 AWG)"]));
  });

  it("штуки на партию: одна строка — число, равные — «3 провода × 500», разные или нет норм — чипа нет; время — «время: …»", () => {
    expect(etkResultQty({ result: [{ norm: "1500", unit: "Шт." }] })).toEqual({ unit: "шт", value: "1\u202f500" });
    expect(etkResultQty({ type: "cutWireCrimp", result: [{ norm: "500", unit: "Шт." }, { norm: "500", unit: "шт" }, { norm: "500", unit: "шт" }] })).toEqual({ unit: "шт", value: `${countLabel(3, ["провод", "провода", "проводов"])} × 500` });
    expect(etkResultQty({ type: "insMark", result: [{ norm: "500", unit: "шт" }, { norm: "500", unit: "шт" }] })).toEqual({ unit: "шт", value: `${countLabel(2, ["позиция", "позиции", "позиций"])} × 500` });
    expect(etkResultQty({ result: [{ norm: "500", unit: "шт" }, { norm: "300", unit: "шт" }] })).toBeNull();
    expect(etkResultQty({ result: [{ norm: "2,5", unit: "м" }, { norm: "3", unit: "шт" }] })).toBeNull();
    expect(etkResultQty({})).toBeNull();
    const timed = { ...bothEnds, times: { operation_seconds: "5", setup_seconds: "3600" } };
    const { container } = render(<EtkOperationStation operation={timed} allOps={[timed]} number={1} total={1} />);
    expect(container.querySelector(".etk-st-sub")).toHaveTextContent(/время: 5\s+с/);
  });

  it("режим пайки: конец чипа — тот же, что у таблицы (пустая сторона — А)", () => {
    const solder = { position: 2, type: "solderConn", code: "SDR_CONN", side: "", fields: {}, card: { name: "Пайка разъёма", tooling: [{ section: "Оборудование", name: "Паяльная станция", inventory_number: "ОБ.1" }], steps: [] } };
    const tableEnd = etkParams(solder).sides.find((side) => side.items.some((item) => item[0] === "Жало"))?.end;
    const chipEnd = etkHeadChips(solder).find((group) => group.chips.some((chip) => chip.label === "жало"))?.end;
    expect(chipEnd).toBe(etkNumbersEnd(tableEnd ?? ""));
    expect(chipEnd).toBe("А");
  });

  it("на экране: буква конца и чипы под названием, до шагов; у старой операции без чисел — шапка без чипов и без «undefined»", () => {
    const { container, unmount } = render(<EtkOperationStation operation={bothEnds} allOps={[bothEnds]} number={1} total={1} />);
    const head = container.querySelector(".etk-st-head") as HTMLElement;
    expect(within(head).getAllByLabelText(/^Конец|^Вся операция/).map((group) => group.getAttribute("aria-label"))).toEqual(["Конец А", "Конец В", "Вся операция"]);
    unmount();
    const bare: Row = { position: 3, type: "insMark", card: null };
    const { container: old } = render(<EtkOperationStation operation={bare} allOps={[bare]} number={3} total={3} />);
    expect(old.querySelector(".etk-st-chips")).toBeNull();
    expect(old.querySelector(".etk-st-head")?.textContent ?? "").not.toMatch(/undefined|null|NaN/);
  });
});

describe("блоки по порядку СТО", () => {
  it("Ход → Эскиз; в «Эскизе» таблица чисел раньше рисунка; нет ни рисунка, ни чисел — заголовка «Эскиз» нет", () => {
    const doc = docOf(coaxFixture), first = ops(doc)[0];
    const { container, unmount } = render(<EtkOperationStation operation={first} allOps={ops(doc)} document={doc} number={1} total={ops(doc).length} />);
    const part = screen.getByRole("region", { name: "Эскиз" });
    const numbers = part.querySelector(".etk-st-numbers") as Node, figure = part.querySelector(".etk-st-figure") as Node;
    expect(numbers.compareDocumentPosition(figure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect((container.querySelector(".etk-st-steps") as Node).compareDocumentPosition(part) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    unmount();
    const plain: Row = { position: 4, type: "assembly", fields: {}, card: { name: "Сборка", steps: [{ number: "1", kind: "Операция", text: "Собрать.", tolerance: "" }] } };
    render(<EtkOperationStation operation={plain} allOps={[plain]} number={4} total={4} />);
    expect(screen.queryByRole("region", { name: "Эскиз" })).toBeNull();
  });
});

describe("выданные документы не меняются", () => {
  it.each(FIXTURES)("%s: экран и обе печати читают замороженную копию", (_name, doc) => {
    const frozen = structuredClone(doc);
    const before = JSON.stringify(frozen);
    const freeze = (value: unknown): void => { if (value && typeof value === "object") { Object.freeze(value); Object.values(value).forEach(freeze); } };
    freeze(frozen);
    const own = ops(frozen);
    own.forEach((operation, index) => {
      etkHeadChips(operation);
      const { unmount } = render(<EtkOperationStation operation={operation} allOps={own} document={frozen} number={index + 1} total={own.length} />);
      unmount();
    });
    etkStationDocumentHtml("Листы", card(frozen));
    buildPrintDocumentHtml("ТК", etkPrintPages(card(frozen), []));
    expect(JSON.stringify(frozen)).toBe(before);
  });
});

describe("оглавление: строка операции не теряет букву конца", () => {
  it("«Резка с обжимом А и В (…)» — «Резка с обжимом А и В», не «Резка с обжимом А и»", () => {
    expect(etkOpShortLabels(["Резка с обжимом А и В (SYM-001T-P0.6 / T-DS1071-SC600) — 3 кабеля", "Резка на 320 мм"]))
      .toEqual(["Резка с обжимом А и В", "Резка"]);
  });
});

describe("нижняя полоса и непринятые предупреждения", () => {
  it("«Пересобрать» — слева, перед ревизией; печать — справа отдельной группой", () => {
    const { container } = render(<EtkSheetFooter info="Ред. 2 от 20.12.2026" left={<button type="button">Пересобрать</button>}>
      <button type="button">Печать листа операции</button><button type="button">Печать комплекта</button></EtkSheetFooter>);
    const footer = container.querySelector("footer") as HTMLElement;
    expect([...footer.children].map((child) => child.className)).toEqual(["etk-sheet-footer-left", "etk-sheet-footer-info muted", "etk-sheet-footer-acts"]);
    expect(within(footer.querySelector(".etk-sheet-footer-acts") as HTMLElement).queryByRole("button", { name: "Пересобрать" })).toBeNull();
  });

  const warned = () => ({ ...docOf(coaxFixture), warnings: ["Нет нормы времени. Операция 6 «Надеть гильзу (B)» — в ЭТК время будет «не задано»."] });

  it("«У станка» без права правки — одна строка, список по щелчку", () => {
    quietFetch();
    const { container } = render(<EtkSheet card={card(warned())} principal={user("view")} onChange={() => undefined} />);
    expect(container.querySelector(".etk-open-warnings")).toBeNull();
    const chip = container.querySelector("details.etk-open-chip") as HTMLDetailsElement;
    expect(chip.querySelector("summary")).toHaveTextContent("Непринятые предупреждения: 1 — исправит технолог");
    expect(chip.open).toBe(false);
  });

  it("технолог с правом правки и «Полный по СТО» — прежняя плашка со списком", () => {
    quietFetch();
    render(<EtkSheet card={card(warned())} principal={user("edit")} onChange={() => undefined} />);
    expect(screen.getByText(/Есть непринятые предупреждения: 1\./)).toBeInTheDocument();
    cleanup();
    const viewer = user("view");
    window.localStorage.setItem(etkSheetModeKey(viewer.user.id), "full");
    const { container } = render(<EtkSheet card={card(warned())} principal={viewer} onChange={() => undefined} />);
    expect(container.querySelector(".etk-open-warnings")).not.toBeNull();
    expect(container.querySelector(".etk-open-chip")).toBeNull();
  });
});
