// «Лист операции»: печать одной операции ЭТК на A4 для стола — рисунок, числа этого изделия, присоединения, короткие шаги,
// проверки «что · чем · норма», «Сдать», оснастка и режим пайки. Строится из тех же модели (etkSheetModel.ts) и помощников
// (etkStationData.ts), что и экран «У станка»: правил здесь нет, только вёрстка. Без подписей (они один раз на титуле
// комплекта — etkPrint.ts), без длинного текста по СТО и таблицы дефектов (они в комплекте ТД). Цех печатает на
// монохромном лазерном принтере: цвет проводов — словом рядом с образцом, измеряемые нормы — жирным и рамкой, шрифт не
// светлее 55 % чёрного.
import type { ProjectTechcard, TechcardRevision } from "./api";
import { ARCHIVED_OPERATION_MARK, isArchivedOperation } from "./archivedRefs";
import { coreBackground } from "./CableCoreColors";
import { etkFigure } from "./etkDraw";
import { etkGroupColumns, etkGroupEnds, etkGroupTitleTail } from "./etkFigOps";
import { etkConnectorName } from "./etkEndpoint";
import { etkConfigOp } from "./etkPfArt";
import { etkFigBatch, etkFigContext } from "./etkFigContext";
import { withCoreColors } from "./etkCoreColors";
import { etkDocumentDesignation, operationKeyOf, printKit, currentRevisionStamp } from "./etkPrint";
import { etkHandoff, etkOpLabel, etkSheetCheckRows, etkShortSteps } from "./etkSheetModel";
import {
  ETK_GAP, equipmentLine, etkCheckNorm, etkOperationPf, etkPinLinkInfo, etkSolderLayoutNote, etkStationPins, etkPinsHaveNets, etkPinsSameCore, ETK_SAME_CORE_NOTE, etkSolderParts, etkStationNumbers, etkStationTime, etkStepTolerance,
  list, obj, str, takeLine, type NumberRow, type Row, type ValueKind,
} from "./etkStationData";
import { withStripFacts } from "./etkStripTolerance";
import { formatDateTime, formatDay } from "./format";
import { shopToday } from "./serverTime";
import { openPrintHtml } from "./print";

export type EtkStationPrintOptions = {
  revisions?: TechcardRevision[];
  /** Своя картинка технолога по ключу операции — абсолютной ссылкой на файл в ERP. */
  sketches?: Record<string, string>;
  /** Эскиз ПФ готовой разметкой (SVG/HTML) — рисунок операции, у которой своего нет (ветвь, жгут, сросток). */
  pfArt?: (position: number) => string;
  /** Только эти номера операций (позиции в карте); нет — все. */
  positions?: number[];
  /** Коды операций в архиве (`codeKey`): лист такой операции говорит «операция в архиве». */
  archived?: ReadonlySet<string>;
};

