import { createContext, Fragment, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { TcGenerator } from "./TcGenerator";
import {
  ApiError,
  kitsetsApi,
  productionApi,
  techcardsApi,
  type KitsetBom,
  type OperationRecordEdit,
  type OperationSketch,
  type ProductionTask,
  type Principal,
  type EtkRoute,
  type ProjectTechcard,
  type TechcardRevision,
  failureText,
  type EtkSetupUnit,
  type TaskMachineAction,
  type TaskMachineActions,
} from "./api";
import { DataTable } from "./DataTable";
import { ETK_CONNECTION_COLUMNS, ETK_TUBE_COLUMNS, ETK_NOT_SET, etkDocumentConnectionRows, etkPhysicalConfig, etkTubePlacementRows, etkContactSpecs, etkDrawHarness, etkDrawTubeCut, etkFigure, etkParams, type EtkParam, type EtkParams, type EtkTopologyData } from "./etkDraw";
import { poolSetupParts, setupUnitLabel } from "./equipmentPool";
import { currentRevisionStamp, etkMarkLabelsPage, etkPrintPages, operationKeyOf, revisionStamp } from "./etkPrint";
import { ARCHIVED_OPERATION_MARK, isArchivedOperation } from "./archivedRefs";
import { hasMarkSerial, markLabelList, markSerialTemplate, type MarkSerialRange } from "./markSerial";
import { etkPartSource, etkPfGroups, etkRouteDiagram, etkRouteOf, etkSemiSource, etkSourceLines, formatDuration, pfSourceText, type EtkPfGroup } from "./etkRoute";
import { etkConfigOp, etkPfArt, etkPfOpsShown, type PfArt } from "./etkPfArt";
import { etkDocOperations, etkOpNote, etkPfPinRows, etkTitle, harnessPins, navSub, opCode, reviewNoteText } from "./etkDocOps";
import { etkEditedAt, etkOperationTitle } from "./etkOpHead";
import { pfPending } from "./pfPropose";
import { EtkRouteDiagram } from "./EtkRouteDiagram";
import { PfWorkerStrip } from "./PfWorkerStrip";
import { defectGroupCode, defectOperationCode } from "./etkDefectArt";
import { DefectPicture, useStdFigures } from "./EtkStdFigure";
import { ETK_GAP, applicatorLines, equipmentLine, etkSolderParts } from "./etkStationData";
import { ETK_TOOLING_SECTIONS, etkLabelResult, etkMarkPhase, etkMarkRows, etkTimeRows, etkToleranceLines, etkToleranceParts, parseDefects, solderMode, shrinkRequirementLines, toolingSections, type SolderMode } from "./etkOperation";
import { countLabel, formatDateTime, formatDay, formatNumber, formatQty } from "./format";
import { openPrintDocument } from "./print";
import { printStationSheets } from "./etkPrintStation";
import { createPortal } from "react-dom";
import { renderToStaticMarkup } from "react-dom/server";
import { useCanPrint } from "./rights";
import { MarkingPrintWindow } from "./MarkingPrintWindow";
import { markingTaskSource } from "./markingApi";
import { etkFigBatch, etkFigContext } from "./etkFigContext";
import { SAFETY_HEAD, TcCardEditForm, type EditContext } from "./TcCardEditForm";
import { canSee, hasFullAccess } from "./navigation";
import { EtkFold, EtkFoldScope, useEtkFold } from "./etkFold";
import { EtkHarnessE4, wireMapModel } from "./EtkHarnessE4";
import { etkLinkScheme, EtkLinkSchemeView, type EtkLinkScheme } from "./etkLinkScheme";
import { changesByOperation, revisionAccepted, revisionActor, revisionChanges, revisionSummary } from "./etkRevisions";
import { acceptedFromDocument, checkId, issueStopText, openDocumentWarnings, splitFormWarnings, withEtkWording, type AcceptedEntry } from "./tcGenCheck";
import { IssueWarningsWindow } from "./GenCheck";
import { PageWindow } from "./PageWindow";
import { TdIssuesPanel } from "./TdIssuesPanel";
import { EtkHeadMenu, EtkPrintMenu, EtkModeSwitch, EtkSheetFooter, EtkSheetHead, EtkSheetRoot, EtkTabs, EtkToc, etkPanelProps, etkTocGroups, type EtkSheetTab, type EtkTabSpec } from "./EtkSheetShell";
import { EtkSheetModeProvider, useEtkSheetMode } from "./etkSheetMode";
import { EtkOperationStation, EtkStationTop, SolderLine, type EtkStationSlots } from "./EtkOperationStation";
import { etkConnectorShown, etkEndLetter } from "./etkEndLetter";
import { etkIsMeasured, etkOpShortLabels, etkSplitTolerance } from "./etkSheetModel";
import { EtkFigureZoom } from "./EtkFigureZoom";
import { CableArt } from "./RouteCanvas";
import { EtkPfSchemeHost } from "./EtkPfSchemeHost";
import { activeTasks, pfProgress, pfProgressSummary } from "./pfProgress";
import type { PfBlockProgress } from "./PfScheme";
import "./pfProgress.css";
import { pfNumbers } from "./pfNumbering";
import "./etkEdit.css";
import "./EtkOperationFull.css";
import { coreBackground } from "./CableCoreColors";
import { ETK_TO_TEMPLATE_CONFIRM, etkCardSourceNote } from "./etkCardSource";
import { EtkChangesTable, EtkReturnToTemplate } from "./EtkReturnToTemplate";

/* Электронная ТК сборки проекта и её генератор — вкладки «Генератор» и «ТК КБn» карточки проекта (SUPPLYMAP
   PortalApp kitCardRender_ → mountGen_ / renderTc_ → renderEtk_). */
type EtkRow = { name?: string; art?: string; kd?: string; grn?: string; kit_request?: string; norm?: string; unit?: string; source?: string };
type EtkStep = { number?: string; kind?: string; text?: string; tolerance?: string };
type Housing = {
  title: string; art: string; rows: number; cols: number; n: number; color: string;
  conf: string; note?: string; grid: number[][]; round?: Array<{ pin: number; x: number; y: number }> | null;
};
type EtkWireField = { name?: string; art?: string; pins?: number[] };
/** Метка по КД (etk_builder `_mark_rows`): что, надпись, материал, где, на изделие и на партию. */
type EtkMark = { target?: string; text?: string; material?: string; place?: string; qty?: string; batch?: string; length?: string };
type EtkTool = {
  section?: string; number?: string; name?: string; inventory_number?: string; program?: string;
  parameters?: string; norm?: string; unit?: string;
  /** Только для показа: чего в карте нет у этой строки («нет в карте» у аппликатора). */ missing?: string;
};
type EtkOperation = {
  position?: number;
  type?: string;
  code?: string;
  side?: string;
  title?: string;
  connector?: string;
  connector_article?: string;
  edited?: { at?: string; by?: string };
  /** Откуда карточка (backend etk_live): шаблон из базы, правка в этой ТК, копия на момент сборки. */
  card_source?: string;
  card_changed_at?: string;
  card?: null | { name?: string; safety?: string; defects?: string; steps?: EtkStep[]; tooling?: EtkTool[] };
  components?: EtkRow[];
  semis?: EtkRow[];
  result?: EtkRow[];
  time?: EtkRow[];
  fields?: { wires?: EtkWireField[]; marks?: EtkMark[] };
  housing?: Housing;
};
type EtkTopology = {
  nodes?: Array<{ id: string; conn: string; side?: string; kind?: string; housing?: Housing }>;
  edges?: Array<{ from: string; to: string; wires: string[]; count: number; length: number }>;
};

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

/** Операции документа с цветами жил (etkDocOps). */
function operations(document: ProjectTechcard["document"]): EtkOperation[] {
  return etkDocOperations<EtkOperation>(document);
}

function warnings(document: ProjectTechcard["document"]): string[] {
  const value = document?.warnings;
  return Array.isArray(value) ? value.map(String) : [];
}

/** Блок «Предупреждения сборки» (владелец 11.12): плашка «Есть непринятые предупреждения» уже перечисляет непринятые, поэтому
 *  при ней в блоке — только принятые, с причиной; без плашки (черновик, задание) — все предупреждения как есть. */
export function etkBuildWarnings(document: ProjectTechcard["document"], bannerShown: boolean): string[] {
  const all = warnings(document);
  if (!bannerShown) return all;
  const { accepted } = acceptedFromDocument(document);
  return all.filter((text) => accepted[checkId(text)]).map((text) => `${text} — принято: ${accepted[checkId(text)]}`);
}

/** Строка о ревизии в шапке листа: дата ТЕКУЩЕЙ ревизии (`currentRevisionStamp`) и первый выпуск. */
export function etkRevisionLine(card: Pick<ProjectTechcard, "revision" | "issued_at" | "issued_local" | "revision_local" | "updated_at">, revisions: Array<{ revision: number; occurred_at: string; issued_local?: string | null }>, format: (value: string | null | undefined) => string): string {
  const own = currentRevisionStamp(card, revisions);
  const at = own ? ` от ${format(own)}` : "";
  const issued = card.issued_local || card.issued_at;
  const first = issued && card.revision > 1 ? ` · первый выпуск ${formatDay(issued)}` : issued && !own ? ` · выдана ${format(issued)}` : "";
  return `ревизия ${card.revision}${at}${first}`;
}

function topology(document: ProjectTechcard["document"]): EtkTopology | null {
  const value = document?.topology;
  return value && typeof value === "object" ? value as EtkTopology : null;
}

/** Свой размер рисунка (viewBox) — для правила `.etk-harness` в styles.css: по нему рисунок вписан в блок. */
function figureSize(svg: string): CSSProperties | undefined {
  const [, width, height] = /viewBox="\S+ \S+ (\S+) (\S+)"/.exec(svg)?.map(Number) ?? [];
  return width > 0 && height > 0 ? { "--fig-w": `${width}px`, "--fig-ratio": String(Math.round(width / height * 1000) / 1000) } as CSSProperties : undefined;
}

/** Схема жгута один раз, компактной SVG-картинкой, как в SUPPLYMAP (etkDrawHarness_): разъёмы, пучок жил, число
    проводов и длина. Раскладку контактов показывает только операция монтажа, где она нужна. Под схемой — таблица
    соединений провод за проводом, когда распиновка задана на обоих концах (перекрёст виден по номерам контактов).
    Свёрнута, пока её не откроют (владелец 13.10). В задании монтажника (`task`) — вид «Схема Э4», как в редакторе
    чертежа: сохранённый чертёж КБ только для просмотра или плоская схема по ЭТК; таблица соединений — под ней, свёрнута.
    Есть распиновка генератора или таблица соединений (`scheme`, владелец 14.10: «не подтянулась новая версия») — схема
    связей Э4, та же, что в генераторе: таблицы разъёмов с каждым проводом и линии между контактами; прежние объёмные
    разъёмы и плоская таблица соединений её не повторяют. */
function HarnessView({ value, list, connections, raw, task, scheme, document }: {
  value: EtkTopology | null; list: EtkOperation[]; connections: string[][]; raw?: unknown; task?: { project: string; index: string; taskId?: string };
  scheme?: EtkLinkScheme | null; document?: unknown;
}) {
  // Рисунок жгута считается заново, только когда сменилась ЭТК, а не на каждую перерисовку листа (блок чаще всего свёрнут).
  const drawn = !scheme && !task;
  const svg = useMemo(() => (drawn && !etkPhysicalConfig(document) ? etkDrawHarness(value as EtkTopologyData | null, harnessPins(list), document) : ""), [drawn, value, list, document]);
  const links = scheme ? <div className="etk-link-scheme"><EtkLinkSchemeView scheme={scheme} titled={false} /></div> : null;
  if (etkPhysicalConfig(document)) {
    const tubes = etkTubePlacementRows(document);
    return <EtkFold block="schema" className="etk-schema" summary="Схема связей и таблица соединений">
      {links}
      <h3>Таблица соединений</h3>
      {connections.length ? <div className="table-wrap"><table className="etk-result-table etk-links" style={{ width: "100%", minWidth: 0 }} aria-label="Таблица соединений">
        <thead><tr>{ETK_CONNECTION_COLUMNS.map((column, i) => <th key={i} scope="col">{column}</th>)}</tr></thead>
        <tbody>{connections.map((row) => <tr key={row[0]}>{row.map((cell, i) => <td key={i} className={i === 0 || i === 3 || i === 5 ? "num" : undefined}>{cell}</td>)}</tr>)}</tbody>
      </table></div> : <p className="empty">Соединения не заданы.</p>}
      {tubes.length > 0 && <><h3>Размещение трубок</h3><div className="table-wrap"><table className="etk-result-table" style={{ width: "100%", minWidth: 0, tableLayout: "fixed", overflowWrap: "anywhere" }} aria-label="Размещение трубок">
        <thead><tr>{ETK_TUBE_COLUMNS.map((column, i) => <th key={column} scope="col" style={{ width: [20, 8, 8, 28, 12, 24][i] + "%", textAlign: i === 1 || i === 2 ? "right" : "left", whiteSpace: "normal" }}>{column}</th>)}</tr></thead>
        <tbody>{tubes.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j} className={j === 1 || j === 2 ? "num" : undefined}>{cell}</td>)}</tr>)}</tbody>
      </table></div></>}
    </EtkFold>;
  }
  if (task && links) {
    return <EtkFold block="schema" className="etk-schema" lazy summary="Схема Э4">
      <EtkHarnessE4 project={task.project} index={task.index} taskId={task.taskId} model={null} fallback={links} />
    </EtkFold>;
  }
  if (links) return <EtkFold block="schema" className="etk-schema" summary="Схема связей">{links}</EtkFold>;
  const table = connections.length > 0 && <table className="etk-result-table etk-links" aria-label="Таблица соединений">
    <thead><tr>{ETK_CONNECTION_COLUMNS.map((column, index) => <th key={index}>{column}</th>)}</tr></thead>
    <tbody>{connections.map((row) => <tr key={row[0]}>{row.map((cell, index) =>
      <td key={index} className={index === 0 || index === 3 || index === 5 ? "num" : undefined}>{cell}</td>)}</tr>)}</tbody>
  </table>;
  if (task) {
    return <EtkFold block="schema" className="etk-schema" lazy summary={`Схема Э4${connections.length ? " и таблица соединений" : ""}`}>
      <EtkHarnessE4 project={task.project} index={task.index} taskId={task.taskId} model={wireMapModel(raw, value as EtkTopologyData | null, harnessPins(list), document)} />
      {table && <EtkFold block="links" className="etk-links-fold" summary={`Таблица соединений · ${connections.length}`}>{table}</EtkFold>}
    </EtkFold>;
  }
  if (!svg && !connections.length) return null;
  return <EtkFold block="schema" className="etk-schema" summary={`${svg ? "Схема жгута" : "Таблица соединений"}${svg && connections.length > 0 ? " и таблица соединений" : ""}`}>
    {svg && <div className="etk-harness" style={figureSize(svg)}><EtkFigureZoom title="Схема жгута" svg={svg} /></div>}
    {table}
  </EtkFold>;
}

export { harnessPins };

/** Цвет жилы в таблице «Куда какой провод»: квадрат цвета (двухцветная — пополам) и название «белый/синий». */
function CoreColorCell({ name }: { name: string }) {
  const bg = name ? coreBackground(name) : null;
  return <>{bg && <span className="etk-core-swatch" style={{ background: bg }} aria-hidden="true" />}{name}</>;
}

/** Куда какой провод встаёт в разъём этого ПФ: провод · цвет · сечение → разъём и № контакта. Данные — те же, что в
 *  таблице соединений и на эскизе монтажа (операции монтажа контактов), только по разъёмам и сторонам этого ПФ. */
function EtkPfPins({ rows }: { rows: ReturnType<typeof etkPfPinRows> }) {
  return <section className="etk-pf-pins" aria-label="Схема соединений ПФ">
    <h3>Куда какой провод</h3>
    <div className="table-wrap"><table className="etk-result-table" style={{ width: "100%", minWidth: 0 }} aria-label="Провод и контакт разъёма">
      <thead><tr><th scope="col">Провод</th><th scope="col">Цвет</th><th scope="col" style={{ textAlign: "right" }}>Сечение, мм²</th><th scope="col">Разъём</th><th scope="col" style={{ textAlign: "right" }}>Контакт</th></tr></thead>
      <tbody>{rows.map((row, at) => <tr key={`${row.connector}:${row.pin}:${at}`}>
        <td>{row.wire}</td><td><CoreColorCell name={row.color} /></td><td className="num">{row.section}</td><td>{row.connector}</td><td className="num"><b>{row.pin}</b></td></tr>)}</tbody>
    </table></div>
  </section>;
}

/** «2000 шт», «184,8 м» — число по-русски, единица строчными (аудит 10.10, ЭТК-2); без нормы — пусто, а не «— шт». */
export function quantity(row: EtkRow): string {
  return row.norm ? formatQty(row.norm, row.unit) : "";
}

/** Название полуфабриката одной и той же строкой в «Входе» и «Результате»: части по «; » — короткими строками, текст
 *  целиком тот же слово в слово (в DOM части склеены обратно в исходную строку). */
