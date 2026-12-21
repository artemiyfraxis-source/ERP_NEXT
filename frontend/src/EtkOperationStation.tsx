import { Fragment, type ReactNode } from "react";
import { ARCHIVED_OPERATION_MARK } from "./archivedRefs";
import { coreBackground } from "./CableCoreColors";
import { EtkFigureZoom } from "./EtkFigureZoom";
import { ETK_NOT_SET, etkFigure } from "./etkDraw";
import { etkCardSourceNote, type EtkCardSourceFields } from "./etkCardSource";
import { EtkFold } from "./etkFold";
import { etkConfigOp } from "./etkPfArt";
import { etkFigBatch, etkFigContext } from "./etkFigContext";
import { etkEditedAt, etkOperationTitle } from "./etkOpHead";
import { etkGroupColumns, etkGroupEnds, etkGroupTitleTail, type GroupEndRow } from "./etkFigOps";
import { etkCheckRows, etkHandoff, etkOpKind, etkOpLabel, etkShortSteps, type EtkCheckRow, type EtkStep } from "./etkSheetModel";
import {
  ETK_GAP, equipmentLine, etkContactArticle, etkOperationPf, list, obj, str, type Row, etkCheckNorm, etkPinLinkInfo, etkSolderLayoutNote, etkSolderParts, etkStationPins, etkPinsHaveNets, etkPinsSameCore, ETK_SAME_CORE_NOTE, type StationPinRow, etkStationNumbers, etkStationTime, etkStepTolerance, takeLine,
  type NumberRow, type StationNumbers,
} from "./etkStationData";
import { SAFETY_HEAD } from "./TcCardEditForm";
import { etkConnectorName } from "./etkEndpoint";
import { countLabel } from "./format";
import "./EtkOperationStation.css";

// Присоединения — у операций с разъёмом (монтаж контактов в колодку, пайка на разъём); у обжима и резки провода с номерами
// гнёзд таблица не про эту операцию (EtkStationTop).
// Чистые помощники живут в etkStationData.ts (их читает и печать листа); отсюда — для прежних импортов.
export { ETK_GAP, etkMergeEnds, etkPinLinks, etkStationNumbers, etkStationTime } from "./etkStationData";

/* Лист ТК, режим «У станка» (макет TC-MOCK А.1/А.3): операция так, как её читают у станка с 60–70 см. Сначала рисунок
   (увеличивается в окне), числа этого изделия и присоединения, затем короткие шаги с числами, проверки «что · чем ·
   норма» и «Сдать». Остальное, что показывает полная карточка операции — безопасность, вход, оснастка целиком, дефекты,
   результат, своя картинка технолога, — свёрнутыми блоками ниже: ничего не теряется. Числа — только из документа ЭТК:
   чего в карте нет, то так и названо («нет в карте»), значение по умолчанию ERP помечено «типовое». */

/** Блоки полной карточки операции, которые «У станка» держит свёрнутыми: их строит ProjectEtk (общие с «Полным по СТО»). */
export type EtkStationSlots = {
  /** «Править операцию», размеры зачистки. */
  actions?: ReactNode;
  /** Своя картинка технолога к операции (загрузить / заменить). */
  sketch?: ReactNode;
  /** Эскиз ПФ этой операции, когда у самой операции рисунка нет (ветвь, жгут, сросток). */
  pfArt?: { title: string; node: ReactNode } | null;
  /** «Что взять / Сколько / Откуда» и места установки меток. */
  input?: ReactNode;
  /** Оснастка целиком: инструмент, оборудование с инвентарными номерами, расходники, температурный режим. */
  tooling?: ReactNode;
  defects?: ReactNode;
  result?: ReactNode;
  /** «Печать листа»: печатает лист этой операции для стола (etkPrintStation.ts). */
  print?: () => void;
};


function Value({ row }: { row: NumberRow }) {
  if (row.kind === "gap") return <span className="etk-st-gap">{ETK_GAP}</span>;
  return <>{row.value}{row.kind === "typical" && <span className="etk-st-typical">типовое</span>}</>;
}

