// Печатная форма электронной ТК (SUPPLYMAP PortalApp.html etkPrintHtml_ / etkPrint_): титул с маршрутом и
// журналом ревизий, затем по листу на операцию — шапка документа, безопасность и разделы в порядке экрана ЭТК
// (1 Вход · 2 Оснастка · 3 Ход операции · 4 Типовые дефекты · 5 Эскиз · 6 Результат); подписи — один раз, на титуле. Через
// общий print.ts. Лист операции для стола (одна операция — один лист) — etkPrintStation.ts.
// Схема жгута (титул) и эскизы операций — SVG-строки из etkDraw.ts (порт etkDrawHarness_ / etkDraw*). Есть распиновка или
// таблица соединений — на титуле схема связей Э4, та же, что на экране ЭТК и в генераторе (etkLinkScheme.tsx).
import type { EtkRoute, EtkSetupUnit, ProjectTechcard, TechcardRevision } from "./api";
import { etkLinkScheme, etkLinkSchemeMarkup } from "./etkLinkScheme";
import { setupUnitLabel } from "./equipmentPool";
import { pinCoreColor, withCoreColors } from "./etkCoreColors";
import {
  ETK_CONNECTION_COLUMNS, ETK_TUBE_COLUMNS, etkDocumentConnectionRows, etkPhysicalConfig, etkTubePlacementRows, etkContactSpecs, etkDrawHarness, etkFigure, etkParams, type EtkParam,
  type EtkTopologyData,
} from "./etkDraw";
import { ETK_TOOLING_SECTIONS, etkLabelResult, etkMarkPhase, etkMarkRows, etkTimeRows, etkToleranceLines, parseDefects, solderMode, shrinkRequirementLines, toolingSections } from "./etkOperation";
import { figuresForDefect, stdFiguresPrintHtml, type StdFigureIndex } from "./stdFigures";
import { formatDateTime, formatNumber, unitLabel } from "./format";
import { etkCardSourceNote } from "./etkCardSource";
import { etkKitRows } from "./etkStationData";
import { etkFigBatch, etkFigContext } from "./etkFigContext";
import { etkTitle } from "./etkDocOps";
import { ARCHIVED_OPERATION_MARK, isArchivedOperation } from "./archivedRefs";
import { etkConnectorName, etkConnectorText } from "./etkEndpoint";
import { etkPartSource, etkPfGroups, etkPfNeed, etkPfOutput, etkRouteDiagram, etkRouteOf, etkSemiSource, formatTimeBasis, opNumber, type EtkPfRow } from "./etkRoute";
import { hasMarkSerial, markLabelList, markSerialTemplate, type MarkSerialRange } from "./markSerial";
import { minutesText, secondsText } from "./durationText";
import type { PrintBlock, PrintPage } from "./print";

type Row = Record<string, unknown>;

/** Подписи — один раз, на титуле комплекта (листы операций их не несут), сеткой 3×2 с фиксированными ячейками (подпись / расшифровка и дата), без переноса по словам. */
const SIGN_CELL = "________________\n(подпись / расшифровка)\nДата: ____________";
function signBlocks(): PrintBlock[] {
  return [
    ["Разработал", "Проверил", "Утвердил"],
    ["Задание выполнил", "Задание принял", "ОТК провёл"],
  ].map((columns) => ({ table: { columns, rows: [columns.map(() => SIGN_CELL)] } }));
}

function text(value: unknown): string {
  return value == null ? "" : String(value);
}

function rows(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : [];
}