function ProductText({ text }: { text: string }) {
  const parts = text.split("; ");
  if (parts.length < 2) return <>{text}</>;
  return <span className="etk-prod">{parts.map((part, index) =>
    <span key={index} className="etk-prod-line">{part}{index < parts.length - 1 ? "; " : ""}</span>)}</span>;
}

/** «Вход» таблицей во всю ширину блока, одно значение — одна клетка (28.12.2026): Что взять · Наименование · Для (конец и провод
 *  контакта) · Аналог вместо (артикул по КД) · ГРН · Сколько · Откуда. Сначала полуфабрикаты с прошлой операции (название — то же, что в её
 *  «Результате», с пометкой «ПФ»), потом комплектующие. Колонка, пустая во всех строках, не показывается; узкий блок (телефон) —
 *  карточка на строку, подписи — `data-label`. */
function PickList({ semis = [], parts = [], fields, semiFrom, route = null, letters }: { semis?: EtkRow[]; parts?: EtkRow[]; fields?: unknown; semiFrom: string; route?: EtkRoute | null;
  /** Операция: буква конца в строке контакта (`etkEndLetter`). */ letters?: unknown }) {
  const crimp = fields && typeof fields === "object" ? fields as Record<string, unknown> : {};
  const rows = parts.map((row) => ({ row, name: row.art ? row.name ?? "" : "", specs: etkContactSpecs(crimp, row.art, letters) }));
  const names = rows.some((item) => item.name && item.name !== item.row.art), specs = rows.some((item) => item.specs.length), kd = rows.some((item) => item.row.kd), grn = rows.some((item) => item.row.grn);
  const cell = (show: boolean, label: string, className: string, value: ReactNode) => show
    && <td className={value ? className : `${className} etk-pick-none`} data-label={label || undefined}>{value || "—"}</td>;
  const sources = etkSourceLines(semiFrom);
  // Телефон: источник, общий для соседних строк, — один раз подписью над первой из них (`data-source`), не в каждой карточке.
  const froms = parts.map(etkPartSource), shared = (index: number) => froms[index] === froms[index - 1] || froms[index] === froms[index + 1];
  return <div className="etk-pick-box"><table className="etk-pick" aria-label="Что взять">
    <thead><tr><th scope="col">Что взять</th>{names && <th scope="col">Наименование</th>}{specs && <th scope="col">Для</th>}{kd && <th scope="col" title="Артикул по КД, вместо которого взят аналог">Аналог вместо</th>}{grn && <th scope="col">ГРН</th>}
      <th scope="col" className="num">Сколько</th><th scope="col">Откуда</th></tr></thead>
    <tbody>
      {semis.map((row, index) => {
        // Один ПФ-источник на строку входа; если число строк и источников не сошлось — все источники столбиком.
        const name = row.name || row.art || "—";
        // Строка с `source` от сервера («ПФ 1.2», «операция 09») — её собственный источник (метка уровня — номером ПФ);
        // иначе общая строка схемы.
        const own = row.source?.trim() ? [pfSourceText(row.source.trim(), route)] : sources.length === semis.length ? [sources[index]] : sources;
        return <tr key={`semi:${row.name || row.art}:${index}`} className="etk-pick-semi">
          <td className="etk-pick-what" colSpan={1 + [names, specs, kd, grn].filter(Boolean).length}><abbr className="etk-pick-pf" title="полуфабрикат">ПФ</abbr>{" "}<span className="etk-pick-name" title={name}>{name}</span></td>
          <td className="num">{quantity(row) || "—"}</td>
          <td className="etk-pick-from">{own.map((line) => <span key={line} className="etk-pick-src">{line}</span>)}</td>
        </tr>;
      })}
      {rows.map(({ row, name, specs: own }, index) => <tr key={`part:${row.art || row.name}:${index}`} data-source={shared(index) && froms[index] !== froms[index - 1] ? froms[index] : undefined}>
        <td className="etk-pick-what"><b>{row.art || row.name || "—"}</b></td>
        {cell(names, "", "etk-pick-title", name === row.art ? "" : name)}
        {cell(specs, "Для", "etk-pick-for", own.length > 0 && own.map((spec) => <span key={spec} className="etk-spec"><MarkMissing text={spec} /></span>))}
        {cell(kd, "Аналог вместо", "etk-pick-kd", row.kd)}
        {cell(grn, "ГРН", "etk-pick-grn", row.grn && row.grn.split(/,\s+/).map((lot) => <span key={lot}>{lot}</span>))}
        <td className="num">{quantity(row) || "—"}</td>
        <td className={shared(index) ? "etk-pick-from etk-pick-same" : "etk-pick-from"}>{froms[index]}</td>
      </tr>)}
    </tbody>
  </table></div>;
}

function minutes(value: string | undefined): number {
  const number = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(number) ? number : 0;
}

/** 6 Результат: компактный блок. Слева главное — полуфабрикат (жирное название, части короткими строками), рядом тесная
 *  пара «подпись над значением»: количество и расчётное время одного размера, на одной базовой линии, цифры
 *  моноширинные. Несколько строк результата — плотная таблица (время по строкам — колонкой, если у каждой своё). */
function ResultView({ label, result = [], time = [], figure = "" }: { label: string; result?: EtkRow[]; time?: EtkRow[]; figure?: string }) {
  const byName = new Map(time.map((row) => [row.name || "", row.norm || ""]));
  const perRow = time.length > 1 && result.length === time.length && result.every((row) => byName.has(row.name || ""));
  const total = time.reduce((sum, row) => sum + minutes(row.norm), 0);
  const missingTime = time.some((row) => !row.norm?.trim());
  const timeKv = time.length > 0 && <div className="etk-time" aria-label="Расчётное время">
    <dt>{perRow || time.length > 1 ? "Расчётное время, итого" : "Расчётное время"}</dt>
    <dd>{missingTime ? "не задано" : formatDuration(total)}</dd>
  </div>;
  const detail = !perRow && time.length > 1 && <ul className="etk-time-list">{time.map((row, index) =>
    <li key={`${row.name}:${index}`}><span>{row.name}</span><span className="num">{row.norm?.trim() ? formatDuration(minutes(row.norm)) : "не задано"}</span></li>)}</ul>;
  // Нарезанные трубки — рисунком планок (etkDrawTubeCut): что и сколько получилось, видно без чтения строки.
  const art = figure && <div className="etk-result-art" aria-hidden="true" dangerouslySetInnerHTML={{ __html: figure }} />;
  if (result.length === 1) {
    const [row] = result;
    return <div className="etk-result etk-result-one">
      <div className="etk-result-name"><small>{label}</small><b><ProductText text={row.name || "—"} /></b></div>
      <dl className="etk-kv">
        <div><dt>Количество</dt><dd>{quantity(row) || "—"}</dd></div>
        {timeKv}
      </dl>
      {detail}
      {art}
    </div>;
  }
  return <div className="etk-result">
    {result.length > 0 && <table className="etk-result-table">
      <thead><tr><th>{label}</th><th>Кол-во</th>{perRow && <th>Время</th>}</tr></thead>
      <tbody>{result.map((row, index) => <tr key={`${row.name}:${index}`}>
        <td><ProductText text={row.name || "—"} /></td>
        <td className="num">{quantity(row)}</td>
        {perRow && <td className="num">{byName.get(row.name || "") ? formatDuration(minutes(byName.get(row.name || ""))) : "не задано"}</td>}
      </tr>)}</tbody>
    </table>}
    {timeKv && <dl className="etk-kv">{timeKv}</dl>}
    {detail}
    {art}
  </div>;
}

/** «не задано» в тексте нормы — тоном опасности (erp-screens: пустая норма видна, а не угадывается). */
function MarkMissing({ text }: { text: string }) {
  const parts = text.split(ETK_NOT_SET);
  return <>{parts.map((part, index) => <Fragment key={index}>{part}{index < parts.length - 1 && <b className="tone-danger">{ETK_NOT_SET}</b>}</Fragment>)}</>;
}

/** Диаметры по проводам партии (etkParams, строки «провод → значение»): одна таблица «Провод · Внешний диаметр · Диаметр жилы»
 *  вместо двух столбиков подписей; нет строк по проводам — таблицы нет, величины остаются в общем списке. */
const WIRE_PARAMS = ["Внешний диаметр", "Диаметр жилы"] as const;
function wireTable(items: EtkParam[]): { names: string[]; rows: Array<[string, string, string]> } | null {
  const outer = items.find((item) => item[0] === WIRE_PARAMS[0] && item[2]?.length), core = items.find((item) => item[0] === WIRE_PARAMS[1] && item[2]?.length);
  if (!outer || !core) return null;
  const names = [...new Set([...(outer[2] ?? []), ...(core[2] ?? [])].map(([name]) => name))];
  const at = (item: EtkParam, name: string) => item[2]?.find(([sub]) => sub === name)?.[1] ?? "—";
  return { names: [...WIRE_PARAMS], rows: names.map((name) => [name, at(outer, name), at(core, name)]) };
}

/** Параметры операции в шапке: «Сторона А» | «Общие» | «Сторона В» рядом по ширине карточки (колонка стороны — только если
 *  конец обрабатывается); подпись слева, значение сразу за ней. Провода партии с разными диаметрами — таблицей.
 *  «Нет в карте» — тоном опасности. */
function EtkParamBlock({ params }: { params: EtkParams }) {
  const [left, right] = [params.sides.find((side) => side.end === "A"), params.sides.find((side) => side.end === "B")];
  const wires = wireTable(params.common);
  const common = wires ? params.common.filter((item) => !(WIRE_PARAMS as readonly string[]).includes(item[0]) || !item[2]?.length) : params.common;
  const columns = [left && { key: "A", title: left.title, items: left.items }, { key: "common", title: "Общие", items: common },
    right && { key: "B", title: right.title, items: right.items }].filter((column) => column && column.items.length);
  if (!columns.length && !wires) return null;
  return <div className="etk-params" aria-label="Параметры операции">
    {columns.map((column) => column && <section key={column.key} aria-label={column.title}>
      <strong>{column.title}</strong>
      <dl>{column.items.map(([label, value, rows]) => <div key={label} className={rows ? "etk-param-rows" : undefined}><dt>{label}</dt>
        <dd>{rows ? rows.map(([sub, line]) => <span key={sub}><small>{sub}</small><MarkMissing text={line} /></span>) : <MarkMissing text={value} />}</dd></div>)}</dl>
    </section>)}
    {wires && <section aria-label="Провода" className="etk-params-wires">
      <strong>Провода</strong>
      <table><thead><tr><th scope="col">Провод</th>{wires.names.map((name) => <th key={name} scope="col" className="num">{name}</th>)}</tr></thead>
        <tbody>{wires.rows.map(([name, outer, core]) => <tr key={name}><th scope="row">{name}</th>
          <td className="num"><MarkMissing text={outer} /></td><td className="num"><MarkMissing text={core} /></td></tr>)}</tbody></table>
    </section>}
  </div>;
}

/** Допуск шага, которого нет в данных («длина не задана» у нарезки трубок-маркеров) — красным. */
const NOT_SET = /не задан/i;
const BARE_UNIT = /^(?:Н|кгс|мм|мкм|°\s?[CС]|с|сек|мин|Ом|МОм|В|кВ|%)$/i;

/** Строка шага «Хода операции» полного листа (макет TC-MOCK 02): № · Тип · Описание · Допуск (число) · Норма (ссылка).
 *  Тип — своей колонкой: «операция» словом или красная метка «КОНТРОЛЬ»; допуск — измеримая часть (число, ±, ≥/≤, диапазон,
 *  единица), норма — ссылка (ГОСТ, IPC, СТО, п. …). Чего нет — «—». Контроль с измеряемой величиной — красная полоса слева,
 *  проверка без числа — серая. */
function StepRow({ step, index }: { step: EtkStep; index: number }) {
  const split = etkSplitTolerance(step.tolerance), warn = NOT_SET.test(step.tolerance || "");
  const control = String(step.kind || "").trim() === "Контроль";
  const tolerance = split.tolerance || (warn ? String(step.tolerance || "").trim() : "");
  // Единица без числа («Н» у испытания на разрыв) — ни нормы, ни ссылки.
  const reference = warn && !split.tolerance ? "" : split.reference.split(/;\s+/).filter((part) => !BARE_UNIT.test(part)).join("; ");
  const lines = (text: string) => etkToleranceLines(text);
  const kind = String(step.kind || "").trim();
  return <tr className={control ? (etkIsMeasured(step) ? "ctl" : "chk") : undefined}>
    <td className="num">{index + 1}</td>
    <td className="etk-step-kind">{control ? <span className="etk-step-mark">Контроль</span> : kind && kind !== "Операция" ? kind.toLocaleLowerCase("ru-RU") : "операция"}</td>
    <td className="etk-step-text">{step.text}</td>
    <td className={`etk-step-tol${warn ? " tone-danger" : ""}`}>{tolerance ? <dl aria-label="Допуск">{lines(tolerance).map((line, index) => <div key={index}>
      {line.label && <dt>{line.label}</dt>}<dd>{etkToleranceParts(line.value).map((part, at) => part.strong ? <b key={at}>{part.text}</b> : <Fragment key={at}>{part.text}</Fragment>)}</dd>
    </div>)}</dl> : <span className="etk-step-none">—</span>}</td>
    <td className="etk-step-ref">{reference ? reference.split(/;\s+/).map((part, index) => <div key={index}>{part}</div>) : <span className="etk-step-none">—</span>}</td>
  </tr>;
}

/** Номера изделий задания для «№ изделия» в надписях и печать их списка; вне задания — нет (номер «по партии»). */
/** Коды операций в архиве (`codeKey`): операция листа с таким кодом помечена «операция в архиве» (#1501, OPS-PICK). */
const ArchivedOpsContext = createContext<ReadonlySet<string>>(new Set());
const MarkSerialContext = createContext<{ range: MarkSerialRange; print?: () => void } | null>(null);

/** Without a task, retain the template and its project quantity instead of inventing serial numbers. */
function MarkText({ text, batch }: { text?: string; batch?: string }) {
  if (!text || !hasMarkSerial(text)) return <b>{text || "—"}</b>;
  return <><b>{markSerialTemplate(text)}</b> <span className="etk-mark-serial">— номер по заданию{batch ? `, ${formatNumber(batch)} шт.` : ""}</span></>;
}

/** Метки по КД в «Результате»: какие надписи должны получиться, их размещение и количество. */
function MarksView({ marks, batch, caption = "Метки по КД", summary = "" }: { marks: EtkMark[]; batch: string; caption?: string; /** «3 вида, 45 шт.» — итог в подвале таблицы напечатанных этикеток. */ summary?: string }) {
  const serial = useContext(MarkSerialContext);
  const lengths = marks.some((mark) => mark.length);
  const labels = serial ? markLabelList(marks, serial.range) : [];
  if (labels.length && serial) return <><table className="etk-marks" aria-label={caption} style={{ overflowWrap: "anywhere" }}>
    <caption>{caption}</caption>
    <thead><tr><th className="num">№</th><th>Текст</th><th>Где</th><th>Материал</th>{lengths && <th className="num">Длина, мм</th>}<th className="num">Кол-во</th></tr></thead>
    <tbody>{labels.map((label, index) => <tr key={index}>
      <td className="num">{index + 1}</td><td><b translate="no">{label.text || "—"}</b></td><td>{label.place || "—"}</td><td>{label.material || "—"}</td>
      {lengths && <td className="num">{label.length || "—"}</td>}<td className="num">× {formatNumber(label.quantity)}</td>
    </tr>)}</tbody>
    {summary && <tfoot><tr><td colSpan={4 + (lengths ? 1 : 0) + 1}>Итого: {summary}</td></tr></tfoot>}
  </table><div className="etk-marks-print">
    {serial.print && <button type="button" className="secondary small" onClick={serial.print}>Печать надписей № {serial.range.first}–{serial.range.last}</button>}
    <span className="muted">{countLabel(serial.range.last - serial.range.first + 1, ["изделие", "изделия", "изделий"])} задания</span>
  </div></>;
  const table = <table className="etk-marks" aria-label={caption}>
    <caption>{caption}</caption>
    <thead><tr><th>№</th><th>Что маркируем</th><th>Надпись</th><th>Материал</th><th>Где</th>{lengths && <th className="num">Длина, мм</th>}<th className="num">На изделие</th><th className="num">{batch ? `На партию ${formatQty(batch, "шт")}` : "На партию"}</th></tr></thead>
    <tbody>{marks.map((mark, index) => <tr key={index}>
      <td className="num">{index + 1}</td><td>{mark.target || "—"}</td><td><MarkText text={mark.text} batch={mark.batch} /></td><td>{mark.material || "—"}</td>
      <td>{mark.place || "—"}</td>{lengths && <td className="num">{mark.length || ""}</td>}<td className="num">{mark.qty || ""}</td><td className="num">{mark.batch || ""}</td>
    </tr>)}</tbody>
    {summary && <tfoot><tr><td colSpan={7 + (lengths ? 1 : 0)}>Итого: {summary}</td></tr></tfoot>}
  </table>;
  return table;
}

