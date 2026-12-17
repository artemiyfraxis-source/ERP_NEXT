import { describe, expect, it } from "vitest";
import type { ProjectTechcard } from "./api";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkCheckNorm } from "./etkStationData";
import { buildPrintDocumentHtml } from "./print";
import fixture from "./fixtures/ds1071OpenEndKb2.json";
import { opsGroup78, opsLace } from "./etkFigOpsFixtures";

type Row = Record<string, unknown>;

const ETK_FIXTURES = Object.entries(import.meta.glob(["./fixtures/*.json", "./__fixtures__/*.json"], { eager: true, import: "default" }))
  .map(([name, value]) => {
    const own = value as Row;
    const doc = (own && typeof own === "object" && !Array.isArray(own) && own.document && typeof own.document === "object" ? own.document : own) as Row;
    return { name, doc };
  })
  .filter(({ doc }) => doc && !Array.isArray(doc) && Array.isArray(doc.operations) && (doc.operations as unknown[]).length > 0);

const tool = (section: string, name: string, inventory_number = "") => ({ section, name, inventory_number });

function op(type: string, fields: Row, extra: Row = {}): Row {
  return {
    position: 1, type, code: "CUT_WIRE+1crimp", side: "A", connector: "", connector_article: "",
    card: {
      name: "Операция", safety: "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nРаботать в очках.", defects: "Типовые дефекты: подрез жил.",
      steps: [
        { number: "1", kind: "Операция", text: "Выполнить по шапке карты.", tolerance: "" },
        { number: "2", kind: "Контроль", text: "Измерить микрометром высоту опрессовки.", tolerance: "IPC/WHMA-A-620F (Раздел 5)" },
      ],
      tooling: [tool("Инструмент", "MK-1 | Микрометр для высоты обжима", "СИ.999"), tool("Оборудование", "Пресс ручной", "ОБ.999")],
    },
    components: [{ art: "T-999-01", name: "Контакт", unit: "Шт.", norm: "100" }],
    result: [{ name: "Готово", norm: "100", unit: "Шт." }],
    times: { operation_seconds: "6", setup_seconds: "120" },
    fields, ...extra,
  };
}

const crimpEnd = (over: Row = {}) => ({ ends: ["A"], art: "T-999-01", section: "0,35 мм²", applicator: "A9", crimpHeight: "0,99–1,10", pullForce: "30", strip: "3", ...over });

/** Карта с пустым `kit.project`, как у настоящих выданных карт: проект и КБ — из полей карты. */
function card(operations: Row[], document: Row = {}): ProjectTechcard {
  return { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут датчиков ЖД-1", revision: 3, status: "Выдана", updated_at: "2026-12-10T10:00:00Z",
    document: { kit: { project: "", index: "", name: "", part_quantity: "40" }, operations, ...document } } as unknown as ProjectTechcard;
}

const sheets = (html: string) => html.split('<section class="op">').slice(1);
const FORBIDDEN = /\b(?:null|undefined|NaN)\b|\[object Object\]|CUT_WIRE|\+crimp|insTerm|cutWire|prsTerm|по умолчанию/;