function object(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

/** SUPPLYMAP etkUnwrap_ keeps the text; the safety heading stays in print (only the screen folds it). */
export function etkOperationTitle(operation: Row): string {
  return etkTitle(operation);
}

/** Обозначение документа: титул — «ТК.<проект>.<КБ>», лист операции — «ТК.<проект>.<КБ>.<NN>» (NN — номер операции в
 *  карте, две цифры). Внутренний код операции в обозначение не входит. */
export function etkDocumentDesignation(kit: Row, position?: number): string {
  return ["ТК", text(kit.project).replace(/\.$/, ""), text(kit.index || kit.item).trim(), position ? opNumber(position) : ""].filter(Boolean).join(".");
}

function head(kit: Row, revision: number, position?: number): PrintBlock[] {
  const project = text(kit.project);
  return [
    { table: { columns: ["ПРЕДПРИЯТИЕ", "ОБОЗНАЧЕНИЕ ДОКУМЕНТА", "РЕВИЗИЯ", "РМ"], rows: [[
      "ООО «ЗЭП «ФРАКСИС»", etkDocumentDesignation(kit, position), String(revision), "",
    ]] } },
    { table: { columns: ["НАИМЕНОВАНИЕ ИЗДЕЛИЯ (СБОРКИ ПО КД)", "КОД ИЗДЕЛИЯ", "НОМЕР ПРОЕКТА"], rows: [[
      text(kit.name), text(kit.index), project,
    ]] } },
  ];
}

/** Блок параметров операции — те же три колонки, что в шапке экрана: «Сторона А» | «Общие» | «Сторона В». */
function paramsTable(operation: Row): PrintBlock[] {
  const params = etkParams(operation);
  // Распиновка пайки и трубка усадки — как на экране: у своей стороны, когда она есть, иначе в «Общих».
  etkKitRows(operation).forEach((row) => {
    (params.sides.find((side) => side.end === row.end)?.items ?? params.common).unshift([row.what, row.value]);
  });
  const left = params.sides.find((side) => side.end === "A"), right = params.sides.find((side) => side.end === "B");
  const columns = [left && { title: "СТОРОНА А", items: left.items }, { title: "ОБЩИЕ", items: params.common },
    right && { title: "СТОРОНА В", items: right.items }].filter((column) => column && column.items.length) as Array<{ title: string; items: EtkParam[] }>;
  if (!columns.length) return [];
  const height = Math.max(...columns.map((column) => column.items.length));
  return [{ table: { columns: columns.map((column) => column.title), rows: Array.from({ length: height }, (_, row) =>
    columns.map((column) => {
      const item = column.items[row];
      if (!item) return "";
      // По сечениям — строкой на сечение под подписью.
      // Экранная пометка «(по умолчанию)» в печати — «(типовое)»: служебного слова люди не видят.
      const shown = (value: string) => value.replaceAll("(по умолчанию)", "(типовое)");
      // «Время» шапки — тем же читаемым временем, что и маршрут (на экране оно в секундах и дробных минутах).
      if (!item[2] && item[0] === "Время") {
        const times = object(operation.times);
        return `Время: ${secondsText(text(times.operation_seconds)) || "—"} ${text(times.each_label) || "на шт."} · подгот. ${secondsText(text(times.setup_seconds)) || "—"}`;
      }
      return item[2] ? [`${item[0]}:`, ...item[2].map(([sub, value]) => `${sub} — ${shown(value)}`)].join("\n") : `${item[0]}: ${shown(item[1])}`;
    })) } }];
}

/** Режим пайки строками таблицы оснастки: жало и температура обязательны (типовое значение в печати помечено словом «типовое»,
 *  а не служебной пометкой). */
function solderRows(operation: Row): string[][] {
  const mode = solderMode(operation);
  if (!mode) return [];
  const mark = (assumed: boolean) => assumed ? "типовое" : "";
  return [
    ["Режим пайки", "", `${mode.method === "bath" ? "Паяльник" : "Жало паяльника"}: ${mode.tip}`, "", mark(mode.tipAssumed), "", ""],
    ["Режим пайки", "", `${mode.method === "bath" ? "Температура ванны" : mode.method === "induction" ? "Нагрев" : "Температура жала"}: ${mode.temperature}${mode.tolerance ? ` (${mode.tolerance})` : ""}`, "", mark(mode.temperatureAssumed), "", ""],
  ];
}

export function operationKeyOf(operation: Row): string {
  return text(operation.operation_key) || `${text(operation.code).trim()}::${text(operation.connector).trim()}::${text(operation.side).trim()}`;
}

function sketchImg(url: string | undefined): string {
  return url ? `<img class="etk-sketch-print" src="${url.replaceAll("&", "&amp;").replaceAll('"', "&quot;")}" alt="Эскиз" style="max-width:100%;max-height:120mm;display:block;margin-top:4mm"/>` : "";
}

/** Распиновка по узлу схемы «артикул::сторона» — как harnessPins на экране. */
function harnessPinsOf(operations: Row[]): Record<string, Record<number, string>> {
  const out: Record<string, Record<number, string>> = {};
  operations.forEach((operation) => {
    const article = text(operation.connector_article).trim();
    const wires = rows(object(operation.fields).wires);
    if (!article) return;
    wires.forEach((wire) => (Array.isArray(wire.pins) ? wire.pins as number[] : []).forEach((pin) => {
      (out[`${article}::${text(operation.side)}`] ||= {})[pin] = pinCoreColor(wire, pin) || text(wire.art || wire.name);
    }));
  });
  return out;
}

/** Строки оснастки по разделам; Инструмент · Оборудование · Расходники есть всегда — пустой раздел строкой «нет»
 *  (erp-screens §6, как на экране). */
function toolNameAndInventory(tool: Row, unit?: EtkSetupUnit): [string, string] {
  const label = setupUnitLabel(text(tool.name), text(tool.inventory_number), unit);
  return label ? [label, ""] : [text(tool.name), text(tool.inventory_number)];
}

function toolingRows(items: Row[], unit?: EtkSetupUnit): string[][] {
  const order = toolingSections([...ETK_TOOLING_SECTIONS, ...items.map((tool) => text(tool.section))]);
  return order.flatMap((section) => {
    const tools = items.filter((tool) => text(tool.section) === section);
    if (!tools.length) return [[section, "", "нет", "", "", "", ""]];
    return tools.map((tool) => [
      text(tool.section), text(tool.number), ...toolNameAndInventory(tool, unit),
      [tool.program && tool.program !== "-" ? text(tool.program) : "", text(tool.parameters)].filter(Boolean).join(" · "),
      text(tool.norm), unitLabel(text(tool.unit)),
    ]);
  });
}

/** Норма времени строки «Расчётное время» (в карте — минуты строкой): читаемо, нет значения — «—». Не число — как есть. */
function timeNorm(value: unknown): string {
  const raw = text(value).trim();
  if (!raw) return "—";
  return Number.isNaN(Number(raw.replace(",", "."))) ? raw : minutesText(raw) || "—";
}

function pfQty(row: EtkPfRow): string {
  return row.norm ? `${row.norm} ${unitLabel(row.unit || "")}`.trim() : "";
}

/** Полуфабрикаты на титуле — компактной таблицей «ПФ · операции · вход · выход» (владелец 17.10: схема ПФ стала
 *  навигацией ЭТК, список ПФ слева убран). ПФ один или схемы нет — таблицы нет. */
function pfTable(route: EtkRoute | null, operations: Row[], batch: number): PrintBlock[] {
  if (!route || route.blocks.length < 2) return [];
  const groups = etkPfGroups(route, operations, batch);
  const inputs = new Map(etkRouteDiagram(route).columns.flatMap((column) => column.boxes).map((box) => [box.key, box.inputs]));
  const need = etkPfNeed(route, batch);
  return [{ heading: `Полуфабрикаты — количества и время на партию ЭТК ${batch} шт` }, { table: {
    columns: ["ПФ", "Операции", "Вход", "Выход"],
    rows: groups.map((group) => [
      [`ПФ ${group.label}${group.final ? " · изделие" : ""}`, group.name, formatTimeBasis(group.minutes, group.unknownOperations, { after: "на партию" })].filter(Boolean).join("\n"),
      group.ops.map((position) => `${opNumber(Number(operations[position - 1]?.position) || position)} ${operations[position - 1] ? etkOperationTitle(operations[position - 1]) : ""}`.trim()).join("\n"),
      [...(inputs.get(group.key) ?? []).map((input) => `ПФ ${input.label}: ${input.text}${input.times ? ` ${input.times}` : ""}`),
        ...group.components.map((row) => [row.art || row.name || "", pfQty(row)].filter(Boolean).join(" — "))].join("\n"),
      // Выход — все строки результата одной суммой (как на схеме), не первая строка с чужим количеством (techcards2:TC-08).
      (({ name, qty }) => [name, qty].filter(Boolean).join(" — "))(etkPfOutput(group, need.get(group.key) ?? 0)),
    ]),
  } }];
}

function table(columns: string[], body: string[][]): PrintBlock[] {
  return body.length ? [{ table: { columns, rows: body } }] : [];
}

/** Рисунки стандартов для печати ЭТК: список по строкам СТО и адрес ERP (ссылки в окне печати — абсолютные). */
export interface EtkPrintFigures { index: StdFigureIndex; base: string }

/** Под текстом «Типовых дефектов» — рисунки стандартов пунктов, у которых они есть (цеховая печать: ГОСТ и IPC). */
function defectFigures(defects: string, figures: EtkPrintFigures | null | undefined): PrintBlock[] {
  if (!figures) return [];
  return parseDefects(defects).groups.flatMap((group) => group.items)
    .map((item) => stdFiguresPrintHtml(item.name, figuresForDefect(figures.index, item.name), figures.base))
    .filter(Boolean).map((figure) => ({ figure }));
}

/** `sketches` — своя картинка эскиза по ключу операции (код::разъём::сторона), абсолютной ссылкой на файл в ERP.
 *  `serial` supplies the task's label numbers, expanded in both the operation and the separate label list;
 *  without a task, serial inscriptions retain their template and project quantity. */
/** Шапка печати: проект, КБ и название — из паспорта комплекта в документе, а где он пуст (у выданных карт `kit.project`
 *  бывает пустой строкой) — из самой карты: номер проекта в обозначении и в шапке не теряется. */
export function printKit(card: ProjectTechcard): Row {
  const kit = object(object(card.document).kit);
  return { ...kit, project: text(kit.project).trim() || card.project, index: text(kit.index).trim() || card.item_index, name: text(kit.name).trim() || card.product_name };
}

/** Время ревизии на листе и на экране: штамп, с которым она выпущена (сервер хранит его с 0271); нет — момент выпуска. */
export function revisionStamp(revision: { occurred_at: string; issued_local?: string | null } | undefined): string {
  return revision?.issued_local || revision?.occurred_at || "";
}

/** Время показанной ревизии карты: из журнала ревизий; журнал не открыт сотруднику или не загрузился — штамп на самой карте;
 *  записи в журнале нет вовсе — у ревизии 1 это время выдачи карты. Прежний сервер штампов не отдаёт — обновление карты.
 *  Одно правило для листа, печати и окна. */
export function currentRevisionStamp(card: Pick<ProjectTechcard, "revision" | "issued_local" | "revision_local" | "updated_at">,
  revisions: Array<{ revision: number; occurred_at: string; issued_local?: string | null }>): string {
  const number = card.revision || 1;
  return revisionStamp(revisions.find((item) => item.revision === number)) || card.revision_local
    || (number === 1 ? card.issued_local : "") || card.updated_at;
}

export function etkPrintPages(card: ProjectTechcard, revisions: TechcardRevision[], sketches: Record<string, string> = {},
  serial?: MarkSerialRange | null, figures?: EtkPrintFigures | null, units?: EtkSetupUnit[] | null,
  /** Коды операций в архиве (`codeKey`): «операция в архиве» в маршруте и на листе операции. */ archived: ReadonlySet<string> = new Set()): PrintPage[] {
  const archivedMark = (operation: Row) => (isArchivedOperation(operation, archived) ? ` (${ARCHIVED_OPERATION_MARK})` : "");
  const document = object(card.document);
  // Разъём операции — обозначением и артикулом; служебный перечень концов сборщика в печать не идёт.
  const connectorOf = (operation: Row) => (text(operation.connector_article).trim() ? etkConnectorName(document, operation) : etkConnectorText(operation));
  const kit = printKit(card);
  const revision = card.revision || 1;
  const operations = withCoreColors(rows(document.operations), document);
  const linkScheme = etkLinkScheme(card.document);
  const linkSvg = linkScheme ? etkLinkSchemeMarkup(linkScheme) : "";
  const physical = etkPhysicalConfig(document);
  // Схема связей перечисляет каждый провод в таблицах разъёмов — прежние схема жгута и таблица соединений её не повторяют.
  const harness = linkSvg || physical ? "" : etkDrawHarness(document.topology as EtkTopologyData | undefined, harnessPinsOf(operations), document);
  const connections = linkSvg && !physical ? [] : etkDocumentConnectionRows(document);
  const tubes = etkTubePlacementRows(document);
  const revisionDate = card.status === "Выдана" ? formatDateTime(currentRevisionStamp(card, revisions)) : "";
  const route = etkRouteOf(card.document);
  const batch = Number(String(object(document.kit).part_quantity ?? "").replace(",", ".")) || 1;
  const cover: PrintPage = {
    title: "Технологическая карта сборки",
    subtitle: `${text(kit.name)} · ${text(kit.project)} ${text(kit.index)} · ревизия ${revision}${revisionDate ? ` от ${revisionDate}` : ""}`,
    blocks: [
      ...head(kit, revision),
      // Полуфабрикаты — таблицей под шапкой, как боксы схемы ПФ на экране.
      ...pfTable(route, operations, batch),
      ...(linkSvg ? [{ heading: "Схема связей" }, { figure: linkSvg }] as PrintBlock[] : []),
      ...(harness ? [{ heading: "Схема жгута" }, { figure: harness }] as PrintBlock[] : []),
      ...(connections.length ? [{ heading: "Таблица соединений" }, { table: { columns: ETK_CONNECTION_COLUMNS, rows: connections } }] as PrintBlock[] : []),
      ...(tubes.length ? [{ heading: "Размещение трубок" }, { table: { columns: ETK_TUBE_COLUMNS, rows: tubes } }] as PrintBlock[] : []),
      { heading: "Маршрут" },
      { table: {
        columns: ["№", "Обозначение", "Операция", "Разъём / сторона", "Время операции", "Подготовка"],
        rows: operations.map((operation, index) => {
          const times = object(operation.times);
          return [
            text(operation.position || index + 1), etkDocumentDesignation(kit, Number(operation.position) || index + 1),
            etkOperationTitle(operation) + (operation.edited ? " (правлена)" : "") + archivedMark(operation), connectorOf(operation),
            secondsText(text(times.operation_seconds)) || "—", secondsText(text(times.setup_seconds)) || "—",
          ];
        }),
      } },
      ...(revisions.length ? [
        { heading: "Журнал ревизий" },
        { table: {
          columns: ["Рев.", "Дата", "Кто", "Изменение"],
          rows: revisions.map((item) => [
            String(item.revision), formatDateTime(revisionStamp(item)), item.actor_name, item.reason,
          ]),
        } },
      ] as PrintBlock[] : []),
      ...signBlocks(),
    ],
    sign: `Ревизия ${revision}`,
  };
  const pages = operations.map((operation, index): PrintPage => {
    const opCard = object(operation.card);
    const numbered = (items: Row[], pick: (item: Row) => string[]) => items.map((item, row) => [String(row + 1), ...pick(item)]);
    // Разделы — в порядке экрана ЭТК (erp-screens §6): Вход → Оснастка → Ход операции → Типовые дефекты → Эскиз →
    // Результат; номер считается по напечатанным разделам, как на экране.
    let shown = 0;
    const section = (title: string): PrintBlock => ({ heading: `${++shown}. ${title}` });
    const components = numbered(rows(operation.components), (item) => [
      text(item.art) + (item.kd ? ` (по КД: ${text(item.kd)}, аналог)` : ""),
      // Обжимаемый контакт: под наименованием — спецификация обжима своего конца (как на экране).
      [text(item.name), ...etkContactSpecs(object(operation.fields), item.art, operation)].filter(Boolean).join("\n"), text(item.grn),
      text(item.norm), "", unitLabel(text(item.unit)), etkPartSource(item),
    ]);
    // «Что взять»: полуфабрикат — то же название, что в «Результате» прошлой операции, и откуда его брать.
    const semiFrom = etkSemiSource(route, Number(operation.position) || index + 1);
    const semis = numbered(rows(operation.semis), (item) => [text(item.name), text(item.norm), "", unitLabel(text(item.unit)), semiFrom]);
    const markRows = etkMarkRows(operation) as Row[];
    const withLength = markRows.some((mark) => text(mark.length));
    const labels = serial ? markLabelsTable(markRows, serial) : null;
    const markColumns = ["№", "Что маркируем", "Надпись", "Материал", "Где", ...(withLength ? ["Длина, мм"] : []), "На изделие", "На партию"];
    const installMarks = etkMarkPhase(operation) === "install";
    const marks = labels?.rows ?? numbered(markRows, (mark) => [
      text(mark.target), hasMarkSerial(text(mark.text))
        ? `${markSerialTemplate(text(mark.text))} — номер по заданию${text(mark.batch) ? `, ${formatNumber(text(mark.batch))} шт.` : ""}` : text(mark.text),
      text(mark.material), text(mark.place), ...(withLength ? [text(mark.length)] : []), text(mark.qty), text(mark.batch),
    ]);
    // Допуска нет в данных («длина не задана») — со знаком внимания, как «нет данных» у высоты обжима.
    // Допуск — строка на значение («Сторона В: 2–3 мм», «± 10 °C»), как колонка допусков на экране.
    const steps = rows(opCard.steps).map((step) => {
      const tolerance = etkToleranceLines(step.tolerance).map((line) => (line.label ? `${line.label}: ${line.value}` : line.value)).join("\n");
      return [text(step.kind), text(step.number), text(step.text), /не задан/i.test(tolerance) ? `⚠ ${tolerance}` : tolerance];
    });
    const defects = text(opCard.defects);
    const figure = etkFigure(operation, etkFigBatch(document), etkFigContext(document, operation, etkFigBatch(document))) + sketchImg(sketches[operationKeyOf(operation)]);
    const labelResult = etkLabelResult(operation, serial);
    const result = numbered(labelResult ? [labelResult] : rows(operation.result), (item) => [text(item.name), text(item.norm), "", unitLabel(text(item.unit))]);
    const time = numbered(etkTimeRows(operation), (item) => [labelResult && rows(operation.result).some((row) => row.name === item.name) ? labelResult.name : text(item.name), timeNorm(item.norm), ""]);
    return {
      title: `Операция ${text(operation.position || index + 1)}. ${etkOperationTitle(operation)}${connectorOf(operation) ? ` — ${connectorOf(operation)}` : ""}${archivedMark(operation)}`,
      subtitle: etkCardSourceNote({ card_source: text(operation.card_source), card_changed_at: text(operation.card_changed_at) }),
      blocks: [
        ...head(kit, revision, Number(operation.position) || index + 1),
        ...paramsTable(operation),
        { text: text(opCard.safety) },
        section("Вход"),
        ...table(["№", "Что взять: полуфабрикат", "Сколько", "Факт", "Ед.", "Откуда"], semis),
        ...table(["№", "Что взять: комплектующие, артикул", "Наименование", "ГРН", "Сколько", "Факт", "Ед.", "Откуда"], components),
        ...(components.length || semis.length || installMarks ? [] : [{ text: "Комплектующих и полуфабрикатов на входе нет." }]),
        ...(installMarks && marks.length ? [{ text: "Места установки меток" },
          ...table(labels?.columns ?? markColumns, marks)] : []),
        section("Оснастка: инструмент, оборудование, расходники"),
        ...table(["Раздел", "№", "Наименование", "Инв. №", "№ прог. / параметры", "Норма", "Ед."],
          [...solderRows(operation), ...shrinkRequirementLines(operation).map((item) =>
            ["Температурный режим", "", `${item.material}. ${item.text}${item.sourceUrl ? ` · Источник: ${item.sourceUrl}` : ""}`, "", "", "", ""]),
            ...toolingRows(rows(opCard.tooling), units?.find((unit) => unit.etk_position === Number(operation.position || index + 1)))]),
        ...(steps.length ? [
          section("Ход операции"),
          ...table(["Тип", "№", "Описание операции, материалов и оснастки", "Допуск"], steps),
        ] : []),
        ...(defects ? [section("Типовые дефекты"), { text: defects }, ...defectFigures(defects, figures)] : []),
        ...(figure ? [section("Эскиз"), { figure }] : []),
        ...(result.length || time.length || (marks.length && !installMarks) ? [
          section("Результат"),
          ...table(["№", text(operation.result_label) || "Результат", "Норма", "Факт / брак", "Ед."], result),
          ...(installMarks ? [] : [
            ...(labelResult ? [{ text: "Что напечатано" }] : []),
            ...table(labels?.columns ?? markColumns, marks),
            ...(labelResult ? [{ text: `Итого: ${labelResult.summary}` }] : []),
          ]),
          ...table(["№", "Расчётное время", "Норма", "Факт"], time),
        ] : []),
      ],
      sign: `Ревизия ${revision}`,
    };
  });
  const labels = serial ? etkMarkLabelsPage(card, serial) : null;
  return labels ? [cover, ...pages, labels] : [cover, ...pages];
}

/** Метки с «№ изделия» во всех операциях ЭТК, по порядку. */
export function etkSerialMarks(document: unknown): Row[] {
  return rows(object(document).operations).flatMap((operation) => rows(object(operation.fields).marks))
    .filter((mark) => hasMarkSerial(text(mark.text)));
}

function markLabelsTable(marks: Row[], serial: MarkSerialRange) {
  const labels = markLabelList(marks, serial);
  if (!labels.length) return null;
  const withLength = labels.some((label) => label.length);
  return {
    columns: ["№", "Текст", "Где", "Материал", ...(withLength ? ["Длина, мм"] : []), "Кол-во"],
    rows: labels.map((label, index) => [String(index + 1), label.text, label.place, label.material,
      ...(withLength ? [label.length] : []), `× ${formatNumber(label.quantity)}`]),
  };
}

/** One row per numbered inscription, then fixed inscriptions with their task quantities. */
export function etkMarkLabelsPage(card: ProjectTechcard, serial: MarkSerialRange): PrintPage | null {
  const marks = rows(object(card.document).operations).flatMap((operation) => rows(object(operation.fields).marks));
  const table = markLabelsTable(marks, serial);
  if (!table) return null;
  const kit = printKit(card);
  return {
    title: "Надписи меток по КД",
    subtitle: [text(kit.name), `${text(kit.project)} ${text(kit.index)}`.trim(), serial.task ? `задание ${serial.task}` : "",
      `изделия № ${serial.first}–${serial.last}`].filter(Boolean).join(" · "),
    blocks: [{ table }],
    sign: "Напечатал: ____________ / ________ Дата: ______    Проверил: ____________ / ________ Дата: ______",
  };
}