/** Операция ЭТК в порядке, который задал производство (SUPPLYMAP renderEtk_, доведённый): безопасность (свёрнута) →
 *  1 вход: комплектующие и полуфабрикаты → 2 инструмент, оборудование, расходники + режим пайки (жало, температура) →
 *  3 ход операции → 4 типовые дефекты с пиктограммами → 5 эскиз → 6 результат и расчётное время. */
function EtkOperationCard({ operation, number, total, batch = "", route = null, actions, sketch, units, setupUnits, showCode = true, document = null, allOps, pfArt = null }: {
  /** Все операции карты и эскиз ПФ — для верха карточки (рисунок, «Числа этого изделия», «Присоединения»), общего с «У станка». */
  allOps?: Array<Record<string, unknown>>; pfArt?: EtkStationSlots["pfArt"];
  operation: EtkOperation; /** Документ карты: рисунок операции берёт из него провода, трубки и метки. */ document?: Record<string, unknown> | null; number: number; total: number; batch?: string; /** Код карты — технологу; в задании монтажника его нет. */ showCode?: boolean; route?: EtkRoute | null; actions?: ReactNode; sketch?: ReactNode;
  /** Task view only: ready setups of concrete units by ETK position. */
  units?: EtkSetupUnit[];
  /** Card view only: all ready setups on open tasks (several per position), shown on the pool rows. */
  setupUnits?: EtkSetupUnit[];
}) {
  const raw = operation as Record<string, unknown>;
  const serial = useContext(MarkSerialContext);
  const archived = isArchivedOperation(raw, useContext(ArchivedOpsContext));
  const labelResult = etkLabelResult(raw, serial?.range);
  // Эскизы — SVG-строки etkDraw (как в печати); монтаж в разъём — торец серии с номерами контактов всегда, даже без
  // распиновки в генераторе (тогда под ним список проводов «по КД»). `sketch` — своя картинка технолога и кнопки.
  const figure = etkFigure(raw, etkFigBatch(document), etkFigContext(document, raw, etkFigBatch(document)));
  const tooling = operation.card?.tooling ?? [];
  const solder = solderMode(raw);
  const safety = String(operation.card?.safety || "").replace(SAFETY_HEAD, "").trim();
  const resultLabel = String(raw.result_label || "") || "Результат";
  const marks = etkMarkRows(raw) as EtkMark[];
  // Печать — таблица выхода («Результат»); монтаж меток — места установки, спецификация на входе (по фазе, не по коду).
  const installMarks = etkMarkPhase(raw) === "install";
  const resultMarks = installMarks ? [] : marks;
    const hasResult = Boolean(labelResult || resultMarks.length || operation.result?.length || operation.time?.length);
  // Номера разделов подряд по показанным блокам (эскиза бывает нет).
  let shown = 0;
  const next = () => ++shown;
  return <article className="etk-op">
    <header className="etk-op-head">
      <span className="operation-number">{number}</span>
      <div>
        {/* Название — то же, что «У станка» и строки «Проверки» (etkOperationTitle, TC-18); без документа карты — как было. */}
        <h3>{document ? etkOperationTitle(raw, document) : <>{etkTitle(operation)}{operation.connector && !/^\d+$/.test(operation.connector) && <span className="etk-conn"> — {etkConnectorShown(operation, operation.connector)}</span>}</>}</h3>
        <small><span title={showCode && opCode(operation) ? opCode(operation) : undefined}>операция {number} из {total}</span>
          {operation.edited && <b className="tr-edited"> · правлена {etkEditedAt(operation.edited.at)}{operation.edited.by ? ` · ${operation.edited.by}` : ""}</b>}
          {archived && <b className="etk-op-archived" title="Операция из справочника ушла в архив: в этой ЭТК она остаётся со своим временем, в новые ЭТК не попадает"> · {ARCHIVED_OPERATION_MARK}</b>}</small>
        {etkCardSourceNote(operation) && <small className="etk-card-source">{etkCardSourceNote(operation)}</small>}
      </div>
      {actions}
    </header>
    <EtkParamBlock params={etkParams(raw)} />
    {safety && <EtkFold block="safety" className="etk-safety" summary="Требование безопасности"><div>{safety}</div></EtkFold>}
    {!operation.card && <div className="warning-inline">Карточка операции отсутствует в библиотеке.</div>}
    <EtkSection label="Вход" number={next()}>
      {operation.components?.length || operation.semis?.length ? <PickList semis={operation.semis} parts={operation.components} fields={raw.fields} letters={raw}
        semiFrom={etkSemiSource(route, operation.position || number)} route={route} />
      : installMarks ? null : <div className="empty">Комплектующих и полуфабрикатов на входе нет.</div>}
      {installMarks && <MarksView marks={marks} batch={batch} caption="Места установки меток" />}
    </EtkSection>
    <EtkSection label="Оснастка" number={next()}>
      {solder && <SolderPanel mode={solder} />}
      <ShrinkPanel operation={raw} />
      <ToolingBySection tooling={tooling} fixed unit={units?.find((item) => item.etk_position === (operation.position || number))}
        poolUnits={setupUnits?.filter((item) => item.etk_position === (operation.position || number))} />
    </EtkSection>
    {operation.card?.steps?.length ? <EtkSection label="Ход операции" number={next()} hint={stepsHint(operation.card.steps)}>
      <table className="etk-steps" aria-label="Ход операции">
        <thead><tr><th scope="col" className="num">№</th><th scope="col">Тип</th><th scope="col">Описание</th><th scope="col">Допуск (число)</th><th scope="col">Норма (ссылка)</th></tr></thead>
        <tbody>{operation.card.steps.map((step, index) => <StepRow key={`${step.number}:${index}`} step={step} index={index} />)}</tbody>
      </table></EtkSection> : null}
    {/* Куда какой провод — к ходу операции (присоединения, концы «× N»), как у «У станка». */}
    {document && <div className="etk-full-top"><EtkStationTop operation={raw} allOps={allOps ?? [raw]} document={document} part="links" /></div>}
    {operation.card?.defects && <DefectsView text={operation.card.defects} code={defectOperationCode(operation.code || "", operation.type)} number={next()} table />}
    {/* Эскиз — пятым блоком СТО (erp-screens §6): рисунок, числа этого изделия, своя картинка технолога — те же, что «У станка». */}
    {document ? <EtkSection label="Эскиз" number={next()}>
      <div className="etk-full-top"><EtkStationTop operation={raw} allOps={allOps ?? [raw]} document={document} pfArt={pfArt} sketch={sketch} part="sketch" /></div>
    </EtkSection> : (sketch || figure) && <EtkSection label="Эскиз" number={next()}>
      <div className="etk-fig-row">
        {figure && <div className="etk-fig" dangerouslySetInnerHTML={{ __html: figure }} />}
        {sketch}
      </div>
    </EtkSection>}
    {hasResult && <EtkSection label="Результат" number={next()}>
      <ResultView label={resultLabel} result={labelResult ? [labelResult] : operation.result} time={etkTimeRows(raw)} figure={etkDrawTubeCut(raw)} />
      {resultMarks.length > 0 && <MarksView marks={resultMarks} batch={batch} caption={labelResult ? "Что напечатано" : undefined} summary={labelResult?.summary} />}
    </EtkSection>}
  </article>;
}

/** Температурный режим усадки трубок — из выданной операции (shrinkRequirementLines); нет данных — предупреждением. */
function ShrinkPanel({ operation }: { operation: Record<string, unknown> }) {
  const shrink = shrinkRequirementLines(operation);
  if (!shrink.length) return null;
  return <div aria-label="Температурный режим">
    <h4>Температурный режим</h4>
    {shrink.map((item, index) => <div key={index} className={item.missing ? "warning-inline" : undefined} style={{ marginBottom: 8, overflowWrap: "anywhere" }}>
      <div><strong>{item.material}</strong><div style={{ fontVariantNumeric: "tabular-nums" }}>{item.text}</div>
        {item.sourceUrl && <a href={item.sourceUrl} target="_blank" rel="noreferrer" title={item.quote || undefined}>Источник</a>}</div>
    </div>)}
  </div>;
}

/** Оснастка листа «У станка»: строки карты и аппликаторы операции, которых в карте строкой нет, — раскрытый блок называет всё, что
 *  называет его свёрнутая строка (`equipmentLine`). */
function withApplicators(operation: EtkOperation): EtkTool[] {
  const tooling = operation.card?.tooling ?? [], raw = operation as Record<string, unknown>;
  const listed = tooling.filter((tool) => tool.section === "Оборудование");
  // Код целиком: «A1» — не «A14» и не часть «S10/A1».
  const words = (text: string) => ` ${text.replace(/[|,;()«»]+/g, " ").replace(/\s+/g, " ").trim()} `;
  const extra = applicatorLines(raw).filter((item) => item.gap || !tooling.some((tool) => words(tool.name ?? "").includes(words(item.name.replace(/^аппликатор\s+/, "")))));
  return [...tooling, ...extra.map((item, index) => ({ section: "Оборудование", number: String(listed.length + index + 1),
    name: `А${item.name.slice(1)}`, missing: item.gap ? ETK_GAP : undefined }))];
}

/** Блоки полной карточки, которые лист «У станка» держит свёрнутыми (EtkOperationStation): вход, оснастка целиком,
 *  типовые дефекты, результат — те же компоненты, что у «Полного по СТО», чтобы ничего из карточки не потерялось. */
function stationSlots({ operation, number, batch, route, units, setupUnits }: {
  operation: EtkOperation; number: number; batch: string; route: EtkRoute | null; units?: EtkSetupUnit[]; setupUnits?: EtkSetupUnit[];
}, serial: { range: MarkSerialRange } | null): EtkStationSlots {
  const raw = operation as Record<string, unknown>;
  const labelResult = etkLabelResult(raw, serial?.range);
  const marks = etkMarkRows(raw) as EtkMark[];
  const installMarks = etkMarkPhase(raw) === "install";
  const resultMarks = installMarks ? [] : marks;
  const position = operation.position || number;
  const hasInput = Boolean(operation.components?.length || operation.semis?.length);
  const hasTooling = Boolean(operation.card?.tooling?.length || units?.some((item) => item.etk_position === position)
    || setupUnits?.some((item) => item.etk_position === position) || shrinkRequirementLines(raw).length || equipmentLine(raw).length || etkSolderParts(raw));
  return {
    input: hasInput || installMarks ? <>
      {hasInput && <PickList semis={operation.semis} parts={operation.components} fields={raw.fields} letters={raw} semiFrom={etkSemiSource(route, position)} route={route} />}
      {installMarks && <MarksView marks={marks} batch={batch} caption="Места установки меток" />}
    </> : undefined,
    // Нет ни строк оснастки, ни оборудования, ни режима усадки или пайки — блока «Оснастка» нет вовсе (ручные операции), а не пустой заголовок.
    tooling: hasTooling ? <>
      <SolderLine operation={raw} />
      <ShrinkPanel operation={raw} />
      <div className="etk-st-tools"><ToolingBySection tooling={withApplicators(operation)} fixed unit={units?.find((item) => item.etk_position === position)}
        poolUnits={setupUnits?.filter((item) => item.etk_position === position)} /></div>
    </> : undefined,
    defects: operation.card?.defects ? <DefectsView text={operation.card.defects} code={defectOperationCode(operation.code || "", operation.type)} /> : null,
    result: labelResult || resultMarks.length || operation.result?.length || operation.time?.length ? <>
      <ResultView label={String(raw.result_label || "") || "Результат"} result={labelResult ? [labelResult] : operation.result} time={etkTimeRows(raw)} figure={etkDrawTubeCut(raw)} />
      {resultMarks.length > 0 && <MarksView marks={resultMarks} batch={batch} caption={labelResult ? "Что напечатано" : undefined} summary={labelResult?.summary} />}
    </> : null,
  };
}

/** Эскиз ПФ (как в блоке схемы ПФ) — рисунок операции «У станка», когда своего у неё нет: ветвь, жгут, сросток. */
function PfArtView({ art }: { art: PfArt }) {
  return <div className="etk-st-pfart">
    {art.main && ("svg" in art.main ? <div dangerouslySetInnerHTML={{ __html: art.main.svg }} />
      : "cable" in art.main ? <div title={art.main.cable.title}><CableArt wire={art.main.cable} /></div>
      : <img src={art.main.image} alt="" />)}
    {art.layers && <div dangerouslySetInnerHTML={{ __html: art.layers }} />}
  </div>;
}

/** Эскиз ПФ, в который входит операция `position` (1-based), когда у самой операции рисунка нет: ветвь, жгут, сросток.
 *  Один для экрана «У станка» и печати листа операции. */
function stationPfArt(card: ProjectTechcard, list: EtkOperation[], position: number, image: (item: EtkOperation) => string): { group: EtkPfGroup; art: PfArt } | null {
  const route = etkRouteOf(card.document);
  const operation = list[position - 1];
  const source = etkConfigOp(card.document);
  if (!route || !operation || etkFigure(operation as Record<string, unknown>, etkFigBatch(card.document), etkFigContext(card.document, operation as Record<string, unknown>, etkFigBatch(card.document)))) return null;
  const parts = Number(String(record(card.document?.kit).part_quantity ?? "").replace(",", ".")) || 1;
  const group = etkPfGroups(route, list, parts).find((entry) => entry.ops.includes(position));
  if (!group) return null;
  const box = etkRouteDiagram(route).columns.flatMap((column) => column.boxes).find((entry) => entry.key === group.key);
  const art = etkPfArt({
    group, inputs: box?.inputs.map((input) => input.text) ?? [], document: card.document, pins: harnessPins(list), batch: parts,
    image: (item) => image(item as EtkOperation),
    // Надевание трубки ПВХ / гофры / оплётки: на эскизе только то, что уже на жгуте к этой операции; усадка, маркировка и
    // прочее, что надевают позже в том же ПФ, не рисуется как готовое.
    operations: etkPfOpsShown(group.ops, position, source(operation as Record<string, unknown>))
      .map((at) => list[at - 1]).filter(Boolean) as Array<Record<string, unknown>>,
  });
  return art && (art.main || art.layers) ? { group, art } : null;
}

/** Режим пайки: жало и температура обязательны. Не из карты операции — помечено «типовое». */
function SolderPanel({ mode }: { mode: SolderMode }) {
  const assumed = <span className="etk-assumed" title="В карте операции не указано — типовое значение ERP для Sn63Pb37.">типовое</span>;
  return <div className="etk-solder" aria-label="Режим пайки">
    <div><small>{mode.method === "bath" ? "Паяльник" : "Жало паяльника"}</small><b>{mode.tip}</b>{mode.tipAssumed && assumed}</div>
    <div><small>{mode.method === "bath" ? "Температура ванны" : mode.method === "induction" ? "Нагрев" : "Температура жала"}</small>
      <b>{mode.temperature}{mode.tolerance && ` (${mode.tolerance})`}</b>{mode.temperatureAssumed && assumed}</div>
  </div>;
}

/** «— полный текст по СТО · 9 шагов, из них контроль 3» — подпись блока «Ход операции» в полном листе. */
function stepsHint(steps: EtkStep[]): string {
  const control = steps.filter((step) => String(step.kind || "").trim() === "Контроль").length;
  return ` — полный текст по СТО · ${countLabel(steps.length, ["шаг", "шага", "шагов"])}${control ? `, из них контроль ${control}` : ""}`;
}

/** Блок ЭТК, который сворачивается щелчком по заголовку, как «Типовые дефекты» (владелец, 12.10: «не могу скрыть»).
 *  Закрыт по умолчанию, кроме «Оснастки» и «Хода операции» (владелец 16.10); выбор сотрудника помнится (etkFold.tsx);
 *  печать (etkPrint.ts) печатает все блоки. */
function EtkSection({ label, number, hint, children }: { label: string; number: number; /** Пояснение в заголовке: «— полный текст по СТО · 9 шагов, из них контроль 3». */ hint?: string; children: ReactNode }) {
  const fold = useEtkFold(`sec:${label}`);
  return <section className="etk-sec" aria-label={label}>
    <details className="etk-fold" open={fold.open} onToggle={fold.onToggle}>
      <summary><h4><span className="etk-sec-n">{number}</span>{label}{hint && hint.split(" · ").map((part, at) => <span key={at} className={at ? "etk-sec-hint" : "etk-sec-title-more"}>{part}</span>)}</h4></summary>
      {children}
    </details>
  </section>;
}

/** Типовые дефекты: на каждый дефект рисунок «Норма | Брак» из общей библиотеки (в Google — сплошной текст). Рисунок
 *  выбирается при показе по названию дефекта и коду операции. `table` — «Полный по СТО» (макет TC-MOCK 02): блок открыт,
 *  дефекты таблицей «Норма | Брак · Дефект · Признак». Карта хранит только текст шаблона («Название: признак»), поэтому
 *  колонок «Причина» и «Класс» нет: придумывать их нельзя. */
