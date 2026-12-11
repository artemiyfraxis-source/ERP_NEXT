import { Fragment, type ReactNode } from "react";
import { coreBackground } from "./CableCoreColors";
import { EtkFigureZoom } from "./EtkFigureZoom";
import { ETK_NOT_SET, crimpText, etkCrimpEnds, etkFigure, etkParams, type EtkParam } from "./etkDraw";
import { etkPfPinRows, type EtkDocOperation, type EtkPinRow } from "./etkDocOps";
import { etkCardSourceNote, type EtkCardSourceFields } from "./etkCardSource";
import { EtkFold } from "./etkFold";
import { etkMarkRows, etkTimeRows, solderMode } from "./etkOperation";
import { etkRouteLevels, etkRouteOf } from "./etkRoute";
import { etkBenchText, etkCheckRows, etkCutLengthText, etkHandoff, etkOpKind, etkOpLabel, etkShortSteps, etkSplitTolerance, type EtkCheckRow, type EtkStep } from "./etkSheetModel";
import { minutesText, secondsText } from "./durationText";
import { SAFETY_HEAD } from "./TcCardEditForm";
import { countLabel, formatQty } from "./format";
import "./EtkOperationStation.css";

/* Лист ТК, режим «У станка» (макет TC-MOCK А.1/А.3): операция так, как её читают у станка с 60–70 см. Сначала рисунок
   (увеличивается в окне), числа этого изделия и присоединения, затем короткие шаги с числами, проверки «что · чем ·
   норма» и «Сдать». Остальное, что показывает полная карточка операции — безопасность, вход, оснастка целиком, дефекты,
   результат, своя картинка технолога, — свёрнутыми блоками ниже: ничего не теряется. Числа — только из документа ЭТК:
   чего в карте нет, то так и названо («нет в карте»), значение по умолчанию ERP помечено «типовое». */

type Row = Record<string, unknown>;

function obj(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

function list(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : [];
}

const str = (value: unknown) => (value == null ? "" : String(value));

/** Пробел в карте — так и называется; это пробел технолога, а не «не задано — проверить». */
export const ETK_GAP = "нет в карте";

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
};

type ValueKind = "ok" | "gap" | "typical";
export type NumberRow = { what: string; where: string; value: string; kind: ValueKind; calc: boolean };

const PLACEHOLDER = /^(?:—|-|не задано|по КД)$/i;

/** Значение параметра для таблицы чисел: пусто, «—», «не задано», «по КД» — пробел карты; «(по умолчанию)» — типовое. */
function numberValue(value: string): { value: string; kind: ValueKind } {
  const text = value.trim();
  if (!text || PLACEHOLDER.test(text) || /^не задано\s+\S+$/i.test(text) || (text.includes(ETK_NOT_SET) && !/\d/.test(text.replace(ETK_NOT_SET, "")))) {
    return { value: ETK_GAP, kind: "gap" };
  }
  if (/\(по умолчанию\)/.test(text)) return { value: text.replace(/\s*\(по умолчанию\)/g, "").trim(), kind: "typical" };
  return { value: text, kind: "ok" };
}

