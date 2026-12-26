import type { ProductionInstrument } from "./api";
import { formatDayMonth, formatNumber } from "./format";
import { formatServerClock, serverDay, viewerDay } from "./serverTime";
import { type Face, isPortSeries, mates, parseFace, parseFaces, placeFixed, placeLink, planeOf, reversedOf, sideOpen } from "./vnaStandDraw";
import { verdictBig } from "./vswrLegacyBorder";
import {
  fixtureChain, withSide, refusalText,
  type VnaBenchCablePart, type VnaBenchFixtureChoice, type VnaBenchIdent, type VnaBenchItem, type VnaBenchPlan, type VnaPlanParts,
  type VnaBenchSession, type VnaBenchState, type VnaItemPort, type VnaPortAdapterChoice, type VnaBenchTarget, type VnaStandLink, type VnaStandLinkInput,
} from "./vnaBenchApi";
import { lostSweep, type BenchAction } from "./vnaBenchWorkflow";
import { parseServerTime } from "./serverTime";

/* Модель окна «Стенд» (VNA-T1): что нарисовано на схеме и что пишет строка состояния. Только данные, без вёрстки —
   сервер остаётся хозяином команд и вердиктов, здесь выводится лишь то, что оператор видит. */

/** Звено или блок стенда: номер, артикул, зав. №, ГРН и настоящая серия («3,5 мм розетка», не ключ стыковки). */
export interface StandPart extends VnaBenchIdent { number: string; text: string; name?: string;
  /** Известен только номер: артикула, зав. № и ГРН сервер не прислал. */
  nameless?: boolean }

/** Состояние звена стенда: стоит и берётся в замер · «из прошлого раза» (не подтверждено) · не годится · стоит, но в замер
 *  не берётся · программа предлагает поставить. */
export type StandRowState = "kept" | "carried" | "unfit" | "unused" | "proposed";
export const STAND_TAG: Record<StandRowState, string> = { kept: "стоит", carried: "из прошлого раза", unfit: "не годится",
  unused: "в замер не берётся", proposed: "поставьте" };

/** Почему переход не годится: в какой строке его данных это видно (`other` — строки нет) и слова сервера. */
export interface StandReason { row: "frequency" | "resource" | "control" | "other"; text: string;
  /** Причина — файл снятия: при замере без поправки она не мешает. */
  file?: boolean }

/** Одно звено порта — всё, что о нём показывает экран, без привязки к раскладке. `index` — место среди объявленных; null — звено ещё только предложено. */
export interface StandRow extends VnaBenchIdent {
  key: string; id: string; port: 1 | 2; index: number | null; number: string; name: string; state: StandRowState;
  /** Почему не годится — по одной причине; пусто — годен. */
  reasons: StandReason[];
  /** Концы словами реестра и разобранные (сторона 1, сторона 2); не читаются — null. */
  series: string; faces: [Face, Face] | null;
  /** Как объявлена сторона; неизвестно (звено только предложено) — undefined. */
  reversed?: boolean | null;
  /** Сторону решает оператор: стыковка её не определяет. */
  sideOpen?: boolean;
  /** Встаёт любым концом — слово сервера; нет ключа — сервер старый, судим по концам. */
  turnable?: boolean;
  /** План до калибровки: какой стороной к порту и вносится ли поправка; null — сервер не сказал. */
  facing?: 1 | 2 | null; corrected?: boolean | null;
  /** «с 14:12», прежний день — «с 20.12»; у предложенного — "". */
  since: string;
  /** Звено ждёт подтверждения «из прошлого раза» (может быть и негодным — тогда `state` = unfit). */
  carried: boolean;
  /** Стоит, а плану выбранного изделия не нужно: до замера снять. */
  extra: boolean;
  /** Цепочка замера сама говорит: мерить через него без поправки. */
  bare?: boolean;
  fMax: number | null; used: number | null; limit: number | null; due: string | null;
  /** Ресурс на исходе: предупреждение плана словами сервера без своего номера; "" — нет. */
  warning: string;
  /** Предел ресурса в карточке не задан — тихо, словами сервера; "" — задан или план об этом не говорит. */
  resourceNote: string;
}
export interface StandPortView {
  port: 1 | 2;
  /** Строка сервера: почему стенд не ведёт замер. */
  line: string;
  rows: StandRow[];
  /** Объявленные звенья порта — основа тела следующей записи. */
  links: VnaStandLinkInput[];
  /** Цепочка программы для этого порта, когда на порту стоит не она; null — менять нечего. */
  proposal: VnaStandLinkInput[] | null;
  /** Стоит не то, что выбрали до сеанса. */
  contested?: boolean;
}
/** Чем сервер предлагает занять место на порту. */
export interface StandCandidate extends VnaBenchIdent { id: string; number: string; name: string; text: string; note: string; reversed: boolean | null;
  /** Уже стоит: на этом месте или на другом порту / месте. */
  standing: string }
export interface StandPort { port: 1 | 2; cables: StandPart[]; permanent: StandPart[] }
export interface StandItem extends VnaBenchIdent { title: string; kind: "instrument" | "assembly" | "adhoc";
  /** План до сеанса, карточка СИ прочитана: пустые поля — «не задано», а не «ещё не пришли». */
  known?: boolean;
  /** Артикулы разъёмов сторон А и Б (или 1 и 2 у СИ); неизвестен — "". */
  ends: [string, string] ; number?: string; /** Концы СИ: сторона 1, сторона 2. */ faces?: [Face, Face] | null }
export interface StandChain {
  source: "session" | "card" | "none";
  /** Сеанса нет · калибровки нет (на портах АКМ, снимаемых переходов в тракте нет) · калибровка действует. */
  /** Парный переход СИ с концом чужой серии; null — не нужен. */
  pair: StandPair | null;
  /** Порты, на которых стороне СИ не хватает перехода (сказал сервер). */
  wanted: (1 | 2)[];
  /** Разъём в карточке не указан — слова сервера; замеру не мешает. */
  warnings: string[];
  stage: "closed" | "uncalibrated" | "calibrated";
  /** Схема замера, который ещё впереди: стенд не объявлен, на портах — план. */
  ahead?: boolean;
  /** Стенд собран на один порт: порт 2 свободен. */
  onePort: boolean;
  ports: [StandPort, StandPort];
  /** Что нарисовано на портах: стоящее, а если сервер о стоящем не говорит — цепочка плана. */
  drawn: { 1: StandRow[]; 2: StandRow[] };
  item: StandItem | null;
  /** Что стоит на портах (таблица под схемой); null — сеанса нет или сервер о стенде не говорит. */
  views: StandPortView[] | null;
  /** Чем сервер предлагает занять место `index` порта (`replacing` — вместо предложенного звена); null — списка нет. */
  candidates: (port: 1 | 2, index: number, replacing?: boolean) => StandCandidate[] | null;
  /** Что мешает замеру на самой схеме: звено с причиной или незаполненное место; null — ничего. */
  block: StandBlock | null;
}

/** Отказ плана, привязанный к схеме. `incomplete` — на порту не хватает перехода (жёлтое: место ещё не заполнено);
 *  `block` — настоящая помеха (красное): звенья `faults` не годятся (у каждого — своя причина) или (без звеньев) причина у кнопки. */
