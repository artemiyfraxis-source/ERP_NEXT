import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { EtkSheetFooter, etkTocGroups } from "./EtkSheetShell";
import { EtkSheet } from "./ProjectEtk";
import { ETK_END_A, ETK_END_B, etkCardText, etkEndLetter, etkEndText } from "./etkEndLetter";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkSheetModeKey } from "./etkSheetMode";
import { etkOpShortLabels } from "./etkSheetModel";
import { etkHeadChips, etkResultQty, etkStationNumbers } from "./etkStationData";
import { formatQty } from "./format";
import { buildPrintDocumentHtml } from "./print";
import coaxFixture from "./__fixtures__/coaxSerialEtk.json";
import wireFixture from "./fixtures/ds1071OpenEndKb2.json";
// Библиотека ERP — та, что копирует сборка образа (Dockerfile, стадия web); поставочная `techcard-library.json` — её предок.
import libraryErp from "../../backend/data/techcard-library-erp.json";

/* Лист ЭТК у станка (ETK-MACHINE, 22.12.2026): одна буква конца «А» / «Б» во всех видах, числа операции в шапке,
   непринятые предупреждения строкой, «Пересобрать» не рядом с печатью. Выданные документы не меняются. */

type Row = Record<string, unknown>;

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

const coaxDoc = ((coaxFixture as Row).document ?? coaxFixture) as Row;
const wireDoc = (wireFixture as Row).document as Row;
const ops = (doc: Row) => doc.operations as Row[];

const card = (document: Row, status = "Выдана") => ({ id: "c1", version: 3, project: "999К.9", item_index: "КБ1", product_name: "Демо", status, revision: 2,
  issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document }) as unknown as ProjectTechcard;
const user = (techcards: string): Principal => ({ user: { id: `u-${techcards}`, email: "t@x.ru", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards } } as Principal);
const quietFetch = () => vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
  new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));

describe("буква конца: одна функция по ключу стороны", () => {
  it.each([
    ["A", "\u0041", ETK_END_A], ["a", "\u0061", ETK_END_A], ["А (U+0410)", "\u0410", ETK_END_A], ["а (U+0430)", "\u0430", ETK_END_A],
    ["B", "\u0042", ETK_END_B], ["b", "\u0062", ETK_END_B], ["Б (U+0411)", "\u0411", ETK_END_B], ["В (U+0412)", "\u0412", ETK_END_B], ["в (U+0432)", "\u0432", ETK_END_B],
  ])("%s → %s", (_name, key, letter) => {
    expect(etkEndLetter(key)).toBe(letter);
    expect(etkEndLetter(` ${key} `)).toBe(letter);
  });

  it("буквы — русские А (U+0410) и Б (U+0411); не сторона — пусто", () => {
    expect([ETK_END_A.codePointAt(0), ETK_END_B.codePointAt(0)]).toEqual([0x410, 0x411]);
    for (const value of ["", "C", "AB", "middle", "1", null, undefined, 5, {}]) expect(etkEndLetter(value)).toBe("");
  });
});

