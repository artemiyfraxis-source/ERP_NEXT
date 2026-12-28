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
import { etkCardLines, etkHandoff, etkOpKind, etkOpLabel, etkSheetCheckRows, etkShortSteps, type EtkCheckRow, type EtkStep } from "./etkSheetModel";
import {
  ETK_GAP, equipmentLine, etkContactArticle, etkOperationPf, list, obj, str, type Row, etkCheckNorm, etkPinLinkInfo, etkSolderLayoutNote, etkSolderParts, etkStationPins, etkPinsHaveNets, etkPinsSameCore, ETK_SAME_CORE_NOTE, type StationPinRow, etkStationNumbers, etkStationTime, etkStepTolerance, takeLine,
  etkHeadChips, type HeadChipGroup, type NumberRow, type StationNumbers,
} from "./etkStationData";
import { withStripFacts } from "./etkStripTolerance";
import { SAFETY_HEAD } from "./TcCardEditForm";
import { etkConnectorName } from "./etkEndpoint";
import { countLabel } from "./format";
import "./EtkOperationStation.css";

// Присоединения — у операций с разъёмом (монтаж контактов в колодку, пайка на разъём); у обжима и резки провода с номерами
// гнёзд таблица не про эту операцию (EtkStationTop).
// Чистые помощники живут в etkStationData.ts (их читает и печать листа); отсюда — для прежних импортов.
export { ETK_GAP, etkMergeEnds, etkPinLinks, etkStationNumbers, etkStationTime } from "./etkStationData";

/* Лист ТК, режим «У станка»: операция так, как её читают у станка с 60–70 см (ETK-MACHINE, 22.12.2026). В шапке — числа
   этой операции крупно (аппликатор, высота обжима, отрыв, зачистка по концам А и Б, длина реза, партия). Ниже блоки в
   порядке СТО (erp-screens §6): Вход → Оснастка (свёрнуты, в строке — что взять и чем) → Ход (шаги, присоединения,
   проверки) → Типовые дефекты → Эскиз (рисунок, «Числа этого изделия» целиком, своя картинка технолога) → Результат и
   «Сдать». Числа — только из документа ЭТК: чего в карте нет, то так и названо («нет в карте»), значение по умолчанию ERP
   помечено «типовое». */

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
  // Допуск — в строке своего шага и со словом «допуск» у голого «±3 мм»: отдельной строкой он читался шагом без номера.
  return <span className={`etk-st-tol${split.warn ? " etk-st-warn" : ""}`}>
    {split.tolerance && <b>{/^±/.test(split.tolerance) ? "допуск " : ""}{split.tolerance}</b>}{split.tolerance && split.bench ? " · " : ""}{split.bench && <span className="etk-st-ref">{split.bench}</span>}
  </span>;
}

function Steps({ steps, composed }: { steps: EtkStep[]; composed: boolean }) {
  return <section className="etk-st-box">
    <h4>Как делать <span className="etk-st-count">{countLabel(steps.length, ["шаг", "шага", "шагов"])}</span></h4>
    <ol className="etk-st-steps">{steps.map((step, index) => <li key={`${step.number}:${index}`} className={step.note ? "etk-st-calc" : undefined}>
      <span>{step.text}</span>{!composed && step.tolerance && <>{" "}<StepTolerance text={step.tolerance} /></>}
    </li>)}</ol>
  </section>;
}