export interface StandFault { key: string; number: string; side: "left" | "right"; cause: string }
export interface StandBlock { kind: "incomplete" | "block"; cause: string; faults?: StandFault[]; side?: "left" | "right";
  /** Части отказа, которые не назвали ни одно звено схемы: их говорит строка у кнопки. */
  rest?: string }

/** Ссылка на реестр СИ — где смотреть карточки переходов. */
export const REGISTRY_HREF = "?section=references&tab=ob_measuring";

const escapeRe = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** «Переход СИ.027 годен только до 4 ГГц» у самого СИ.027 → «годен только до 4 ГГц»: свой номер звено не повторяет. */
const withoutNumber = (text: string, number: string): string => !number ? text
  : text.replace(new RegExp(`^(?:Переход\\s+|Оснастка\\s+)?${escapeRe(number)}\\s*[:—-]?\\s*`, "u"), "").trim() || text;

/** Отказ плана → место на схеме. Сервер называет звено номером («Переход СИ.027 годен только до 4 ГГц…»), несколько звеньев —
 *  через «; » (`adapter_uncharacterized`): каждое названное звено красное со своей частью причины, без повтора своего номера.
 *  «no_adapter» — место ещё не заполнено. */
export function standBlock(plan: VnaPlanParts | null, left: StandRow[], right: StandRow[]): StandBlock | null {
  const refusal = plan?.refusal;
  if (!refusal || refusal.code === "other_calibration") return null;
  const cause = refusalText(refusal);
  const named = refusal.problems?.filter((one) => one.text) ?? [];
  if (refusal.code === "no_adapter") {
    const ports = [...new Set(named.map((one) => one.port).filter((port) => port === 1 || port === 2))];
    const side = ports.length === 1 ? ports[0] === 1 ? "left" : "right"
      : !left.length && right.length ? "left" : !right.length && left.length ? "right" : undefined;
    return { kind: "incomplete", cause, ...(side ? { side } : {}) };
  }
  const links = [...left, ...right].filter((entry) => entry.number);
  const faults: StandFault[] = [];
  const rest: string[] = [];
  // Сервер называет переход и порт каждой причины сам; старый ответ — причины одной строкой через «; ».
  const reasons = named.length ? named.map((one) => ({ part: one.text.trim(), id: one.instrument_id, port: one.port }))
    : cause.split(/;\s+/).map((text) => ({ part: text.trim(), id: null, port: null })).filter((one) => one.part);
  for (const { part, id, port } of reasons) {
    const link = id ? links.find((entry) => entry.id === id && (port === null || port === entry.port)) ?? links.find((entry) => entry.id === id)
      : named.length ? undefined : links.find((entry) => new RegExp(`(^|[^\\p{L}\\d.])${escapeRe(entry.number)}(?![\\d])`, "u").test(part));
    if (!link) { rest.push(part); continue; }
    const own = withoutNumber(part, link.number);
    const known = faults.find((fault) => fault.key === link.key);
    if (known) known.cause = `${known.cause}; ${own}`;
    else faults.push({ key: link.key, number: link.number, side: link.port === 1 ? "left" : "right", cause: own });
  }
  if (!faults.length) return { kind: "block", cause };
  return { kind: "block", cause, faults, ...(rest.length ? { rest: rest.join("; ") } : {}) };
}

/** Артикул, зав. № и ГРН одной строкой: «зав. № N8B139 · ГРН FRX.26.000123»; пустое не показывается. */
export const identText = (ident: VnaBenchIdent | null | undefined): string => [
  ident?.serial_number ? `зав. № ${ident.serial_number}` : "", ident?.grn ? `ГРН ${ident.grn}` : ""].filter(Boolean).join(" · ");

const part = (value: VnaBenchCablePart | null | undefined): StandPart | null => value ? {
  number: value.number ?? "", text: value.text || value.name || "", name: value.name, article: value.article, serial_number: value.serial_number,
  grn: value.grn } : null;

const emptyPort = (port: 1 | 2): StandPort => ({ port, cables: [], permanent: [] });

/** Кабели и постоянные переходы портов: из открытого сеанса, без сеанса — из скелета `state.stand` (по карточке ВАЦ). */
export function standPorts(state: VnaBenchState | null | undefined, session: VnaBenchSession | null): { source: StandChain["source"]; ports: [StandPort, StandPort] } {
  const ports: [StandPort, StandPort] = [emptyPort(1), emptyPort(2)];
  const fromSession = session?.cables ?? [];
  if (fromSession.length) {
    for (const entry of fromSession) {
      const target = ports[entry.port === 2 ? 1 : 0];
      const cable = part(entry.cable), adapter = part(entry.adapter);
      if (cable) target.cables.push(cable);
      if (adapter) target.permanent.push(adapter);
    }
    return { source: "session", ports };
  }
  const stand = state?.stand;
  if (!stand?.ports?.length) return { source: "none", ports };
  for (const entry of stand.ports) {
    const target = ports[entry.port === 2 ? 1 : 0];
    target.cables.push(...(entry.cables ?? []).map(part).filter((value): value is StandPart => value !== null));
    target.permanent.push(...(entry.permanent ?? []).map(part).filter((value): value is StandPart => value !== null));
  }
  return { source: session ? "session" : stand.source, ports };
}

/** Переход на кабеле при калибровке, по портам. Сеанс открыт — показано, с чем он открыт, и менять нечего. */
export interface StandPortChoice { off: { 1: boolean; 2: boolean }; options: { 1: VnaPortAdapterChoice | null; 2: VnaPortAdapterChoice | null }; locked: boolean; note: string;
  /** Так сеанс не откроется: слова сервера, пока ни на одном порту переход не снят. */
  problem: string }
export function portChoice(state: VnaBenchState | null | undefined, session: VnaBenchSession | null, wanted: readonly (1 | 2)[], ports: readonly StandPort[]): StandPortChoice | null {
  // Нет карточки перехода — порт и так работает концом кабеля, выбирать нечего.
  const of = (port: 1 | 2) => { const one = state?.stand?.ports?.find((entry) => entry.port === port)?.port_adapter; return one?.number ? one : null; };
  const options = { 1: of(1), 2: of(2) };
  if (!options[1] && !options[2]) return null;
  // Недоступный вариант не выбирается: остаётся тот, который сервер разрешает.
  const off = (port: 1 | 2): boolean => { const one = options[port];
    return session ? one?.now ? one.now === "without" : !ports[port - 1].permanent.length : Boolean(one?.without.ok) && (wanted.includes(port) || !one?.with.ok); };
  const why = ([1, 2] as const).flatMap((port) => { const one = options[port]; return one ? [one.with, one.without].flatMap((option) => !option.ok && option.reason ? [`порт ${port}: ${option.reason}`] : []) : []; });
  const problem = !session && !off(1) && !off(2) ? state?.stand?.port_adapter_problem ?? "" : "";
  const note = session ? "Выбрано при открытии сеанса. Другой выбор — новый сеанс и новая калибровка" : why.join("; ");
  return { off: { 1: off(1), 2: off(2) }, options, locked: Boolean(session), problem, note: note && `${note.charAt(0).toUpperCase()}${note.slice(1)}` };
}
/** Порты без перехода — для `POST /sessions`; все с переходом — поля нет, запрос как раньше. */
export const withoutAdapter = (choice: StandPortChoice | null): { without_port_adapter?: (1 | 2)[] } => {
  const ports = ([1, 2] as const).filter((port) => choice?.options[port] && choice.off[port]);
  return ports.length ? { without_port_adapter: ports } : {};
};