describe("буква конца в тексте системы (etkEndText)", () => {
  // Каждая строка — в трёх написаниях конца Б: русская «В» (U+0412), латинская «B» (U+0042), уже «Б».
  it.each([
    ["Опрессовка терминалов (#)", "Опрессовка терминалов (Б)"],
    ["Резка с обжимом А и # (SYM-001T-P0.6 / T-DS1071-SC600) — 3 кабеля", "Резка с обжимом А и Б (SYM-001T-P0.6 / T-DS1071-SC600) — 3 кабеля"],
    ["Резка с разделкой (А) и зачисткой (#)", "Резка с разделкой (А) и зачисткой (Б)"],
    ["Сторона # собрана: провода вставлены в разъём X2", "Сторона Б собрана: провода вставлены в разъём X2"],
    ["Обжатые провода, сторона #", "Обжатые провода, сторона Б"],
    ["Зачистить конец # на 3,2 мм под контакт", "Зачистить конец Б на 3,2 мм под контакт"],
    ["Снять оболочку концов А и #: L3 6 мм", "Снять оболочку концов А и Б: L3 6 мм"],
    ["Пайка разъёма X1…X10 — TS-1 (сторона #)", "Пайка разъёма X1…X10 — TS-1 (сторона Б)"],
    ["ТУТ у конца #", "ТУТ у конца Б"],
    ["этап (ст. #)", "этап (ст. Б)"],
    ["резка, обжим А, сторона А, обжим #, сторона #", "резка, обжим А, сторона А, обжим Б, сторона Б"],
    ["Зачистка стороны # (голый конец)", "Зачистка стороны Б (голый конец)"],
  ])("%s", (template, expected) => {
    for (const letter of ["\u0412", "\u0042", "\u0411"]) expect(etkEndText(template.replaceAll("#", letter))).toBe(expected);
  });

  it("латинская A стороны — русская А", () => {
    expect(etkEndText("Обжим (A), сторона A и B")).toBe("Обжим (А), сторона А и Б");
  });

  it.each([
    "В разъём X1 вставить контакты", "Напряжение 12 В", "конец В1 провода", "контакты В12, В13", "AWG 24", "28 AWG", "Провод МГТФ 0,12 Ø В-2",
    "Зачистка в размер", "SMA-B", "USB-B", "тип B-01", "ВАЦ", "ПВАМ 0,5 белый", "Сборка ВЧ-кабеля",
  ])("не трогает: %s", (text) => {
    expect(etkEndText(text)).toBe(text);
  });

  it("тексты библиотеки шаблонов ERP: меняется только буква стороны, остальное — символ в символ", () => {
    const changed: string[] = [];
    const walk = (value: unknown): void => {
      if (typeof value === "string") {
        const fixed = etkEndText(value);
        if (fixed === value) return;
        changed.push(value);
        expect(fixed.length).toBe(value.length);
        [...value].forEach((char, at) => {
          if (char !== fixed[at]) expect(`${char}→${fixed[at]}`).toMatch(/^(?:A→А|B→Б|В→Б)$/u);
        });
      } else if (Array.isArray(value)) value.forEach(walk);
      else if (value && typeof value === "object") Object.values(value).forEach(walk);
    };
    walk(libraryErp);
    // В библиотеке есть и «стороны В» (U+0412), и латинские «Зачистка A:» / «Зачистка B:» — обе приводятся.
    expect(changed).toEqual(expect.arrayContaining(["Зачистка B:", "Сторона В: 2–3 мм"]));
  });

  it("текст, набранный технологом в «Править операцию», — как написан", () => {
    expect(etkCardText({ edited: { at: "2026-12-20T10:00:00Z" } })("Сторона В: 2–3 мм")).toBe("Сторона В: 2–3 мм");
    expect(etkCardText({ card_source: "edited" })("сторона В")).toBe("сторона В");
    expect(etkCardText({})("Сторона В: 2–3 мм")).toBe("Сторона Б: 2–3 мм");
  });
});

// Буква стороны прежнего вида рядом со словом стороны, в паре или в скобках: «сторона В», «конец B», «А и В», «(В)».
const OLD_SIDE = /(?:[Сс]торон[а-я]*|[Кк]он(?:ец|ца|цы|цов)|ст\.)\s+(?:[АA]\s+и\s+)?[ВB](?![0-9A-Za-zА-яЁё])|\([ВB]\)|(?<![0-9A-Za-zА-яЁё])[АA]\s+и\s+[ВB](?![0-9A-Za-zА-яЁё])/u;
const NEW_SIDE = /(?:[Сс]торон[а-я]*|[Кк]он(?:ец|ца|цы|цов))\s+Б|\(Б\)|А\s+и\s+Б/u;