/** Числа операции в шапке (ETK-MACHINE): по концам — буква конца крупно и чипы «подпись · значение»; общие — без буквы. */
function HeadChips({ groups }: { groups: HeadChipGroup[] }) {
  if (!groups.length) return null;
  return <div className="etk-st-chips" aria-label="Числа операции">
    {groups.map((group) => <div key={group.end || "common"} className="etk-st-chip-group" aria-label={group.end ? `Конец ${group.end}` : "Вся операция"}>
      {group.end && <span className="etk-st-chip-end" aria-hidden="true">{group.end}</span>}
      {group.chips.map((chip, index) => <span key={`${chip.label}:${index}`} className={chip.gap ? "etk-st-chip etk-st-chip-gap" : chip.calc ? "etk-st-chip etk-st-chip-calc" : "etk-st-chip"} title={chip.title || undefined}>
        <span>{chip.label}</span>
        <b>{chip.value}{chip.typical && <span className="etk-st-typical">типовое</span>}{chip.calc && <span className="etk-st-typical">{chip.mark || "расчётная"}</span>}</b>
      </span>)}
    </div>)}
  </div>;
}

/** Указание осмотра: «что осмотреть» — первой строкой, перечень требований после двоеточия — под ней; коротко — одной строкой. */
function checkParts(row: EtkCheckRow): { what: string; more: string } {
  if (row.measured || row.rest) return { what: row.what, more: row.rest };
  const at = row.what.indexOf(": ");
  return at > 0 && at <= 100 && row.what.length > 80 ? { what: row.what.slice(0, at), more: row.what.slice(at + 2) } : { what: row.what, more: "" };
}

/** Норма: измеряемая — число крупно; ссылки на стандарты — вторым планом, каждая с новой строки. */
function NormParts({ text }: { text: string }) {
  const parts = text.split(/;\s+/);
  return parts.length < 2 ? <>{text}</> : <>{parts.map((part, index) => <span key={index} className="etk-st-line">{part}</span>)}</>;
}

/** `numbered` — ниже есть «Текст карты» со ссылками «5–7 — см. «Проверить»»: у строк стоят номера шагов карты. */
function Checks({ rows, numbered }: { rows: EtkCheckRow[]; numbered: boolean }) {
  // Ни у одной проверки нет прибора — пустую колонку «Чем» не показываем (на телефоне она съедала ширину).
  const anyTool = rows.some((row) => row.tool);
  return <section className="etk-st-box">
    <h4>Проверить</h4>
    <table className={`etk-st-table etk-st-checks${anyTool ? "" : " etk-st-checks-2"}${numbered ? " etk-st-checks-n" : ""}`}>
      <thead><tr>{numbered && <th scope="col" className="etk-st-step">Шаг</th>}<th scope="col">Что проверить</th>{anyTool && <th scope="col">Чем</th>}<th scope="col">Норма</th></tr></thead>
      <tbody>{rows.map((row, index) => {
        // Величину проверяют (высота, отрыв, длина), а числа в карте нет — пробел технолога, а не пустая клетка.
        const { what, more } = checkParts(row), gaps = row.gaps ?? [], norm = etkCheckNorm(row);
        return <tr key={`${row.number}:${index}`} className={[row.measured ? "etk-st-measure" : "", row.note ? "etk-st-calc" : ""].filter(Boolean).join(" ") || undefined}>
          {numbered && <td className="etk-st-step">{row.number}</td>}
          <th scope="row">{row.measured && <span className="etk-st-ctl">Контроль</span>}{what}{more && !row.measured && !row.rest ? ": " : ""}
            {more && <small className="etk-st-rest">{more}</small>}
            {row.kind && !row.measured && <small className="etk-st-kind">{row.kind}</small>}</th>
          {anyTool && <td className="etk-st-tool"><NormParts text={row.tool} /></td>}
          <td className={row.measured ? "etk-st-norm" : "etk-st-ref"}>{norm.gap ? <span className="etk-st-gap">{ETK_GAP}</span>
            : norm.warn ? <span className="etk-st-warn">{norm.text}</span> : norm.text ? <NormParts text={norm.text} /> : gaps.length === 0 && <span className="etk-st-ref">—</span>}
            {gaps.map((name) => <span key={name} className="etk-st-line etk-st-gap">{name} — {ETK_GAP}</span>)}
            {row.also && <small className="etk-st-rest">{row.also}</small>}</td>
        </tr>;
      })}</tbody>
    </table>
  </section>;
}

