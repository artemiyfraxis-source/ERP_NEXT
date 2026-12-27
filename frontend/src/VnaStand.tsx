import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { formatDay, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { withSide } from "./vnaBenchApi";
import type { StandRefusal, VnaBenchIdent, VnaStandLinkInput } from "./vnaBenchApi";
import { isPortSeries, placeFixed, placeLink, parseFaces, schemeColumns, turnable, type Face, type Placed } from "./vnaStandDraw";
import { REGISTRY_HREF } from "./vnaStandModel";
import type { StandCandidate, StandChain, StandMate, StandPair, StandPart, StandPort, StandPortChoice, StandPortView, StandRow } from "./vnaStandModel";
import "./VnaStand.css";

/* Стенд ВАЦ (вариант Б, docs/screens/vna-stand-1222/designs): тракт нарисован один раз, и он же таблица — под каждой деталью её
   артикул, зав. №, ГРН, частота, ресурс, контроль и состояние, подписи строк стоят один раз слева. Гайка — вилка, резьба —
   розетка; латунь — SMA, сталь — 3,5 мм и N. Серое поле — внутри калибровки, белая рамка — то, что оператор может менять. */

/** «заменить ▾»: короткий список под кнопкой (своя цепочка сборки, переходы «Не используется» сюда не попадают). */
export function ReplaceMenu({ label, summary, items }: {
  label: string; summary: string;
  items: { key: string; number: string; text: string; note: string; on: boolean; pick: () => void; ident?: VnaBenchIdent }[];
}) {
  return <details className="vna-replace">
    <summary aria-label={label}>{summary} ▾</summary>
    <div className="vna-replace-menu" role="group" aria-label={label}>
      {items.map((entry) => <button key={entry.key || "direct"} type="button" aria-pressed={entry.on} className={entry.on ? "on" : ""}
        onClick={(event) => { (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open"); if (!entry.on) entry.pick(); }}>
        <b>{entry.number}</b><span className="vna-replace-cell" title={entry.ident?.article}>{entry.ident?.article ?? ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.serial_number ? `зав. № ${entry.ident.serial_number}` : ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.grn ? `ГРН ${entry.ident.grn}` : ""}</span>
        <span className="vna-replace-cell" title={entry.text}>{entry.text}</span>
        <span className="machine-muted">{entry.note}</span>
      </button>)}
    </div>
  </details>;
}

/* ---- рисунок ---- */

const n = (value: number) => Math.round(value * 10) / 10;
const metal = (face: Face | null) => !face?.series ? "" : face.series === "SMA" ? "brass" : "steel";
const scaleOf = (face: Face | null) => face?.series === "N" ? 1.3 : 1;
/** Длина разъёма вдоль оси в долях размера гайки. */
const depth = (face: Face | null) => (face?.male ? 0.96 : 0.62) * scaleOf(face);

/** Разъём: `x` — плоскость стыка, `d` — куда он смотрит (1 — вправо). Гайка со штырём — вилка, резьба — розетка. */
function Connector({ x, y, d, face, size }: { x: number; y: number; d: 1 | -1; face: Face | null; size: number }) {
  const h = size * scaleOf(face), at = (part: number) => x - d * part * h;
  const box = (from: number, to: number, high: number) => <rect x={n(Math.min(at(from), at(to)))} y={n(y - high * h / 2)} width={n(Math.abs(to - from) * h)} height={n(high * h)} rx="1.5" />;
  return <g className={metal(face)}>{face?.male ? <>
    <line className="pin" x1={n(at(0))} x2={n(at(0.3))} y1={y} y2={y} />{box(0.2, 0.8, 1)}
    {[-0.23, 0.23].map((dy) => <line key={dy} className="fine" x1={n(at(0.2))} x2={n(at(0.8))} y1={n(y + dy * h)} y2={n(y + dy * h)} />)}{box(0.8, 0.96, 0.72)}
  </> : <>{box(0, 0.46, 0.62)}{[0.1, 0.19, 0.28, 0.37].map((part) => <line key={part} className="fine" x1={n(at(part))} x2={n(at(part))} y1={n(y - 0.31 * h)} y2={n(y + 0.31 * h)} />)}{box(0.46, 0.62, 0.86)}</>}</g>;
}

interface Span { from: number; to: number }
function Adapter({ span, y, left, right, number, sides, size, state }: { span: Span; y: number; left: Face | null; right: Face | null; number: string; sides?: [number, number]; size: number; state?: string }) {
  const gap = Math.max(2, size * 0.1), a = span.from + gap, b = span.to - gap, x1 = a + depth(left) * size, x2 = b - depth(right) * size, room = x2 - x1;
  return <g className="part" data-state={state}><Connector x={a} y={y} d={-1} face={left} size={size} /><Connector x={b} y={y} d={1} face={right} size={size} />
    <rect className="body" x={n(x1)} y={n(y - size * 0.42)} width={n(room)} height={n(size * 0.84)} rx="2" /><text x={n((x1 + x2) / 2)} y={n(y)}>{number}</text>
    {sides && room > size * 3.4 && <><text className="side" x={n(x1 + size * 0.3)} y={n(y)}>{sides[0]}</text><text className="side" x={n(x2 - size * 0.3)} y={n(y)}>{sides[1]}</text></>}</g>;
}
function Cable({ span, y, left, right, number, size }: { span: Span; y: number; left: Face | null; right: Face | null; number: string; size: number }) {
  const gap = Math.max(2, size * 0.1), a = span.from + gap, b = span.to - gap, x1 = a + depth(left) * size, x2 = b - depth(right) * size, m = (x1 + x2) / 2, tag = size * 2.3;
  return <g className="part"><Connector x={a} y={y} d={-1} face={left} size={size} /><Connector x={b} y={y} d={1} face={right} size={size} />
    <rect className="wire" x={n(x1)} y={n(y - size * 0.15)} width={n(Math.max(0, x2 - x1))} height={n(size * 0.3)} />
    {x2 - x1 > tag * 0.75 && <><rect className="body" x={n(m - tag / 2)} y={n(y - size * 0.42)} width={n(tag)} height={n(size * 0.84)} rx={n(size * 0.42)} /><text x={n(m)} y={n(y)}>{number}</text></>}</g>;
}
/** Изделие: два конца и кабель между ними; у СИ — один корпус. Серию концов сервер не присылает: виден только пол — ответный тракту. */
function Item({ span, y, left, right, marks, number, size, solid }: { span: Span; y: number; left: Face | null; right: Face | null; marks: [string, string]; number?: string; size: number; solid: boolean }) {
  const gap = Math.max(2, size * 0.1), a = span.from + gap, b = span.to - gap, x1 = a + depth(left) * size, x2 = b - depth(right) * size, q = size * 0.8;
  const drop = size * 0.98, run = size * 0.2, turn = Math.min(size * 0.7, Math.max(0, x2 - x1 - 2 * (q + run)) / 3.2);
  return <g className="part item"><Connector x={a} y={y} d={-1} face={left} size={size} /><Connector x={b} y={y} d={1} face={right} size={size} />
    {solid ? <rect className="body" x={n(x1)} y={n(y - size * 0.42)} width={n(Math.max(0, x2 - x1))} height={n(size * 0.84)} rx="2" />
      : <path className="lead" d={`M${n(x1 + q)} ${n(y)}h${n(run)}c${n(turn)} 0 ${n(turn * 0.5)} ${n(drop)} ${n(turn * 1.5)} ${n(drop)}H${n(x2 - q - run - turn * 1.5)}c${n(turn)} 0 ${n(turn * 0.5)} ${n(-drop)} ${n(turn * 1.5)} ${n(-drop)}h${n(run)}`} />}
    {solid && number && x2 - x1 > size * 4.4 && <text x={n((x1 + x2) / 2)} y={n(y)}>{number}</text>}
    {[[x1, marks[0]], [x2 - q, marks[1]]].map(([x, mark]) => <g key={String(mark)}><rect className="body" x={n(x as number)} y={n(y - q / 2)} width={n(q)} height={n(q)} rx="2" /><text x={n((x as number) + q / 2)} y={n(y)}>{mark}</text></g>)}</g>;
}

/* ---- схема: рисунок и данные под ним ---- */

const Grn = ({ value }: { value?: string }) => value ? <>{value}</> : <span className="tone-warn">не задан</span>;
const STATE_WORD: Record<StandRow["state"], string> = { kept: "", carried: "с прошлого раза", unfit: "", unused: "не в замере", proposed: "поставить" };
const has = (row: StandRow, kind: string) => row.reasons.some((one) => one.row === kind);
/** «Стоит»: с какого времени, или что с переходом не так, если этого не видно в других строках (файл, реестр, отказ плана). */
const stateWord = (row: StandRow) => has(row, "other") || has(row, "frequency") ? "не годится" : row.bare && (row.state === "kept" || row.state === "proposed") ? "без поправки" : STATE_WORD[row.state] || row.since || "стоит";

const LABELS = ["Артикул", "Зав. №", "ГРН", "Частота", "Ресурс", "Контроль", "Стоит"], AHEAD = ["Артикул", "Зав. №", "ГРН", "К порту", "Замер"];

/** Ресурс: сколько выбрано и полоска; исчерпан — словом. */
function Resource({ row, wide }: { row: StandRow; wide: boolean }) {
  if (row.limit === null) return <span className="cap">{row.resourceNote ? wide ? "предел не задан" : "не задан" : ""}</span>;
  const text = `${formatNumber(row.used ?? 0, { digits: 0 })} из ${formatNumber(row.limit, { digits: 0 })}`, out = has(row, "resource");
  return <span className={out ? "bad" : row.warning ? "tone-warn" : undefined}>{out && wide ? `исчерпан: ${text}` : text}
    {!out && wide && <span className="vb-meter" aria-hidden="true"><i style={{ width: `${Math.min(100, Math.round((row.used ?? 0) / (row.limit || 1) * 100))}%` }} /></span>}</span>;
}

/** Открытое окно: переход на порту (`row`) или место для нового. */
interface Pick { port: 1 | 2; index: number; row: StandRow | null; replacing: boolean }

export function VnaStand({ chain, editable = false, locked = "", declare, find, acm = "", notice = "", note = "", problem = "", adapters = null, onAdapter, pairOpen = false, onPairOpen, onPair, adding = null, onAdding, onClosed, cables = null }: {
  chain: StandChain;
  /** Управляет ли этот человек стендом: без права кнопок нет. */
  editable?: boolean;
  /** Почему стенд сейчас не меняется («идёт замер»); "" — меняется. */
  locked?: string;
  /** Одна запись порта; null — принято, иначе отказ сервера. */
  declare?: (port: 1 | 2, links: VnaStandLinkInput[], open: () => boolean) => Promise<StandRefusal | null>;
  /** Переход по номеру или скану (поиск ведёт сервер); строка — почему не найден. */
  find?: (query: string) => Promise<{ id: string } | string>;
  /** Модель подключённого АКМ. */
  acm?: string;
  /** Замер не начат: сервер назвал, что в цепочке изменилось. */
  notice?: string;
  /** Выбранное до сеанса сброшено: что и почему. */
  note?: string;
  /** На портах не два кабеля — почему схема пуста (слова сервера). */
  problem?: string;
  /** Калибровать с переходом на кабеле или без него; null — сервер выбора не даёт. */
  adapters?: StandPortChoice | null; onAdapter?: (port: 1 | 2, off: boolean) => void;
  /** Окно выбора парного перехода открывают с места на схеме и с пульта; `onPair(null)` — без пары. */
  pairOpen?: boolean; onPairOpen?: (open: boolean) => void; onPair?: (id: string | null) => void;
  /** Пульт просит поставить переход на этот порт: открывается то же окно, что с кнопки «+» на схеме. */
  adding?: 1 | 2 | null; onAdding?: (port: null) => void;
  /** Окно выбора закрылось. До сеанса фокус уходит в поле скана: на клавише Enter следующего скана открыл бы окно снова. */
  onClosed?: () => void;
  /** Кабели на портах можно поменять местами — до сеанса: откуда расстановка и окно, где её меняют. */
  cables?: { source: string; notice: string; open: (() => void) | null; confirm: () => void } | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, row: 13, nut: 22, draw: 46 });
  useEffect(() => {
    const node = box.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const read = () => { const style = getComputedStyle(node), px = (name: string, or: number) => parseFloat(style.getPropertyValue(name)) || or;
      const next = { width: node.clientWidth, row: px("--fs-row", 13), nut: px("--nut", 22), draw: px("--h-draw", 46) };
      setSize((now) => now.width === next.width && now.row === next.row && now.nut === next.nut ? now : next); };
    const observer = new ResizeObserver(read);
    observer.observe(node); read();
    return () => observer.disconnect();
  }, []);
  const [pick, setPick] = useState<Pick | null>(null);
  const [parts, setParts] = useState(false);
  const { views } = chain;
  useEffect(() => { if (!adding) return; if (views) setPick({ port: adding, index: views[adding - 1].links.length, row: null, replacing: false }); onAdding?.(null); }, [adding]);
  const windowUp = Boolean(pick) || pairOpen, wasUp = useRef(false);
  useEffect(() => { if (wasUp.current && !windowUp) onClosed?.(); wasUp.current = windowUp; }, [windowUp]);   // после того как окно вернуло фокус на клавишу
  const calibrated = chain.stage === "calibrated";
  const one = calibrated ? chain.drawn[1] : [], two = calibrated ? chain.drawn[2] : [];
  const pair = calibrated ? chain.pair : null;
  const named = Boolean(pair) || chain.wanted.length > 0;   // клавиши под изделием называют порт
  const columnsAt = (px: number) => schemeColumns(px, size.row, one.length, two.length + (pair ? 1 : 0), size.nut, named && editable);
  // Под свёрнутым кабелем переключателю «на кабеле / снят» тесно: с ним схема не сворачивается, а прокручивается.
  const fitted = columnsAt(size.width), columns = fitted.fold && !calibrated && adapters ? { ...columnsAt(0), needs: columnsAt(0).needs + size.nut * 8 } : fitted;
  const { fold } = columns;
  const can = editable && Boolean(chain.views);
  const width = Math.max(size.width, columns.needs);

  // Колонки слева направо; у порта 2 переходы идут от изделия к порту.
  const known = chain.ports.some((port) => port.cables.length || port.permanent.length);
  const choice = chain.stage === "calibrated" ? null : adapters, off = (port: 1 | 2) => Boolean(choice?.options[port] && choice.off[port]);
  // Порт откалиброван без постоянного перехода — колонки перехода нет, плоскость калибровки на конце кабеля.
  const bare = (port: 1 | 2) => known && fold < 2 && !choice?.options[port] && !chain.ports[port - 1].permanent.length;
  const fixedOf = (port: 1 | 2) => fold === 2 ? ["adapter"] : bare(port) ? ["cable"] : ["cable", "adapter"];
  const zoneOf = (port: 1 | 2) => ({ from: port === 1 ? `${fixedOf(1)[0]}1` : `${fixedOf(2).at(-1)}2`, wide: fixedOf(port).length });
  const names = ["label", ...fixedOf(1).map((name) => `${name}1`), "plane1", ...one.map((_, index) => `a${index}`), ...(pair?.side === 1 ? ["mate"] : []), "item", ...(pair?.side === 2 ? ["mate"] : []), ...two.map((_, index) => `b${two.length - 1 - index}`), "plane2", ...fixedOf(2).reverse().map((name) => `${name}2`), "end"];
  const widthOf = (name: string) => name === "item" ? 0 : name === "label" ? columns.label : name === "end" ? columns.end : name.startsWith("cable") ? columns.cable : name.startsWith("adapter") ? columns.adapter
    : name.startsWith("plane") ? columns.plane : columns.link;
  const rest = width - names.reduce((sum, name) => sum + widthOf(name), 0);
  const spans: Record<string, Span> = {};
  names.reduce((from, name) => { const to = from + (name === "item" ? rest : widthOf(name)); spans[name] = { from, to }; return to; }, 0);
  const at = (name: string, row: number, tall = 1, wide = 1) => ({ gridArea: `${row} / ${names.indexOf(name) + 1} / span ${tall} / span ${wide}` });
  const ahead = Boolean(chain.ahead), rows = ahead && (pair || one.length + two.length > 0) ? 5 : calibrated && one.length + two.length > 0 ? 7 : 3, last = rows + 3;

  // Что куда повёрнуто: от порта к изделию каждый следующий конец стыкуется с предыдущим.
  // До сеанса сервер не рисует переход, который открыть нельзя (один на два порта), но номер его называет; постоянный переход порта — всегда 3,5 мм розетка – вилка.
  const portOf = (port: 1 | 2): StandPort => { const real = chain.ports[port - 1], card = choice?.options[port], number = card?.number;
    return real.permanent.length || !card || !number ? real : { ...real, permanent: [{ number, name: card.name, article: card.article, serial_number: card.serial_number, grn: card.grn, text: card.text || "3,5 мм розетка – 3,5 мм вилка", nameless: card.article === undefined }] }; };
  const inside = { 1: placeFixed(parseFaces(portOf(1).cables[0]?.text), parseFaces(portOf(1).permanent[0]?.text)), 2: placeFixed(parseFaces(portOf(2).cables[0]?.text), parseFaces(portOf(2).permanent[0]?.text)) };
  const planeFace = (port: 1 | 2) => portOf(port).permanent.length && !off(port) ? inside[port].adapter.outer : inside[port].cable.outer;
  const placedOf = (port: 1 | 2, list: StandRow[]): Placed[] => list.reduce<Placed[]>((done, row) => [...done, placeLink(row.faces, done.length ? done.at(-1)!.outer : planeFace(port), port, row.reversed)], []);
  const placed = { 1: placedOf(1, one), 2: placedOf(2, two) };
  const against = (face: Face | null): Face | null => face && { series: "", male: !face.male, angled: false };
  const reach = (port: 1 | 2) => placed[port].at(-1)?.outer ?? planeFace(port);
  const y = size.draw * 0.46;
  // СИ с известными концами: в паре конец SMA у порта 1, иначе сторона 1 — к порту 1.
  const itemOwn = chain.item?.kind === "instrument" ? chain.item.faces ?? null : null, flipped = Boolean(pair?.partner && itemOwn && isPortSeries(itemOwn[1]) && !isPortSeries(itemOwn[0]));
  const itemFaces: [Face, Face] | null = itemOwn && (flipped ? [itemOwn[1], itemOwn[0]] : itemOwn);
  const mateFaces: [Face | null, Face | null] = pair?.partner?.faces ? isPortSeries(pair.partner.faces[0]) ? [pair.partner.faces[1], pair.partner.faces[0]] : pair.partner.faces
    : pair ? (([foreign, port]) => pair.side === 2 ? [foreign, port] : [port, foreign])([pair.face ? { ...pair.face, male: !pair.face.male } : { series: pair.series, male: false, angled: false }, against(reach(pair.side))]) as [Face | null, Face | null] : [null, null];

  const cells = (name: string, values: ReactNode[], titles: (string | undefined)[] = []) => values.map((value, index) => value === null ? null
    : <div key={`${name}-${index}`} className="c" style={at(name, index + 3)} title={titles[index]}>{value}</div>);
  const ends = (name: string, left: Face | null, right: Face | null) => left?.series && right && left.series === right.series && left.male === right.male && spans[name].to - spans[name].from < 9.5 * size.row
    ? <div key={`${name}-ends`} className="ends same" style={at(name, 1)}><span>{left.series}<br />обе {left.male ? "вилки" : "розетки"}</span></div> : <div key={`${name}-ends`} className="ends" style={at(name, 1)}>{[left, right].map((face, index) => <span key={index}>{face?.series ? <>{face.series}<br />{face.male ? "вилка" : "розетка"}</> : ""}</span>)}</div>;
  const own = (part: StandPart | undefined) => part?.nameless ? [0, 1, 2].map((key) => <span key={key} title="Сервер прислал только номер перехода">—</span>) : part ? [part.article || "—", part.serial_number || "—", <Grn key="g" value={part.grn} />] : [];
  const sideNumbers = (place: Placed, port: 1 | 2): [number, number] | undefined => place.side === null ? undefined : port === 1 ? [place.side, 3 - place.side] : [3 - place.side, place.side];
  const calibratedPart = (port: 1 | 2) => {
    const cable = portOf(port).cables[0], adapter = portOf(port).permanent[0], { cable: c, adapter: a } = inside[port];
    const flip = (place: Placed): [Face | null, Face | null] => port === 1 ? [place.inner, place.outer] : [place.outer, place.inner];
    if (fold === 2) return <div key={`fold${port}`} className="fold" style={at(`adapter${port}`, 2, 2)}>{[cable, adapter].map((part) => part && <b key={part.number}>{part.number}</b>)}</div>;
    return [cable && (fold ? [<div key={`cn${port}`} className="ends fold-number" style={at(`cable${port}`, 1)}><b>{cable.number}</b></div>] : [ends(`cable${port}`, ...flip(c)), cells(`cable${port}`, own(cable))]),
      adapter && [ends(`adapter${port}`, ...flip(a)), cells(`adapter${port}`, own(adapter).map((value, index) => off(port) ? <span key={index} className="taken-off">{value}</span> : value))]];
  };
  const long = Boolean(pair) || one.length > 1 || two.length > 1, wide = !long && columns.link >= 10.5 * size.row;   // помещается ли причина словами и полоска ресурса
  const linkCells = (row: StandRow, name: string, place: Placed) => {
    const words = row.reasons.map((reason) => reason.text).join("; ");
    return [<div key={`${name}-frame`} className="frame" data-state={row.state} data-fault={row.state === "unfit" || undefined} style={at(name, 1, last)} />,
      ends(name, ...(row.port === 1 ? [place.inner, place.outer] : [place.outer, place.inner]) as [Face | null, Face | null]),
      ahead ? cells(name, [row.article || "—", row.serial_number || "—", <Grn key="g" value={row.grn} />, row.facing ? `стороной ${row.facing}` : "—",
        words ? <span className="bad">не годится</span> : row.corrected == null ? "—" : <span className={row.corrected ? undefined : "tone-warn"}>{row.corrected ? "с поправкой" : "без поправки"}</span>],
        [row.article, row.serial_number ?? undefined, row.grn, undefined, words || undefined])
      : cells(name, [row.article || "—", row.serial_number || "—", <Grn key="g" value={row.grn} />,
        row.fMax === null ? "" : <span className={has(row, "frequency") ? "bad" : undefined}>до {formatNumber(row.fMax, { digits: 1 })} ГГц</span>,
        <Resource key="r" row={row} wide={wide} />,
        row.due ? has(row, "control") ? <span className="bad">{((text) => columns.link >= 11.8 * size.row ? text : columns.link >= 9.5 * size.row ? text.replace(/\.\d{4}$/u, "") : `до ${formatDay(row.due!)}`)(row.reasons.find((one) => one.row === "control")!.text)}</span> : `до ${formatDay(row.due)}` : has(row, "control") ? <span className="bad">просрочен</span> : "",
        <span key="s" className={stateWord(row) === "не годится" ? "bad" : (row.state === "kept" || row.state === "unfit") && !row.bare ? undefined : "tone-warn"}>{stateWord(row)}</span>],
      [row.article, row.serial_number ?? undefined, row.grn, undefined, row.warning || row.resourceNote || undefined, words || undefined, words || undefined]),
      can && row.index !== null && <div key={`${name}-act`} className="act" style={at(name, last)}><button type="button" disabled={Boolean(locked)} aria-label={`Изменить ${row.number}`}
        onClick={() => setPick({ port: row.port, index: row.index!, row, replacing: false })}>{row.carried ? "Подтвердить" : long || columns.link < 10.5 * size.row ? "Изменить" : row.state === "unfit" ? "Заменить или снять" : "Снять или заменить"}</button></div>,
      can && row.index === null && chain.views![row.port - 1].rows.length === 1 && <div key={`${name}-act`} className="act" style={at(name, last)}><button type="button" disabled={Boolean(locked)} aria-label={`Другой вместо ${row.number}`}
        onClick={() => setPick({ port: row.port, index: 0, row, replacing: true })}>Другой</button></div>];
  };
  const add = (port: 1 | 2) => { const view = chain.views?.[port - 1];
    if (ahead && !can && chain.wanted.includes(port)) return <span className="need">{rest > 14.2 * size.row ? `нужен переход на порт ${port}` : "нужен переход"}</span>;
    return can && view && !(ahead && !chain.wanted.includes(port)) && !(chain.onePort && port === 2) && view.links.length < 3 && (ahead || !view.rows.some((row) => row.index === null)) ? <button type="button" className="add" data-wanted={chain.wanted.includes(port) || undefined} disabled={Boolean(locked)} aria-label={`Поставить переход на порт ${port}`}
      onClick={() => setPick({ port, index: view.links.length, row: null, replacing: false })}>{rest > (named ? 14.2 : 12.1) * size.row ? named ? `+ На порт ${port}` : "+ Переход" : "+"}</button> : <span />; };

  const lines = [...chain.warnings, ...(chain.views ?? []).flatMap((view) => [
    ...(view.line ? [`Порт ${view.port}. ${view.line.charAt(0).toUpperCase()}${view.line.slice(1)}`] : []),
    // Причину, которой нет ни в строке сервера, ни в данных перехода, экран говорит отдельно.
    ...view.rows.flatMap((row) => row.reasons.filter((reason) => (reason.row === "other" || reason.row === "frequency") && !view.line.includes(reason.text) && !chain.block?.cause.includes(reason.text)).map((reason) => `${row.number} на порту ${row.port}: ${reason.text}`)),
    ...view.rows.filter((row) => row.warning).map((row) => `${row.number} на порту ${row.port}: ${row.warning}`)])];
  const item = chain.item;
  const roomy = rest > 140 * size.row / 13 + size.nut * 0.6 + 6;   // обе стороны изделия в одну строку
  const marks: [string, string] = item?.kind === "instrument" ? flipped ? ["2", "1"] : ["1", "2"] : ["А", "Б"];

  return <section className="vb-stand" aria-label={ahead ? "Схема замера" : "Стенд"} data-ahead={ahead || undefined}>
    {notice && <p className="error-banner" role="alert">{notice}</p>}
    {problem && <p className="vb-lines" role="status"><span>{problem}. <a href={REGISTRY_HREF} target="_blank" rel="noreferrer">Открыть реестр СИ</a></span></p>}
    <div className="vb-scroll"><div ref={box} className="vb-scheme" role="group" aria-label={ahead ? "Цепочка замера" : "Цепочка подключения"} data-stage={chain.stage} data-fold={fold} data-one={chain.onePort || undefined}
      style={{ gridTemplateColumns: names.map((name) => name === "item" ? "minmax(0, 1fr)" : `${n(widthOf(name))}px`).join(" "), minWidth: size.width ? n(columns.needs) : undefined, ["--rows" as string]: rows }}>
      {known && ([1, 2] as const).map((port) => <div key={`z${port}`} className="zone" data-port={port} style={at(zoneOf(port).from, 1, last, zoneOf(port).wide)} />)}
      {known && calibrated && fold < 2 && ([1, 2] as const).map((port) => { const { from, wide: span } = zoneOf(port), tall = rows >= 5;
        return <div key={`i${port}`} className="inside" data-port={port} style={at(from, tall ? rows + 1 : last, tall ? 2 : 1, span)}><span>{chain.onePort && port === 2 ? "порт 2 свободен" : "внутри калибровки"}</span>{(!bare(port) || columns.cable > 142 * size.row / 13) && <span>плоскость калибровки</span>}</div>; })}
      {/* Узкая схема: две подписи легли бы друг на друга — одна на обе плоскости. */}
      {!calibrated && known && !off(1) && !off(2) && rest < 22.5 * size.row ? <div className="lab soft both" style={at("item", 5)}>плоскости калибровки</div>
        : !calibrated && known && ([1, 2] as const).filter((port) => !off(port)).map((port) => <div key={`s${port}`} className="lab soft" data-port={port} style={at("item", 5)}>плоскость калибровки</div>)}
      {(ahead ? AHEAD : LABELS).slice(0, rows).map((text, index) => <div key={text} className="lab" style={at("label", index + 3)}>{text}</div>)}
      {known && ([1, 2] as const).map((port) => <i key={`p${port}`} className="plane" data-soft={!calibrated || undefined} title="плоскость калибровки" style={off(port) ? { ...at(`adapter${port}`, 1, last), justifySelf: port === 1 ? "start" : "end" } : at(`plane${port}`, 1, last)} />)}
      {choice && <div className="lab choice-label" style={at("label", last)}>Переход</div>}
      <svg className="drawing" style={{ gridArea: "2 / 1 / span 1 / -1" }} viewBox={`0 0 ${n(width)} ${size.draw}`} aria-hidden="true">
        <line className="axis" x1={spans.label.to} x2={spans.end.from} y1={y} y2={y} />
        {([1, 2] as const).map((port) => { const x = port === 1 ? spans.label.to : spans.end.from, d = port === 1 ? 1 as const : -1 as const, w = size.nut * 1.78, from = port === 1 ? x - size.nut * 0.47 - w : x + size.nut * 0.47, m = from + w / 2;
          const high = size.nut * 1.85, r = 5, a = port === 1 ? from : from + w, b = port === 1 ? from + w : from;   // скруглены только наружные углы
          return <g key={port} className="part vna" data-port={port}><Connector x={x} y={y} d={d} face={{ series: "N", male: false, angled: false }} size={size.nut} />
            <path className="case" d={`M${n(b)} ${n(y - high / 2)}H${n(a + d * r)}Q${n(a)} ${n(y - high / 2)} ${n(a)} ${n(y - high / 2 + r)}V${n(y + high / 2 - r)}Q${n(a)} ${n(y + high / 2)} ${n(a + d * r)} ${n(y + high / 2)}H${n(b)}Z`} />
            <text className="cap" x={n(m)} y={n(y - Math.max(7.5, size.nut * 0.28))}>порт</text><text x={n(m)} y={n(y + Math.max(6.5, size.nut * 0.22))}>{port}</text></g>; })}
        {fold < 2 && ([1, 2] as const).map((port) => { const cable = portOf(port).cables[0], adapter = portOf(port).permanent[0], { cable: c, adapter: a } = inside[port];
          const pair = (place: Placed): [Face | null, Face | null] => port === 1 ? [place.inner, place.outer] : [place.outer, place.inner];
          return <g key={port} data-port={port}>{cable && <Cable span={spans[`cable${port}`]} y={y} left={pair(c)[0]} right={pair(c)[1]} number={cable.number} size={size.nut} />}
            {adapter && <g className={off(port) ? "taken-off" : undefined}><Adapter span={spans[`adapter${port}`]} y={y} left={pair(a)[0]} right={pair(a)[1]} number={adapter.number} size={size.nut} /></g>}</g>; })}
        {one.map((row, index) => <Adapter key={row.key} span={spans[`a${index}`]} y={y} left={placed[1][index].inner} right={placed[1][index].outer} number={row.number} sides={sideNumbers(placed[1][index], 1)} size={size.nut} state={row.state} />)}
        {two.map((row, index) => <Adapter key={row.key} span={spans[`b${index}`]} y={y} left={placed[2][index].outer} right={placed[2][index].inner} number={row.number} sides={sideNumbers(placed[2][index], 2)} size={size.nut} state={row.state} />)}
        {item && calibrated && <Item span={spans.item} y={y} left={itemFaces?.[0] ?? against(reach(1))} right={itemFaces?.[1] ?? against(reach(2))} marks={marks} number={item.number} size={size.nut} solid={item.kind === "instrument"} />}
        {pair && <Adapter span={spans.mate} y={y} left={mateFaces[0]} right={mateFaces[1]} number={pair.partner?.number ?? "?"} size={size.nut} state={pair.partner ? pair.fault ? "unfit" : "kept" : "empty"} />}
        {calibrated && item && chain.wanted.filter((port) => !(pair && !pair.partner && pair.side === port)).map((port) => { const edge = port === 1 ? spans[pair?.side === 1 ? "mate" : "item"].from : spans[pair?.side === 2 ? "mate" : "item"].to;
          const x = edge + (port === 1 ? -1 : 1) * ((port === 1 ? one : two).length ? 0 : size.nut * 0.5), q = size.nut * 0.17;   // место, где концы не свинчиваются
          return <g key={`x${port}`} className="clash"><circle cx={n(x)} cy={n(y)} r={n(size.nut * 0.42)} /><path d={`M${n(x - q)} ${n(y - q)}l${n(2 * q)} ${n(2 * q)}m0 ${n(-2 * q)}l${n(-2 * q)} ${n(2 * q)}`} /></g>; })}
        {(!calibrated || !item) && (() => { const m = (spans.item.from + spans.item.to) / 2, w = size.nut * 6.4, x1 = m - w / 2 + depth(against(planeFace(1))) * size.nut, x2 = m + w / 2 - depth(against(planeFace(2))) * size.nut;
          return <g className="part ghost">{!calibrated && <><Connector x={m - w / 2} y={y} d={-1} face={against(planeFace(1))} size={size.nut} /><Connector x={m + w / 2} y={y} d={1} face={against(planeFace(2))} size={size.nut} /></>}
            <rect className="body" x={n(x1)} y={n(y - size.nut * 0.85)} width={n(x2 - x1)} height={n(size.nut * 1.7)} rx="4" /><text x={n(m)} y={n(y)}>{calibrated ? "Изделие или СИ" : "АКМ"}</text></g>; })()}
      </svg>
      {([1, 2] as const).map(calibratedPart)}
      {one.map((row, index) => linkCells(row, `a${index}`, placed[1][index]))}{two.map((row, index) => linkCells(row, `b${index}`, placed[2][index]))}
      {item && calibrated ? <>{itemFaces ? ends("item", itemFaces[0], itemFaces[1]) : roomy && <div className="ends" style={at("item", 1)}><span>сторона {marks[0]}</span><span>сторона {marks[1]}</span></div>}
        <h3 className="visually-hidden-text">{item.title}</h3>
        {item.kind === "instrument" ? <div className="c" style={at("item", 3)}>{item.article || (item.known ? "—" : "")}</div>
          : roomy ? <div className="c pair" style={at("item", 3)}>{item.ends.map((article, index) => <span key={index}>{article}</span>)}</div>
            : item.ends.map((article, index) => article && <div key={index} className="c" style={at("item", 3 + index)} title={`сторона ${marks[index]}: ${article}`}>{article}</div>)}
        {item.kind === "instrument" && [<div key="s" className="c" style={at("item", 4)}>{item.serial_number || (item.known ? "—" : "")}</div>, <div key="g" className="c" style={at("item", 5)}>{item.known ? <Grn value={item.grn} /> : item.grn || ""}</div>]}</>
        : calibrated ? <div className="c middle" style={at("item", 3, 2)}>ещё не выбрано</div> : <div className="ends middle" style={at("item", 1)}><span>{acm ? `${acm}, ` : ""}к обоим портам</span></div>}
      {pair && (pair.partner ? [<div key="mf" className="frame" data-state={pair.fault || pair.open ? "unfit" : "kept"} data-fault={pair.fault || pair.open || undefined} style={at("mate", 1, last)} />, ends("mate", mateFaces[0], mateFaces[1]),
        cells("mate", [pair.partner.article || "—", pair.partner.serial_number || "—", <Grn key="g" value={pair.partner.grn} />, ...(ahead ? [] : mateFacts(pair.partner))]),
        <div key="mw" className={`c mate-word${pair.fault || pair.open ? " bad" : ""}`} style={at("mate", ahead ? 7 : 9)} title={pair.fault || pair.open || undefined}>{pair.fault ? "не годится" : pair.open ? "не стыкуется" : "в паре"}</div>]
        : [<div key="mf" className="frame" data-state={pair.gap ? "wanted" : "spare"} style={at("mate", 1, last)} />,
          <MateText key={`mw-${pair.refused}-${pair.choices.length}-${Math.round(columns.link)}-${size.row}`} pair={pair} ahead={ahead && !editable} style={at("mate", 3, !ahead ? 7 : editable ? 5 : 6)} />])}
      {pair && editable && onPair && (pair.partner || pair.choices.length > 0) && <div className="act" style={at("mate", last)}><button type="button" disabled={Boolean(locked)} aria-label={pair.partner ? `Изменить пару ${pair.partner.number}` : "Выбрать парный переход на схеме"} onClick={() => onPairOpen?.(true)}>{pair.partner ? "Изменить" : "Выбрать"}</button></div>}
      {calibrated && <div className="adds" style={at("item", last)}>{add(1)}{add(2)}</div>}
      {choice && ([1, 2] as const).map((port) => { const one = choice.options[port], { from, wide: columns } = zoneOf(port);
        return one && <div key={`ch${port}`} className="seg-tabs choice" data-port={port} role="group" aria-label={`Калибровка порта ${port}: переход${one.number ? ` ${one.number}` : ""}`} style={at(from, last, 1, columns)}>
          {([["на кабеле", false, one.with], ["снят", true, one.without]] as const).map(([text, value, option]) => <button key={text} type="button" className={choice.off[port] === value ? "on" : ""} aria-pressed={choice.off[port] === value}
            disabled={choice.locked || !editable || Boolean(locked) || !option.ok} title={option.reason ?? undefined} onClick={() => { if (choice.off[port] !== value) onAdapter?.(port, value); }}>{text}</button>)}</div>; })}
      {(choice?.note || cables && !calibrated) && <div className="choice-note" style={at("item", last)}>{choice?.note && <p>{choice.note}</p>}
        {cables && !calibrated && <><p className={cables.notice ? "tone-warn" : "cap"}>{cables.notice || cables.source}</p>{cables.open && <div className="choice-acts"><button type="button" className="secondary" disabled={Boolean(locked)} onClick={cables.open}>Поменять кабели местами…</button>
          {cables.notice && <button type="button" className="secondary" disabled={Boolean(locked)} onClick={cables.confirm}>Всё верно</button>}</div>}</>}</div>}
      {known && fold > 0 && ([1, 2] as const).map((port) => <div key={`more${port}`} className="act" data-side={port} style={at(zoneOf(port).from, last, 1, zoneOf(port).wide)}><button type="button" aria-label={`Данные кабеля и постоянного перехода порта ${port}`} onClick={() => setParts(true)}>Данные</button></div>)}
    </div></div>
    {note && <p className="vb-locked tone-warn" role="status">{note}</p>}
    {lines.length > 0 && <div className="vb-lines">{lines.map((text) => <p key={text}>{text}</p>)}</div>}
    {/* «Идёт замер» уже сказано на лампе: вторая строка только сдвигала бы график. */}
    {locked && locked !== "Идёт замер" && can && <p className="vb-locked" role="status">{locked}</p>}
    {pair && pairOpen && onPair && <PairWindow pair={pair} number={chain.item?.number ?? ""} locked={locked} pick={onPair} close={() => onPairOpen?.(false)} />}
    {pick && chain.views && <LinkWindow chain={chain} pick={pick} view={chain.views[pick.port - 1]} locked={locked} declare={declare} find={find} close={() => setPick(null)} />}
    {parts && <PageWindow label="Внутри калибровки" size="l" close={() => setParts(false)}><div className="panel vna-window"><div className="vna-window-head"><h2>Внутри калибровки</h2><button type="button" className="secondary" onClick={() => setParts(false)} aria-label="Закрыть">×</button></div>
      <div className="vb-list"><table><thead><tr>{["Порт", "Номер", "Что это", "Артикул", "Зав. №", "ГРН"].map((text) => <th key={text} scope="col">{text}</th>)}</tr></thead>
        <tbody>{chain.ports.flatMap((port) => [...port.cables, ...port.permanent].map((part) => <tr key={`${port.port}${part.number}`}><td>{port.port}</td><td><b>{part.number}</b></td><td>{part.text}</td><td>{part.article || "—"}</td><td>{part.serial_number || "—"}</td><td><Grn value={part.grn} /></td></tr>))}</tbody></table></div></div></PageWindow>}
  </section>;
}

/** Окно перехода: подтвердить, снять, развернуть, заменить; или что поставить на пустое место. Каждое действие — одна запись всего
 *  порта; отказ сервера стоит здесь же, окно закрывает только принятая запись. */
function LinkWindow({ chain, pick, view, locked, declare, find, close }: {
  chain: StandChain; pick: Pick; view: StandPortView; locked: string; close: () => void;
  declare?: (port: 1 | 2, links: VnaStandLinkInput[], open: () => boolean) => Promise<StandRefusal | null>; find?: (query: string) => Promise<{ id: string } | string>;
}) {
  const [query, setQuery] = useState("");
  const [refusal, setRefusal] = useState("");
  const [working, setWorking] = useState(false);
  const pending = useRef(false), open = useRef(true);
  useEffect(() => { open.current = true; return () => { open.current = false; }; }, []);
  const { port, index, row, replacing } = pick;
  // Стенд за это время изменился — окно говорит о переходе, которого на этом месте уже нет: действий у него нет.
  const gone = Boolean(row && row.index !== null && view.links[index]?.instrument_id !== row.id);
  const off = Boolean(locked) || working || gone;
  async function run(task: () => Promise<StandRefusal | null>) {
    if (pending.current) return;
    pending.current = true; setWorking(true); setRefusal("");
    try {
      const refused = await task();
      if (!refused) { close(); return; }
      setRefusal(refused.problems.length ? [...new Set(refused.problems.map((one) => one.text))].join("; ") : refused.text);
    } finally { pending.current = false; setWorking(false); }
  }
  const send = (links: VnaStandLinkInput[]) => void run(async () => await declare?.(port, links, () => open.current) ?? null);
  const placed = (link: VnaStandLinkInput): VnaStandLinkInput[] => replacing ? [link] : row ? view.links.map((one, at) => at === index ? link : one) : [...view.links, link];
  const byNumber = (event: FormEvent) => {
    event.preventDefault();
    const text = query.trim();
    if (!text || off || !find) return;
    void run(async () => {
      const found = await find(text);
      return typeof found === "string" ? { text: found, problems: [], stale: false } : await declare?.(port, placed({ instrument_id: found.id, source: "scan" }), () => open.current) ?? null;
    });
  };
  const list = chain.candidates(port, index, replacing);
  const notes = Boolean(list?.some((one) => one.note));
  const title = row ? `${row.number} на порту ${port}` : `Переход на порт ${port}`;
  const carried = view.rows.filter((one) => one.carried);
  // Сторону подходящего перехода называет сервер — той он и встанет; не назвал — не отправляем.
  const put = (one: StandCandidate) => send(placed(withSide({ instrument_id: one.id, source: "picked" as const }, one.reversed)));
  return <PageWindow label={title} size="l" close={close} initialFocus='input[name="vna-stand-number"]'><div className="panel vna-window vb-window">
    <div className="vna-window-head"><h2>{title}</h2><button type="button" className="secondary" onClick={close} aria-label="Закрыть">×</button></div>
    {row && <p className="vb-window-what">{[row.name, row.series, row.reasons.map((one) => one.text).join("; ")].filter(Boolean).join(". ")}</p>}
    {refusal && <p className="error-banner" role="alert">{refusal}</p>}
    {row && row.index !== null && <div className="vb-window-acts">
      {row.carried && <button type="button" className="primary" disabled={off} onClick={() => send(view.links)}>{carried.length > 1 ? `Подтвердить все ${carried.length}: ${carried.map((one) => one.number).join(", ")}` : `Подтвердить ${row.number}`}</button>}
      <button type="button" className="secondary" disabled={off} onClick={() => send(view.links.filter((_, at) => at !== index))}>Снять {row.number}</button>
      {(row.turnable ?? (turnable(row.faces) || row.sideOpen)) && <button type="button" className="secondary" disabled={off} onClick={() => send(view.links.map((link, at) => at === index ? { ...link, reversed: !(link.reversed ?? row.reversed) } : link))}>Развернуть</button>}
    </div>}
    <h3>{row ? `Поставить вместо ${row.number}` : "Что поставить"}</h3>
    <form className="vb-window-find" aria-label={title} onSubmit={byNumber}>
      <input name="vna-stand-number" aria-label="Скан или номер перехода" value={query} autoComplete="off" spellCheck={false} placeholder="Скан или номер: СИ.008…" onChange={(event) => setQuery(event.target.value)} />
      <button type="submit" className="secondary" disabled={off || !query.trim()}>Поставить</button></form>
    {list ? <div className="vb-list"><table aria-label="Подходят на это место"><thead><tr>{["Номер", "Название", "Артикул", "Зав. №", "ГРН", "Разъёмы", ...(notes ? ["Поправка"] : [])].map((text) => <th key={text} scope="col">{text}</th>)}
      <th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
      <tbody>{list.map((one) => <tr key={one.id}><td><b>{one.number}</b></td><td>{one.name || "—"}</td><td>{one.article || "—"}</td><td>{one.serial_number || "—"}</td><td>{one.grn || "—"}</td><td>{one.text}</td>{notes && <td>{one.note}</td>}
        <td>{one.standing ? <span className="machine-muted">{one.standing}</span> : <button type="button" className="secondary" disabled={off} aria-label={`Поставить ${one.number}`} onClick={() => put(one)}>Поставить</button>}</td></tr>)}</tbody></table></div>
      : <p className="machine-muted">{chain.item ? "Списка подходящих для этого места нет: введите или отсканируйте номер." : "Список подходящих появится, когда выбрано изделие. Сейчас введите или отсканируйте номер."}</p>}
  </div></PageWindow>;
}

const NOT_SENT = "Сервер эти данные о парном переходе не прислал";
/** Частота, ресурс и контроль парного перехода; сервер не прислал — прочерк с причиной, а не пустое место. */
const mateFacts = (one: StandMate): ReactNode[] => {
  const none = (key: string) => <span key={key} className="cap" title={NOT_SENT}>—</span>, unset = (key: string) => <span key={key} className="cap">не задан</span>;
  return [one.fMax === undefined ? none("f") : one.fMax === null ? <span key="f" className="cap">не задана</span> : `до ${formatNumber(one.fMax, { digits: 1 })} ГГц`,
    one.limit === undefined ? none("r") : one.limit === null ? unset("r") : <span key="r" className={(one.used ?? 0) >= one.limit ? "bad" : undefined}>{formatNumber(one.used ?? 0, { digits: 0 })} из {formatNumber(one.limit, { digits: 0 })}</span>,
    one.due === undefined ? none("d") : one.due === null ? unset("d") : `до ${formatDay(one.due)}`];
};

/** Слова на месте пары. Обрезанного текста не бывает: не помещается отказ целиком — номера подходящих, не помещаются и они — только
 *  «выберите». Полная причина всегда на пульте. */
function MateText({ pair, ahead, style }: { pair: StandPair; ahead: boolean; style: React.CSSProperties }) {
  const fit = pair.choices.length ? `подойдут ${pair.choices.slice(0, 3).map((entry) => entry.number).join(", ")}${pair.choices.length > 3 ? ` и ещё ${pair.choices.length - 3}` : ""}` : "в реестре подходящего нет";
  const words = [...(pair.refused && !ahead ? [pair.refused] : []), fit, ""];
  const box = useRef<HTMLDivElement>(null), [step, setStep] = useState(0);
  useLayoutEffect(() => { const node = box.current; if (node && step < words.length - 1 && node.scrollHeight > node.clientHeight + 1) setStep(step + 1); }, [step, words.length]);
  return <div ref={box} className="mate-text" style={style} title={pair.text || undefined}><b>{ahead ? "Парный переход — выбирается в сеансе, после калибровки" : pair.gap ? "Парный переход — выберите" : "Парный переход — если мерить в паре"}</b>{words[step] && <span>{words[step]}</span>}</div>;
}

/** Парный переход: что подходит по реестру; выбор сразу меняет план, прибор ничего не делает. */
function PairWindow({ pair, number, locked, pick, close }: { pair: StandPair; number: string; locked: string; pick: (id: string | null) => void; close: () => void }) {
  const facts = pair.choices.some((one) => one.fMax !== undefined || one.limit !== undefined || one.due !== undefined);
  const title = `Парный переход для ${number}`, choose = (id: string | null) => { pick(id); close(); };
  const reach = pair.choices.some((one) => one.direct !== null), said = pair.text || [pair.open, pair.other].filter(Boolean).join(". ");
  return <PageWindow label={title} size="l" close={close}><div className="panel vna-window vb-window">
    <div className="vna-window-head"><h2>{title}</h2><button type="button" className="secondary" onClick={close} aria-label="Закрыть">×</button></div>
    {(pair.fault || said) && <p className={pair.fault ? "error-banner" : "vb-window-what"} role={pair.fault ? "alert" : undefined}>{pair.fault || said}</p>}
    {!said && !pair.fault && <p className="vb-window-what">Два перехода свинчивают по {pair.series} и меряют вместе, потом замер делят на каждый.</p>}
    {pair.partner && <div className="vb-window-acts"><button type="button" className="secondary" disabled={Boolean(locked)} onClick={() => choose(null)}>Убрать {pair.partner.number}</button></div>}
    <div className="vb-list"><table aria-label="Подходят в пару"><thead><tr>{["Номер", "Название", "Артикул", "Зав. №", "ГРН", "Разъёмы", ...(reach ? ["На порт 2"] : []), ...(facts ? ["Частота", "Ресурс", "Контроль"] : [])].map((text) => <th key={text} scope="col">{text}</th>)}<th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
      <tbody>{pair.choices.map((one) => <tr key={one.id}><td><b>{one.number}</b></td><td>{one.name || "—"}</td><td>{one.article || "—"}</td><td>{one.serial_number || "—"}</td><td>{one.grn || "—"}</td><td>{one.text}</td>{reach && <td>{one.direct === null ? "—" : one.direct ? "встаёт сразу" : <span className="tone-warn">нужен ещё переход</span>}</td>}{facts && mateFacts(one).map((value, index) => <td key={index}>{value}</td>)}
        <td>{one.id === pair.partner?.id ? <span className="machine-muted">в паре</span> : <button type="button" className="secondary" disabled={Boolean(locked)} aria-label={`Взять в пару ${one.number}`} onClick={() => choose(one.id)}>Взять в пару</button>}</td></tr>)}</tbody></table></div>
  </div></PageWindow>;
}