describe("одна карта во всех видах — одна буква конца", () => {
  const document = coaxDoc;
  const list = ops(document);

  it("«У станка» — каждая операция", () => {
    list.forEach((operation, index) => {
      const { container, unmount } = render(<EtkOperationStation operation={operation} allOps={list} document={document} number={index + 1} total={list.length} />);
      const text = container.textContent ?? "";
      expect(text, `операция ${index + 1}`).not.toMatch(OLD_SIDE);
      if (operation.side === "B") expect(text, `операция ${index + 1}`).toMatch(NEW_SIDE);
      unmount();
    });
  });

  it("оглавление, «Полный по СТО» и шапка с непринятыми — каждая операция", () => {
    quietFetch();
    const principal = user("edit");
    window.localStorage.setItem(etkSheetModeKey(principal.user.id), "full");
    const { container } = render(<EtkSheet card={card(document)} principal={principal} onChange={() => undefined} />);
    expect(container.querySelector(".etk-toc")?.textContent ?? "").not.toMatch(OLD_SIDE);
    expect(container.querySelector(".etk-toc")?.textContent ?? "").toMatch(NEW_SIDE);
    container.querySelectorAll<HTMLButtonElement>(".etk-toc-op").forEach((button, index) => {
      fireEvent.click(button);
      const own = container.querySelector(".etk-op") as HTMLElement;
      expect(own.textContent ?? "", `операция ${index + 1}`).not.toMatch(OLD_SIDE);
    });
  });

  it("печать листа операции и комплекта", () => {
    const station = etkStationDocumentHtml("Листы", card(document)).replace(/<[^>]+>/g, " ");
    expect(station).not.toMatch(OLD_SIDE);
    expect(station).toMatch(NEW_SIDE);
    const full = buildPrintDocumentHtml("ТК", etkPrintPages(card(document), [])).replace(/<[^>]+>/g, " ");
    expect(full).not.toMatch(OLD_SIDE);
    expect(full).toMatch(NEW_SIDE);
  });

  it("сохранённый документ не меняется: экран и печать читают замороженную копию", () => {
    const frozen = structuredClone(document);
    const before = JSON.stringify(frozen);
    const freeze = (value: unknown): void => { if (value && typeof value === "object") { Object.freeze(value); Object.values(value).forEach(freeze); } };
    freeze(frozen);
    const own = ops(frozen);
    own.forEach((operation, index) => {
      const { unmount } = render(<EtkOperationStation operation={operation} allOps={own} document={frozen} number={index + 1} total={own.length} />);
      unmount();
    });
    etkStationDocumentHtml("Листы", card(frozen));
    buildPrintDocumentHtml("ТК", etkPrintPages(card(frozen), []));
    expect(JSON.stringify(frozen)).toBe(before);
  });
});