function NumbersTable({ numbers }: { numbers: StationNumbers }) {
  const { rows, matrix } = numbers;
  const placed = rows.some((row) => row.where);
  return <section className="etk-st-box">
    <h4>Числа этого изделия</h4>
    {rows.length > 0 && <table className={`etk-st-table etk-st-numbers${placed ? " etk-st-placed" : ""}`}>
      <thead><tr><th scope="col">Что</th>{placed && <th scope="col">Где</th>}<th scope="col">Значение</th></tr></thead>
      <tbody>{rows.map((row, index) => <tr key={`${row.what}:${row.where}:${index}`} className={row.calc ? "etk-st-calc" : undefined}>
        <th scope="row">{row.what}</th>{placed && <td>{row.where}</td>}<td className="etk-st-value"><Value row={row} /></td>
      </tr>)}</tbody>
    </table>}
    {matrix && <table className="etk-st-table etk-st-numbers etk-st-matrix">
      <thead><tr><th scope="col">Провод</th>{matrix.columns.map((column) => <th key={column} scope="col" className="num">{column}</th>)}</tr></thead>
      <tbody>{matrix.rows.map((row) => <tr key={row.name}>
        <th scope="row">{row.name}</th>
        {row.values.map((value, index) => <td key={index} className="num etk-st-value"><Value row={{ what: "", where: "", value: value.value, kind: value.kind, calc: false }} /></td>)}
      </tr>)}</tbody>
    </table>}
  </section>;
}

function PinsTable({ rows, link, title, contact = "", ambiguous = "", note = "" }: { rows: StationPinRow[]; link: (row: StationPinRow) => string; title: string; /** Артикул контакта, общий для всех гнёзд. */ contact?: string;
  /** Разъём операции не определён — колодка, чьи разъёмы показаны все. */ ambiguous?: string; /** «расположение контактов — по чертежу». */ note?: string }) {
  const links = rows.map(link);
  const anyLink = links.some(Boolean), anyNet = etkPinsHaveNets(rows), same = etkPinsSameCore(rows);
  const anySection = rows.some((row) => !row.empty && Boolean(row.section));
  const span = 2 + (anySection ? 1 : 0) + (anyLink ? 1 : 0) + (anyNet ? 1 : 0);
  return <section className="etk-st-box">
    <h4>{title}</h4>
    {note && <p className="etk-st-contact">{note}</p>}
    {contact && <p className="etk-st-contact">контакт <b>{contact}</b> во всех гнёздах</p>}
    {ambiguous && anyLink && <p className="warning-inline etk-st-ambiguous">Разъём операции не определён: показаны концы всех разъёмов {ambiguous} — сверить с чертежом</p>}
    <table className="etk-st-table etk-st-pins">
      <thead><tr><th scope="col" className="num">Гнездо</th><th scope="col">Цвет</th>{anyNet && <th scope="col" className="etk-st-net-head">Цепь</th>}<th scope="col">Провод</th>{anySection && <th scope="col" className="num etk-st-section">Сечение, мм²</th>}{anyLink && <th scope="col">Откуда → куда</th>}</tr></thead>
      <tbody>{rows.map((row, index) => {
        const bg = row.color ? coreBackground(row.color) : null;
        if (row.empty) {
          return <tr key={`${row.connector}:${row.pin}:${index}`} className="etk-st-empty">
            <td className="num"><b>{row.label ?? row.pin}</b></td><td colSpan={span}>{row.wire}</td>
          </tr>;
        }
        return <tr key={`${row.connector}:${row.pin}:${index}`}>
          <td className="num"><b>{row.pin}</b></td>
          <td>{bg && <span className="etk-core-swatch" style={{ background: bg }} aria-hidden="true" />}{row.color}</td>
          {anyNet && <td className="etk-st-net">{row.net}</td>}
          <td>{row.wire}</td>{anySection && <td className="num etk-st-section">{row.section}</td>}{anyLink && <td className="etk-st-link">{links[index]}</td>}
        </tr>;
      })}</tbody>
    </table>
    {same && <p className="etk-st-same">{ETK_SAME_CORE_NOTE}</p>}
  </section>;
}

/** Операция «× N» (V1): обозначение → провод → контакт из таблицы сборщика (`fields.groupEnds`), столбцами — 78 строк читаются
 *  на 1366 без прокрутки вбок; обозначение один раз на свои строки. Пустое значение — «нет в карте». */