function esc(value: unknown): string {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

const GAP = `<b class="gap">${ETK_GAP}</b>`;

function valueHtml(value: string, kind: ValueKind): string {
  if (kind === "gap") return GAP;
  return `${esc(value)}${kind === "typical" ? ` <span class="typ">(типовое)</span>` : ""}`;
}

function numbersHtml(operation: Row, document: Row): string {
  const { rows, matrix } = etkStationNumbers(withStripFacts(operation, document));
  if (!rows.length && !matrix) return "";
  const placed = rows.some((row) => row.where);
  const line = (row: NumberRow) => `<tr><th scope="row">${esc(row.what)}</th>${placed ? `<td>${esc(row.where)}</td>` : ""}<td class="v">${valueHtml(row.value, row.kind)}</td></tr>`;
  const table = rows.length ? `<table class="t nums${placed ? " placed" : ""}"><thead><tr><th>Что</th>${placed ? "<th>Где</th>" : ""}<th>Значение</th></tr></thead><tbody>${rows.map(line).join("")}</tbody></table>` : "";
  const grid = matrix ? `<table class="t"><thead><tr><th>Провод</th>${matrix.columns.map((column) => `<th class="n">${esc(column)}</th>`).join("")}</tr></thead><tbody>${
    matrix.rows.map((row) => `<tr><th scope="row">${esc(row.name)}</th>${row.values.map((value) => `<td class="n v">${valueHtml(value.value, value.kind)}</td>`).join("")}</tr>`).join("")}</tbody></table>` : "";
  return `<section class="box"><h2>Числа этого изделия</h2>${table}${grid}</section>`;
}

function pinsHtml(operation: Row, document: Row): string {
  const pins = etkStationPins(operation);
  if (!pins.length) return "";
  // Как на экране (EtkStationTop): без таблицы соединений — рёбра схемы; лист на бумаге не беднее экрана.
  const info = etkPinLinkInfo(document, operation, { topology: true });
  const links = pins.map(info.link);
  const anyLink = links.some(Boolean);
  const connector = etkConnectorName(document, operation);
  const title = `Присоединения${connector ? ` ${esc(connector)}` : ""}`;
  const note = etkSolderLayoutNote(operation);
  const lead = (note ? `<p class="same">${esc(note)}</p>` : "")
    + (info.ambiguous && anyLink ? `<p class="same"><b>Разъём операции не определён: показаны концы всех разъёмов ${esc(str(operation.connector_article).trim())} — сверить с чертежом</b></p>` : "");
  const anyNet = etkPinsHaveNets(pins), same = etkPinsSameCore(pins);
  const columns = 3 + (anyLink ? 1 : 0) + (anyNet ? 1 : 0);
  const rows = pins.map((pin, index) => {
    if (pin.empty) return `<tr class="empty"><td class="n"><b>${esc(pin.label ?? pin.pin)}</b></td><td colspan="${columns}">${esc(pin.wire)}</td></tr>`;
    const background = pin.color ? coreBackground(pin.color) : null;
    return `<tr><td class="n"><b>${esc(pin.pin)}</b></td><td>${background ? `<span class="sw" style="background:${esc(background)}"></span>` : ""}${esc(pin.color)}</td>` +
      `${anyNet ? `<td><b>${esc(pin.net ?? "")}</b></td>` : ""}<td>${esc(pin.wire)}</td><td class="n">${esc(pin.section)}</td>${anyLink ? `<td>${esc(links[index]).replace(/\n/g, "<br>")}</td>` : ""}</tr>`;
  }).join("");
  return `<section class="box"><h2>${title}</h2>${lead}<table class="t"><thead><tr><th class="n">Гнездо</th><th>Цвет</th>${anyNet ? "<th>Цепь</th>" : ""}<th>Провод</th><th class="n">Сеч., мм²</th>${anyLink ? "<th>Откуда → куда</th>" : ""}</tr></thead><tbody>${rows}</tbody></table>${same ? `<p class="same">${ETK_SAME_CORE_NOTE}</p>` : ""}</section>`;
}

/** Операция «× N»: обозначение → провод → контакт, столбцами (строки одного обозначения не разрываются). */
function groupHtml(operation: Row): string {
  const rows = etkGroupEnds(operation);
  if (!rows.length) return "";
  const ends = new Set(rows.map((row) => row.label)).size;
  const cell = (value: string) => (value ? esc(value) : GAP);
  const anyOther = rows.some((row) => row.other);
  const tables = etkGroupColumns(rows).map((column) => `<table class="t grp"><thead><tr><th>Обозн.</th><th>Провод</th><th class="n">Конт.</th>${anyOther ? "<th>Другой конец</th>" : ""}</tr></thead><tbody>${
    column.map((block) => block.rows.map((row, i) => `<tr>${i ? "" : `<td class="v" rowspan="${block.rows.length}">${cell(block.label)}</td>`}<td>${cell(row.wire)}</td><td class="n v">${cell(row.pin)}</td>${anyOther ? `<td class="v">${cell(row.other)}</td>` : ""}</tr>`).join("")).join("")}</tbody></table>`).join("");
  return `<section class="box"><h2>Концы операции × ${ends} · ${etkGroupTitleTail(rows.length)}</h2><div class="grpcols">${tables}</div></section>`;
}

function stepsHtml(operation: Row, document: Row): string {
  const short = etkShortSteps(operation, etkConfigOp(document)(operation));
  if (!short.steps.length) return "";
  const items = short.steps.map((step) => {
    const split = !short.composed && step.tolerance ? etkStepTolerance(step.tolerance) : null;
    const tolerance = split ? ` <span class="tol">${split.tolerance ? `<b>${esc(split.tolerance)}</b>` : ""}${split.tolerance && split.bench ? " · " : ""}${esc(split.bench)}</span>` : "";
    return `<li>${esc(step.text)}${tolerance}</li>`;
  }).join("");
  return `<section class="box"><h2>Как делать</h2><ol class="steps">${items}</ol></section>`;
}

function checksHtml(operation: Row, document: Row): string {
  // Те же строки, что на экране «У станка» (etkSheetCheckRows): своих правил у печати нет, только вёрстка.
  const rows = etkSheetCheckRows(withStripFacts(operation, document), undefined, etkConfigOp(document)(operation));
  if (!rows.length) return "";
  const body = rows.map((row) => {
    const norm = etkCheckNorm(row);
    const cell = norm.gap ? GAP : [esc(norm.text), ...(row.gaps ?? []).map((name) => `${esc(name)} — ${GAP}`), row.also ? `<small>${esc(row.also)}</small>` : ""].filter(Boolean).join("; ");
    return `<tr class="${row.measured ? "m" : ""}"><th scope="row">${row.measured ? `<span class="ctl">Контроль</span> ` : ""}${esc(row.what)}${row.number.includes(",") ? ` <small>шаги ${esc(row.number)}</small>` : ""}${row.rest ? ` <small>${esc(row.rest)}</small>` : ""}${row.kind && !row.measured ? ` <small>${esc(row.kind)}</small>` : ""}</th>` +
      `<td>${esc(row.tool)}</td><td class="${row.measured ? "norm" : ""}">${cell}</td></tr>`;
  }).join("");
  return `<section class="box"><h2>Проверить</h2><table class="t checks"><thead><tr><th>Что проверить</th><th>Чем</th><th>Норма</th></tr></thead><tbody>${body}</tbody></table></section>`;
}

function toolingHtml(operation: Row): string {
  const lines: string[] = [];
  const equipment = equipmentLine(operation);
  if (equipment.length) {
    lines.push(`<p><b>Оборудование:</b> ${equipment.map((item) => `${esc(item.name)}${item.inventory ? ` (${esc(item.inventory)})` : ""}${item.gap ? ` — ${GAP}` : ""}`).join(" · ")}</p>`);
  }
  const take = takeLine(operation, Infinity);
  if (take) lines.push(`<p><b>Взять:</b> ${esc(take)}</p>`);
  const solder = etkSolderParts(operation);
  if (solder) {
    const parts = solder.parts.map((part) => `${esc(part.label)}: <b>${esc(part.value)}</b>${part.typical ? ` <span class="typ">(типовое)</span>` : ""}`);
    lines.push(`<p><b>${solder.bath ? "Лужение погружением в ванну" : "Пайка"}:</b> ${parts.join(" · ")}</p>`);
  }
  return lines.length ? `<section class="tools">${lines.join("")}</section>` : "";
}

function sketchHtml(url: string | undefined): string {
  return url ? `<img class="sketch" src="${esc(url)}" alt="Эскиз"/>` : "";
}

const CSS = `
  @page { size: A4 portrait; margin: 10mm 11mm; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: Arial, Helvetica, sans-serif; font-size: 10pt; line-height: 1.3; color: #000; }
  .op { break-after: page; page-break-after: always; }
  .op:last-child { break-after: auto; page-break-after: auto; }
  table.frame { width: 100%; border-collapse: collapse; }
  table.frame > thead > tr > td, table.frame > tbody > tr > td { border: 0; padding: 0; }
  .run { display: flex; justify-content: space-between; gap: 8mm; border-bottom: 1.2pt solid #000; padding-bottom: 1.2mm; margin-bottom: 1.2mm; font-size: 9pt; }
  .run b { font-size: 10pt; }
  .foot { display: flex; justify-content: space-between; gap: 8mm; border-top: 1pt solid #000; padding-top: 1.2mm; margin-top: 2mm; font-size: 8.5pt; }
  h1 { font-size: 17pt; margin: 0 0 1mm; line-height: 1.2; }
  .meta { margin: 0 0 3mm; font-size: 10pt; display: flex; flex-wrap: wrap; gap: 0 5mm; }
  h2 { font-size: 11pt; margin: 0 0 1.2mm; }
  .box { margin: 0 0 3.5mm; }
  .box h2 { break-after: avoid; page-break-after: avoid; }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 0 5mm; align-items: start; }
  .pair.one { grid-template-columns: 1fr; }
  .fig { margin: 0 0 3.5mm; border: 0.75pt solid #000; padding: 1.5mm; text-align: center; break-inside: avoid; page-break-inside: avoid; }
  .fig svg { width: 100%; height: auto; max-height: 100mm; }
  .fig .sketch { max-width: 100%; max-height: 90mm; }
  table.t { width: 100%; border-collapse: collapse; font-size: 9pt; }
  table.t th, table.t td { border: 0.75pt solid #000; padding: 0.7mm 1.6mm; text-align: left; vertical-align: top; }
  table.t thead th { background: #e4e4e4; font-weight: 700; }
  table.t tbody th { font-weight: 400; }
  table.t + table.t { margin-top: 2mm; }
  .grpcols { display: grid; grid-template-columns: repeat(auto-fit, minmax(55mm, 1fr)); gap: 0 4mm; align-items: start; }
  .grpcols table.t + table.t { margin-top: 0; }
  table.grp td.v, table.grp td.n { white-space: nowrap; }
  tr { break-inside: avoid; page-break-inside: avoid; }
  .n { text-align: right !important; font-variant-numeric: tabular-nums; }
  .v { font-weight: 700; }
  .sw { display: inline-block; width: 3.2mm; height: 3.2mm; border: 0.75pt solid #000; margin-right: 1.5mm; vertical-align: -0.5mm; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .gap { font-weight: 700; font-style: italic; border-bottom: 1pt dashed #000; }
  tr.empty td:not(.n) { font-style: italic; color: #333; }
  .same { margin: 1.5mm 0 0; font-size: 8.5pt; color: #555; }
  .typ { font-weight: 400; font-style: italic; font-size: 8.5pt; }
  ol.steps { margin: 0; padding-left: 6mm; font-size: 10.5pt; }
  ol.steps li { margin: 0 0 1mm; break-inside: avoid; page-break-inside: avoid; }
  .tol { font-size: 9pt; }
  tr.m th { font-weight: 700; }
  td.norm { font-weight: 700; box-shadow: inset 0 0 0 1.6pt #000; }
  table.nums th:nth-child(1) { width: 34%; }
  table.nums.placed th:nth-child(2) { width: 14%; }
  table.checks th:nth-child(1) { width: 46%; }
  table.checks th:nth-child(2) { width: 28%; }
  .ctl { display: inline-block; border: 0.75pt solid #000; font-size: 8pt; font-weight: 700; padding: 0 1mm; margin-right: 1mm; text-transform: uppercase; }
  small { font-size: 8pt; color: #333; }
  .hand { border: 1.6pt solid #000; padding: 2mm 3mm; margin: 0 0 3.5mm; font-size: 11pt; break-inside: avoid; page-break-inside: avoid; }
  .tools { margin: 0 0 3.5mm; break-inside: avoid; page-break-inside: avoid; }
  .tools p { margin: 0 0 1mm; }
`;

/** Лист одной операции: шапка (повторяется сверху на каждой странице — thead), название, рисунок, числа, присоединения,
 *  шаги, проверки, «Сдать», оснастка. */
function sheetHtml(card: ProjectTechcard, operation: Row, operations: Row[], index: number, options: EtkStationPrintOptions, printedOn: string): string {
  const document = obj(card.document);
  const kit = printKit(card);
  const number = Math.round(Number(operation.position) || index + 1);
  const revision = card.revision || 1;
  const date = card.status === "Выдана" ? formatDateTime(currentRevisionStamp(card, options.revisions ?? [])) : "";
  const batch = str(kit.part_quantity).trim();
  const label = etkOpLabel(operation, operations, obj(document.build_config));
  const time = etkStationTime(operation);
  const pf = etkOperationPf(document, operation, number);
  const figure = etkFigure(operation, etkFigBatch(document), etkFigContext(document, operation, etkFigBatch(document))) || options.pfArt?.(number) || "";
  const own = sketchHtml(options.sketches?.[operationKeyOf(operation)]);
  const handoff = etkHandoff(operation, document);
  const numbers = numbersHtml(operation, document), pins = pinsHtml(operation, document);
  // Шапка и подвал — как в макете TC-MOCK 06: «Лист операции · ЭТК проект КБ «изделие» · ред.» слева, «ПФ · тираж» справа;
  // внизу обозначение документа, куда смотреть за полным текстом, дата печати.
  const product = str(kit.name).trim(), project = [str(kit.project).trim(), str(kit.index).trim()].filter(Boolean).join(" ");
  const run = `<div class="run"><span><b>Лист операции</b> · ЭТК ${esc(project)}${product ? ` «${esc(product)}»` : ""} · ред. ${esc(revision)}</span>` +
    `<span>${esc([pf, batch ? `тираж ${batch} шт` : ""].filter(Boolean).join(" · "))}</span></div>`;
  const foot = `<div class="foot"><span>${esc(etkDocumentDesignation(kit, number))} · полный текст по СТО, дефекты и ссылки на нормы — в комплекте ТД</span>` +
    `<span>${date ? `ред. ${esc(revision)} от ${esc(date)} · ` : ""}напечатано ${esc(printedOn)}</span></div>`;
  const body = `<h1>${number}. ${esc(label)}</h1>` +
    `<p class="meta"><span>операция ${number} из ${operations.length}</span>${options.archived && isArchivedOperation(operation, options.archived) ? `<b>${ARCHIVED_OPERATION_MARK}</b>` : ""}${pf ? `<span>${esc(pf)}</span>` : ""}${time.missing ? `<span>время: ${GAP}</span>` : `<b>${esc(time.text)}</b>`}</p>` +
    (figure || own ? `<div class="fig">${figure}${own}</div>` : "") +
    (numbers || pins ? `<div class="pair${numbers && pins ? "" : " one"}">${numbers}${pins}</div>` : "") +
    groupHtml(operation) +
    stepsHtml(operation, document) + checksHtml(operation, document) +
    (handoff ? `<p class="hand"><b>Сдать:</b> ${esc(handoff.text.replace(/^Сдать:\s*/, ""))}</p>` : "") +
    toolingHtml(operation);
  return `<section class="op"><table class="frame"><thead><tr><td>${run}</td></tr></thead><tbody><tr><td>${body}</td></tr></tbody><tfoot><tr><td>${foot}</td></tr></tfoot></table></section>`;
}

/** Все листы операций (или выбранные) одной HTML-строкой: страница на операцию, длинная — на вторую с той же шапкой. */
export function etkStationDocumentHtml(title: string, card: ProjectTechcard, options: EtkStationPrintOptions = {}): string {
  const document = obj(card.document);
  const operations = withCoreColors(list(document.operations), document);
  const printedOn = formatDay(shopToday());
  const body = operations.map((operation, index) => ({ operation, index }))
    .filter(({ operation, index }) => !options.positions || options.positions.includes(Math.round(Number(operation.position) || index + 1)))
    .map(({ operation, index }) => sheetHtml(card, operation, operations, index, options, printedOn)).join("");
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>${CSS}</style></head><body>${body}</body></html>`;
}

/** В диалог печати браузера (тот же iframe, что у «Печать / PDF»). */
export function printStationSheets(title: string, card: ProjectTechcard, options: EtkStationPrintOptions = {}): void {
  openPrintHtml(etkStationDocumentHtml(title, card, options));
}