export function DefectsView({ text, code, number, alwaysOpen = false, table = false }: { text: string; code: string; number?: number; alwaysOpen?: boolean; table?: boolean }) {
  const parsed = parseDefects(text);
  const count = parsed.groups.reduce((sum, group) => sum + group.items.length, 0);
  const fold = useEtkFold(table ? "sec:Типовые дефекты СТО" : "sec:Типовые дефекты");
  const signs = parsed.groups.some((group) => group.items.some((item) => item.text));
  return <details className="etk-sec etk-defects etk-fold" open={alwaysOpen || fold.open} onToggle={fold.onToggle} aria-label="Типовые дефекты">
    <summary><h4>{number !== undefined && <span className="etk-sec-n">{number}</span>}Типовые дефекты{table ? count ? <span className="etk-sec-hint">{count}</span> : null : count ? ` · ${count}` : ""}</h4></summary>
    {count ? <>
      {parsed.intro.length > 0 && <small className="etk-def-intro">{parsed.intro.join(" · ")}</small>}
      {table ? <table className="etk-def-table" aria-label="Таблица типовых дефектов">
        <thead><tr><th scope="col">Норма | Брак</th><th scope="col">Дефект</th>{signs && <th scope="col">Признак</th>}</tr></thead>
        <tbody>{parsed.groups.flatMap((group, index) => [
          ...(group.title ? [<tr key={`g${index}`} className="etk-def-group-row"><td colSpan={signs ? 3 : 2}><b>{group.title}</b></td></tr>] : []),
          ...group.items.map((item, position) => <tr key={`${index}:${item.name}:${position}`}>
            <td className="etk-def-pic-cell"><DefectPicture className="etk-def-pic" name={item.name} note={item.text} code={defectGroupCode(code, group.title)} /></td>
            <td className="etk-def-name">{item.name}</td>
            {signs && <td>{item.text || <span className="etk-step-none">—</span>}</td>}
          </tr>),
        ])}</tbody>
      </table> : parsed.groups.map((group, index) => <div className="etk-def-group" key={`${group.title}:${index}`}>
        {group.title && <div className="tr-sec-h">{group.title}</div>}
        <div className="etk-def-grid">{group.items.map((item, position) => <div className="etk-def" key={`${item.name}:${position}`}>
          <DefectPicture className="etk-def-pic" name={item.name} note={item.text} code={defectGroupCode(code, group.title)} />
          <div><b>{item.name}</b><small>{item.text}</small></div>
        </div>)}</div>
      </div>)}
    </> : <div className="etk-def-text">{text}</div>}
  </details>;
}

/** Название операции, как в шапке листа: с документом карты — общее название всех видов (etkOperationTitle); без него —
 *  название карточки и разъём, позиционный номер вместо разъёма («Резка — 1») не приклеивается. */
export function operationName(operation: EtkOperation, document?: unknown): string {
  if (document && typeof document === "object") return etkOperationTitle(operation as Record<string, unknown>, document);
  const connector = etkConnectorShown(operation, operation.connector).trim();
  return etkTitle(operation) + (connector && !/^\d+$/.test(connector) ? ` — ${connector}` : "");
}

/** Same key as backend project_cards.operation_key: code::connector::side. */
function etkOperationKey(operation: EtkOperation): string {
  return operationKeyOf(operation);
}

function toolSub(tool: EtkTool): string {
  return [
    tool.program && tool.program !== "-" ? `прогр. ${tool.program}` : "",
    tool.parameters || "",
  ].filter(Boolean).join(" · ");
}

/** Оснастка по разделам: инструмент → оборудование → расходники → прочее; номер считается внутри раздела
 *  (SUPPLYMAP renderEtk_ / renderCard). */
const SKETCH_TYPES = "image/png,image/jpeg,image/webp,image/gif";

/** Своя картинка эскиза к операции (владелец 30.09: «нет схемы и некуда её добавлять»): хранится в базе ERP, одна на
 *  операцию; «Загрузить» — файлом или вставкой скриншота (Ctrl+V), «Заменить», «Убрать». */