const solderGap = (value: string) => !value.trim() || value.includes(ETK_NOT_SET);

/** Режим пайки первой строкой «Оснастки»: жало и температура — обязательные строки (erp-screens §6), чего нет — «не задано» красным. */
export function SolderLine({ operation }: { operation: Row }) {
  const solder = etkSolderParts(operation);
  if (!solder) return null;
  const typical = <span className="etk-st-typical">типовое</span>;
  return <p className="etk-st-solder" aria-label="Режим пайки">
    {solder.bath && <span>Лужение погружением в ванну</span>}
    {solder.parts.map((part) => <span key={part.label}>{part.label}: {solderGap(part.value)
      ? <b className="etk-st-warn">{ETK_NOT_SET}</b> : <b>{part.value}</b>}{part.typical && typical}</span>)}
  </p>;
}

/** Текст карты по порядку (`etkCardLines`): номера карты (в них ссылки «по переходу 3» читаются без пересчёта), допуск — в строке
 *  своего шага, шаги «Контроль» — ссылкой на «Проверить»; в заголовке — сколько шагов перечислено. Только у видов с короткими шагами: у прочих
 *  шаги карты и есть «Как делать» (ревью #1396). */
function CardSteps({ operation }: { operation: Row }) {
  const { lines, steps, lifted } = etkCardLines(operation);
  return <EtkFold block="st:Текст карты" className="etk-st-fold" summary={<>Текст карты <span className="etk-st-take">{countLabel(steps, ["шаг", "шага", "шагов"])}{lifted > 0 && `, из них ${lifted} — в «Проверить»`}</span></>}>
    <div className="etk-st-card-box"><ol className="etk-st-card-steps" role="list">{lines.map((line, index) => <li key={`${line.number}:${index}`}>
      <span className="etk-st-card-n">{line.number}</span>
      {line.lifted ? <span className="etk-st-ref">проверка — см. «Проверить»</span>
        : <span>{line.text}{line.tolerance && <>{" "}<StepTolerance text={line.tolerance} /></>}</span>}
    </li>)}</ol></div>
  </EtkFold>;
}

/** Части верха карточки: `sketch` — рисунок, своя картинка технолога и «Числа этого изделия» (блок «Эскиз»), `links` —
 *  присоединения и концы операции «× N» (блок «Ход»: куда какой провод), `all` — всё подряд. */
export type EtkStationTopPart = "all" | "sketch" | "links";

/** Рисунок операции с числами этого изделия и присоединениями — один и тот же блок в «У станка» и «Полном по СТО» (макет
 *  TC-MOCK 02). `sketch` — своя картинка технолога под рисунком; ничего нет — блока нет. */