describe("лист операции", () => {
  it("один лист на операцию; шапка с обозначением, ревизией, проектом из карты при пустом kit.project, тиражом и «операция N из M»", () => {
    const html = etkStationDocumentHtml("Листы", card([op("prsTerm", { crimpEnds: [crimpEnd()] }), op("heatTut", {}, { position: 2 })]));
    const pages = sheets(html);
    expect(pages).toHaveLength(2);
    expect(pages[0]).toContain("ТК.999К.1.КБ1.01");
    expect(pages[1]).toContain("ТК.999К.1.КБ1.02");
    expect(pages[0]).toContain("ред. 3");
    expect(pages[0]).toContain("ЭТК 999К.1 КБ1 «Жгут датчиков ЖД-1» · ред. 3");
    expect(pages[0]).toContain("тираж 40 шт");
    expect(pages[0]).toMatch(/напечатано \d{2}\.\d{2}\.\d{4}/);
    expect(pages[0]).toContain("операция 1 из 2");
    expect(pages[1]).toContain("операция 2 из 2");
    expect(html).not.toMatch(FORBIDDEN);
  });

  it("выбранные операции — только они", () => {
    const html = etkStationDocumentHtml("Лист", card([op("prsTerm", { crimpEnds: [crimpEnd()] }), op("heatTut", {}, { position: 2 })]), { positions: [2] });
    expect(sheets(html)).toHaveLength(1);
    expect(html).toContain("ТК.999К.1.КБ1.02");
  });

  it("обжим: числа, шаги, измеряемая норма в рамке, оснастка; расчётная пометка один раз; без подписей, СТО и дефектов", () => {
    const operation = op("prsTerm", { crimpEnds: [crimpEnd({ crimpHeightNote: "расчётная: ближайшее сечение +10 %" })] });
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(page).toContain("Числа этого изделия");
    expect(page).toContain("Как делать");
    expect(page).toContain("Проверить");
    expect(page).toContain('<td class="norm">');
    expect(page).toContain("Оборудование:");
    expect(page).toContain("аппликатор A9");
    expect((page.match(/Обжать[^<]*расчётная/g) ?? []).length).toBe(1);
    expect(page).not.toMatch(/Разработал|подпись|Типовые дефекты|Подготовить/);
  });

  it("отрыв: норма в проверке — «≥ N Н», как в числах; диапазон и «не менее» без изменений", () => {
    const pull = (value: string) => etkCheckNorm({ number: "1", what: "Отрыв", kind: "", tool: "", norm: value, reference: "", note: "", measured: true, rest: "" });
    expect(pull("29,4 Н").text).toBe("≥ 29,4 Н");
    expect(pull("30 Н").text).toBe("≥ 30 Н");
    expect(pull("25–30 Н").text).toBe("25–30 Н");
    expect(pull("не менее 29,4 Н").text).toBe("не менее 29,4 Н");
    expect(pull("≥ 29,4 Н").text).toBe("≥ 29,4 Н");
    const operation = op("prsTerm", { crimpEnds: [crimpEnd()] });
    (operation.card as { steps: Row[] }).steps.push({ number: "3", kind: "Контроль", text: "Проверить усилие отрыва проводника из контакта.", tolerance: "" });
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(page).toContain('<td class="norm">≥ 30 Н</td>');
    expect(page).not.toMatch(/<td class="norm">30 Н/);
  });

  it("резка и монтаж в колодку (фикстура): рисунок, присоединения, «Сдать»", () => {
    const doc = fixture.document as unknown as Row;
    const pages = sheets(etkStationDocumentHtml("Л", { ...card([]), document: doc } as unknown as ProjectTechcard));
    expect(pages).toHaveLength(2);
    expect(pages[0]).toContain("<svg");
    expect(pages[0]).toContain("Длина реза");
    expect(pages[0]).toMatch(/<b>Сдать:<\/b> Нарезанные и обжатые провода — 1\s500\sшт → ПФ 2/);
    expect(pages[1]).toContain("Присоединения");
    expect(pages[1]).toContain('class="sw"');
    expect(pages[1]).toMatch(/Цвет<\/th>/);
  });

  it("гнездо корпуса без провода на листе печати названо «пусто»", () => {
    const operation = op("insTerm", { wires: [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", pins: [1] }] }, { connector: "X1", connector_article: "DS-03", code: "", housing: { n: 3, cols: 3, rows: 1, grid: [[1, 2, 3]], color: "#fff" } });
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(page).toContain('<tr class="empty"><td class="n"><b>2</b></td><td colspan="3">пусто</td></tr>');
    expect(page).toContain('<tr class="empty"><td class="n"><b>3</b></td>');
  });

  it("«Откуда → куда» на листе печати — дальний конец; два провода в гнезде — по строке на каждый, документ без соединений — без колонки", () => {
    const wires = [{ name: "ПВАМ 0,5 красный", art: "ПВАМ 0,5 красный", pins: [1] }, { name: "ПВАМ 0,5 чёрный", art: "ПВАМ 0,5 чёрный", pins: [2] }];
    const operation = op("insTerm", { wires }, { connector: "X1", connector_article: "DS-04", code: "" });
    const near = { conn: "DS-04", pin: "1", label: "X1", end: "A" };
    const connections = [
      { wire: "ПВАМ 0,5 красный", from: near, to: { end: "С1", kind: "splice", label: "", conn: "" } },
      { wire: "ПВАМ 0,5 красный", from: near, to: { conn: "DS-04", pin: "3", label: "X2", end: "B" } },
      { wire: "ПВАМ 0,5 чёрный", from: { ...near, pin: "2" }, to: { end: "хвост", kind: "free", label: "", conn: "" } },
    ];
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation], { connections })));
    expect(page).toContain("<th>Откуда → куда</th>");
    expect(page).toContain("<td>С1<br>X2:3</td>");
    expect(page).toContain("<td>свободный конец</td>");
    const [old] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(old).not.toContain("Откуда → куда");
  });

  it("маркировка и операция без композитора", () => {
    const [mark] = sheets(etkStationDocumentHtml("Л", card([op("insMark", { marks: [{ target: "X1", text: "A6", place: "30 мм от колодки", qty: "1" }] }, { code: "" })])));
    expect(mark).toContain("Надеть метку «A6» на X1, 30 мм от колодки");
    const [plain] = sheets(etkStationDocumentHtml("Л", card([op("heatTut", {})])));
    expect(plain).toContain("Выполнить по шапке карты.");
    expect(plain).not.toContain("Числа этого изделия");
  });

  it("числа нет в карте — «нет в карте»", () => {
    const [page] = sheets(etkStationDocumentHtml("Л", card([op("prsTerm", { crimpEnds: [crimpEnd({ crimpHeight: "", pullForce: "" })] })])));
    expect(page).toContain("нет в карте");
    expect(page).not.toMatch(FORBIDDEN);
  });

  it("«Сдать» без количества (qty null) — без «null» и «0»", () => {
    const route = { blocks: [{ key: "b1", name: "Провода", ops: [1], final: false }, { key: "b2", name: "Жгут", ops: [2], final: true }], edges: [{ from: "b1", to: "b2" }] };
    const operation = { ...op("heatTut", {}), result: [{ name: "Провода", norm: "", unit: "Шт." }] };
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation], { route, kit: { project: "", part_quantity: "" } })));
    expect(page).toContain("<b>Сдать:</b> Провода → ПФ 2 «Жгут»");
    expect(page).not.toMatch(/null|undefined|NaN|\b0\s*шт/);
  });

  it("эскиз ПФ и своя картинка — рисунком, когда у операции его нет", () => {
    const [page] = sheets(etkStationDocumentHtml("Л", card([op("heatTut", {})]), { pfArt: () => "<svg id=\"pf\"></svg>", sketches: { "CUT_WIRE+1crimp::::A": "https://x/s.png" } }));
    expect(page).toContain('<svg id="pf">');
    expect(page).toContain('src="https://x/s.png"');
  });

  it("лужение в ванне: строка режима, типовое помечено", () => {
    const operation = op("tin", { wires: [{ name: "НВ4 0,2 красный", art: "НВ4 0,2 красный" }] });
    Object.assign(operation.card as Row, { name: "Лужение", tooling: [tool("Оборудование", "Ванна лужения", "ОБ.100")] });
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(page).toContain("Лужение погружением в ванну");
    expect(page).toContain("Температура ванны:");
    expect(page).toContain("(типовое)");
  });

  it.each(ETK_FIXTURES.map((item) => [item.name, item.doc] as const))("%s: оба вида печати без ошибок и без служебных слов; сетка подписей одна", (_name, doc) => {
    const base = { ...card([]), document: doc } as unknown as ProjectTechcard;
    const html = etkStationDocumentHtml("Л", base);
    expect(sheets(html)).toHaveLength((doc.operations as Row[]).length);
    expect(html).not.toMatch(FORBIDDEN);
    const full = buildPrintDocumentHtml("ТК", etkPrintPages(base, []));
    expect((full.match(/Разработал/g) ?? []).length).toBe(1);
    expect((full.match(/Задание выполнил/g) ?? []).length).toBe(1);
  });
});