describe("числа операции в шапке", () => {
  const crimp = (fields: Row, extra: Row = {}): Row => ({
    position: 1, type: "cutWireCrimp", code: "CUT_WIRE+2crimp", side: "A", fields, card: { name: "Автомат резка + опрессовка", steps: [] },
    result: [{ name: "Провода нарезаны и обжаты", norm: "1500", unit: "Шт." }], ...extra,
  });
  const both = crimp({
    lengthKd: "320", cutTolerance: "3", strip: { a: true, b: true, lenA: "2,5", lenB: "3,2" },
    crimpEnds: [
      { ends: ["A"], art: "SYM-001T-P0.6", section: "24 AWG", applicator: "A7", crimpHeight: "0,85–0,95", pullForce: "29,4", strip: "2,5" },
      { ends: ["B"], art: "T-DS1071-SC600", section: "24 AWG", applicator: "A14", crimpHeight: "0,68–0,73", pullForce: "29,4", strip: "3,2" },
    ],
  });
  const flat = (operation: Row) => etkHeadChips(operation).map((group) => [group.end, group.chips.map((chip) => `${chip.label} ${chip.value}`)]);

  it("обжим двух концов: по концам А и Б (одинаковое — у обоих), длина реза и партия — общие, значения — из таблицы чисел", () => {
    const length = etkStationNumbers(both).rows.find((row) => row.what === "Длина реза")?.value;
    expect(flat(both)).toEqual([
      ["А", ["аппликатор A7", "высота обжима 0,85–0,95 мм", "отрыв ≥ 29,4 Н", "зачистка 2,5 мм"]],
      ["Б", ["аппликатор A14", "высота обжима 0,68–0,73 мм", "отрыв ≥ 29,4 Н", "зачистка 3,2 мм"]],
      ["", [`длина реза ${length}`, `на партию ${formatQty(1500, "шт")}`]],
    ]);
  });

  it("концы во всём одинаковы — одна группа «А и Б»", () => {
    const same = crimp({ crimpEnds: [{ ends: ["A", "B"], art: "T-1", applicator: "A9", crimpHeight: "0,9", pullForce: "20", strip: "3" }], strip: { a: true, b: true, lenA: "3", lenB: "3" } }, { result: [] });
    expect(etkHeadChips(same).map((group) => group.end)).toEqual(["А и Б"]);
  });

  it("на экране: буква конца и чипы под названием, до шагов", () => {
    const { container } = render(<EtkOperationStation operation={both} allOps={[both]} number={1} total={1} />);
    const head = container.querySelector(".etk-st-head") as HTMLElement;
    const groups = within(head).getAllByLabelText(/^Конец|^Вся операция/);
    expect(groups.map((group) => group.getAttribute("aria-label"))).toEqual(["Конец А", "Конец Б", "Вся операция"]);
    expect(within(groups[1]).getByText("0,68–0,73 мм")).toBeInTheDocument();
    expect(head.compareDocumentPosition(container.querySelector(".etk-st-steps") as Node) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("значения нет в карте — чипа нет; ни одного — шапка без чипов, без «undefined» и «—»", () => {
    const gaps = crimp({ crimpEnds: [{ ends: ["A"], art: "T-1", applicator: "", crimpHeight: "", pullForce: "" }] }, { result: [] });
    expect(flat(gaps)).toEqual([]);
    const bare: Row = { position: 3, type: "insMark", card: null };
    expect(etkHeadChips(bare)).toEqual([]);
    const { container } = render(<EtkOperationStation operation={bare} allOps={[bare]} number={3} total={3} />);
    expect(container.querySelector(".etk-st-chips")).toBeNull();
    expect(container.querySelector(".etk-st-head")?.textContent ?? "").not.toMatch(/undefined|null|NaN|—/);
  });

  it("партия — сумма «Результата» одной единицы; единицы разные или норм нет — пусто", () => {
    expect(etkResultQty({ result: [{ norm: "700", unit: "Шт." }, { norm: "700", unit: "шт" }] })).toBe(formatQty(1400, "шт"));
    expect(etkResultQty({ result: [{ norm: "2,5", unit: "м" }, { norm: "3", unit: "шт" }] })).toBe("");
    expect(etkResultQty({ result: [{ norm: "", unit: "шт" }] })).toBe("");
    expect(etkResultQty({})).toBe("");
  });

  it.each([["coaxSerialEtk", coaxDoc], ["ds1071OpenEndKb2", wireDoc]])("%s: у каждой операции чипы без пустых значений", (_name, doc) => {
    ops(doc).forEach((operation) => etkHeadChips(operation).forEach((group) => group.chips.forEach((chip) => {
      expect(chip.value.trim()).not.toBe("");
      expect(`${chip.label} ${chip.value}`).not.toMatch(/undefined|null|NaN|нет в карте|не задано|^—$/);
    })));
  });
});

describe("оглавление: строка операции не теряет букву конца", () => {
  it("«Резка с обжимом А и В (…)» — «Резка с обжимом А и Б», не «Резка с обжимом А и»", () => {
    const labels = ["Резка с обжимом А и В (SYM-001T-P0.6 / T-DS1071-SC600) — 3 кабеля", "Резка с обжимом А и зачисткой В — 4 кабеля"].map(etkEndText);
    expect(etkOpShortLabels(labels)).toEqual(["Резка с обжимом А и Б", "Резка с обжимом А и зачисткой Б"]);
    // Прежняя «В» в конце строки сокращение больше не принимает за предлог «в».
    expect(etkOpShortLabels(["Резка с обжимом А и В (X)"])).toEqual(["Резка с обжимом А и В"]);
  });

  it("сторона одноимённых операций — буквой по ключу", () => {
    const groups = etkTocGroups(null, [{ position: 1, side: "A" }, { position: 2, side: "B" }], () => "Пайка разъёма X1");
    expect(groups[0].items.map((item) => item.title)).toEqual(["Пайка разъёма X1 (сторона А)", "Пайка разъёма X1 (сторона Б)"]);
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

  const warned = () => ({ ...coaxDoc, warnings: ["Нет нормы времени. Операция 6 «Надеть гильзу (B)» — в ЭТК время будет «не задано»."] });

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