export function EtkStationTop({ operation, allOps, document, pfArt, sketch, part = "all" }: {
  operation: Row; allOps: Row[]; document?: Row | null; pfArt?: EtkStationSlots["pfArt"]; sketch?: ReactNode; part?: EtkStationTopPart;
}) {
  const label = etkOpLabel(operation, allOps, obj(document?.build_config));
  const figure = etkFigure(operation, etkFigBatch(document), etkFigContext(document, operation, etkFigBatch(document)));
  const numbers = part === "links" ? { rows: [], matrix: null } : etkStationNumbers(withStripFacts(operation, document));
  const pins = part === "sketch" ? [] : etkStationPins(operation);
  const groupEnds = part === "sketch" ? [] : etkGroupEnds(operation);
  const connector = etkConnectorName(document, operation);
  const pinTitle = `Присоединения${connector ? ` ${connector}` : ""}`;
  const picture = part === "links" ? null : figure
    ? <EtkFigureZoom title={`Рисунок операции: ${label}`} svg={figure} />
    : pfArt ? <EtkFigureZoom title={pfArt.title}>{pfArt.node}</EtkFigureZoom> : null;
  const hasNumbers = numbers.rows.length > 0 || Boolean(numbers.matrix);
  const pinInfo = etkPinLinkInfo(document, operation, { topology: true }), pinLink = pinInfo.link;
  // Узкое окно (макет 05): числа и присоединения двумя колонками рядом, пока ни у одной таблицы нет лишней колонки («Где»,
  // «Откуда → куда», матрица проводов) — иначе друг под другом.
  const side = hasNumbers && pins.length > 0 && !numbers.matrix && !numbers.rows.some((row) => row.where) && !pins.some((row) => pinLink(row)) && !etkPinsHaveNets(pins);
  const figureBlock = part !== "links" && (picture || sketch) ? <div className="etk-st-figure">{picture}{sketch}</div> : null;
  // «Эскиз»: таблица чисел — первой (запасной путь ко всему, чего нет в чипах; на планшете — сразу за свёрнутыми дефектами),
  // рисунок под ней. «Всё подряд» — прежний порядок: рисунок, числа.
  return <>
    {part !== "sketch" && figureBlock}
    {(hasNumbers || pins.length > 0) && <div className={side ? "etk-st-pair etk-st-pair-side" : "etk-st-pair"}>
      {hasNumbers && <NumbersTable numbers={numbers} />}
      {pins.length > 0 && <PinsTable rows={pins} link={pinLink} title={pinTitle}
        contact={etkOpKind(operation) === "insert" ? etkContactArticle(document, operation) : ""}
        ambiguous={pinInfo.ambiguous ? str(operation.connector_article).trim() : ""} note={etkSolderLayoutNote(operation)} />}
    </div>}
    {part === "sketch" && figureBlock}
    {groupEnds.length > 0 && <GroupEndsTable rows={groupEnds} />}
  </>;
}

/** Есть ли что показать в «Эскизе»: рисунок операции, эскиз ПФ или числа этого изделия. */
function hasSketch(operation: Row, document: Row | null | undefined, pfArt: EtkStationSlots["pfArt"]): boolean {
  const numbers = etkStationNumbers(operation);
  return Boolean(pfArt || numbers.rows.length || numbers.matrix
    || etkFigure(operation, etkFigBatch(document), etkFigContext(document, operation, etkFigBatch(document))));
}