/** «0,5 мм²: 0,9 мм; 0,2 мм²: не задано» → строка на сечение; одно значение — одна строка. */
function expand(param: EtkParam, where: string): NumberRow[] {
  const [label, value, rows] = param;
  const parts: Array<[string, string]> = rows?.length ? rows : [["", value]];
  return parts.map(([sub, line]) => {
    const own = numberValue(line);
    return { what: label, where: [where, sub].filter(Boolean).join(", "), ...own, calc: /\(расчётная/.test(own.value) };
  });
}

/** Числа по проводам партии (диаметры по марке, etkParams `rows`): таблица «провод × величина»; провода с одинаковыми
 *  числами — одной строкой («ПВАМ 0,35 оранжевый, белый, красный»). */
export type NumberMatrix = { columns: string[]; rows: Array<{ name: string; values: Array<{ value: string; kind: ValueKind }> }> };

export type StationNumbers = { rows: NumberRow[]; matrix: NumberMatrix | null };

/** Подпись параметра у станка: «Длина по КД» — это длина реза. */
const LABELS: Record<string, string> = { "Длина по КД": "Длина реза" };

/** Имена с общим началом до последнего слова — начало один раз: «ПВАМ 0,35 белый», «ПВАМ 0,35 красный» → «ПВАМ 0,35 белый, красный». */
function joinNames(names: string[]): string {
  if (names.length < 2) return names[0] ?? "";
  const head = (name: string) => name.replace(/\s+\S+$/, "");
  const first = head(names[0]);
  if (first && first !== names[0] && names.every((name) => head(name) === first)) {
    return `${first} ${names.map((name) => name.slice(first.length).trim()).join(", ")}`;
  }
  return names.join(", ");
}

const CUT_LABELS = new Set(["Длина по КД", "Длина реза", "Допуск реза"]);
const WIRE_LABELS = new Set(["Внешний диаметр", "Диаметр жилы", "Сечение жилы"]);
/** Жало и температура пайки — строкой режима пайки (SolderLine), с пометкой «типовое» там, где их нет в карте. */
const SOLDER_LABELS = new Set(["Ванна", "Жало", "Температура"]);

const row = (what: string, value: string, where = ""): NumberRow => {
  const own = numberValue(value);
  return { what, where, ...own, calc: false };
};

/** Монтаж в колодку: колодка и сколько контактов — раскладку несут рисунок и таблица присоединений. */
function insertNumbers(operation: Row): StationNumbers {
  const connector = str(operation.connector).trim();
  const housing = str(operation.connector_article).trim() || (/^\d+$/.test(connector) ? "" : connector);
  const pins = etkPfPinRows([operation as EtkDocOperation]).length;
  return { rows: [row("Колодка", housing), ...(pins ? [row("Контактов", String(pins))] : [])], matrix: null };
}

/** Маркировка: надпись, где и сколько. */
function markNumbers(operation: Row): StationNumbers {
  return {
    rows: etkMarkRows(operation).filter((mark) => str(mark.text).trim()).map((mark) => {
      const length = str(mark.length).trim(), qty = str(mark.qty).trim();
      const value = [str(mark.place).trim(), length ? `длина ${length} мм` : "", str(mark.material).trim(), qty ? `${qty} шт на изделие` : ""].filter(Boolean).join(", ");
      return row(`«${str(mark.text).trim()}»`, value, str(mark.target).trim());
    }),
    matrix: null,
  };
}

/** Строки концов А и В: одинаковое (величина, сечение, значение и его вид — карта, пробел, типовое) — одной строкой «А и В»;
 *  значение карты и типовое с одним текстом — разные строки, пометка «типовое» не теряется и не переходит на число карты. */
export function etkMergeEnds(a: NumberRow[], b: NumberRow[]): NumberRow[] {
  const out: NumberRow[] = [];
  const key = (row: NumberRow, end: string) => `${row.what}\n${row.where.replace(new RegExp(`^${end}(, )?`), "")}\n${row.kind}\n${row.value}`;
  const inB = new Map(b.map((row) => [key(row, "В"), row]));
  const used = new Set<NumberRow>();
  a.forEach((row) => {
    const twin = inB.get(key(row, "А"));
    if (twin && !used.has(twin)) {
      used.add(twin);
      out.push({ ...row, where: row.where.replace(/^А/, "А и В") });
    } else out.push(row);
  });
  b.filter((row) => !used.has(row)).forEach((row) => out.push(row));
  return out;
}

/** Числа этой операции — только то, что нужно для неё (координатор 11.12): резка — длины с допуском у каждой и диаметры;
 *  обжим — контакт, аппликатор, высота, отрыв, зачистка, сечение и диаметры; разделка и лужение — по концам; свивка — шаг
 *  и пары; монтаж в колодку — колодка и число контактов; маркировка — надпись, место, количество; прочие — что даёт
 *  etkParams, без длин реза, если операция не режет. «Время» — в заголовок, режим пайки — своей строкой; одинаковое на
 *  концах А и В — одной строкой «А и В», числа по проводам — отдельной таблицей. */
export function etkStationNumbers(operation: Row): StationNumbers {
  const kind = etkOpKind(operation), type = str(operation.type);
  if (kind === "insert") return insertNumbers(operation);
  if (kind === "mark") return markNumbers(operation);
  const cuts = kind === "cut" || /^(?:cut|coaxCut)/i.test(type);
  const wires = kind === "cut" || kind === "crimp" || !kind;
  const params = etkParams(operation);
  const keep = (item: EtkParam) => !SOLDER_LABELS.has(item[0]) && item[0] !== "Время" && (cuts || !CUT_LABELS.has(item[0]))
    && (wires || !WIRE_LABELS.has(item[0])) && (kind !== "twist" || item[0] === "Шаг свивки" || item[0] === "Пар");
  // Длина реза — с допуском у каждой длины (модель листа); отдельная строка «Допуск реза» её тогда не повторяет.
  const lengthText = cuts ? etkCutLengthText(obj(operation.fields)) : "";
  const withTolerance = /±|допуск|\(/.test(lengthText);
  const relabel = (item: EtkParam): EtkParam => {
    const label = LABELS[item[0]] ?? item[0];
    return label === "Длина реза" && lengthText && !item[2]?.length ? [label, lengthText] : [label, item[1], item[2]];
  };
  const sides = params.sides.map((side) => ({ end: side.end === "A" ? "А" : "В", rows: side.items.filter(keep).map(relabel).flatMap((item) => expand(item, side.end === "A" ? "А" : "В")) }));
  const out: NumberRow[] = [];
  if (sides.length === 2) out.push(...etkMergeEnds(sides[0].rows, sides[1].rows));
  else sides.forEach((side) => out.push(...side.rows));
  // Обжим без длины зачистки в карте: она нужна у станка — пробелом карты, а не пропуском строки.
  if (kind === "crimp" && !out.some((item) => item.what === "Зачистка")) {
    const ends = [...new Set(etkCrimpEnds(obj(operation.fields)).flatMap((entry) => entry.ends))].sort();
    if (ends.length) out.push(row("Зачистка", "", ends.map((end) => (end === "B" ? "В" : "А")).join(" и ")));
  }
  const common = params.common.filter(keep).filter((item) => !(withTolerance && item[0] === "Допуск реза")).map(relabel);
  const perWire = common.filter((item) => item[2]?.length);
  common.filter((item) => !item[2]?.length).forEach((item) => out.push(...expand(item, "")));
  let matrix: NumberMatrix | null = null;
  if (perWire.length) {
    const names = [...new Set(perWire.flatMap((item) => (item[2] ?? []).map(([sub]) => sub)))];
    const groups = new Map<string, { names: string[]; values: Array<{ value: string; kind: ValueKind }> }>();
    names.forEach((name) => {
      const values = perWire.map((item) => {
        const found = (item[2] ?? []).find(([sub]) => sub === name);
        const own = numberValue(found ? found[1] : "");
        return { value: own.value, kind: own.kind };
      });
      const id = values.map((value) => `${value.kind}:${value.value}`).join("\n");
      const group = groups.get(id) ?? { names: [], values };
      group.names.push(name);
      groups.set(id, group);
    });
    matrix = { columns: perWire.map((item) => item[0]), rows: [...groups.values()].map((group) => ({ name: joinNames(group.names), values: group.values })) };
  }
  return { rows: out, matrix };
}

/** Время операции для заголовка: на штуку и подготовка из `times`, на партию — сумма расчётного времени. */
export function etkStationTime(operation: Row): { text: string; missing: boolean } {
  const times = obj(operation.times);
  const each = secondsText(str(times.operation_seconds)), setup = secondsText(str(times.setup_seconds));
  const rows = etkTimeRows(operation);
  const batch = rows.length && rows.every((row) => row.norm.trim())
    ? minutesText(rows.reduce((sum, row) => sum + (Number(row.norm.replace(",", ".")) || 0), 0)) : "";
  const parts = [each ? `${each} на шт.` : "", setup ? `подготовка ${setup}` : "", batch ? `на партию ${batch}` : ""].filter(Boolean);
  return { text: parts.join(" · "), missing: !parts.length };
}

/** Оборудование и аппликаторы операции одной строкой — видны без раскрытия «Оснастки»; аппликатор нужен (обжим), а его
 *  в карте нет — так и сказано. */
function equipmentLine(operation: Row): Array<{ name: string; inventory: string; gap?: boolean }> {
  const tooling = list(obj(operation.card).tooling).filter((tool) => str(tool.section).trim() === "Оборудование" && str(tool.name).trim());
  const items: Array<{ name: string; inventory: string; gap?: boolean }> = tooling.map((tool) => ({ name: str(tool.name).trim().replace(/\s*\|\s*/g, " — "), inventory: str(tool.inventory_number).trim() }));
  const fields = obj(operation.fields), entries = etkCrimpEnds(fields);
  const raw = [...entries.map((entry) => entry.applicator ?? ""), ...("applicator" in fields ? [str(fields.applicator)] : [])];
  const known = [...new Set(raw.map((value) => crimpText(value)).filter((value) => value && !value.includes(ETK_NOT_SET)))];
  known.forEach((name) => items.push({ name: `аппликатор ${name}`, inventory: "" }));
  if (!known.length && (entries.length || "applicator" in fields)) items.push({ name: "аппликатор", inventory: "", gap: true });
  return items;
}

/** «Взять: …» — что на входе одной строкой; длинный вход — только число позиций (таблица — в «Входе»). */
function takeLine(operation: Row): string {
  const rows = [...list(operation.semis), ...list(operation.components)];
  if (!rows.length) return "";
  const parts = rows.map((row) => {
    const name = str(row.art || row.name).trim() || "—";
    const qty = str(row.norm).trim() ? formatQty(str(row.norm), str(row.unit)) : "";
    return qty ? `${name} — ${qty}` : name;
  });
  const line = parts.join("; ");
  return line.length <= 110 ? line : countLabel(rows.length, ["позиция", "позиции", "позиций"]);
}

/** Откуда → куда по таблице соединений документа для гнезда разъёма этой операции. Связь ищется по разъёму (артикул
 *  колодки, сторона), номеру гнезда и проводу; показывается, только если она одна: два провода в одном гнезде (двойной
 *  обжим) не получают чужую трассу, а без артикула колодки (ручные операции) гнездо с тем же номером другого разъёма не
 *  подставляется — тогда ничего. */
export function etkPinLinks(document: Row | null | undefined, operation: Row): (row: EtkPinRow) => string {
  const article = str(operation.connector_article).trim(), side = str(operation.side).trim();
  const links = list(obj(document).connections);
  const label = (end: Row) => {
    const name = [str(end.end), str(end.label)].filter(Boolean).join(" ") || str(end.conn);
    return `${name}${str(end.pin) ? `:${str(end.pin)}` : ""}`;
  };
  // Конец связи — ключ конца генератора («А4», «В2»), не сторона: сторону сверяют, только если там она сама («A» / «B»).
  const here = (end: Row, pin: number) => str(end.pin) === String(pin) && str(end.conn).trim() === article
    && (!side || !/^[AB]$/.test(str(end.end)) || str(end.end) === side);
  const norm = (text: unknown) => str(text).trim().toLocaleLowerCase("ru-RU").replace(/\s+/g, " ");
  return (row) => {
    if (!article) return "";
    const atPin = links.filter((item) => here(obj(item.from), row.pin) || here(obj(item.to), row.pin));
    const wire = norm(row.wire);
    // Провод связи назван — он должен быть проводом строки; не назван — связь годится, только если она в гнезде одна.
    const named = atPin.filter((item) => norm(item.wire));
    const matches = named.length ? named.filter((item) => wire && (norm(item.wire) === wire || wire.includes(norm(item.wire)) || norm(item.wire).includes(wire))) : atPin;
    if (matches.length !== 1 || (!named.length && atPin.length !== 1)) return "";
    const from = obj(matches[0].from), to = obj(matches[0].to);
    return to.case === true ? `${label(from)} → корпус` : `${label(from)} → ${label(to)}`;
  };
}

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

function PinsTable({ rows, link, title }: { rows: EtkPinRow[]; link: (row: EtkPinRow) => string; title: string }) {
  const links = rows.map(link);
  const anyLink = links.some(Boolean);
  return <section className="etk-st-box">
    <h4>{title}</h4>
    <table className="etk-st-table etk-st-pins">
      <thead><tr><th scope="col" className="num">Гнездо</th><th scope="col">Цвет</th><th scope="col">Провод</th><th scope="col" className="num">Сечение, мм²</th>{anyLink && <th scope="col">Откуда → куда</th>}</tr></thead>
      <tbody>{rows.map((row, index) => {
        const bg = row.color ? coreBackground(row.color) : null;
        return <tr key={`${row.connector}:${row.pin}:${index}`}>
          <td className="num"><b>{row.pin}</b></td>
          <td>{bg && <span className="etk-core-swatch" style={{ background: bg }} aria-hidden="true" />}{row.color}</td>
          <td>{row.wire}</td><td className="num">{row.section}</td>{anyLink && <td>{links[index]}</td>}
        </tr>;
      })}</tbody>
    </table>
  </section>;
}

function StepTolerance({ text }: { text: string }) {
  const split = etkSplitTolerance(text);
  const bench = etkBenchText(split.reference);
  if (!split.tolerance && !bench) return null;
  return <span className={`etk-st-tol${/не задан/i.test(text) ? " etk-st-warn" : ""}`}>
    {split.tolerance && <b>{split.tolerance}</b>}{split.tolerance && bench ? " · " : ""}{bench && <span className="etk-st-ref">{bench}</span>}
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

/** Величины, которые проверка измеряет (etkCheckRows QUANTITIES). */
const MEASURED_WHAT = /^(?:Длина реза|Зачистка|Лужение|Высота обжима|Отрыв)/;

function Checks({ rows }: { rows: EtkCheckRow[] }) {
  return <section className="etk-st-box">
    <h4>Проверить</h4>
    <table className="etk-st-table etk-st-checks">
      <thead><tr><th scope="col">Что проверить</th><th scope="col">Чем</th><th scope="col">Норма</th></tr></thead>
      <tbody>{rows.map((row, index) => {
        const norm = row.measured ? row.norm : etkBenchText(row.norm);
        // Величину проверяют (высота, отрыв, длина), а числа в карте нет — пробел технолога, а не пустая клетка.
        const gap = !norm && MEASURED_WHAT.test(row.what);
        return <tr key={`${row.number}:${index}`} className={[row.measured ? "etk-st-measure" : "", row.note ? "etk-st-calc" : ""].filter(Boolean).join(" ") || undefined}>
          <th scope="row">{row.measured && <span className="etk-st-ctl">Контроль</span>}{row.what}
            {row.kind && !row.measured && <small className="etk-st-kind">{row.kind}</small>}</th>
          <td>{row.tool}</td>
          <td className={row.measured ? "etk-st-norm" : "etk-st-ref"}>{gap ? <span className="etk-st-gap">{ETK_GAP}</span>
            : norm.includes(ETK_NOT_SET) ? <span className="etk-st-warn">{norm}</span> : norm}</td>
        </tr>;
      })}</tbody>
    </table>
  </section>;
}

/** Допуск температуры в шагах карты («(+/-) 10 °C», «±5 °C»), как его ищет solderMode; нет — solderMode подставляет свой. */
const OWN_SOLDER_TOLERANCE = /(?:\(\+\/-\)|±|\+\/-)\s*\d+\s*°/;

/** Режим пайки у станка: жало и температура; значение ERP вместо карты — «типовое», и допуск тоже. Ванна — «Лужение
 *  погружением в ванну», без подписи «Паяльник». */
function SolderLine({ operation }: { operation: Row }) {
  const mode = solderMode(operation);
  if (!mode) return null;
  const ownTolerance = list(obj(operation.card).steps).some((step) => OWN_SOLDER_TOLERANCE.test(str(step.tolerance)));
  const typical = <span className="etk-st-typical">типовое</span>;
  return <p className="etk-st-solder">
    {mode.method === "bath" ? <span>Лужение погружением в ванну</span>
      : <span>Жало: <b>{mode.tip}</b>{mode.tipAssumed && typical}</span>}
    <span>{mode.method === "bath" ? "Температура ванны" : mode.method === "induction" ? "Нагрев" : "Температура жала"}: <b>{mode.temperature}</b>
      {mode.temperatureAssumed && typical}</span>
    {mode.tolerance && <span>Допуск: <b>{mode.tolerance}</b>{(mode.temperatureAssumed || !ownTolerance) && typical}</span>}
  </p>;
}

/** Шаги «Операция» карты как есть, с допусками — у видов с короткими шагами их иначе не видно (ревью #1396). */
function CardSteps({ operation }: { operation: Row }) {
  const steps = list(obj(operation.card).steps).filter((step) => str(step.kind).trim() !== "Контроль" && str(step.text).trim());
  if (!steps.length) return null;
  return <EtkFold block="st:Текст карты" className="etk-st-fold" summary={`Текст карты · ${countLabel(steps.length, ["шаг", "шага", "шагов"])}`}>
    <ol className="etk-st-card-steps">{steps.map((step, index) => <li key={`${str(step.number)}:${index}`}>
      <span>{str(step.text)}</span>{str(step.tolerance).trim() && <StepTolerance text={str(step.tolerance)} />}
    </li>)}</ol>
  </EtkFold>;
}

export function EtkOperationStation({ operation, allOps, document, number, total, slots = {} }: {
  operation: Row; allOps: Row[]; document?: Row | null; number: number; total: number; slots?: EtkStationSlots;
}) {
  const config = obj(document?.build_config);
  const label = etkOpLabel(operation, allOps, config);
  const card = operation.card ? obj(operation.card) : null;
  const safety = str(card?.safety).trim().replace(SAFETY_HEAD, "").trim();
  const figure = etkFigure(operation);
  const numbers = etkStationNumbers(operation);
  // Присоединения — у операций с разъёмом (монтаж контактов в колодку, пайка на разъём); у обжима и резки провода с
  // номерами гнёзд таблица не про эту операцию.
  const pins = etkOpKind(operation) === "insert" || /^solder/i.test(str(operation.type)) ? etkPfPinRows([operation as EtkDocOperation]) : [];
  const short = etkShortSteps(operation);
  const checks = etkCheckRows(operation);
  const handoff = etkHandoff(operation, document);
  const time = etkStationTime(operation);
  const route = etkRouteOf(document);
  const position = Math.round(Number(operation.position) || number);
  const block = route?.blocks.find((item) => item.ops.includes(position));
  const pf = block && route ? `ПФ ${etkRouteLevels(route).get(block.key)?.label ?? ""} · ${block.name.trim()}` : "";
  const edited = obj(operation.edited);
  const source = etkCardSourceNote(operation as EtkCardSourceFields);
  const equipment = equipmentLine(operation);
  const take = takeLine(operation);
  const connector = str(operation.connector).trim();
  const pinTitle = `Присоединения${connector && !/^\d+$/.test(connector) ? ` ${connector}` : ""}`;
  const picture = figure
    ? <EtkFigureZoom title={`Рисунок операции: ${label}`} svg={figure} />
    : slots.pfArt ? <EtkFigureZoom title={slots.pfArt.title}>{slots.pfArt.node}</EtkFigureZoom> : null;

  return <article className="etk-st" aria-label={`Операция ${number}: ${label}`}>
    <header className="etk-st-head">
      <span className="operation-number">{number}</span>
      <div className="etk-st-title">
        <h3>{label}</h3>
        <p className="etk-st-sub">
          <span>операция {number} из {total}</span>
          {pf && <span>{pf}</span>}
          {time.missing ? <span>время: <span className="etk-st-gap">{ETK_GAP}</span></span> : <b>{time.text}</b>}
          {edited.at ? <b className="tr-edited">правлена {str(edited.at)}{edited.by ? ` · ${str(edited.by)}` : ""}</b> : null}
          {source && <span className="etk-card-source">{source}</span>}
        </p>
      </div>
      {slots.actions && <div className="etk-st-actions">{slots.actions}</div>}
    </header>
    {!card && <div className="warning-inline">Карточка операции отсутствует в библиотеке.</div>}
    <div className="etk-st-body">
      <div className="etk-st-main">
        {(picture || slots.sketch) && <div className="etk-st-figure">{picture}{slots.sketch}</div>}
        {(numbers.rows.length > 0 || numbers.matrix || pins.length > 0) && <div className="etk-st-pair">
          {(numbers.rows.length > 0 || numbers.matrix) && <NumbersTable numbers={numbers} />}
          {pins.length > 0 && <PinsTable rows={pins} link={etkPinLinks(document, operation)} title={pinTitle} />}
        </div>}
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