function GroupEndsTable({ rows }: { rows: GroupEndRow[] }) {
  const ends = new Set(rows.map((row) => row.label)).size;
  const cell = (value: string) => (value || <span className="etk-st-gap">{ETK_GAP}</span>);
  const anyOther = rows.some((row) => row.other);
  return <section className="etk-st-box etk-st-group">
    <h4>Концы операции × {ends}<span className="etk-st-count">{etkGroupTitleTail(rows.length)}</span></h4>
    <div className="etk-st-group-cols">{etkGroupColumns(rows).map((column, at) => <table key={at} className="etk-st-table etk-st-group-table">
      <thead><tr><th scope="col">Обозначение</th><th scope="col">Провод</th><th scope="col" className="num">Контакт</th>{anyOther && <th scope="col">Другой конец</th>}</tr></thead>
      <tbody>{column.map((block, b) => block.rows.map((row, i) => <tr key={`${b}:${i}`} className={i === 0 ? "etk-st-group-first" : undefined}>
        {i === 0 && <th scope="rowgroup" rowSpan={block.rows.length} className="etk-st-group-label">{cell(block.label)}</th>}
        <td>{cell(row.wire)}</td><td className="num"><b>{cell(row.pin)}</b></td>{anyOther && <td><b>{cell(row.other)}</b></td>}
      </tr>))}</tbody>
    </table>)}</div>
  </section>;
}

function StepTolerance({ text }: { text: string }) {
  const split = etkStepTolerance(text);
  if (!split) return null;
  return <span className={`etk-st-tol${split.warn ? " etk-st-warn" : ""}`}>
    {split.tolerance && <b>{split.tolerance}</b>}{split.tolerance && split.bench ? " · " : ""}{split.bench && <span className="etk-st-ref">{split.bench}</span>}
  </span>;
}

function Steps({ steps, composed }: { steps: EtkStep[]; composed: boolean }) {
  return <section className="etk-st-box">
    <h4>Как делать <span className="etk-st-count">{countLabel(steps.length, ["шаг", "шага", "шагов"])}</span></h4>
    <ol className="etk-st-steps">{steps.map((step, index) => <li key={`${step.number}:${index}`} className={step.note ? "etk-st-calc" : undefined}>
      <span>{step.text}</span>{!composed && step.tolerance && <StepTolerance text={step.tolerance} />}
    </li>)}</ol>
  </section>;
}

function Checks({ rows }: { rows: EtkCheckRow[] }) {
  // Ни у одной проверки нет прибора — пустую колонку «Чем» не показываем (на телефоне она съедала ширину).
  const anyTool = rows.some((row) => row.tool);
  return <section className="etk-st-box">
    <h4>Проверить</h4>
    <table className={`etk-st-table etk-st-checks${anyTool ? "" : " etk-st-checks-2"}`}>
      <thead><tr><th scope="col">Что проверить</th>{anyTool && <th scope="col">Чем</th>}<th scope="col">Норма</th></tr></thead>
      <tbody>{rows.map((row, index) => {
        // Величину проверяют (высота, отрыв, длина), а числа в карте нет — пробел технолога, а не пустая клетка.
        const norm = etkCheckNorm(row);
        return <tr key={`${row.number}:${index}`} className={[row.measured ? "etk-st-measure" : "", row.note ? "etk-st-calc" : ""].filter(Boolean).join(" ") || undefined}>
          <th scope="row">{row.measured && <span className="etk-st-ctl">Контроль</span>}{row.what}
            {row.kind && !row.measured && <small className="etk-st-kind">{row.kind}</small>}
            {row.rest && <small className="etk-st-rest" title={row.rest}>{row.rest}</small>}</th>
          {anyTool && <td>{row.tool}</td>}
          <td className={row.measured ? "etk-st-norm" : "etk-st-ref"}>{norm.gap ? <span className="etk-st-gap">{ETK_GAP}</span>
            : norm.warn ? <span className="etk-st-warn">{norm.text}</span> : norm.text}</td>
        </tr>;
      })}</tbody>
    </table>
  </section>;
}