/** Переход, который можно взять в пару. Поля нет (undefined) — сервер его не прислал; null — в карточке не задано. */
export interface StandMate extends StandPart { id: string; fMax?: number | null; used?: number | null; limit?: number | null; due?: string | null;
  /** Встаёт ли его конец SMA на порт 2 без ещё одного перехода; null — разъём неизвестен. */
  direct: boolean | null }

/** Парный замер СИ: у него один конец SMA / 3,5 мм, другой — чужой серии. Второй переход пары навинчивают на чужой конец. */
export interface StandPair {
  series: string;
  /** К какому порту смотрит чужой конец СИ; в собранной паре СИ всегда у порта 1, пара — у порта 2. */
  side: 1 | 2;
  /** Чужой конец СИ; карточка не читается — null. */
  face: Face | null;
  partner: (StandMate & { faces: [Face, Face] | null }) | null;
  choices: StandMate[];
  /** Чужому концу не к чему подключиться: ни пары, ни перехода этой серии на порту. */
  gap: boolean;
  /** Что сказать: отказ сервера, пока его нет — своими словами; "" — пара собрана или не нужна. */
  text: string;
  /** Пара выбрана, но её конец SMA не встаёт на порт 2 — почему; "" — встаёт. */
  open: string;
  /** Другой выход словами: «Или выберите пару с SMA розеткой: ВО.042»; "" — такой пары нет. */
  other: string;
  /** Отказ сервера о неподключённой стороне — его же словами на месте пары; "" — сервер не отказал. */
  refused: string;
  /** Пара не годится — слова сервера. */
  fault: string;
}