describe("комплект: подписи один раз", () => {
  it("сетка подписей — на титуле, листы операций несут ревизию и обозначение без подписей", () => {
    const base = card([op("prsTerm", { crimpEnds: [crimpEnd()] }), op("heatTut", {}, { position: 2 })]);
    const pages = etkPrintPages(base, []);
    const withSign = (page: (typeof pages)[number]) => JSON.stringify(page.blocks).includes("Разработал");
    expect(withSign(pages[0])).toBe(true);
    expect(pages.slice(1).some(withSign)).toBe(false);
    expect(pages[1].sign).toBe("Ревизия 3");
    expect(JSON.stringify(pages[1].blocks)).toContain("ТК.999К.1.КБ1.01");
  });
});

describe("лист операции: операции 389К.3", () => {
  it("«× N»: таблица концов на листе — те же 78 строк в трёх столбцах", () => {
    const [page] = sheets(etkStationDocumentHtml("Л", card([opsGroup78()])));
    expect(page).toContain("Концы операции × 26 · 78 проводов");
    expect(page.split('<table class="t grp">').length - 1).toBe(3);
    expect(page.split("<tr>").length - 1).toBeGreaterThanOrEqual(78);
    expect(page).not.toMatch(FORBIDDEN);
  });

  it("бандаж: тот же рисунок, что на экране", () => {
    const [page] = sheets(etkStationDocumentHtml("Л", card([opsLace()])));
    expect(page).toContain('data-fig="lace"');
  });

  it("допуск со ссылкой в скобках: без «( , )»", () => {
    const operation = op("solderConn", {}, { card: { name: "Пайка", steps: [{ number: "1", kind: "Контроль", text: "Проверить чашку.", tolerance: "чашка ≥ 75 % (ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2)" }], tooling: [] } });
    const [page] = sheets(etkStationDocumentHtml("Л", card([operation])));
    expect(page).toContain("чашка ≥ 75 %");
    expect(page.replace(/<[^>]+>/g, "")).not.toMatch(/\(\s*[,;]?\s*\)/);
  });
});