/** Блок листа с подписью раздела СТО («Ход», «Эскиз»): заголовок мелко, без рамки — рамки у самих таблиц. */
function Part({ label, children }: { label: string; children: ReactNode }) {
  return <section className="etk-st-part" aria-label={label}><h4 className="etk-st-part-h">{label}</h4>{children}</section>;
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
  const known = withStripFacts(operation, document);
  const checks = etkSheetCheckRows(known, undefined, generator);
  const cardText = etkCardLines(operation).lines.some((line) => !line.lifted);
  const handoff = etkHandoff(operation, document);
  // Экран «У станка» — точное время резки («3,5 с») и «на отрез» / «на партию (по скорости станка)»; печать листа — как была (L17).
  const time = etkStationTime(operation, { exact: true });
  const pf = etkOperationPf(document, operation, number);
  const edited = obj(operation.edited);
  const source = etkCardSourceNote(operation as EtkCardSourceFields);
  const equipment = equipmentLine(operation);
  const take = takeLine(operation);
  const inputs = list(operation.semis).length + list(operation.components).length;
  const solderMissing = (etkSolderParts(operation)?.parts ?? []).filter((part) => solderGap(part.value));
  const chips = etkHeadChips(known);
  const links = <EtkStationTop operation={operation} allOps={allOps} document={document} part="links" />;
  const sketch = <EtkStationTop operation={operation} allOps={allOps} document={document} pfArt={slots.pfArt} sketch={slots.sketch} part="sketch" />;

  return <article className="etk-st" aria-label={`Операция ${number}: ${label}`}>
    <header className="etk-st-head">
      <span className="operation-number">{number}</span>
      <div className="etk-st-title">
        <h3>{label}</h3>
        <p className="etk-st-sub">
          <span>операция {number} из {total}</span>
          {pf && <span>{pf}</span>}
          {/* «время:» — чтобы «на партию» времени не читалось как штуки чипа «шт на партию». */}
          {time.missing ? <span>время: <span className="etk-st-gap">{ETK_GAP}</span></span> : <b>время: {time.text}</b>}
          {edited.at ? <b className="tr-edited">правлена {etkEditedAt(edited.at)}{edited.by ? ` · ${str(edited.by)}` : ""}</b> : null}
          {archived && <b className="etk-op-archived" title="Операция из справочника ушла в архив: в этой ЭТК она остаётся со своим временем, в новые ЭТК не попадает">{ARCHIVED_OPERATION_MARK}</b>}
          {source && <span className="etk-card-source">{source}</span>}
        </p>
        <HeadChips groups={chips} />
      </div>
      {(slots.actions || slots.print) && <div className="etk-st-actions">{slots.actions}
        {slots.print && <button type="button" className="secondary small" onClick={slots.print}>Печать листа</button>}</div>}
    </header>
    {!card && <div className="warning-inline">Карточка операции отсутствует в библиотеке.</div>}
    {/* Порядок блоков СТО (erp-screens §6): Вход → Оснастка → Ход → Типовые дефекты → Эскиз → Результат. */}
    <div className="etk-st-body">
      <div className="etk-st-main">
        {safety && <EtkFold block="safety" className="etk-st-fold etk-safety" summary="Требование безопасности"><div className="etk-st-safety">{safety}</div></EtkFold>}
        {/* Свёрнутый блок называет главное своей строкой; раскрытый её не повторяет — содержимое ниже (28.12.2026). */}
        {slots.input && <EtkFold block="st:Вход" className="etk-st-fold" openSummary={<>Вход{inputs > 1 && <span className="etk-st-take">{countLabel(inputs, ["позиция", "позиции", "позиций"])}</span>}</>} summary={<>Вход{take && <span className="etk-st-take">Взять: {take}</span>}</>}>{slots.input}</EtkFold>}
        {slots.tooling && <EtkFold block="st:Оснастка" className="etk-st-fold" openSummary="Оснастка" summary={<>Оснастка{equipment.length > 0 && <span className="etk-st-take">
          {equipment.map((item, index) => <Fragment key={`${item.name}:${index}`}>{index > 0 && " · "}{item.name}{item.inventory && <span className="tr-inv">{item.inventory}</span>}
            {item.gap && <span className="etk-st-gap">{ETK_GAP}</span>}</Fragment>)}</span>}
          {solderMissing.map((part) => <span key={part.label} className="etk-st-take">{part.label}: <b className="etk-st-warn">{ETK_NOT_SET}</b></span>)}</>}>
          {slots.tooling}</EtkFold>}
        {!slots.tooling && solderMissing.length > 0 && <SolderLine operation={operation} />}
        {short.steps.length > 0 && <Steps steps={short.steps} composed={short.composed} />}
        {links}
        {checks.length > 0 && <Checks rows={checks} numbered={short.composed && cardText} />}
        {short.composed && cardText && <CardSteps operation={operation} />}
        {slots.defects}
      </div>
      <div className="etk-st-side">
        {/* Ни рисунка, ни чисел — заголовка «Эскиз» нет; своя картинка технолога (если есть) остаётся. */}
        {hasSketch(operation, document, slots.pfArt) ? <Part label="Эскиз">{sketch}</Part> : sketch}
        {handoff && <p className="etk-st-hand"><span className="etk-st-hand-label">Сдать</span>
          <span>{handoff.text.replace(/^Сдать:\s*/, "")}</span></p>}
        {slots.result && <EtkFold block="st:Результат" className="etk-st-fold" summary="Результат и расчётное время">{slots.result}</EtkFold>}
      </div>
    </div>
  </article>;
}