/** Переход, выбранный для СИ или пары до сеанса. */
export interface StandChosen extends StandPart { id: string; reversed?: boolean | null }
export interface StandInput {
  /** Выбрано до сеанса и на стенде ещё не стоит: порт сверяют с этим, что бы план о нём ни сказал. */
  chosen?: Partial<Record<1 | 2, { ids: string[]; rows: StandChosen[] }>>;
  state: VnaBenchState | null | undefined;
  session: VnaBenchSession | null;
  target: VnaBenchTarget | null;
  /** Название изделия (номер и что это). */
  itemTitle: string;
  /** Артикулы разъёмов сторон КБ — из ЭТК задания. */
  ends?: [string, string];
  targetCard?: VnaBenchIdent | null;
  /** Концы измеряемого СИ по карточке (сторона 1, сторона 2). */
  itemFaces?: [Face, Face] | null;
  plan: VnaPlanParts | null;
  fixtures: ProductionInstrument[] | null;
  suggested: { ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null;
}

/** Стенд так собрать нельзя, а отказа рядом нет — это тоже отказ: слова берём у стенда. */
export function settledPlan<P extends VnaPlanParts>(plan: P): P {
  return plan.stand?.can_build === false && !plan.refusal
    ? { ...plan, refusal: { code: "no_adapter", message: plan.stand.reason || "Изделие не стыкуется с портом — проверьте переходы на стенде" } } : plan;
}
/** Чью поправку возьмёт замер — по плану, который посчитал сервер (не по тому, что стоит): какие переходы учтены, какие нет.
 *  null — отказ или замер напрямую: применять нечего. */
export function correctionWords(target: VnaBenchTarget, plan: VnaBenchPlan, numberOf: (id: string) => string): { text: string; bare: boolean } | null {
  if (plan.refusal) return null;
  // СИ сервер меряет только через переходы с годным файлом (иначе отказ); у сборки каждый переход говорит за себя.
  const used = target.kind === "instrument" ? [...fixtureChain(target.left), ...fixtureChain(target.right)].map((one) => ({ number: numberOf(one.instrument_id), taken: true }))
    : (plan.adapters ?? []).map((one) => ({ number: one.number, taken: one.corrected ?? one.characterized }));
  if (!used.length) return null;
  const numbers = (taken: boolean) => used.filter((one) => Boolean(one.taken) === taken).map((one) => one.number).filter(Boolean).join(", ");
  if (used.every((one) => one.taken)) return { bare: false, text: `✓ Поправка на ${target.kind === "instrument" ? "оснастку" : "переходы"} ${numbers(true)} учтена`.replace(/ {2,}/gu, " ") };
  return { bare: true, text: `Поправка: ${[numbers(true) && `${numbers(true)} учтена`, `${numbers(false)} — без поправки`].filter(Boolean).join(" · ")}` };
}
/** Замер ведут по стенду: своих переходов порта у цели нет (сервер ставит выбор в цели выше стенда). */
export function withoutPorts(target: VnaBenchTarget): VnaBenchTarget {
  if (target.kind === "instrument" || (target.port1 === undefined && target.port2 === undefined)) return target;
  const next = { ...target };
  delete next.port1; delete next.port2;
  return next;
}

/** Стороны, которыми переходы цели стоят на самом деле: по ответу плана (`adapters`). Сами переходы и их порядок — прежние. */
export function withAnswered(target: VnaBenchTarget, plan: VnaBenchPlan): VnaBenchTarget {
  if (target.kind !== "instrument") return target;
  const side = (value: typeof target.left, end: "A" | "B") => value == null ? value : fixtureChain(value).map((one) =>
    withSide({ instrument_id: one.instrument_id }, one.reversed == null ? null : plan.adapters?.find((entry) => entry.end === end && entry.instrument_id === one.instrument_id)?.reversed ?? one.reversed));
  return { ...target, ...(target.left !== undefined ? { left: side(target.left, "A") } : {}), ...(target.right !== undefined ? { right: side(target.right, "B") } : {}) };
}
/** Сторона перехода на порту, как её назвали на стенде; null — не называли, ждёт подтверждения или там его нет. */
export const standSide = (state: VnaBenchState, port: number, id: string): boolean | null => {
  const link = state.stand?.links?.find((entry) => entry.port === port)?.links.find((one) => one.instrument_id === id);
  return link && link.turnable !== false && !link.carried_over ? link.reversed : null;
};
/** Те же переходы цели, но сторонами стенда: потерянный шаг держит свои переходы, меняется только то, как они стоят. */
export function asStands(target: VnaBenchTarget, state: VnaBenchState): VnaBenchTarget {
  if (target.kind !== "instrument") return target;
  const side = (value: typeof target.left, port: number) => value == null ? value : fixtureChain(value).map((one) => withSide({ instrument_id: one.instrument_id }, standSide(state, port, one.instrument_id) ?? one.reversed));
  return { ...target, ...(target.left !== undefined ? { left: side(target.left, 1) } : {}), ...(target.right !== undefined ? { right: side(target.right, 2) } : {}) };
}
/** Переход развернули после того, как план составлен: на стенде он той же позиции, а стороной другой. Сервер по такому плану не меряет
 *  (`stand_side_differs`). Порт, который ждёт подтверждения «из прошлого раза», план в счёт не берёт; старый сервер сторон не говорит. */
export const sidesDiffer = (plan: VnaBenchPlan | null, state: VnaBenchState): boolean => Boolean(plan && state.stand?.links?.some((entry) => !entry.links.some((link) => link.carried_over)
  && entry.links.some((link) => link.turnable && link.reversed != null && plan.adapters?.some((one) => one.instrument_id === link.instrument_id && one.end === (entry.port === 1 ? "A" : "B")
    && one.reversed != null && one.reversed !== link.reversed))));

/** Стенд изменили — план снова выбирает сервер по стенду: прежняя цепочка цели (подбор СИ, ручная цепочка своей сборки)
 *  снимается. Паре переходов сервер цепочку не подбирает — ей отдаются звенья стенда как есть. */
export function followStand(target: VnaBenchTarget, state: VnaBenchState): VnaBenchTarget {
  const next = { ...withoutPorts(target) } as VnaBenchTarget;
  if (next.kind === "instrument") {
    delete next.left; delete next.right;
    if (next.pair_with) {
      // Паре сервер сторону перехода не подбирает (одиночному СИ — подбирает): разные концы ставим тем, которым они стыкуются, — как на схеме.
      const { ports } = standPorts(state, state.session?.status === "open" ? state.session : null);
      for (const entry of state.stand?.links ?? []) {
        const port = entry.port === 2 ? 2 : 1, fixed = ports[port - 1];
        let before = planeOf(parseFaces(fixed.cables[0]?.text), parseFaces(fixed.permanent[0]?.text), fixed.permanent.length > 0);
        const chain = entry.links.map((link) => { const placed = placeLink(parseFaces(link.text, link.status?.faces), before, port, link.reversed); before = placed.outer;
          return withSide({ instrument_id: link.instrument_id }, reversedOf(placed, port)); });
        next[port === 2 ? "right" : "left"] = chain.length ? chain : null;
      }
    }
  } else if (next.kind === "adhoc") {
    // Поставили ровно то, что назвала цепочка от руки (в том числе «без поправки»), — выбор человека остаётся.
    const stands = (port: number) => (state.stand?.links?.find((entry) => entry.port === port)?.links ?? []).map((link) => link.instrument_id).join();
    const own = (next.chain1 != null || next.chain2 != null) && (next.chain1 ?? []).join() === stands(1) && (next.chain2 ?? []).join() === stands(2);
    if (!own) { delete next.chain1; delete next.chain2; }
    delete next.chain_confirmed;
  }
  return next;
}

/** «с 14:12», прежний день — «с 20.12». */
const standsSince = (moment: string | null): string => !moment ? ""
  : `с ${viewerDay(moment) === viewerDay(Date.now()) ? formatServerClock(moment) : formatDayMonth(serverDay(moment))}`;

/** Звено стенда для записи: сторону, которую никто не называл, не отправляем — сервер оставит её несказанной. */
const inputOf = (link: VnaStandLink): VnaStandLinkInput => withSide({ instrument_id: link.instrument_id, source: link.source }, link.reversed);

const linkReasons = (link: VnaStandLink): StandReason[] => {
  const status = link.status;
  const out: StandReason[] = link.problem ? [{ row: "other", text: withoutNumber(link.problem, link.number) }] : [];
  if (!status) return out;
  if (!status.frequency_ok) out.push({ row: "frequency", text: status.frequency_text });
  if (status.resource_left === 0) out.push({ row: "resource", text: status.resource_text.replace(/^ресурс /u, "") });
  if (status.control_overdue) out.push({ row: "control", text: status.control_text.replace(/^контроль /u, "") });
  if (!status.has_file || status.file_problem) out.push({ row: "other", text: status.file_text, file: true });
  return out;
};

/** Парный переход измеряемого СИ; null — оба конца СИ подключаются к портам сами. */
function pairOf(input: StandInput, ports: readonly StandPort[], rows: Record<1 | 2, StandRow[]>, drawnOf: (port: 1 | 2) => StandRow[], nameOf: (id: string) => StandPart, portOf: (port: 1 | 2) => VnaItemPort | null): StandPair | null {
  const { target, plan } = input;
  if (target?.kind !== "instrument" || !plan || !(plan.pair_series || plan.pair_choices?.length || target.pair_with)) return null;
  const choices = (plan.pair_choices ?? []).map((one): StandMate => ({ fMax: one.f_max_ghz, used: one.resource_used, limit: one.resource_limit, due: one.control_due, direct: null, id: one.instrument_id, number: one.number, name: one.name, text: one.text, article: one.article, serial_number: one.serial_number, grn: one.grn }));
  const chosen: StandMate | null = target.pair_with ? choices.find((one) => one.id === target.pair_with) ?? { id: target.pair_with, direct: null, ...nameOf(target.pair_with), ...(target.pair_number ? { number: target.pair_number } : {}) } : null;
  const said1 = parseFace(portOf(1)?.item_face), said2 = parseFace(portOf(2)?.item_face);
  const own = !chosen && said1 && said2 ? [said1, said2] : input.itemFaces ?? null;   // концы СИ: из ответа плана, иначе из карточки
  const at = own?.findIndex((one) => !isPortSeries(one)) ?? -1, face = at < 0 ? null : own![at];
  const side: 1 | 2 = !chosen && at === 0 ? 1 : 2, series = plan.pair_series || face?.series || "";
  // Чем заканчивается порт: последний стоящий переход, без переходов — плоскость калибровки.
  const fixed = placeFixed(parseFaces(ports[side - 1].cables[0]?.text), parseFaces(ports[side - 1].permanent[0]?.text));
  const plane = ports[side - 1].permanent.length ? fixed.adapter.outer : fixed.cable.outer;
  const endOf = (list: StandRow[]): Face | null => list.reduce<Face | null>((before, row) => placeLink(row.faces, before, side, row.reversed).outer, plane);
  const fits = (list: StandRow[]) => face ? mates(face, endOf(list)) : list.some((row) => row.faces?.some((one) => one.series === series));
  const code = plan.refusal?.code, met = portOf(side);
  // Сервер сказал: переход с замером есть — ставят его, пара не нужна; другой отказ (порядок, файл, частота) говорит за себя.
  const gap = !chosen && (!code || code === "no_adapter") && (met ? met.fits === false && !met.adapters.some((one) => one.measured) && choices.length > 0
    : !fits(drawnOf(side)) && !fits(rows[side].filter((row) => row.index === null)));
  const said = plan.refusal ? refusalText(plan.refusal) : "";
  // Конец SMA пары — к порту 2: чем кончается порт, говорит сервер, без него — схема.
  const smaOf = (one: StandMate): Face | null => parseFaces(one.text)?.find(isPortSeries) ?? null;
  const end = parseFace(portOf(2)?.port_face) ?? (side === 2 ? endOf(drawnOf(2)) : null);
  for (const one of choices) { const sma = smaOf(one); one.direct = sma && end ? mates(sma, end) : null; }
  choices.sort((a, b) => Number(b.direct === true) - Number(a.direct === true));   // сначала те, что встают сразу
  const half = chosen && smaOf(chosen), gender = (one: Face) => `${one.series} ${one.male ? "вилка" : "розетка"}`;
  const open = !chosen || (code && code !== "no_adapter") ? "" : portOf(2) ? portOf(2)!.fits === false ? portOf(2)!.reason : ""
    : half && end && !mates(half, end) ? `${chosen.number} (${gender(half)}) не стыкуется с портом 2 (${gender(end)}): на порт 2 нужен переход между ними` : "";
  const direct = open ? choices.filter((one) => one.direct && one.id !== chosen?.id) : [], theirs = direct.length ? smaOf(direct[0]) : null;
  // Новый сервер называет эти пары в самом отказе — второй раз их не повторяем.
  const named = open && direct.some((one) => said.includes(one.number));
  const instead = theirs && !named ? `Или выберите пару с ${theirs.series} ${theirs.male ? "вилкой" : "розеткой"}: ${direct.slice(0, 4).map((one) => one.number).join(", ")}` : "";
  const other = face ? `${series} ${face.male ? "розетка" : "вилка"}` : `разъём ${series}`;
  return { series, side, face, choices, gap, open, other: instead, refused: gap ? met?.reason || (code === "no_adapter" ? said : "") : "", fault: chosen && code === "pair_invalid" ? said : "",
    partner: chosen && { ...chosen, faces: parseFaces(chosen.text) },
    text: !gap ? "" : code === "no_adapter" ? said : met?.reason ? met.reason : `${face ? `Сторона ${at + 1} у ${target.number} — ${series} ${face.male ? "вилка" : "розетка"}` : `У ${target.number} один конец — ${series}`}, к порту ${face ? "она" : "он"} не подключится. Мерить нужно в паре с переходом, у которого ${other} и SMA.${choices.length ? "" : " В реестре такого перехода нет."}` };
}

/** Что стоит на портах и через что пойдёт замер: стоящее — из `state.stand`, цепочка замера — из плана. */
export function buildStandChain(input: StandInput): StandChain {
  const { state, session, target, plan, fixtures, suggested } = input;
  // Стыкуется ли СИ с портами, решает сервер; без ключа `stand` (старый сервер, отказ раньше проверки) — свой расчёт ниже.
  const meets = target?.kind === "instrument" ? plan?.stand ?? null : null;
  const portOf = (port: 1 | 2): VnaItemPort | null => meets?.ports?.find((entry) => entry.port === port) ?? null;
  const base = standPorts(state, session);
  const instrument = target?.kind === "instrument";
  const choices = [...(suggested?.choices.left ?? []), ...(suggested?.choices.right ?? [])];
  const standLinks = session ? state?.stand?.links : undefined;
  const declaredOf = (port: 1 | 2): VnaStandLink[] => standLinks?.find((entry) => entry.port === port)?.links ?? [];
  const nameOf = (id: string): StandPart => {
    const known = choices.find((entry) => entry.instrument_id === id) ?? [...declaredOf(1), ...declaredOf(2)].find((entry) => entry.instrument_id === id);
    if (known) return { number: known.number, name: known.name, text: known.text, article: known.article, serial_number: known.serial_number, grn: known.grn };
    const card = fixtures?.find((entry) => entry.id === id);
    return { number: card?.inventory_number ?? "…", name: card?.name, text: card?.name ?? "", article: card?.article, serial_number: card?.serial_number, grn: card?.warehouse_grn };
  };
  type Drawn = StandPart & { id: string; reversed?: boolean | null };
  /** Сторона словами плана: сама или через «какой стороной к порту»; не сказано — null. */
  const saidSide = (one: { reversed?: boolean | null; side_to_port?: 1 | 2 | null } | undefined, port: 1 | 2): boolean | null => one?.reversed ?? (one?.side_to_port ? reversedOf({ side: one.side_to_port }, port) : null);
  /** Цепочка, через которую пойдёт замер: у СИ — цепочка цели, у КБ и своей сборки — переходы плана. */
  const plannedOf = (port: 1 | 2): Drawn[] => {
    if (!target || !plan) return [];
    if (target.kind === "instrument") return fixtureChain(target[port === 1 ? "left" : "right"]).map((fixture) => ({ id: fixture.instrument_id, ...nameOf(fixture.instrument_id), reversed: saidSide((plan.adapters ?? []).find((one) => one.instrument_id === fixture.instrument_id && one.end === (port === 1 ? "A" : "B")), port) ?? fixture.reversed }));
    const walked = plan.chain?.ports.find((entry) => entry.port === port)?.adapters;
    return (plan.adapters ?? []).filter((adapter) => adapter.end === (port === 1 ? "A" : "B")).map((adapter) => ({ id: adapter.instrument_id, number: adapter.number,
      name: adapter.name, text: adapter.text || adapter.name, article: adapter.article, serial_number: adapter.serial_number, grn: adapter.grn,
      reversed: saidSide(adapter, port) ?? saidSide(walked?.find((entry) => entry.instrument_id === adapter.instrument_id), port) }));
  };
  const chosenOf = (port: 1 | 2): Drawn[] => { const found = plannedOf(port), pick = session ? input.chosen?.[port] : undefined;
    return pick && !pick.ids.every((id) => found.some((one) => one.id === id)) ? pick.rows : found; };
  const planned = { 1: chosenOf(1), 2: chosenOf(2) };
  /** Стенд порта спорит с выбором: стоит не то, не всё или выбранное для другого порта. Подтверждать тут нечего — сначала переставить. */
  const forced = (port: 1 | 2): boolean => { const pick = session ? input.chosen?.[port] : undefined, other = session ? input.chosen?.[port === 1 ? 2 : 1] : undefined, stands = declaredOf(port).map((link) => link.instrument_id);
    return Boolean(pick) && stands.join() !== planned[port].map((one) => one.id).join() || Boolean(other) && planned[port === 1 ? 2 : 1].some((one) => stands.includes(one.id)); };
  const uncorrected = new Set((plan?.adapters ?? []).filter((adapter) => adapter.corrected === false).map((adapter) => adapter.instrument_id));
  // Цепочка замера известна: план есть и либо годится, либо отказ назвал переходы.
  const byPlan = Boolean(target && plan && (!plan.refusal || planned[1].length || planned[2].length));
  // СИ ждёт пару, а цепочки у него ещё нет: про стоящие переходы план ничего не сказал.
  const waitsPair = target?.kind === "instrument" && Boolean(plan?.pair_series || plan?.pair_choices?.length) && !target.pair_with && !planned[1].length && !planned[2].length;
  const ready = byPlan && !plan?.refusal && !waitsPair;
  const resourceOf = (port: 1 | 2, id: string, number: string): { warning: string; resourceNote: string } => {
    const one = plan?.resource_warnings?.find((entry) => entry.instrument_id === id && entry.port === port), text = one ? withoutNumber(one.text, number) : "";
    return one?.status === "unknown" ? { warning: "", resourceNote: text } : { warning: text, resourceNote: "" };
  };
  const standing = (port: 1 | 2): StandRow[] => declaredOf(port).map((link, index) => ({ key: `${port}-${index}-${link.instrument_id}`, id: link.instrument_id, port, index,
    number: link.number, name: link.name, article: link.article, serial_number: link.serial_number, grn: link.grn, state: "kept", reasons: linkReasons(link), carried: link.carried_over, extra: false,
    series: link.text, faces: parseFaces(link.text, link.status?.faces), reversed: link.reversed ?? planned[port].find((one) => one.id === link.instrument_id)?.reversed, turnable: link.turnable, since: standsSince(link.set_at), fMax: link.f_max_ghz, used: link.resource_used, limit: link.resource_limit,
    due: link.control_due, ...resourceOf(port, link.instrument_id, link.number) }));
  const offered = (port: 1 | 2): StandRow[] => (byPlan || session && input.chosen?.[port] ? planned[port] : []).filter((one) => !declaredOf(port).some((link) => link.instrument_id === one.id)).map((one) => ({
    key: `${port}-plan-${one.id}`, id: one.id, port, index: null, number: one.number, name: one.name || "", article: one.article, serial_number: one.serial_number, grn: one.grn, state: "proposed", reasons: [],
    carried: false, extra: false, series: one.text, faces: parseFaces(one.text), reversed: one.reversed, since: "", fMax: null, used: null, limit: null, due: null, ...resourceOf(port, one.id, one.number) }));
  const raw = { 1: [...standing(1), ...offered(1)], 2: [...standing(2), ...offered(2)] };
  for (const port of [1, 2] as const) {
    const fixed = base.ports[port - 1];
    let before = planeOf(parseFaces(fixed.cables[0]?.text), parseFaces(fixed.permanent[0]?.text), fixed.permanent.length > 0);
    for (const row of raw[port]) { row.sideOpen = (before !== null || Boolean(target?.kind === "instrument" && target.pair_with)) && sideOpen(row.faces, before); before = placeLink(row.faces, before, port, row.reversed).outer; }
  }
  const block = target ? standBlock(plan, raw[1], raw[2]) : null;
  const viewOf = (port: 1 | 2): StandPortView => {
    const chain = planned[port], contested = forced(port), settled = ready || contested;
    const line = standLinks?.find((one) => one.port === port)?.unused ?? "";
    const rows = raw[port].map((given): StandRow => {
      const bare = uncorrected.has(given.id), row = bare ? { ...given, bare, reasons: given.reasons.filter((one) => !one.file) } : given;   // файла нет — так и решили мерить
      const fault = block?.faults?.find((one) => one.key === row.key)?.cause;
      const reasons = fault && !row.reasons.some((one) => fault.includes(one.text)) ? [...row.reasons, { row: "other" as const, text: fault }] : row.reasons;
      if (row.index === null) return { ...row, reasons, state: reasons.length ? "unfit" : "proposed" };
      const inPlan = settled && chain.some((one) => one.id === row.id), extra = settled && !inPlan, carried = row.carried && !contested;
      return { ...row, carried, reasons, extra, state: reasons.length ? "unfit" : carried ? "carried" : inPlan || !(extra || line) ? "kept" : "unused" };
    });
    const missing = rows.some((row) => row.index === null);
    return { port, line, rows, contested, links: declaredOf(port).map(inputOf),
      proposal: settled && missing ? chain.map((one): VnaStandLinkInput => withSide({ instrument_id: one.id, source: "proposed-confirmed" as const },
        // Стоящий — той стороной, которую назвали на стенде (план мог её ещё не знать); остальные — как их поставил план.
        declaredOf(port).find((link) => link.instrument_id === one.id)?.reversed ?? one.reversed)) : null };
  };
  const both: [StandPortView, StandPortView] = [viewOf(1), viewOf(2)];
  const views = standLinks ? both : null;
  // На столе — то, что объявлено; порт пуст — предложенное программой (пунктиром).
  const drawnOf = (port: 1 | 2): StandRow[] => { const rows = both[port - 1].rows, real = rows.filter((row) => row.index !== null); return real.length ? real : rows; };

  function candidates(port: 1 | 2, index: number, replacing = false): StandCandidate[] | null {
    if (!target || !plan) return null;
    const before = replacing ? planned[port].map((one) => one.id) : declaredOf(port).map((link) => link.instrument_id);
    const at = before[index];
    const placeOf = (id: string): string => id === at && !replacing ? "стоит" : [1, 2].map((other) => {
      const place = declaredOf(other as 1 | 2).findIndex((link) => link.instrument_id === id);
      return place < 0 ? "" : other === port ? "уже на этом порту" : `стоит на порту ${other}`;
    }).find(Boolean) ?? "";
    const view = (one: VnaBenchIdent & { instrument_id: string; number: string; name: string; text: string }, note: string, reversed: boolean | null = null): StandCandidate => ({ id: one.instrument_id,
      number: one.number, name: one.name, text: one.text, article: one.article, serial_number: one.serial_number, grn: one.grn, note, reversed, standing: placeOf(one.instrument_id) });
    const single = index === 0 && before.length <= 1;   // КБ и СИ сервер подбирает по одному переходу на порт
    if (instrument) {
      // Место после стоящего на порту: чем его закрыть, сервер назвал сам (снятые первыми).
      // Пара выбрана — ни она сама, ни другие парные переходы на порт не предлагаются.
      const paired = new Set(target.kind === "instrument" && target.pair_with ? [target.instrument_id, target.pair_with, ...(plan.pair_choices ?? []).map((one) => one.instrument_id)] : []);
      const closing = !replacing && index === before.length ? (portOf(port)?.adapters ?? []).filter((one) => !paired.has(one.instrument_id)) : [];
      if (closing.length) return closing.map((one) => view(one, one.measured ? "снят — поправка учтётся" : "нужен замер", saidSide(one, port)));
      // Подбор, прочитанный до выбора пары, к паре не относится: ей подходит только то, что назвал сервер для этого стыка.
      const options = target.kind === "instrument" && target.pair_with ? [] : suggested?.choices[port === 1 ? "left" : "right"] ?? [];
      return single && options.length ? options.map((one) => view(one, one.measured ? "снят — поправка учтётся" : "нужен замер", saidSide(one, port))) : null;
    }
    const walked = plan.chain?.ports.find((entry) => entry.port === port);
    if (walked) {
      const same = before.slice(0, index).every((id, place) => walked.adapters[place]?.instrument_id === id);
      const options = !same ? [] : walked.adapters[index]?.options ?? (index === walked.adapters.length ? walked.add_options : []);
      return options.length ? options.map((one) => view(one, `${one.usable ? "измерен" : one.characterized ? "файл не годен" : "без файла снятия"}${one.fits === false ? " · дальше не стыкуется" : ""}`)) : null;
    }
    const options = plan.adapter_choices?.[port === 1 ? "port1" : "port2"] ?? [];
    return single && options.length ? options.map((one) => view(one, "", saidSide(one, port))) : null;
  }
  const item: StandItem | null = target ? {
    title: input.itemTitle, kind: target.kind,
    ends: target.kind === "adhoc" ? [target.connector_a, target.connector_b] : input.ends ?? ["", ""],
    ...(target.kind === "instrument" ? { article: input.targetCard?.article || fixtures?.find((card) => card.id === target.instrument_id)?.article || "",
      grn: input.targetCard?.grn || fixtures?.find((card) => card.id === target.instrument_id)?.warehouse_grn || "",
      serial_number: target.serial_number, number: target.number, faces: input.itemFaces ?? null } : {}),
  } : null;
  const pair = pairOf(input, base.ports, { 1: both[0].rows, 2: both[1].rows }, drawnOf, nameOf, portOf);
  const wanted = ([1, 2] as const).filter((port) => (portOf(port)?.fits === false || port === 2 && Boolean(pair?.open)) && !(pair?.gap && pair.side === port));
  const warnings = ([1, 2] as const).flatMap((port) => { const one = portOf(port); return one && one.fits === null && one.reason ? [one.reason] : []; });
  return { source: base.source, pair, wanted, warnings, stage: !session ? "closed" : state?.calibration.valid ? "calibrated" : "uncalibrated", onePort: Boolean(session) && state?.stand?.mode === "one_port", ports: base.ports, drawn: { 1: drawnOf(1), 2: drawnOf(2) }, item, block, views, candidates };
}

/** Как стенд будет стоять при замере, пока сеанса нет: постоянные переходы — как выбрано для калибровки, дальше — переходы плана и изделие.
 *  Выбирают на нём из того же, что и на стенде: дополняют или меняют переходы плана. */
export function aheadStand(input: Omit<StandInput, "session">, choice: StandPortChoice | null): StandChain {
  const { state, plan, targetCard, fixtures } = input;
  const permanent = (port: 1 | 2, real: VnaBenchCablePart[] | undefined): VnaBenchCablePart[] => { const card = choice?.options[port];
    return !card ? real ?? [] : choice.off[port] ? [] : real?.length ? real : [{ number: card.number ?? "", name: card.name, text: card.text, article: card.article, serial_number: card.serial_number, grn: card.grn } as VnaBenchCablePart]; };
  const clean = state?.stand ? { ...state, stand: { ...state.stand, links: undefined, ports: state.stand.ports?.map((entry) => ({ ...entry, permanent: permanent(entry.port === 2 ? 2 : 1, entry.permanent) })) } } : state;
  const chain = buildStandChain({ ...input, session: null, state: clean as VnaBenchState | null | undefined });
  const told = (row: StandRow): StandRow => { const one = plan?.adapters?.find((entry) => entry.instrument_id === row.id && entry.end === (row.port === 1 ? "A" : "B"));
    return { ...row, ...(one ? { number: one.number || row.number, article: one.article || row.article, serial_number: one.serial_number || row.serial_number, grn: one.grn || row.grn } : {}), facing: one?.side_to_port ?? null, corrected: plan?.refusal ? null : one ? one.corrected ?? one.characterized : null }; };
  // Пара «если захотите» — забота сеанса; здесь только нужное: пара, без которой не измерить, и выбранная.
  const pair = chain.pair && (chain.pair.gap || chain.pair.partner) ? chain.pair : null;
  const drawn = { 1: chain.drawn[1].map(told), 2: chain.drawn[2].map(told) };
  const view = (port: 1 | 2): StandPortView => ({ port, line: "", rows: drawn[port], proposal: null,
    links: drawn[port].map((row) => withSide({ instrument_id: row.id, source: "picked" as const }, row.reversed)) });   // дополняют цепочку плана, а не ставят вместо неё
  // Уже занятые планом — не предлагаются: один переход на два места не поставить.
  const taken = (port: 1 | 2, id: string) => drawn[port].some((row) => row.id === id) ? "в плане" : drawn[port === 1 ? 2 : 1].some((row) => row.id === id) ? `по плану на порту ${3 - port}` : "";
  const candidates: StandChain["candidates"] = (port, index, replacing) => chain.candidates(port, replacing ? index : 0, replacing)?.map((one) => ({ ...one, standing: taken(port, one.id) })) ?? null;
  return { ...chain, pair, candidates, item: chain.item && { ...chain.item, known: Boolean(targetCard || fixtures) }, drawn, views: [view(1), view(2)], stage: "calibrated", ahead: true };
}

/** Есть ли что рисовать: отказ не про переходы (нет ЭТК, нормы, карточки) — замера не будет, и схемы тоже. */
export const aheadDrawn = (plan: VnaPlanParts | null, chain: StandChain | null): boolean => Boolean(plan && chain) && !(plan!.refusal && plan!.refusal.code !== "no_adapter" && !chain!.pair && !chain!.drawn[1].length && !chain!.drawn[2].length);

/** Что сделать руками, чтобы стенд совпал с нужным замеру: по портам — снять и поставить; null — стенд такой, как нужно. */
/** `other` — подтверждён в этом сеансе, но для другого изделия: паре его молча не берём. */
export type StandTodo = { kind: "confirm"; other?: boolean; ports: { port: 1 | 2; rows: StandRow[] }[] }
  | { kind: "swap"; ports: { port: 1 | 2; remove: StandRow[]; put: StandRow[] }[] };
export function standTodo(chain: StandChain): StandTodo | null {
  const views = chain.views ?? [];
  // Выбор до сеанса — раньше любого «подтвердить»: иначе одно нажатие записало бы переход, вместо которого человек взял другой.
  if (views.some((view) => view.contested)) return !chain.item || chain.block ? null : { kind: "swap", ports: views.filter((view) => view.contested || !view.rows.some((row) => row.carried) && view.rows.some((row) => row.extra || row.state === "proposed")).map((view) => ({ port: view.port, remove: view.rows.filter((row) => row.extra), put: view.rows.filter((row) => row.index === null) })) };
  const carried = views.map((view) => ({ port: view.port, rows: view.rows.filter((row) => row.carried) })).filter((one) => one.rows.length);
  if (carried.length) return { kind: "confirm", ports: carried };
  if (!chain.item || chain.block) return null;   // отказ плана сам говорит, что мешает
  const ports = views.map((view) => ({ port: view.port, remove: view.rows.filter((row) => row.extra), put: view.rows.filter((row) => row.state === "proposed") }))
    .filter((one) => one.remove.length || one.put.length);
  return ports.length ? { kind: "swap", ports } : null;
}

/* ---- лампа пульта: одно состояние словом ---- */

export type StandTone = "neutral" | "ok" | "warn" | "danger";
/** `text` — слово лампы; `detail` — одно предложение под ней, если состояние само знает, что делать. */
export interface StandStatus { tone: StandTone; text: string; detail?: string }

export interface StatusInput {
  /** План не прочитан: почему. */
  planError?: string;
  pair?: StandPair | null;
  /** Не выполнен шаг другого изделия, не того, что на схеме: его имя. */
  lost?: string;
  /** Выбор «на кабеле / снят» до сеанса. */
  adapters?: StandPortChoice | null;
  state: VnaBenchState;
  session: VnaBenchSession | null;
  target: VnaBenchTarget | null;
  plan: VnaBenchPlan | null;
  item: VnaBenchItem | null;
  action: BenchAction;
  /** Причина, по которой кнопка недоступна, как её уже собрал экран, поздняя («считаю цепочку…», причина действия). */
  reason?: string;
  /** Причина-«ворота» главной кнопки («Проверьте связь с ВАЦ…», «Дождитесь завершения…», «Подтвердите очистку»): строка состояния
   *  всегда говорит то же, что кнопка, поэтому ворота проверяются раньше «Сеанс не открыт» и «Нужна калибровка». */
  gate?: string;
  /** Может ли этот человек управлять ВАЦ (право правки и свой сеанс); без поля — может. */
  canEdit?: boolean;
  loadError?: string;
  running?: boolean;
  /** Стенд расходится с нужным замеру (`standTodo`). */
  todo?: StandTodo | null;
  /** Отказ плана на схеме (`standBlock`): строка называет состояние, причина — на звене или у кнопки. */
  block?: StandBlock | null;
}

const tonesOf: Record<string, StandTone> = { ok: "ok", danger: "danger", warn: "warn" };

/** Одно предложение: что сейчас со стендом. Порядок — от того, что мешает всему, к тому, что мешает именно этому замеру. */
export function deriveStandStatus(input: StatusInput): StandStatus {
  const { state, session, target, plan, item, action, reason, gate, loadError, running } = input;
  const { device } = state;
  if (loadError) return { tone: "danger", text: "Нет связи с ERP", detail: "Показано последнее известное состояние." };
  if (state.restore_fence) return { tone: "danger", text: "Прибор заперт", detail: "Настройки прибора после прошлого сеанса ещё не вернулись." };
  if (session && session.owned === false) return { tone: "neutral", text: "Сеанс чужой", detail: `Сеанс ведёт ${session.operator || "другой сотрудник"}, управлять им может только он.` };
  if (input.canEdit === false) return { tone: "neutral", text: "Только просмотр", detail: "Управлять ВАЦ может сотрудник ОТК с правом правки." };
  if (device.refusal) return { tone: "danger", text: "ВАЦ не готов", detail: refusalText(device.refusal) };
  if (!device.agent_online) return { tone: "danger", text: "Нет связи с ВАЦ", detail: "Агент на ПК прибора не отвечает: проверьте, что ПК включён." };
  if (device.vna_online === false) return { tone: "danger", text: "Нет связи с ВАЦ", detail: "Прибор не подключён к ПК: включите ВАЦ, подключите USB и запустите S2VNA." };
  // Потерян замер изделия, а на кабелях, может быть, мера проверки: повторить нечего, пока её не сняли, — об этом и лампа.
  if (session?.state === "recovery_required" && !(action.kind === "removed" && lostSweep(session))) return session.can_retry
    ? { tone: "warn", text: input.lost ? `Потерян замер ${input.lost}` : "Последний шаг не выполнен" } : { tone: "danger", text: "Сеанс остановлен" };
  // Идёт замер изделия: строка называет, что меряют (команда агента — та же развёртка).
  if (running && target) return { tone: "neutral", text: "Идёт замер", detail: "Не трогайте изделие и кабели до конца развёртки." };
  if (session?.command) return { tone: "neutral", text: "Прибор занят", detail: `Выполняется: ${session.command.label}.` };
  if (device.warmup_min !== null && device.warmup_min < 40) return { tone: "warn", text: "Прибор греется", detail: `До начала работы ещё ${formatNumber(40 - device.warmup_min)} мин.` };
  if (gate && (!session || action.kind === "wait")) return { tone: "warn", text: session ? "Прибор не готов" : "Сеанс не открыт", detail: gate };
  if (!session && input.adapters?.problem) return { tone: "warn", text: "Не хватает перехода", detail: `${input.adapters.problem}. Снимите переход на одном из портов: сеанс откроется.` };
  if (!session) return { tone: "neutral", text: "Сеанс не открыт" };
  if (action.kind === "wait") return { tone: "neutral", text: "Прибор занят", detail: action.reason ?? action.label };
  if (action.kind === "check" && !action.failed) return { tone: "warn", text: "Проверка ВАЦ ждёт", detail: "Проверка не закончена: что и куда подключить — в её окне." };
  if (action.kind === "removed") return { tone: "warn", text: "Кабели заняты" };   // чем — строкой над клавишей
  if (action.kind === "step") {
    // Первая калибровка — обычный шаг, а не отклонение: цвета нет.
    return action.label.startsWith("Откалибровать заново") ? { tone: "warn", text: "Калибровка истекла" } : { tone: "neutral", text: "Нужна калибровка" };
  }
  if (gate && !item?.verdict?.final) return { tone: "warn", text: "Прибор не готов", detail: gate };
  // Сервер откажет любому замеру: «Стенд готов» было бы неправдой. Итог уже сделанного замера остаётся на месте.
  if (state.due?.some((due) => due.status === "failed") && !item?.verdict?.final) return { tone: "danger", text: "Замеры остановлены", detail: "Проверка ВАЦ не пройдена. Что делать — в окне проверок: «Проверить ВАЦ»." };
  if (action.kind === "open") return { tone: "warn", text: "Нужна другая калибровка" };
  if (!target && input.todo) return { tone: "warn", text: "Проверьте стенд" };
  if (!target) return { tone: "neutral", text: "Стенд готов" };
  if (input.planError) return { tone: "danger", text: "План не прочитан", detail: input.planError };
  // Сначала стенд: остальное план скажет о том, что на столе подтверждено.
  if (input.todo?.kind === "confirm" && !item?.verdict?.final) return { tone: "warn", text: input.todo.other ? "Стенд с прошлого изделия" : "Проверьте стенд" };
  if (input.pair?.gap && !item?.verdict?.final) return { tone: "warn", text: "Нужна пара", detail: input.pair.text };
  if (input.pair?.open && !item?.verdict?.final) return { tone: "warn", text: "Нет перехода", detail: plan?.refusal ? refusalText(plan.refusal) : input.pair.open };
  if (plan?.refusal) {
    // Незаполненное место — не отказ: его ещё соберут.
    return input.block?.kind === "incomplete" ? { tone: "warn", text: "Нет перехода", detail: input.block.cause } : { tone: "danger", text: "Замер невозможен", detail: [refusalText(plan.refusal), plan.stand?.can_build === false ? plan.stand.reason : ""].filter(Boolean).join(". ") };
  }
  const verdict = item?.verdict;
  if (verdict?.final) {
    const big = verdictBig(verdict, item?.target.kind === "instrument");
    return { tone: tonesOf[big.tone] ?? "neutral", text: `${big.word.charAt(0)}${big.word.slice(1).toLowerCase()}` };
  }
  if (!plan) return { tone: "neutral", text: "Считаю план…" };
  if (reason) return { tone: "warn", text: "Подождите", detail: reason };
  if (input.todo) return { tone: "warn", text: input.todo.kind === "confirm" ? "Проверьте стенд" : input.todo.ports.some((one) => one.remove.length) ? "Стенд не по плану" : "Соберите стенд" };
  const plain = (plan.adapters ?? []).filter((adapter) => adapter.corrected === false);
  if (plain.length) return { tone: "warn", text: plain.length === 1 ? `Без поправки на ${plain[0].number}` : "Замер без поправки" };
  return { tone: "neutral", text: "Готов к замеру" };
}

/** Доля оставшегося времени калибровки 0…1; null — калибровки нет или сроки неизвестны. */
export function calibrationLeft(calibration: VnaBenchState["calibration"], now: number): number | null {
  if (!calibration.valid || !calibration.calibrated_at || !calibration.valid_until) return null;
  const from = parseServerTime(calibration.calibrated_at)?.getTime() ?? Number.NaN, to = parseServerTime(calibration.valid_until)?.getTime() ?? Number.NaN;
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
  return Math.min(1, Math.max(0, (to - now) / (to - from)));
}