/** Режим пайки у станка: жало и температура; значение ERP вместо карты — «типовое». Ванна — «Лужение погружением в ванну». */
function SolderLine({ operation }: { operation: Row }) {
  const solder = etkSolderParts(operation);
  if (!solder) return null;
  const typical = <span className="etk-st-typical">типовое</span>;
  return <p className="etk-st-solder">
    {solder.bath && <span>Лужение погружением в ванну</span>}
    {solder.parts.map((part) => <span key={part.label}>{part.label}: <b>{part.value}</b>{part.typical && typical}</span>)}
  </p>;
}

/** Шаги «Операция» карты как есть, с допусками и номерами карты (в них ссылки «по переходу 3» читаются без пересчёта) — у видов с короткими шагами их иначе не видно (ревью #1396). */
function CardSteps({ operation }: { operation: Row }) {
  const steps = list(obj(operation.card).steps).filter((step) => str(step.kind).trim() !== "Контроль" && str(step.text).trim());
  if (!steps.length) return null;
  return <EtkFold block="st:Текст карты" className="etk-st-fold" summary={`Текст карты · ${countLabel(steps.length, ["шаг", "шага", "шагов"])}`}>
    <ol className="etk-st-card-steps">{steps.map((step, index) => <li key={`${str(step.number)}:${index}`} value={Number(str(step.number)) || undefined}>
      <span>{str(step.text)}</span>{str(step.tolerance).trim() && <StepTolerance text={str(step.tolerance)} />}
    </li>)}</ol>
  </EtkFold>;
}

/** Рисунок операции с числами этого изделия и присоединениями — верх листа «У станка» и «Полного по СТО» (макет TC-MOCK 02):
 *  один и тот же блок в обоих режимах. `sketch` — своя картинка технолога под рисунком; ничего нет — блока нет. */
export function EtkStationTop({ operation, allOps, document, pfArt, sketch }: {
  operation: Row; allOps: Row[]; document?: Row | null; pfArt?: EtkStationSlots["pfArt"]; sketch?: ReactNode;
}) {
  const label = etkOpLabel(operation, allOps, obj(document?.build_config));
  const figure = etkFigure(operation, etkFigBatch(document), etkFigContext(document, operation, etkFigBatch(document)));
  const numbers = etkStationNumbers(operation);
  const pins = etkStationPins(operation);
  const groupEnds = etkGroupEnds(operation);
  const connector = etkConnectorName(document, operation);
  const pinTitle = `Присоединения${connector ? ` ${connector}` : ""}`;
  const picture = figure
    ? <EtkFigureZoom title={`Рисунок операции: ${label}`} svg={figure} />
    : pfArt ? <EtkFigureZoom title={pfArt.title}>{pfArt.node}</EtkFigureZoom> : null;
  const hasNumbers = numbers.rows.length > 0 || Boolean(numbers.matrix);
  const pinInfo = etkPinLinkInfo(document, operation, { topology: true }), pinLink = pinInfo.link;
  // Узкое окно (макет 05): числа и присоединения двумя колонками рядом, пока ни у одной таблицы нет лишней колонки («Где»,
  // «Откуда → куда», матрица проводов) — иначе друг под другом.
  const side = hasNumbers && pins.length > 0 && !numbers.matrix && !numbers.rows.some((row) => row.where) && !pins.some((row) => pinLink(row)) && !etkPinsHaveNets(pins);
  return <>
    {(picture || sketch) && <div className="etk-st-figure">{picture}{sketch}</div>}
    {(hasNumbers || pins.length > 0) && <div className={side ? "etk-st-pair etk-st-pair-side" : "etk-st-pair"}>
      {hasNumbers && <NumbersTable numbers={numbers} />}
      {pins.length > 0 && <PinsTable rows={pins} link={pinLink} title={pinTitle}
        contact={etkOpKind(operation) === "insert" ? etkContactArticle(document, operation) : ""}
        ambiguous={pinInfo.ambiguous ? str(operation.connector_article).trim() : ""} note={etkSolderLayoutNote(operation)} />}
    </div>}
    {groupEnds.length > 0 && <GroupEndsTable rows={groupEnds} />}
  </>;
}