function OperationSketchView({ cardId, operationKey, canEdit, sketch, onChanged, url, onStart }: {
  cardId: string; operationKey: string; canEdit: boolean; sketch?: OperationSketch; onChanged: (cardVersion?: number) => void; url: (key: string, at: string) => string;
  onStart?: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!sketch && !canEdit) return null;

  function upload(file: File | null | undefined) {
    if (!file || busy) return;
    if (!SKETCH_TYPES.split(",").includes(file.type)) { setError("Эскиз — картинка PNG, JPG, WEBP или GIF"); return; }
    const reader = new FileReader();
    onStart?.();
    reader.onload = () => {
      setBusy(true); setError("");
      void techcardsApi.putSketch(cardId, operationKey, {
        file_name: file.name && file.name !== "image.png" ? file.name : "", content_type: file.type, content_base64: String(reader.result || ""),
      }).then((result) => onChanged(result.card_version)).catch((reason) => setError(failureText(reason, "Картинка не загружена"))).finally(() => setBusy(false));
    };
    reader.readAsDataURL(file);
  }

  async function remove() {
    if (busy || !window.confirm("Убрать картинку эскиза из этой операции?")) return;
    onStart?.();
    setBusy(true); setError("");
    try { onChanged((await techcardsApi.deleteSketch(cardId, operationKey)).card_version); }
    catch (reason) { setError(failureText(reason, "Картинка не убрана")); }
    finally { setBusy(false); }
  }

  return <div className="etk-sketch" tabIndex={canEdit ? 0 : undefined}
    onPaste={canEdit ? (event) => upload(Array.from(event.clipboardData.files).find((file) => file.type.startsWith("image/"))) : undefined}>
    {sketch && <a href={url(operationKey, sketch.uploaded_at)} target="_blank" rel="noreferrer">
      <img src={url(operationKey, sketch.uploaded_at)} alt="Эскиз операции" />
    </a>}
    {canEdit && <div className="etk-sketch-bar">
      <input ref={input} type="file" accept={SKETCH_TYPES} hidden onChange={(event) => { upload(event.target.files?.[0]); event.target.value = ""; }} />
      <button className="secondary small" disabled={busy} onClick={() => input.current?.click()}>{sketch ? "Заменить картинку" : "Загрузить картинку эскиза"}</button>
      {sketch && <button className="secondary small" disabled={busy} onClick={() => void remove()}>Убрать</button>}
      <small className="muted">{sketch ? `${sketch.uploaded_by} · ${formatDateTime(sketch.uploaded_at)}` : "или вставьте скриншот: щёлкните здесь и Ctrl+V"}</small>
    </div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </div>;
}

/** Оснастка по разделам. `fixed` — операция ЭТК (erp-screens §6): три раздела Инструмент · Оборудование · Расходники
 *  всегда, пустой — «нет» серым; без `fixed` (шаблон в базе) — только заполненные разделы. */
/** Tooling row title. Card view: units set up on open tasks as inventory chips after the pool text (same look as a
 *  concrete unit's number); task view: the one set-up unit; otherwise the pool text or name + inventory chip. */
function toolTitle(tool: EtkTool, unit?: EtkSetupUnit, poolUnits?: EtkSetupUnit[]): ReactNode {
  const parts = poolUnits ? poolSetupParts(tool.name, tool.inventory_number, poolUnits) : null;
  if (parts) return <>{parts.main} · налажены:{parts.units.map((number) => <span key={number} className="tr-inv">{number}</span>)}
    {parts.tail && ` · ${parts.tail}`}</>;
  return setupUnitLabel(tool.name, tool.inventory_number, unit)
    ?? <>{tool.name?.replace(/\s*\|\s*/g, " — ")}{tool.inventory_number && <span className="tr-inv">{tool.inventory_number}</span>}</>;
}

export function ToolingBySection({ tooling, fixed = false, unit, poolUnits }: { tooling: EtkTool[]; fixed?: boolean; unit?: EtkSetupUnit; poolUnits?: EtkSetupUnit[] }) {
  if (!tooling.length && !fixed) return <div className="empty">Инструмент, оборудование и расходники не указаны.</div>;
  const sections = toolingSections([...(fixed ? ETK_TOOLING_SECTIONS : []), ...tooling.map((tool) => tool.section || "")]);
  return <div className="tr-tooling">{sections.map((section) => {
    const tools = tooling.filter((tool) => (tool.section || "") === section);
    return <div className={tools.length ? "tr-sec" : "tr-sec tr-sec-none"} key={section}>
      {section && <div className="tr-sec-h">{section}</div>}
      {!tools.length && <div className="tr-none">нет</div>}
      {tools.map((tool, index) => <div className="tr-tool" key={`${section}:${index}`}>
        <span className="tr-n">{tool.number}</span>
        <span>{toolTitle(tool, unit, poolUnits)}{tool.missing && <> — <span className="etk-st-gap">{tool.missing}</span></>}
          {toolSub(tool) && <small>{toolSub(tool)}</small>}</span>
        {tool.norm && <b className="tr-norm">{formatQty(tool.norm, tool.unit, { digits: 12 })}</b>}
      </div>)}
    </div>;
  })}</div>;
}

/** Что в операции считает генератор (чипы параметров, вход, эскиз, результат) — в форме правки на своих местах, без правки. */
function editContext(operation: EtkOperation, batch: string, sketchUrl: string, document: Record<string, unknown> | null = null): EditContext {
  const raw = operation as Record<string, unknown>;
  const figure = etkFigure(raw, etkFigBatch(document), etkFigContext(document, raw, etkFigBatch(document)));
  const params = etkParams(raw);
  const labelResult = etkLabelResult(raw);
  const installMarks = etkMarkPhase(raw) === "install";
  const marks = installMarks ? [] : operation.fields?.marks ?? [];
  const placed = etkMarkRows(raw) as EtkMark[];
  return {
    chips: <EtkParamBlock params={params} />,
    input: operation.components?.length || operation.semis?.length || installMarks
      ? <>{operation.components?.length || operation.semis?.length
        ? <PickList semis={operation.semis} parts={operation.components} fields={raw.fields} letters={raw} semiFrom={etkSemiSource(null, operation.position || 0)} /> : null}
        {installMarks && <MarksView marks={placed} batch={batch} caption="Места установки меток" />}</> : undefined,
    sketch: figure || sketchUrl ? <div className="etk-fig-row">
      {figure && <div className="etk-fig" dangerouslySetInnerHTML={{ __html: figure }} />}
      {sketchUrl && <div className="etk-sketch"><img src={sketchUrl} alt="Эскиз операции" /></div>}
    </div> : undefined,
    result: labelResult || marks.length || operation.result?.length || operation.time?.length
      ? <><ResultView label={String(raw.result_label || "") || "Результат"} result={labelResult ? [labelResult] : operation.result} time={etkTimeRows(raw)} figure={etkDrawTubeCut(raw)} />
        {marks.length > 0 && <MarksView marks={marks} batch={batch} caption={labelResult ? "Что напечатано" : undefined} summary={labelResult?.summary} />}</> : undefined,
  };
}

export function editDraft(name: string, card: { safety?: string; defects?: string; revision?: string; steps?: EtkStep[]; tooling?: EtkTool[] }): OperationRecordEdit {
  return {
    name,
    safety: String(card.safety || "").replace(SAFETY_HEAD, ""),
    defects: card.defects || "",
    revision: card.revision || "",
    steps: (card.steps || []).map((step) => ({ kind: step.kind || "Операция", text: step.text || "", tolerance: step.tolerance || "" })),
    tooling: (card.tooling || []).map((tool) => ({
      section: tool.section || "Инструмент", name: tool.name || "", inventory_number: tool.inventory_number || "",
      program: tool.program || "", parameters: tool.parameters || "", norm: tool.norm || "", unit: tool.unit || "",
    })),
  };
}


/** Операция, на которой открыть ЭТК (экран «Мои задания»): по коду, иначе по номеру этапа. `positions` — задание по
 *  ПФ: только эти операции ЭТК (1-based позиции, в порядке работы ПФ), каждая свёрнута. */
export interface EtkFocus { code?: string; position?: number; positions?: number[] }

/** Exact task instruction source for equipment navigation; opening a URL never executes a command. */
export function machineLink(action: TaskMachineAction & Pick<TaskMachineActions, "task_id" | "operation_id">, load = false): string {
  const params = new URLSearchParams({ section: "machines", equipment: action.equipment_id ?? "",
    task: action.task_id, operation: action.operation_id, etk_position: String(action.etk_position) });
  if (load) params.set("load", "1");
  return `?${params}`;
}

function TaskOperationList({ list, context, error, pick, selected, allowMachineLoad }: {
  allowMachineLoad: boolean;
  list: EtkOperation[]; context: TaskMachineActions | null; error?: string;
  pick: (position: number) => void; selected: number;
}) {
  const state = (action?: TaskMachineAction) => {
    if (!action) return error ? "Не загружено" : context ? "Не определено" : "Загрузка…";
    const labels: Record<string, string> = { ok: "На связи", online: "На связи", offline: "Нет связи", stale: "Данные устарели",
      not_connected: "Без подключения", not_installed: "Подключение не настроено", port_busy: "Порт занят", no_plc: "Нет связи с контроллером",
      no_service: "Служба связи недоступна", unknown: "Не определено", missing: "Нет данных", error: "Ошибка связи" };
    return labels[action.connectivity.state] ?? "Не определено";
  };
  const rows = list.map((operation) => ({ operation, action: context?.actions?.find((item) => item.etk_position === operation.position) }));
  return <section className="etk-machine-operations" aria-label="Операции инструкции">
    <h3>Операции задания</h3>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <DataTable label="Список операций задания" rows={rows} rowKey={({ operation }) => String(operation.position)}
      compactBelow={Infinity} phoneCards={false} pageSize={1000} columns={[
        { key: "position", title: "№", numeric: true, value: ({ operation }) => operation.position },
        { key: "operation", title: "Операция", value: ({ operation }) => etkTitle(operation), render: ({ operation }) =>
          <button type="button" className="link-button" aria-pressed={selected === operation.position} onClick={() => pick(operation.position || 1)}>{etkTitle(operation)}</button> },
        { key: "model", title: "Станок / модель", value: ({ operation, action }) => action?.model ||
          operation.card?.tooling?.filter((tool) => tool.section === "Оборудование").map((tool) => tool.name).filter(Boolean).join(", ") || "—" },
        { key: "equipment", title: "Конкретный станок", value: ({ action }) => [action?.inventory_number, action?.display_name].filter(Boolean).join(" · ") || "—" },
        { key: "connection", title: "Связь", value: ({ action }) => state(action) },
        { key: "actions", title: "Действие", value: ({ action }) => action?.blocker || "", render: ({ action }) => <div className="etk-machine-actions">
          {context && action?.equipment_id && action.can_open && <a className="secondary small" href={machineLink({ ...action, task_id: context.task_id, operation_id: context.operation_id })}>Открыть станок</a>}
          {allowMachineLoad && context && action?.equipment_id && action.can_load && <a className="primary small" href={machineLink({ ...action, task_id: context.task_id, operation_id: context.operation_id }, true)}>Загрузить в станок</a>}
          {action?.blocker && <span className="warning-inline">{action.blocker}</span>}
        </div> },
      ]} />
  </section>;
}

/** Операция ЭТК задания: код и номер этапа вместе (один код бывает у двух операций — «Монтаж терминалов» стороны А
 *  и В), иначе по коду, иначе по номеру этапа; не нашлась — первая. */
export function focusIndex(list: EtkOperation[], focus?: EtkFocus): number {
  if (!focus) return 0;
  const both = list.findIndex((item) => focus.code && opCode(item) === focus.code && item.position === focus.position);
  if (both >= 0) return both;
  const byCode = list.findIndex((item) => focus.code && opCode(item) === focus.code);
  const position = focus.position ?? focus.positions?.[0];
  return byCode >= 0 ? byCode : Math.max(0, list.findIndex((item) => item.position === position));
}

/** Операции задания по ПФ: позиции `focus.positions`, которые есть в ЭТК, в их порядке; меньше двух — не ПФ-задание. */
export function focusOperations(list: EtkOperation[], focus?: EtkFocus): number[] {
  const positions = (focus?.positions ?? []).filter((position, at, all) => position >= 1 && position <= list.length && all.indexOf(position) === at);
  return positions.length > 1 ? positions : [];
}

/** «ЭТК: правка размеров» (`etksizes`, наладчик, владелец 20.11.2026): зачистка начала и конца резки провода — новой
 *  ревизией «правка наладчика», технологу уходит уведомление. Остальное в ЭТК правит технолог. */
const STRIP_SIZES = [["a", "lenA", "strip_front_mm", "Зачистка начала (сторона А), мм"], ["b", "lenB", "strip_back_mm", "Зачистка конца (сторона В), мм"]] as const;

/** Подпись поля буквой документа: «Зачистка конца (сторона Б), мм» у карты с `endLetters`; прежние — как в STRIP_SIZES. */
const stripLabel = (operation: EtkOperation, [side, , , label]: (typeof STRIP_SIZES)[number]) =>
  side === "b" ? label.replace("(сторона В)", `(сторона ${etkEndLetter(operation, "B")})`) : label;

const STRIP_CUTS = ["cutWire", "cutWireStrip"];  // workflows/ob019_setup.py WIRE_CUTS

function stripSides(operation: EtkOperation) {
  const strip = record(record(record(operation).fields).strip);
  return { strip, sides: STRIP_SIZES.filter(([side]) => Boolean(strip[side])) };
}

function hasStripSizes(operation: EtkOperation) {
  return STRIP_CUTS.includes(String(operation.type ?? "")) && stripSides(operation).sides.length > 0;
}

/** Размер зачистки, как его сравнивает сервер (techcards/api.py `edit_project_etk_sizes`): число по значению — «5,50» = «5,5»;
 *  не число — как набрано (сервер его отклонит). */
export function sizeValue(text: string): string {
  const value = text.trim().replace(",", ".");
  return /^[+-]?\d+(\.\d+)?$/.test(value) ? String(Number(value)) : value;
}

const decimal = (text: unknown) => {
  const value = String(text ?? "").trim().replace(",", ".");
  return /^\d+(\.\d+)?$/.test(value) ? Number(value) : null;
};
const mmText = (value: number) => (Math.round(value * 100) / 100).toString().replace(".", ",");

/** Предел зачистки конца (как сервер, `_refuse_strip_out_of_cut`, обход 21.12 TC-02): больше нуля и меньше длины реза минус
 *  зачистка другого конца (набранная сейчас, иначе из ЭТК). Длина реза — «Длина по КД» операции (у партии разной длины —
 *  самая короткая); нет её — предел 999,99 мм. Пусто — размер годится; иначе текст отказа для поля. */
export function stripSizeProblem(operation: EtkOperation, key: string, values: Record<string, string>): string {
  const { strip, sides } = stripSides(operation);
  const own = sides.find(([, , name]) => name === key);
  if (!own) return "";
  const value = decimal(values[key]);
  const cuts = [...String(record(record(operation).fields).lengthKd ?? "").matchAll(/(\d+(?:[.,]\d+)?)\s*мм/g)]
    .map((match) => Number(match[1].replace(",", "."))).filter((item) => item > 0);
  const cut = cuts.length ? Math.min(...cuts) : null;
  const other = STRIP_SIZES.find(([side]) => side !== own[0])!;
  // Другой конец — набранный сейчас, иначе из ЭТК; хранимый размер вне длины реза (старая карта: 0, вся длина) не ограничивает.
  const typed = sides.some(([, , name]) => name === other[2]) && sizeValue(values[other[2]] ?? "") !== sizeValue(String(strip[other[1]] ?? "").replace(".", ","));
  const raw = strip[other[0]] ? decimal(typed ? values[other[2]] : strip[other[1]]) ?? 0 : 0;
  const otherValue = !typed && (raw <= 0 || (cut !== null && raw >= cut)) ? 0 : raw;
  const top = cut === null ? 999.99 : Math.round((cut - otherValue - 0.01) * 100) / 100;
  if (value === null) return "нужно число, мм";
  if (value > 0 && value <= top) return "";
  if (cut === null) return "от 0,01 до 999,99 мм";
  return `от 0,01 до ${mmText(top)} мм — длина реза ${mmText(cut)} мм${otherValue > 0 ? `, другой конец — ${mmText(otherValue)} мм` : ""}`;
}

function EtkStripSizes({ card, operation, onSaved, onStart, onDirty }: { card: ProjectTechcard; operation: EtkOperation; onSaved: (updated: ProjectTechcard) => void; onStart?: () => void; onDirty?: (dirty: boolean) => void }) {
  const { strip, sides } = stripSides(operation);
  const initial = Object.fromEntries(sides.map(([, len, key]) => [key, String(strip[len] ?? "").replace(".", ",")]));
  const [values, setValues] = useState<Record<string, string>>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Правка — только другое значение: «5,50» поверх «5,5» не правка, флаг «не сохранено» не встаёт.
  const changed = sides.filter(([, , key]) => sizeValue(values[key] ?? "") !== sizeValue(initial[key]));
  const reportDirty = useRef(onDirty);
  reportDirty.current = onDirty;
  const dirty = changed.length > 0;
  useEffect(() => { reportDirty.current?.(dirty); }, [dirty]);
  useEffect(() => () => reportDirty.current?.(false), []);
  if (!hasStripSizes(operation)) return null;
  // Предел — до отправки: 0 или зачистка длиннее провода не уходят на сервер и не выпускают ревизию (TC-02).
  const limits = Object.fromEntries(changed.map(([, , key]) => [key, stripSizeProblem(operation, key, values)]));
  const blocked = Object.values(limits).some(Boolean);
  async function save() {
    onStart?.();
    setBusy(true); setError("");
    try {
      const updated = await techcardsApi.editSizes(card.id, card.version, etkOperationKey(operation),
        Object.fromEntries(changed.map(([, , key]) => [key, values[key].trim()])));
      // «Изменений нет» (та же версия): поля — как в ЭТК, несохранённого нет.
      if (updated.version === card.version) setValues(initial);
      onSaved(updated);
    } catch (reason) { setError(failureText(reason, "Размеры не сохранены")); } finally { setBusy(false); }
  }
  // Отказ о поле («Зачистка начала (сторона А): …») — под этим полем; иначе строкой под кнопкой.
  // Сервер зовёт сторону прежней буквой («сторона В») и у карты с «Б»: поле находят обе подписи.
  const errorSide = sides.find((side) => [side[3], stripLabel(operation, side)].some((label) => error.startsWith(`${label.split(",")[0]}:`)));
  // In the operation header, next to the strip values it changes: two short inputs and one button.
  return <div className="etk-sizes" role="group" aria-label="Размеры зачистки" data-reports-dirty="">
    {sides.map((side) => {
      const key = side[2], label = stripLabel(operation, side);
      const problem = limits[key] || (errorSide?.[2] === key ? error.slice(error.indexOf(":") + 1).trim() : "");
      return <label key={key}><small>{label}</small>
        <input inputMode="decimal" value={values[key]} disabled={busy} onChange={(event) => { setValues({ ...values, [key]: event.target.value }); setError(""); }}
          aria-invalid={Boolean(problem) || undefined} aria-describedby={problem ? `etk-size-error-${key}` : undefined} />
        {problem && <small id={`etk-size-error-${key}`} className="tc-field-error" role="alert">{problem}</small>}
      </label>;
    })}
    <button type="button" className="primary small" disabled={busy || !changed.length || blocked} onClick={() => void save()}>
      Сохранить размеры — ревизия {card.revision + 1}</button>
    {error && !errorSide && <p className="error-banner" role="alert">{error}</p>}
  </div>;
}

/** Электронная ТК: сверху схема ПФ (навигация; ЭТК без схемы — список операций слева), под ней выбранная операция,
 *  «← →» по маршруту и правка операции (SUPPLYMAP renderEtk_).
 *  В задании монтажника (`task`) — только операция задания: без списка операций слева, без «← Назад / Далее» и
 *  полосы маршрута (владелец 13.10: «слева не должно быть следующих операций»). */
function EtkView({ card, principal, taskIds, progress, progressTasks = [], progressTask, canEdit, canSizes = false, canTemplate = false, onSaved, onReturned, onRouteSaved, onAction, onDirty, onEditing, sketches, onSketches, sketchUrl, focus, task = false, bench = false, units, setupUnits, machineActions, machineError, allowMachineLoad = true, shell, onPrintSheet, headMenu }: {
  allowMachineLoad?: boolean;
  /** Лист с вкладками (не задание и не стол монтажника): «Операции» — оглавление и операция, «Схема ПФ» — схема; остальные вкладки ведёт `EtkSheet`. */
  shell?: {
    tab: EtkSheetTab; setTab: (tab: EtkSheetTab) => void; prefix: string; schemeTop?: ReactNode;
    /** Лист в окне: «Печать листа операции» живёт в нижней полосе, у операции её кнопки нет; номер выбранной операции — туда. */
    footer?: boolean; onPosition?: (position: number) => void;
  };
  /** ЭТК у стола монтажника (редизайн 10.12): сначала операция, схема ПФ и станки задания — свёрнутыми строками ниже. */
  bench?: boolean;
  machineActions?: TaskMachineActions | null;
  machineError?: string;
  units?: EtkSetupUnit[];
  setupUnits?: EtkSetupUnit[];
  /** Карточка ПФ в окне (`EtkSheet` в виде задания) читает ту же ЭТК; задания проекта — для кнопки «Открыть задание». */
  principal?: Principal; taskIds?: Record<string, string>;
  /** Ход производства по ключам блоков схемы (pfProgress); нет заданий — схема без хода. */
  progress?: Record<string, PfBlockProgress>;
  /** Действующие задания, по которым считан ход, — их номера называет строка над схемой. */
  progressTasks?: ProductionTask[];
  /** Задание монтажника, из которого открыто окно: строка «Получить / Сдать» под схемой берёт из него входы и коробки. */
  progressTask?: ProductionTask;
  card: ProjectTechcard; canEdit: boolean; canTemplate?: boolean; onSaved: (updated: ProjectTechcard, template?: boolean) => void; onReturned: (updated: ProjectTechcard) => void; onRouteSaved: (updated: ProjectTechcard) => void;
  /** Идёт правка операции: она на месте листа, остальное на листе скрыто. */
  onEditing?: (editing: boolean) => void;
  /** Действие на листе началось: прежнее «Операция сохранена» над ним уже не про него (обход 08.12, TC-15). */
  onAction?: () => void;
  /** Набранное и не сохранённое на листе (правка операции, размеры зачистки): `source` — что именно. */
  onDirty?: (source: string, dirty: boolean) => void;
  /** «ЭТК: правка размеров» — зачистка резки провода (`etksizes` или правка техкарт). */
  canSizes?: boolean;
  sketches: OperationSketch[]; onSketches: (cardVersion?: number) => void; sketchUrl: (key: string, at: string) => string; focus?: EtkFocus;
  task?: boolean;
  /** «Печать листа» у операции «У станка»: печатает лист этой операции (позиция в ЭТК). */
  onPrintSheet?: (position: number) => void;
  /** Окно задания на планшете и телефоне: режим и печать — в «⋯» шапки окна (`host`), операции задания — вкладками. */
  headMenu?: { host: HTMLElement | null; phone: boolean; info: string; items: Array<{ label: string; run: () => void }>; extra?: ReactNode };
}) {
  const archivedCodes = useContext(ArchivedOpsContext);
  const list = useMemo(() => operations(card.document), [card.document]);
  // «У станка» — и на листе с вкладками, и в задании монтажника, и у стола; «Полный по СТО» — прежняя карточка операции.
  const { mode } = useEtkSheetMode();
  const serial = useContext(MarkSerialContext);
  const [selected, setSelected] = useState(() => focusIndex(list, focus));
  const [editing, setEditing] = useState(false);
  const [toTemplate, setToTemplate] = useState(false);
  // «Открыть ЭТК этого ПФ»: документ одного ПФ — вид задания (его операции, схема, куда какой провод) в окне.
  const [pfDoc, setPfDoc] = useState<string | null>(null);
  // Вкладка «Схема ПФ» окна задания на планшете и телефоне: вместо операции показана схема.
  const [schemeTab, setSchemeTab] = useState(false);
  const main = useRef<HTMLDivElement>(null);
  const reportEditing = useRef(onEditing);
  reportEditing.current = onEditing;
  const editingNow = editing && Boolean(list[Math.min(selected, list.length - 1)]?.card);
  const wasEditing = useRef(false);
  useEffect(() => {
    reportEditing.current?.(editingNow);
    // Правка закрылась — назад к той же операции листа (окно ЭТК прокручено к ней).
    if (wasEditing.current && !editingNow) requestAnimationFrame(() => main.current?.scrollIntoView?.({ block: "start" }));
    wasEditing.current = editingNow;
  }, [editingNow]);
  useEffect(() => () => reportEditing.current?.(false), []);
  const reportPosition = shell?.onPosition;
  const positionNow = list.length ? (list[Math.min(selected, list.length - 1)].position || Math.min(selected, list.length - 1) + 1) : 0;
  useEffect(() => { if (positionNow) reportPosition?.(positionNow); }, [positionNow, reportPosition]);
  const route = useMemo(() => etkRouteOf(card.document), [card.document]);
  const batch = String(record(card.document?.kit).part_quantity ?? "");
  const parts = Number(batch.replace(",", ".")) || 1;
  const pins = useMemo(() => (route ? harnessPins(list) : {}), [route, list]);
  const sketchOf = useCallback((item: EtkOperation) => {
    const found = sketches.find((sketch) => sketch.operation_key === etkOperationKey(item));
    return found ? sketchUrl(etkOperationKey(item), found.uploaded_at) : "";
  }, [sketches, sketchUrl]);
  // Эскизы ПФ рисуются для всех блоков схемы: та же функция, пока ЭТК и картинки те же, — схема их не пересчитывает.
  const art = useCallback((group: EtkPfGroup, inputs: string[]) => etkPfArt({
    group, inputs, document: card.document, pins, batch: parts, image: (item) => sketchOf(item as EtkOperation),
    operations: group.ops.map((position) => list[position - 1]).filter(Boolean) as Array<Record<string, unknown>>,
  }), [card.document, pins, parts, sketchOf, list]);
  // Эскиз ПФ выбранной операции: у изделия это рисунок всего жгута — тоже не на каждую перерисовку.
  const pfArtFound = useMemo(() => {
    const at = Math.min(selected, list.length - 1);
    return at < 0 ? null : stationPfArt(card, list, list[at].position || at + 1, sketchOf);
  }, [card, list, selected, sketchOf]);
  if (!list.length) return null;
  const index = Math.min(selected, list.length - 1);
  const operation = list[index];
  const next = list[index + 1];
  const uploaded = sketches.find((item) => item.operation_key === etkOperationKey(operation));
  const several = task ? focusOperations(list, focus) : [];

  /** Операция из схемы ПФ (1-based позиция в ЭТК): открыть её; панель операции за краем экрана — подвести к ней. */
  function pick(position: number) {
    setSelected(Math.min(Math.max(position, 1), list.length) - 1);
    setEditing(false);
    // Со вкладки «Схема ПФ» — на вкладку операций: выбранная операция там.
    shell?.setTab("ops");
    requestAnimationFrame(() => {
      const panel = main.current;
      if (!panel) return;
      const top = panel.getBoundingClientRect().top;
      // Лист с оглавлением: операция выше края окна тоже подводится; прежний вид — только если она за нижним краем.
      if (top > window.innerHeight - 160 || (shell && top < 0)) panel.scrollIntoView?.({ behavior: "smooth", block: "start" });
    });
  }

  async function save(draft: OperationRecordEdit) {
    const updated = await techcardsApi.editOperation(card.id, card.version, etkOperationKey(operation), {
      ...operation,
      card: { ...operation.card, safety: draft.safety, defects: draft.defects, steps: draft.steps, tooling: draft.tooling },
    }, toTemplate);
    setEditing(false);
    setToTemplate(false);
    onSaved(updated, toTemplate);
  }

  // Схема ПФ — навигация ЭТК (владелец 17.10): блок ПФ с эскизом и операциями, щелчок по операции открывает её ниже.
  // ЭТК без схемы (до версии 3) — прежний список операций слева.
  const grouped = !task && route !== null;
  const subOf = (item: EtkOperation) => [navSub(item, !task), item.edited ? "правлена" : ""].filter(Boolean).join(" · ");
  // В блоке ПФ операция — своим названием из генератора («Надеть ТТК X4 «A6» — ТТК 12/4»), не именем карты («Монтаж»
  // дважды); нет строки генератора — название карты (владелец 17.10).
  const configOp = etkConfigOp(card.document as Record<string, unknown> | null);
  const pfTitle = (item: EtkOperation) => String(configOp(item as unknown as Record<string, unknown>).label ?? "").trim() || etkTitle(item);
  // Задание монтажника: схема ПФ под схемой Э4, сразу видна (владелец 20.10: «ему нужна схема ПФ и подсвечивание на том
  // этапе, где он»): его ПФ раскрыт и в рамке, его операции подсвечены; операции из схемы не открываются — только свои.
  const ownBlock = task && route ? route.blocks.find((block) => block.ops.includes(several[0] ?? index + 1))?.key : undefined;
  const taskScheme = task && route ? <EtkRouteDiagram route={route} list={list} batch={parts} current={several[0] ?? index + 1}
    marked={several.length ? several : [index + 1]} title={pfTitle} opNote={etkOpNote} art={art} zoomKey={card.id} progress={progress}
    strip={progressTask && ownBlock ? <PfWorkerStrip route={route} blockKey={ownBlock} task={progressTask} progress={progress?.[ownBlock]} /> : undefined} /> : null;
  // Куда какой провод: разъёмы только операций этого ПФ (Василий 01.12: «не нашёл, в какой контакт идёт провод»).
  const pfOps = several.length ? several : route?.blocks.find((block) => block.ops.includes(index + 1))?.ops ?? [index + 1];
  const pinRows = task ? etkPfPinRows(pfOps.map((position) => list[position - 1]).filter(Boolean)) : [];
  const pinTable = pinRows.length ? <EtkPfPins rows={pinRows} /> : null;
  const docBlock = pfDoc ? route?.blocks.find((block) => block.key === pfDoc) : undefined;
  // Номер ПФ — тот же, что на схеме и в задании (pfNumbering), не сохранённая метка уровня `docBlock.label`.
  const docNumber = docBlock && route ? pfNumbers(route).get(docBlock.key) ?? "" : "";
  const document = docBlock && docBlock.ops.length && principal ? <PageWindow label={`ЭТК ПФ ${docNumber} ${docBlock.name}`.replace(/\s+/g, " ").trim()} size="table" dismissable close={() => setPfDoc(null)}>
    <div className="panel etk-pf-doc">
      <div className="manual-stock-head"><h2>{`ПФ ${docNumber} · ${docBlock.name}`.replace(/\s+/g, " ")}</h2><button type="button" className="tc-edit-x" aria-label="Закрыть окно" onClick={() => setPfDoc(null)}>×</button></div>
      <EtkSheet card={card} principal={{ ...principal, permissions: { myops: "view" } }} onChange={() => undefined} task
        focus={{ position: docBlock.ops[0], positions: docBlock.ops, code: opCode(list[docBlock.ops[0] - 1] ?? {}) }} />
    </div>
  </PageWindow> : null;

  // Задание по ПФ: только его операции в порядке работы, каждая свёрнута до щелчка (инструкция не мешает списку).
  if (several.length && machineActions === undefined) {
    return <>{taskScheme}{pinTable}<div className="etk-task-ops" aria-label="Операции задания">{several.map((position) => {
      const item = list[position - 1];
      return <details key={`${etkOperationKey(item)}:${position}`} className="etk-task-op">
        <summary><span className="etk-no">{String(item.position || position).padStart(2, "0")}</span><b>{etkTitle(item)}</b>{navSub(item, false) && <small>{navSub(item, false)}</small>}</summary>
        {(() => {
          const itemSketch = <OperationSketchView cardId={card.id} operationKey={etkOperationKey(item)} canEdit={false} url={sketchUrl}
            sketch={sketches.find((sketch) => sketch.operation_key === etkOperationKey(item))} onChanged={onSketches} />;
          return mode === "station"
            ? <EtkOperationStation operation={item as Record<string, unknown>} allOps={list as Array<Record<string, unknown>>} archived={isArchivedOperation(item as Record<string, unknown>, archivedCodes)}
              document={card.document as Record<string, unknown> | null} number={item.position || position} total={list.length}
              slots={{ ...stationSlots({ operation: item, number: item.position || position, batch, route, units, setupUnits }, serial),
                sketch: itemSketch, print: onPrintSheet ? () => onPrintSheet(item.position || position) : undefined }} />
            : <EtkOperationCard operation={item} number={item.position || position} total={list.length} batch={batch} route={route} units={units} setupUnits={setupUnits} showCode={false}
              sketch={itemSketch} document={card.document as Record<string, unknown> | null} />;
        })()}
      </details>;
    })}</div></>;
  }

  // «Править операцию» — на месте листа ЭТК (стандарт окна 09.12: окно над окном — только вопрос): строка таблицы,
  // схема ПФ и «Назад / Далее» на время правки скрыты, набранное не пропадает молча; «Отмена» / × / Esc — назад к листу.
  if (editing && operation.card) return <TcCardEditForm
      key={`${card.id}:${etkOperationKey(operation)}`}
      code={opCode(operation)}
      number={operation.position || index + 1}
      nameEditable={false}
      initial={editDraft(operationName(operation), operation.card)}
      window={{
        title: `Правка операции ${operation.position || index + 1} «${operationName(operation, card.document)}»`,
        subtitle: `${card.project} · ${card.item_index} · ревизия ${card.revision}`,
        tooltip: opCode(operation) ? `Карта операции ${opCode(operation)}` : undefined,
      }}
      requireChange
      extraChanged={toTemplate && (Boolean(operation.edited) || operation.card_source === "edited")}
      saveLabel={`Сохранить ревизию ${card.revision + 1}${toTemplate ? " и шаблон" : ""}`}
      // Текст правки не менялся — в ЭТК нечего ревизовать, в шаблон уходит прежняя правка этой ЭТК.
      extraLabel="Сохранить в шаблон"
      confirmSave={toTemplate ? ETK_TO_TEMPLATE_CONFIRM : ""}
      // Сервер уже знает, что правку этой операции в шаблон не примет, — вместо галочки причина и что делать.
      extra={!canTemplate || !record(operation).template_id || operation.card_source === "snapshot" ? null
        : card.template_refusals?.[etkOperationKey(operation)] ? <span className="tc-no-template" role="note"><b>В шаблон не сохранить.</b> {card.template_refusals[etkOperationKey(operation)]}</span>
        : <label className="tc-to-template">
          <input type="checkbox" checked={toTemplate} onChange={(event) => setToTemplate(event.target.checked)} /> Сохранить также в шаблон
        </label>}
      context={editContext(operation, String(record(card.document?.kit).part_quantity ?? ""),
        uploaded ? sketchUrl(etkOperationKey(operation), uploaded.uploaded_at) : "", card.document as Record<string, unknown> | null)}
      onCancel={() => { setEditing(false); setToTemplate(false); }}
      onSave={save}
      onDirtyChange={onDirty ? (dirty) => onDirty("operation", dirty) : undefined}
    />;

  // Вкладка «Схема ПФ»: схема или правка ПФ — выбор в EtkPfSchemeHost.
  const progressLine = route && progress && !task ? pfProgressSummary(progress, route.blocks.length, progressTasks) : "";
  const navigation = grouped && route ? <EtkPfSchemeHost card={card} route={route} list={list} batch={parts} current={index + 1} onPick={pick}
    title={pfTitle} opNote={etkOpNote} art={art} onOpenPf={principal ? setPfDoc : undefined}
    taskHref={taskIds ? (key) => (taskIds[key] ? `?section=production&task=${encodeURIComponent(taskIds[key])}` : null) : undefined}
    canEdit={canEdit} onEditStart={onAction} onRouteSaved={onRouteSaved} progress={progress} headNote={progressLine}
    onDirty={onDirty ? (dirty) => onDirty("scheme", dirty) : undefined}
    onListPick={(position) => { setSelected(position); setEditing(false); shell?.setTab("ops"); }} listTitle={etkTitle} listSub={subOf} /> : taskScheme;
  // Правка размеров зачистки — в «Полном по СТО», не в шапке листа «У станка»: там только название, строка «операция N из M» и «Править операцию».
  const sizesShown = canSizes && !task && mode !== "station";
  const opActions = card.status === "Выдана" && ((canEdit && operation.card) || (sizesShown && hasStripSizes(operation))) ? <>
    {sizesShown && <EtkStripSizes key={`${etkOperationKey(operation)}:${card.version}`} card={card} operation={operation} onSaved={onSaved} onStart={onAction}
      onDirty={onDirty ? (dirty) => onDirty("sizes", dirty) : undefined} />}
    {canEdit && operation.card && <button className="secondary small" onClick={() => { onAction?.(); setToTemplate(false); setEditing(true); }}>Править операцию</button>}
    {canEdit && operation.card && operation.card_source === "edited" && Boolean(record(operation).template_id) && <EtkReturnToTemplate
      key={`return:${etkOperationKey(operation)}:${card.version}`} card={card} operationKey={etkOperationKey(operation)}
      title={`операции ${operation.position || index + 1} «${operationName(operation, card.document)}»`} onStart={onAction} onReturned={onReturned} />}
  </> : null;
  // Загрузка картинки — тому, кто правит карту (то же право, что у «Править операцию»), и только в «Полном по СТО»: у станка полоса не нужна.
  const opSketch = <OperationSketchView cardId={card.id} operationKey={etkOperationKey(operation)} canEdit={canEdit && mode !== "station"} url={sketchUrl}
    sketch={sketches.find((item) => item.operation_key === etkOperationKey(operation))} onChanged={onSketches} onStart={onAction} />;
  /** Эскиз ПФ операции «У станка», когда у самой операции рисунка нет. */
  const operationPfArt: EtkStationSlots["pfArt"] = pfArtFound
    ? { title: `Эскиз ПФ ${pfArtFound.group.label} «${pfArtFound.group.name.trim()}» — на изделие`, node: <PfArtView art={pfArtFound.art} /> } : null;
  // Оглавление — короткая строка на операцию («Резка трубок ТУТ»); полная метка — в подсказке и в шапке операции.
  const fullTitle = grouped ? pfTitle : etkTitle;
  const shortTitles = etkOpShortLabels(list.map((item) => fullTitle(item)));
  const toc = shell ? <EtkToc groups={etkTocGroups(route, list, (_item, at) => shortTitles[at], undefined, fullTitle)} selected={index} onPick={(at) => pick(at + 1)} /> : null;
  const view = <div className={task ? "etk-wrap etk-wrap-task" : shell ? "etk-wrap etk-wrap-shell" : grouped ? "etk-wrap etk-wrap-pf" : "etk-wrap"}>
    {toc}
    {!task && !grouped && !shell && <nav className="etk-nav-route" aria-label="Маршрут ЭТК">{list.map((item, position) =>
      <button key={`${etkOperationKey(item)}:${position}`} className={position === index ? "on" : ""} onClick={() => { setSelected(position); setEditing(false); }}>
        <span className="etk-no">{String(item.position || position + 1).padStart(2, "0")}</span>
        <span>{etkTitle(item)}{(navSub(item) || item.edited) && <small>{[navSub(item), item.edited ? "правлена" : ""].filter(Boolean).join(" · ")}</small>}</span>
      </button>)}
    </nav>}
    <div className="etk-main" ref={main}>
      {mode === "station"
        ? <EtkOperationStation operation={operation as Record<string, unknown>} allOps={list as Array<Record<string, unknown>>} archived={isArchivedOperation(operation as Record<string, unknown>, archivedCodes)}
          document={card.document as Record<string, unknown> | null} number={operation.position || index + 1} total={list.length}
          slots={{ ...stationSlots({ operation, number: operation.position || index + 1, batch, route, units, setupUnits }, serial),
            actions: opActions, sketch: opSketch, pfArt: operationPfArt,
            print: onPrintSheet && !shell?.footer && !headMenu ? () => onPrintSheet(operation.position || index + 1) : undefined }} />
        : <EtkOperationCard operation={operation} number={operation.position || index + 1} total={list.length}
          batch={batch} route={route} units={units} setupUnits={setupUnits} showCode={!task}
          allOps={list as Array<Record<string, unknown>>} pfArt={operationPfArt}
          actions={opActions} sketch={opSketch} document={card.document as Record<string, unknown> | null} />}
      {!task && <div className="etk-nav">
        <button className="secondary small" disabled={!index} onClick={() => setSelected(index - 1)}>← Назад</button>
        <button className="secondary small" disabled={!next} onClick={() => setSelected(index + 1)}>Далее: {next ? etkTitle(next) : "—"} →</button>
      </div>}
    </div>
  </div>;
  const taskList = task && machineActions !== undefined ? <TaskOperationList
    list={several.length ? several.map((position) => list[position - 1]) : [operation]}
    context={machineActions} error={machineError} allowMachineLoad={allowMachineLoad} selected={operation.position || index + 1} pick={pick} /> : null;
  // Макеты 04/05: у задания из нескольких операций ПФ — вкладки «8 · Монтаж в X1 | 9 · Метка A6 | Схема ПФ»; у задания из одной операции вкладок нет.
  const tabsOn = Boolean(bench && headMenu && several.length > 1);
  const nowPosition = operation.position || index + 1;
  const opTabs = tabsOn ? <div className="etk-op-tabs" role="tablist" aria-label="Операции задания">
    {several.map((position) => {
      const on = !schemeTab && (list[position - 1].position || position) === nowPosition;
      return <button key={position} type="button" role="tab" aria-selected={on} className={on ? "on" : undefined} title={etkTitle(list[position - 1])}
        onClick={() => { setSchemeTab(false); pick(position); }}>{list[position - 1].position || position} · {shortTitles[position - 1]}</button>;
    })}
    {navigation && <button type="button" role="tab" aria-selected={schemeTab} className={schemeTab ? "on" : undefined} onClick={() => setSchemeTab(true)}>Схема ПФ</button>}
  </div> : null;
  const menu = bench && headMenu?.host ? createPortal(
    <EtkHeadMenu info={headMenu.info} withMode={headMenu.phone}
      items={[...(onPrintSheet ? [{ label: "Печать листа операции", run: () => onPrintSheet(nowPosition) }] : []), ...headMenu.items]}>{headMenu.extra}</EtkHeadMenu>,
    headMenu.host) : null;
  if (bench) return <>{menu}{opTabs}{tabsOn && schemeTab ? navigation : <>{view}{pinTable}</>}
    {navigation && !tabsOn && <details className="etk-bench-more"><summary>Где эта операция в изделии — схема ПФ</summary>{navigation}</details>}
    {taskList && (several.length > 1 ? taskList : <details className="etk-bench-more"><summary>Станки задания</summary>{taskList}</details>)}
    {document}</>;
  if (shell) return <>
    <div {...etkPanelProps(shell.prefix, "ops")} hidden={shell.tab !== "ops"}>{view}</div>
    <div {...etkPanelProps(shell.prefix, "scheme")} className="etk-scheme-panel" hidden={shell.tab !== "scheme"}>{shell.schemeTop}{navigation}</div>
    {document}</>;
  return <>{navigation}{pinTable}{taskList}{view}{document}</>;
}

function stamp(value: string | null | undefined) {
  return formatDateTime(value);
}

/** Непринятые предупреждения выданной ЭТК (ETK-MACHINE, 22.12.2026): «Полный по СТО» и тот, кто правит техкарты, видят
 *  плашку со списком; «У станка» без права правки — одну строку, список раскрывается по щелчку. Работу у станка они не
 *  меняют: исправляет или принимает их технолог. */
function OpenWarnings({ items, full }: { items: Array<{ id: string; title: string; text: string }>; full: boolean }) {
  const { mode } = useEtkSheetMode();
  const rows = <ul>{items.map((item) => <li key={item.id}>{item.title}. {item.text}</li>)}</ul>;
  if (full || mode === "full") return <div className="warning-inline etk-open-warnings" role="status">
    <strong>Есть непринятые предупреждения: {items.length}.</strong> Исправьте их или примите с причиной: «Пересобрать» → «Проверить ЭТК».
    {rows}
  </div>;
  return <details className="etk-open-chip">
    <summary>Непринятые предупреждения: {items.length} — исправит технолог</summary>
    {rows}
  </details>;
}

/** Вкладка «ТК КБn»: одна строка о карте и действия, схема жгута один раз, схема ПФ и операция под ней, журнал
    ревизий свёрнут. Правят операции здесь («Править операцию»); пересборка — в «Генераторе». */
export type EtkSketchSource = { list: () => Promise<{ items: OperationSketch[] }>; url: (operationKey: string, at: string) => string };

export function EtkSheet({ card, principal, title, focus, progressTask, task = false, bench = false, compactHead = false, headActions, taskId, serial, units, setupUnits, onChange, onRebuild, sketchSource, machineActions, machineError, allowMachineLoad, onDirtyChange, onEditingChange, headMenu }: {
  allowMachineLoad?: boolean;
  /** Окно хозяина уже показывает изделие, проект и статус: шапка листа — только ревизия, тираж и действия, в одну строку с вкладками. */
  compactHead?: boolean;
  /** Кнопка хозяина листа в группе действий шапки (карточка проекта: «Открыть лист ТК»). */
  headActions?: ReactNode;
  /** Есть ли на листе набранная и не сохранённая правка (окно «Править операцию», размеры зачистки): true, пока есть;
   *  false после сохранения, отмены, смены карты и закрытия листа. Окно ЭТК снаружи спрашивает по нему перед закрытием. */
  onDirtyChange?: (dirty: boolean) => void;
  /** Правка операции открыта на месте листа: окно с листом прячет своё (шапку, генератор) до её закрытия. */
  onEditingChange?: (editing: boolean) => void;
  /** ЭТК у стола монтажника: операция первой, схема Э4 и схема ПФ — ниже, свёрнутыми. */
  bench?: boolean;
  /** Окно ЭТК у стола на планшете и телефоне: строка листа (режим, печать) уходит в «⋯» шапки окна, `host` — его место; `extra` — то, что окно добавляет в меню. */
  headMenu?: { host: HTMLElement | null; phone: boolean; extra?: ReactNode };
  machineActions?: TaskMachineActions | null;
  machineError?: string;
  card: ProjectTechcard; principal: Principal; title?: ReactNode; focus?: EtkFocus;
  /** Окно задания: само задание — ход его операций на блоках схемы. */
  progressTask?: ProductionTask;
  /** Задание монтажника: только операция `focus`, схема — вид Э4. */
  task?: boolean;
  /** Задание, чьей карточке принадлежит ЭТК: схема Э4 читает чертёж маршрутом заданий. */
  taskId?: string;
  /** Номера изделий задания: «№ изделия» в надписях меток разворачивается в них; без задания — «№ по партии». */
  serial?: MarkSerialRange;
  /** Task view: ready setups of concrete units replace «любой свободный …» in the tooling rows. */
  units?: EtkSetupUnit[];
  /** Card view: units set up on open tasks per position (screen only; the print does not get them). */
  setupUnits?: EtkSetupUnit[];
  onChange: (card: ProjectTechcard) => void; onRebuild?: () => void;
  /** Откуда брать эскизы; по умолчанию раздел техкарт. Монтажнику экран «Мои задания» даёт свой источник. */
  sketchSource?: EtkSketchSource;
}) {
  const stdFigures = useStdFigures();
  const onDirty = useDirtySources(onDirtyChange);
  const source: EtkSketchSource = useMemo(() => sketchSource ?? {
    list: () => techcardsApi.sketches(card.id),
    url: (operationKey, at) => techcardsApi.sketchUrl(card.id, operationKey, at),
  }, [sketchSource, card.id]);
  const [revisions, setRevisions] = useState<TechcardRevision[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [markingOpen, setMarkingOpen] = useState(false);
  // Карточка проекта: какие ПФ уже запущены в производство — кнопка «Открыть задание» у блока ПФ. Без права на
  // «Производство» или без заданий кнопки нет; сбой чтения её не ломает.
  const [taskIds, setTaskIds] = useState<Record<string, string>>({});
  // Задания этой карточки (лист ТК) или то задание, из которого открыто окно (`progressTask`) — ход на блоках схемы.
  const [cardTasks, setCardTasks] = useState<ProductionTask[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const seeTasks = !task && canSee(principal, "production");
  useEffect(() => {
    if (!seeTasks) return;
    let live = true;
    productionApi.list().then((result) => {
      if (!live) return;
      const found: Record<string, string> = {};
      [...result.tasks].sort((a, b) => String(a.created_at).localeCompare(String(b.created_at))).forEach((entry) => {
        if (entry.project !== card.project || entry.item !== card.item_index) return;
        entry.operations.forEach((operation) => { if (operation.stage_key) found[operation.stage_key] = entry.id; });
      });
      setTaskIds(found);
      setCardTasks(result.tasks.filter((entry) => entry.project === card.project && entry.item === card.item_index));
    }).catch(() => undefined);
    return () => { live = false; };
  }, [seeTasks, card.project, card.item_index]);
  // Лист ТК — документ: ход только по действующим заданиям карточки; окно задания — именно это задание.
  const current = useMemo(() => activeTasks(cardTasks), [cardTasks]);
  const hasProgress = task ? Boolean(progressTask) : current.length > 0;
  useEffect(() => {
    if (!hasProgress) return;
    let live = true;
    productionApi.operators().then((result) => {
      if (live) setNames(Object.fromEntries(result.operators.map((item) => [item.id, item.name])));
    }).catch(() => undefined);
    return () => { live = false; };
  }, [hasProgress]);
  const progress = useMemo(() => (!hasProgress ? undefined
    : task ? pfProgress([progressTask as ProductionTask], { taskId: progressTask?.id, names }) : pfProgress(current, { names })),
  [hasProgress, task, progressTask, current, names]);
  const canEdit = principal.permissions.techcards === "edit";
  // «ЭТК: правка размеров» also needs «Техкарты проектов» on view (backend techcards/api.py edit_project_etk_sizes).
  const canSizes = canEdit || (principal.permissions.etksizes === "edit" && principal.permissions.techcards === "view");
  const canGenerate = Boolean(principal.permissions.tcgen);
  const list = useMemo(() => operations(card.document), [card.document]);
  const issued = card.status === "Выдана";
  const [sketches, setSketches] = useState<OperationSketch[]>([]);
  // «Что изменилось» раскрыто в строке журнала (id ревизии); правка операции на месте листа.
  const [changed, setChanged] = useState("");
  const [editing, setEditing] = useState(false);
  const [issueAsk, setIssueAsk] = useState(false);
  // Лист с вкладками — только у выданной/собранной ЭТК в карточке; задание и стол монтажника держат прежний вид.
  const shellOn = !task && !bench && list.length > 0;
  const [tab, setTab] = useState<EtkSheetTab>("ops");
  const tabsId = useId();
  useEffect(() => setTab("ops"), [card.id]);
  // «Настроить ПФ» (обход 21.12, TC-13): вкладка «Схема ПФ» и её «Править схему» — та же кнопка, что у технолога на вкладке.
  const [pfSetup, setPfSetup] = useState(false);
  useEffect(() => {
    if (!pfSetup || tab !== "scheme") return;
    setPfSetup(false);
    const panel = window.document.getElementById(`${tabsId}-panel-scheme`);
    const edit = [...(panel?.querySelectorAll("button") ?? [])].find((button) => button.textContent?.trim() === "Править схему");
    edit?.click();
  }, [pfSetup, tab, tabsId]);
  const reportEditing = useRef(onEditingChange);
  reportEditing.current = onEditingChange;
  const editingChanged = useCallback((value: boolean) => { setEditing(value); reportEditing.current?.(value); }, []);
  // Журнал ревизий читает только тот, кому открыт раздел «Техкарты проектов»: монтажнику в «Моих заданиях» и окне
  // «Инструкция» он не нужен, и запрос без права давал 403 на каждом открытии ЭТК (обход 08.12, myops-11/F13).
  const readsJournal = canSee(principal, "techcards");
  useEffect(() => {
    if (!readsJournal) { setRevisions([]); return; }
    let live = true;
    void techcardsApi.revisions(card.id).then((result) => { if (live) setRevisions(result.items); }).catch(() => { if (live) setRevisions([]); });
    return () => { live = false; };
  }, [card.id, card.version, readsJournal]);
  // Черновик ЭТК, чей проект удалён: выдавать нечего и не из чего пересобрать — только смотреть (обход 08.12, TC-23).
  const goneProject = useGoneProject(card, canEdit && !issued && Boolean(card.document) && !task);
  const loadSketches = () => void source.list().then((result) => setSketches(result?.items ?? [])).catch(() => setSketches([]));
  useEffect(loadSketches, [card.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // Новый или убранный эскиз снимает пометку «Длина изменилась — проверьте эскиз»: карта получает новую версию.
  const sketchesChanged = (cardVersion?: number) => {
    loadSketches();
    if (cardVersion !== undefined && cardVersion !== card.version) void techcardsApi.get(card.id).then(onChange).catch(() => undefined);
  };

  // ЭТК не выходит с предупреждением, которое не исправили и не приняли: «Выпустить ЭТК» листа открывает то же окно,
  // что генератор (одна причина на все), и выпускает с этими принятыми — без похода в генератор.
  const openWarnings = openDocumentWarnings(card.document);
  const bannerShown = issued && !task && readsJournal && openWarnings.length > 0;
  const buildWarnings = etkBuildWarnings(card.document, bannerShown);
  // Неснимаемое принятием (способ оплёток G4, операция без карточки): выпуск закрыт с причиной, окно принятия не открывается.
  const issueStop = issueStopText(openWarnings);
  function issueClick() {
    if (issueStop) return;
    if (openWarnings.length) { setIssueAsk(true); return; }
    void issue();
  }

  async function issue(accepted: AcceptedEntry[] = []) {
    if (busy) return;
    setIssueAsk(false);
    setBusy(true); setError(""); setNotice("");
    try {
      onChange(await techcardsApi.issue(card.id, card.version, accepted));
      setNotice(accepted.length ? `ЭТК выпущена · ревизия 1 · принято как есть: ${accepted.length}` : "ЭТК выпущена · ревизия 1");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ЭТК не выдана");
    } finally { setBusy(false); }
  }

  const sketchLinks = () => Object.fromEntries(sketches.map((item) =>
    [item.operation_key, window.location.origin + source.url(item.operation_key, item.uploaded_at)]));
  const canPrint = useCanPrint();
  // Коды операций в архиве — для пометки «операция в архиве» на листе и в печати. Нет прав или связи — без пометки.
  const [archivedCodes, setArchivedCodes] = useState<ReadonlySet<string>>(() => new Set());
  useEffect(() => {
    let alive = true;
    Promise.resolve().then(() => techcardsApi.archivedOperationCodes())
      .then((result) => { if (alive && Array.isArray(result?.codes)) setArchivedCodes(new Set(result.codes)); }, () => undefined);
    return () => { alive = false; };
  }, [card.id]);
  const labelsPage = serial ? etkMarkLabelsPage(card, serial) : null;
  // Лист операции для стола: рисунок, числа, шаги, проверки. Эскиз ПФ и своя картинка — абсолютными ссылками (печать в iframe).
  const printSheets = (positions?: number[]) => {
    const image = (item: EtkOperation) => {
      const found = sketches.find((sketch) => sketch.operation_key === etkOperationKey(item));
      return found ? window.location.origin + source.url(etkOperationKey(item), found.uploaded_at) : "";
    };
    printStationSheets(`Листы операций ${card.project} ${card.item_index}`, card, {
      revisions, sketches: sketchLinks(), positions, archived: archivedCodes,
      pfArt: (position) => { const found = stationPfArt(card, list, position, image); return found ? renderToStaticMarkup(<PfArtView art={found.art} />) : ""; },
    });
  };
  const linkScheme = etkLinkScheme(card.document);
  const serialContext = serial && labelsPage ? {
    range: serial, print: canPrint ? () => taskId ? setMarkingOpen(true) : openPrintDocument(`Надписи ${card.project} ${card.item_index}`, [labelsPage]) : undefined,
  } : null;

  async function markingSource() {
    if (!taskId) throw new Error("Откройте выданную инструкцию задания");
    return markingTaskSource(taskId, focus);
  }

  const [position, setPosition] = useState(1);
  const printFullSet = () => openPrintDocument(`ТК ${card.project} ${card.item_index}`, etkPrintPages(card, revisions, sketchLinks(), serial,
    stdFigures ? { index: stdFigures, base: window.location.origin } : null, units, archivedCodes));
  const actions = <>
      {headActions}
      {canPrint && list.length > 0 && (!task && !bench
        ? <EtkPrintMenu items={[{ label: "Комплект ТД (полный)", run: printFullSet }, { label: "Листы операций", run: () => printSheets() }]} />
        : <button className="secondary small etk-print-btn" onClick={printFullSet}>Печать / PDF</button>)}
      {canPrint && taskId && labelsPage && <button type="button" className="secondary small" aria-haspopup="dialog" onClick={() => setMarkingOpen(true)}>Печать надписей</button>}
      {canGenerate && onRebuild && <button className="secondary small" onClick={onRebuild}>Пересобрать</button>}
      {canEdit && !issued && card.document && issueStop && <span className="tone-warn" role="status">{issueStop}</span>}
      {canEdit && !issued && card.document && <button className="primary small" disabled={busy || goneProject || !!issueStop}
        title={goneProject ? `Проекта ${card.project} больше нет — ЭТК не выпустить` : issueStop || undefined} onClick={issueClick}>Выпустить ЭТК</button>}
  </>;
  const harness = !bench ? <HarnessView value={topology(card.document)} list={list} connections={etkDocumentConnectionRows(card.document)} document={card.document}
      raw={card.document?.connections} scheme={linkScheme} task={task ? { project: card.project, index: card.item_index, taskId } : undefined} /> : null;
  const route = shellOn ? etkRouteOf(card.document) : null;
  const batchText = String(record(card.document?.kit).part_quantity ?? "").trim();
  const revisionLine = issued ? etkRevisionLine(card, revisions, stamp) : `черновик от ${stamp(card.updated_at)}, не выпущен`;
  // Нижняя полоса окна: «Ред. 3 от 09.12.2026 · изменена операция 8». Что изменено — из журнала этой ревизии; нет списка — только ревизия и дата.
  const footerInfo = (() => {
    if (!issued) return `Черновик от ${formatDay(card.updated_at)}, не выпущен`;
    const own = revisions.find((item) => item.revision === card.revision);
    const keys = new Map(list.map((item, at) => [etkOperationKey(item), item.position || at + 1]));
    const changes = own ? revisionSummary(own.diff, (key) => keys.get(key) ?? null, list.length) : "";
    return [`Ред. ${card.revision} от ${formatDay(currentRevisionStamp(card, revisions))}`, changes || (card.revision === 1 ? "выпуск" : "")].filter(Boolean).join(" · ");
  })();
  const headTools = bench && task && headMenu ? {
    host: headMenu.host, phone: headMenu.phone, extra: headMenu.extra,
    info: [`${card.project} · ${card.item_index}`, countLabel(list.length, ["операция", "операции", "операций"]), revisionLine].join(" · "),
    items: [
      ...(canPrint && list.length > 0 ? [{ label: "Печать комплекта (PDF)", run: printFullSet }] : []),
      ...(canPrint && taskId && labelsPage ? [{ label: "Печать надписей", run: () => setMarkingOpen(true) }] : []),
    ],
  } : undefined;
  const footerActions = shellOn && compactHead ? <EtkSheetFooter info={footerInfo} title={revisionLine} hidden={editing}
    left={<>{headActions}{canGenerate && onRebuild && <button type="button" className="secondary small" onClick={onRebuild}>Пересобрать</button>}</>}>
    {/* Вкладка «Комплект ТД (ЕСТД)» печатает своё — листы ЭТК там не предлагаются (обход 21.12, TC-15: пять кнопок печати). */}
    {canPrint && list.length > 0 && tab !== "td" && <>
      {tab === "ops" && <button type="button" className="secondary" onClick={() => printSheets([position])}>Печать листа операции</button>}
      <button type="button" className="secondary" onClick={() => printSheets()}>Листы всех операций</button>
      <button type="button" className="primary" onClick={printFullSet}>Печать комплекта</button>
    </>}
    {canEdit && !issued && card.document && issueStop && <span className="tone-warn" role="status">{issueStop}</span>}
    {canEdit && !issued && card.document && <button type="button" className="primary" disabled={busy || goneProject || !!issueStop}
      title={goneProject ? `Проекта ${card.project} больше нет — ЭТК не выпустить` : issueStop || undefined} onClick={issueClick}>Выпустить ЭТК</button>}
  </EtkSheetFooter> : null;
  const tabs: EtkTabSpec[] = [
    { id: "ops", label: "Операции", count: list.length },
    route ? { id: "scheme", label: "Схема ПФ", count: route.blocks.length } : { id: "scheme", label: "Схема" },
    { id: "td", label: "Комплект ТД (ЕСТД)" },
    { id: "journal", label: "Журнал", count: revisions.length },
  ];
  const journal = revisions.map((revision) => {
        const open = changed === revision.id;
        const listed = revisionChanges(revision.diff).length > 0;
        const accepted = revisionAccepted(revision.diff);
        return <div key={revision.id} className="etk-rev">
          <div className="etk-rev-row">
            <span><strong>Ревизия {revision.revision}</strong> · {revision.reason}</span>
            <span className="muted">{stamp(revisionStamp(revision))} · {revisionActor(revision)}</span>
            {listed && <button type="button" className="secondary small" aria-expanded={open} aria-controls={`etk-rev-changes-${revision.id}`}
              onClick={() => setChanged(open ? "" : revision.id)}>{open ? "Свернуть" : "Что изменилось"}</button>}
          </div>
          {/* Принятое как есть этой ревизией — строкой журнала: что, почему, кто и когда (ставит сервер). */}
          {accepted.length > 0 && <ul className="etk-rev-accepted" aria-label={`Принято как есть в ревизии ${revision.revision}`}>
            {accepted.map((item, index) => <li key={index}>Принято как есть: {item.text} — {item.reason}
              {(item.by || item.at) && <span className="muted"> — {[item.by, item.at ? stamp(item.at) : ""].filter(Boolean).join(", ")}</span>}</li>)}
          </ul>}
          {listed && open && <RevisionChanges id={`etk-rev-changes-${revision.id}`} revision={revision} />}
        </div>;
      });

  return <ArchivedOpsContext.Provider value={archivedCodes}><MarkSerialContext.Provider value={serialContext}><EtkFoldScope user={principal.user.id}><EtkSheetModeProvider user={principal.user.id}><EtkSheetRoot shell={shellOn}>
    <div className="etk-part" hidden={editing}>
    {shellOn ? (!compactHead && <EtkSheetHead card={card} batch={batchText} revisionText={revisionLine}>{actions}</EtkSheetHead>)
      : headTools ? null : <div className="etk-top">
        <div className="etk-title">{title ?? <strong>{card.project} · {card.item_index}</strong>}
          <span className="muted">{countLabel(list.length, ["операция", "операции", "операций"])} · {issued ? etkRevisionLine(card, revisions, stamp) : card.document ? `черновик от ${stamp(card.updated_at)}, не выпущен` : "ЭТК не собрана"}</span></div>
        {(task || bench) && <EtkModeSwitch labelled={false} />}
        {actions}
      </div>}
    {issueAsk && <IssueWarningsWindow items={openWarnings} label="Выпустить ЭТК" close={() => setIssueAsk(false)}
      onIssue={(reason) => void issue(openWarnings.map((item) => ({ key: item.id, text: `${item.title}. ${item.text}`, reason })))} />}
    {/* Выданная ЭТК с предупреждением, которое появилось при автоматической ревизии и никем не принято. */}
    {bannerShown && <OpenWarnings items={openWarnings} full={canEdit} />}
    {/* Схема «ПФ на операцию» (до разбивки) — то же, что чип списка «ПФ не настроены», теперь и в окне карты (TC-13). */}
    {shellOn && canEdit && pfPending(card) && <div className="warning-inline etk-pf-pending" role="status">
      <span>ПФ не настроены — разложите операции по ПФ. </span>
      <button type="button" className="secondary small" onClick={() => { setTab("scheme"); setPfSetup(true); }}>Настроить ПФ</button>
    </div>}
    {goneProject && <div className="warning-inline etk-gone" role="status"><p>Проект {card.project} удалён — черновик ЭТК {card.item_index} можно только посмотреть: выдать или пересобрать его нельзя. Удалить черновик — кнопкой «Удалить черновик ЭТК» в блоке генератора.</p></div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    {card.review_note && <div className="warning-inline etk-review" role="status"><strong>Нужна проверка технолога:</strong> {reviewNoteText(card.review_note)}</div>}
    {buildWarnings.length > 0 && <details className="etk-warnings"><summary>{bannerShown ? "Принятые предупреждения сборки" : "Предупреждения сборки"} · {buildWarnings.length}</summary>
      {buildWarnings.map((warning) => <div key={warning}>{warning}</div>)}</details>}
    {!shellOn && harness}
    {shellOn && <div className={compactHead ? "etk-tabbar etk-tabbar-compact" : "etk-tabbar"}>
      <EtkTabs prefix={tabsId} tabs={tabs} value={tab} onChange={setTab} />
      <EtkModeSwitch />
    </div>}
    </div>
    <EtkView key={card.id} shell={shellOn ? { tab, setTab, prefix: tabsId, schemeTop: harness, footer: compactHead, onPosition: setPosition } : undefined} card={card} principal={task ? undefined : principal} taskIds={seeTasks ? taskIds : undefined} progress={progress} progressTasks={current} progressTask={task ? progressTask : undefined} canEdit={canEdit} canSizes={canSizes} canTemplate={principal.permissions.erptctpl === "edit"} focus={focus} task={task} bench={bench} units={units} setupUnits={setupUnits} machineActions={machineActions} machineError={machineError} allowMachineLoad={allowMachineLoad} sketches={sketches} onSketches={sketchesChanged} sketchUrl={source.url} onPrintSheet={canPrint && list.length > 0 ? (position) => printSheets([position]) : undefined} headMenu={headTools}
      onAction={() => { setNotice(""); setError(""); }}
      onDirty={onDirtyChange ? onDirty : undefined}
      onEditing={editingChanged}
      onSaved={(updated, template) => {
        // Тот же номер версии — сервер ничего не записал в ЭТК: правки по сути не было, ревизии нет (с «в шаблон» —
        // записан только шаблон операции).
        if (updated.version === card.version) {
          setNotice(template ? "Шаблон операции сохранён · в ЭТК изменений нет, ревизия не создана" : "Изменений нет — ревизия не создана");
          return;
        }
        onChange(updated);
        setNotice(`Операция сохранена${updated.status === "Выдана" ? ` · ревизия ${updated.revision}` : ""}`);
      }} onReturned={(updated) => {
        onChange(updated);
        setNotice(`Операция возвращена к шаблону · ревизия ${updated.revision}`);
      }} onRouteSaved={(updated) => {
        if (updated.version === card.version) { setNotice("Изменений нет — ревизия не создана"); return; }
        onChange(updated);
        setNotice(`ПФ сохранены${updated.status === "Выдана" ? ` · ревизия ${updated.revision}` : ""}`);
      }} />
    <div className="etk-part" hidden={editing}>
    {bench && <HarnessView value={topology(card.document)} list={list} connections={etkDocumentConnectionRows(card.document)} document={card.document}
      raw={card.document?.connections} scheme={linkScheme} task={task ? { project: card.project, index: card.item_index, taskId } : undefined} />}
    {!list.length && <div className="etk-empty">ЭТК ещё не собрана: в генераторе — «Проверить ЭТК», затем «Выпустить ЭТК».</div>}
    {shellOn ? <>
      <div {...etkPanelProps(tabsId, "td")} hidden={tab !== "td"}><TdIssuesPanel key={`td-${card.id}`} cardId={card.id} canEdit={canEdit} revision={card.revision} /></div>
      <div {...etkPanelProps(tabsId, "journal")} className="etk-revs" hidden={tab !== "journal"}>
        {revisions.length ? journal : <p className="empty">Журнал ревизий пуст.</p>}
      </div>
    </> : revisions.length > 0 && <EtkFold block="revs" className="etk-revs" summary={`Журнал ревизий · ${revisions.length}`}>
      {journal}
    </EtkFold>}
    </div>
    {footerActions}
    {markingOpen && <MarkingPrintWindow source={markingSource} storageKey={`etk:${taskId}:${focus?.position ?? focus?.positions?.[0] ?? focus?.code ?? ""}`}
      title={`${card.project} · ${card.item_index}${serial?.task ? ` · ${serial.task}` : ""}`} close={() => setMarkingOpen(false)} />}
  </EtkSheetRoot></EtkSheetModeProvider></EtkFoldScope></MarkSerialContext.Provider></ArchivedOpsContext.Provider>;
}

/** «Что изменилось» в ревизии — в её строке журнала, раскрыто на месте (только чтение): по операциям — поле, было → стало. */
function RevisionChanges({ id, revision }: { id: string; revision: TechcardRevision }) {
  const groups = changesByOperation(revisionChanges(revision.diff));
  return <div id={id} className="etk-changes" role="region" aria-label={`Что изменилось в ревизии ${revision.revision}`}>
    {groups.map((group) => <section key={group.key} className="etk-changes-op">
      <h3>{group.label}</h3>
      <EtkChangesTable items={group.items} />
    </section>)}
  </div>;
}

/** «Генератор» сборки: «Исходные данные → Проверка → Выпуск» (RD9). Сборка ничего не выпускает сама: «Сохранить черновик
    ЭТК» пишет черновик (карта остаётся «Черновик»), «Выпустить ЭТК» — черновик и выдача ревизии 1, у выданной ЭТК
    «Выпустить ревизию N» — новая ревизия, только если ЭТК изменилась (сервер сравнивает с выданной). */
/** Карточки ТК у сборки ещё нет: генератор открыт «на чтение», карточку заводит первое настоящее действие (PRJ-04). */
export const PENDING_CARD_PREFIX = "pending:";

export function pendingTechcard(project: string, index: string, name: string, calc: string): ProjectTechcard {
  return { id: `${PENDING_CARD_PREFIX}${project}:${index}`, version: 0, project, item_index: index, product_name: name, source_calculation: calc,
    deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [], created_at: "", updated_at: "", issued_at: null };
}

export function GeneratorPane({ card: given, principal, onChange, onDone, builtId, onBuiltChange, onOpenDrawing, onDirtyChange, ensureCard }: {
  card: ProjectTechcard; principal: Principal; onChange: (card: ProjectTechcard) => void;
  /** Заводит карточку ТК сборки (первое действие над «ещё не заведённой»); без него карточка должна быть настоящей. */
  ensureCard?: () => Promise<ProjectTechcard>;
  /** Сборка записана: карта после неё и итог словами («ЭТК выпущена · ревизия 1», «Изменений нет — ревизия не выпущена»). */
  onDone?: (card: ProjectTechcard, message: string) => void;
  /** Черновик, по которому собрали и чей урок ещё не записан (хранит владелец вкладок). */
  builtId?: string; onBuiltChange?: (draftId: string) => void;
  /** «Открыть чертёж» после «Построить чертёж» в генераторе. */
  onOpenDrawing?: () => void;
  /** Генератор сообщает окну, что его ввод может пропасть (черновик формы не сохранился). */
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const hostShowsNotice = (onDone?.length ?? 0) >= 2;
  // Форма генератора ключует состояние по `card.id`: пока панель жива, он остаётся прежним, даже когда карточку завели.
  const shownId = useRef(given.id);
  const card = given.id === shownId.current ? given : { ...given, id: shownId.current };
  const pending = given.id.startsWith(PENDING_CARD_PREFIX);
  const creating = useRef<Promise<ProjectTechcard> | null>(null);
  /** Настоящая карточка: уже есть — она; нет — заводится один раз (параллельные вызовы ждут одного). */
  const real = useCallback(async (): Promise<ProjectTechcard> => {
    if (!pending) return given;
    if (!ensureCard) throw new Error("Карточка ТК не заведена");
    if (!creating.current) {
      creating.current = ensureCard().then((made) => { onChange(made); return made; }, (reason) => { creating.current = null; throw reason; });
    }
    return creating.current;
  }, [pending, given, ensureCard, onChange]);
  // Пока человек ничего не вводил, схема ПФ не просит карточку: просмотр ничего не пишет.
  const [touched, setTouched] = useState(false);
  // Только у ещё не заведённой карточки и один раз. Отметка ставится после разбора самого события: состояние родителя, изменённое
  // внутри обработчика ввода, съедало первую правку любого поля формы под ним («35» становилось «5»).
  const markTouched = () => { if (pending && !touched) window.setTimeout(() => setTouched(true), 0); };
  const [kit, setKit] = useState<{ data: KitsetBom | null; error: string }>({ data: null, error: "" });
  // Как сервер (`section_allowed`): «Техкарты проектов» на правку или полный доступ.
  const canIssue = canSee(principal, "techcards", "edit");
  // Дописать комплектующее в состав — правка набора проекта, как строки спецификации в «Проектах».
  const canKit = hasFullAccess(principal) || principal.permissions.projects === "edit";
  useEffect(() => {
    // SUPPLYMAP portalTcGenData → tcLoadBomFromKit: состав из набора проекта + строки листа КБn расчёта;
    // набора или сборки нет — генератор показывает ошибку.
    setKit({ data: null, error: "" });
    let live = true;
    void kitsetsApi.bom(card.project, card.item_index)
      .then((result) => { if (live) setKit({ data: result, error: "" }); })
      .catch((reason) => { if (live) setKit({ data: null, error: failureText(reason, "Состав сборки не прочитан") }); });
    return () => { live = false; };
  }, [card.project, card.item_index]);

  // Схема ПФ и «Проверка» генератора — сборка ЭТК без записи; версия карты — та, что открыта (сервер её не сверяет).
  // Проверки экрана генератора (провод вне диапазона контакта, операция без карточки) уходят в конфиг сборки — сервер пишет их
  // в ЭТК, и лист требует то же решение, что «Проверка» (обход 21.12, TC-01).
  const buildPreview = useCallback(async (config: Record<string, unknown>, accepted?: AcceptedEntry[]) => {
    const base = await real();
    const sent = splitFormWarnings(config, accepted);
    return techcardsApi.buildPreview(base.id, base.version, withEtkWording(sent.config), sent.accepted);
  }, [real]);

  /** true — записано (черновик или выпуск); отказ сервера — исключением: генератор показывает его строкой «Проверки». */
  async function build(config: Record<string, unknown>, draftId?: string, generatorOrigin?: Record<string, unknown>, mode: "draft" | "issue" = "issue",
    accepted?: AcceptedEntry[]): Promise<boolean> {
    if (busy) return false;
    setBusy(true); setError(""); setNotice("");
    try {
      const base = await real();
      const wasIssued = base.status === "Выдана";
      const sent = splitFormWarnings(config, accepted);
      let updated = await techcardsApi.autoBuild(base.id, base.version, withEtkWording(sent.config), draftId, generatorOrigin, sent.accepted);
      let message: string;
      if (wasIssued) {
        message = updated.revision > base.revision ? `Выпущена ревизия ${updated.revision}` : `Изменений нет — ревизия ${base.revision} остаётся, новая не выпущена`;
      } else if (mode === "issue" && canIssue) {
        try { updated = await techcardsApi.issue(updated.id, updated.version); }
        catch (reason) {
          onChange(updated);
          throw new Error(`Черновик ЭТК сохранён, но не выпущен: ${reason instanceof Error ? reason.message : "ошибка"}`);
        }
        message = `ЭТК выпущена · ревизия ${updated.revision}`;
      } else {
        message = `Черновик ЭТК сохранён ${formatDateTime(updated.updated_at)}, не выпущен`;
      }
      onChange(updated);
      // Сколько осталось решить — тем же счётом, что «Проверка» и окно выпуска листа (непринятые, TC-09).
      const open = openDocumentWarnings(updated.document).length;
      const text = `${message}${open ? ` · не принято предупреждений: ${open}` : ""}`;
      // Хозяин, который берёт итог словами (`onDone(card, message)`), показывает его сам — второй строки нет (TC-09).
      if (!hostShowsNotice) setNotice(text);
      onDone?.(updated, text);
      return true;
    } finally { setBusy(false); }
  }

  /** «Открыть свежую ЭТК» после отказа «ЭТК изменилась…»: карта перечитывается, форма генератора остаётся. */
  async function reload() {
    try { onChange(await techcardsApi.get((await real()).id)); }
    catch (reason) { setError(failureText(reason, "ЭТК не перечитана")); }
  }

  async function discardDraft() {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const base = await real();
      onChange(await techcardsApi.discardDraft(base.id, base.version));
      setNotice("Черновик ЭТК удалён");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Черновик не удалён");
    } finally { setBusy(false); }
  }

  return <div className="gen-pane" onInputCapture={markTouched} onChangeCapture={markTouched}>
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <TcGenerator card={card} kit={kit.data} kitError={kit.error} busy={busy} onBuild={build} onDiscard={discardDraft} builtId={builtId} onBuiltChange={onBuiltChange} onOpenDrawing={onOpenDrawing}
      canIssue={canIssue} onReload={reload} onDirtyChange={onDirtyChange}
      kitEdit={canKit ? {
        add: (row) => kitsetsApi.addComponent(card.project, card.item_index, row),
        remove: async (art) => (await kitsetsApi.removeComponent(card.project, card.item_index, art)).bom,
        apply: (bom) => setKit({ data: bom, error: "" }),
      } : undefined}
      userId={principal.user.id} buildPreview={pending && !touched ? undefined : buildPreview} />
    {error && <div className="error-banner" role="alert">{error}</div>}
  </div>;
}

/** Старая ссылка `?section=techcards&card=`: та же ТК и её генератор одной страницей. */
export function ProjectEtk({ card, principal, onChange }: { card: ProjectTechcard; principal: Principal; onChange: (card: ProjectTechcard) => void }) {
  return <article className="panel project-etk">
    <EtkSheet card={card} principal={principal} onChange={onChange} />
    {principal.permissions.tcgen && <GeneratorPane card={card} principal={principal} onChange={onChange} />}
  </article>;
}

/** Несколько мест листа с несохранённым вводом → одно «есть несохранённое» наружу (только при смене значения; при
 *  уходе листа — false). */
function useDirtySources(onDirtyChange?: (dirty: boolean) => void): (source: string, dirty: boolean) => void {
  const sources = useRef(new Set<string>());
  const reported = useRef(false);
  const callback = useRef(onDirtyChange);
  callback.current = onDirtyChange;
  useEffect(() => () => { if (reported.current) callback.current?.(false); }, []);
  return useCallback((source: string, dirty: boolean) => {
    if (dirty) sources.current.add(source); else sources.current.delete(source);
    const now = sources.current.size > 0;
    if (now !== reported.current) { reported.current = now; callback.current?.(now); }
  }, []);
}

/** Набор проекта черновика ЭТК удалён (GET состава КБ отвечает 404 с `gone`): один запрос на карту за раз. */
function useGoneProject(card: Pick<ProjectTechcard, "project" | "item_index">, ask: boolean): boolean {
  const [gone, setGone] = useState<{ key: string; value: boolean }>({ key: "", value: false });
  const key = `${card.project}\u0000${card.item_index}`;
  useEffect(() => {
    if (!ask) return;
    let live = true;
    void kitsetsApi.bom(card.project, card.item_index).then(
      () => { if (live) setGone({ key, value: false }); },
      (reason) => { if (live) setGone({ key, value: isGone(reason) }); });
    return () => { live = false; };
  }, [ask, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return ask && gone.key === key && gone.value;
}

function isGone(reason: unknown): boolean {
  if (!(reason instanceof ApiError) || reason.status !== 404) return false;
  const body = reason.body as { gone?: unknown; detail?: { gone?: unknown } } | undefined;
  return Boolean(body?.gone ?? body?.detail?.gone);
}

/** Карточка ТК по id — из общего списка (отдельной ручки на одну карту нет). */
const NO_SETUP_UNITS: EtkSetupUnit[] = [];

/** Units set up on open tasks for the card; a failed fetch or 403 silently means «none». */
export function useCardSetupUnits(cardId: string): EtkSetupUnit[] {
  // Keyed by card: right after a card switch the previous card's units are never rendered.
  const [loaded, setLoaded] = useState<{ cardId: string; units: EtkSetupUnit[] }>({ cardId: "", units: [] });
  useEffect(() => {
    let live = true;
    if (!cardId) return;
    void techcardsApi.setupUnits(cardId).then((found) => { if (live) setLoaded({ cardId, units: found.units }); }, () => undefined);
    return () => { live = false; };
  }, [cardId]);
  return loaded.cardId === cardId ? loaded.units : NO_SETUP_UNITS;
}

export function useTechcard(cardId: string) {
  const [card, setCard] = useState<ProjectTechcard | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setCard(null); setError("");
    if (!cardId) return;
    void techcardsApi.get(cardId)
      .then((found) => { if (live) setCard(found); })
      .catch((reason) => { if (live) setError(failureText(reason, "Техкарта не открылась")); });
    return () => { live = false; };
  }, [cardId]);
  return { card, setCard, error };
}