export function EtkOperationStation({ operation, allOps, document, number, total, slots = {}, archived = false }: {
  operation: Row; allOps: Row[]; document?: Row | null; number: number; total: number; slots?: EtkStationSlots;
  /** Карта операции в архиве (#1501): рядом с номером — «операция в архиве». */ archived?: boolean;
}) {
  const config = obj(document?.build_config);
  // Одно название операции на все виды (TC-18): то же дают «Полный по СТО» и строки «Проверки» / окна выпуска.
  const label = etkOperationTitle(operation, { operations: allOps, build_config: config });
  const card = operation.card ? obj(operation.card) : null;
  const safety = str(card?.safety).trim().replace(SAFETY_HEAD, "").trim();
  const generator = etkConfigOp(document)(operation);
  const short = etkShortSteps(operation, generator);
  const checks = etkCheckRows(operation, undefined, generator);
  const handoff = etkHandoff(operation, document);
  // Экран «У станка» — точное время резки («3,5 с») и «на отрез» / «на партию (по скорости станка)»; печать листа — как была (L17).
  const time = etkStationTime(operation, { exact: true });
  const pf = etkOperationPf(document, operation, number);
  const edited = obj(operation.edited);
  const source = etkCardSourceNote(operation as EtkCardSourceFields);
  const equipment = equipmentLine(operation);
  const take = takeLine(operation);

  return <article className="etk-st" aria-label={`Операция ${number}: ${label}`}>
    <header className="etk-st-head">
      <span className="operation-number">{number}</span>
      <div className="etk-st-title">
        <h3>{label}</h3>
        <p className="etk-st-sub">
          <span>операция {number} из {total}</span>
          {pf && <span>{pf}</span>}
          {time.missing ? <span>время: <span className="etk-st-gap">{ETK_GAP}</span></span> : <b>{time.text}</b>}
          {edited.at ? <b className="tr-edited">правлена {etkEditedAt(edited.at)}{edited.by ? ` · ${str(edited.by)}` : ""}</b> : null}
          {archived && <b className="etk-op-archived" title="Операция из справочника ушла в архив: в этой ЭТК она остаётся со своим временем, в новые ЭТК не попадает">{ARCHIVED_OPERATION_MARK}</b>}
          {source && <span className="etk-card-source">{source}</span>}
        </p>
      </div>
      {(slots.actions || slots.print) && <div className="etk-st-actions">{slots.actions}
        {slots.print && <button type="button" className="secondary small" onClick={slots.print}>Печать листа</button>}</div>}
    </header>
    {!card && <div className="warning-inline">Карточка операции отсутствует в библиотеке.</div>}
    <div className="etk-st-body">
      <div className="etk-st-main">
        <EtkStationTop operation={operation} allOps={allOps} document={document} pfArt={slots.pfArt} sketch={slots.sketch} />
      </div>
      <div className="etk-st-side">
        {short.steps.length > 0 && <Steps steps={short.steps} composed={short.composed} />}
        {checks.length > 0 && <Checks rows={checks} />}
        {handoff && <p className="etk-st-hand"><span className="etk-st-hand-label">Сдать</span>
          <span>{handoff.text.replace(/^Сдать:\s*/, "")}</span></p>}
        <SolderLine operation={operation} />
        {safety && <EtkFold block="safety" className="etk-st-fold etk-safety" summary="Требование безопасности"><div className="etk-st-safety">{safety}</div></EtkFold>}
        {slots.input && <EtkFold block="st:Вход" className="etk-st-fold" summary={<>Вход{take && <span className="etk-st-take">Взять: {take}</span>}</>}>{slots.input}</EtkFold>}
        {slots.tooling && <EtkFold block="st:Оснастка" className="etk-st-fold" summary={<>Оснастка{equipment.length > 0 && <span className="etk-st-take">
          {equipment.map((item, index) => <Fragment key={`${item.name}:${index}`}>{index > 0 && " · "}{item.name}{item.inventory && <span className="tr-inv">{item.inventory}</span>}
            {item.gap && <span className="etk-st-gap">{ETK_GAP}</span>}</Fragment>)}</span>}</>}>
          {slots.tooling}</EtkFold>}
        {short.composed && <CardSteps operation={operation} />}
        {slots.defects}
        {slots.result && <EtkFold block="st:Результат" className="etk-st-fold" summary="Результат и расчётное время">{slots.result}</EtkFold>}
      </div>
    </div>
  </article>;
}
