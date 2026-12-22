import type { ProductionInstrument } from "./api";
import { formatDayMonth, formatNumber } from "./format";
import { formatServerClock, serverDay, viewerDay } from "./serverTime";
import { verdictBig } from "./vswrLegacyBorder";
import {
  fixtureChain, refusalText,
  type VnaBenchCablePart, type VnaBenchFixtureChoice, type VnaBenchIdent, type VnaBenchItem, type VnaBenchPlan,
  type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaStandLink, type VnaStandLinkInput,
} from "./vnaBenchApi";
import type { BenchAction } from "./vnaBenchWorkflow";

/* Модель окна «Стенд» (VNA-T1): что нарисовано на схеме и что пишет строка состояния. Только данные, без вёрстки —
   сервер остаётся хозяином команд и вердиктов, здесь выводится лишь то, что оператор видит. */

/** Звено или блок стенда: номер, артикул, зав. №, ГРН и настоящая серия («3,5 мм розетка», не ключ стыковки). */
export interface StandPart extends VnaBenchIdent { number: string; text: string; name?: string }

/** Состояние звена стенда: стоит и берётся в замер · «из прошлого раза» (не подтверждено) · не годится · стоит, но в замер
 *  не берётся · программа предлагает поставить. */
export type StandRowState = "kept" | "carried" | "unfit" | "unused" | "proposed";
export const STAND_TAG: Record<StandRowState, string> = { kept: "стоит", carried: "из прошлого раза", unfit: "не годится",
  unused: "в замер не берётся", proposed: "поставьте" };

export interface StandLink extends StandPart { key: string; id: string; side: "left" | "right"; index: number;
  /** Состояние из таблицы «что стоит на портах»; сервер без стенда — поля нет. */
  state?: StandRowState;
  /** Звено, из-за которого замер невозможен: причина словами сервера («годен только до 4 ГГц, а норма изделия — до 6 ГГц»). */
  fault?: string }

/** Строка таблицы: одно звено порта. `index` — место среди объявленных; null — звено ещё только предложено. */
export interface StandRow extends VnaBenchIdent {
  key: string; id: string; port: 1 | 2; index: number | null; number: string; name: string; state: StandRowState; text: string;
  /** Звено ждёт подтверждения «из прошлого раза» (может быть и негодным — тогда `state` = unfit). */
  carried: boolean;
  /** Стоит, а плану выбранного изделия не нужно: до замера снять. */
  extra: boolean;
  fMax: number | null; used: number | null; limit: number | null; resourceOut: boolean; due: string | null; dueBad: boolean;
  /** Какой стороной звено обращено к порту: «сторона 1, SMA вилка»; неизвестно — "". */
  facing: string;
  /** Ресурс на исходе: предупреждение плана словами сервера без своего номера; "" — нет. */
  warning: string;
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
}
/** Чем сервер предлагает занять место на порту. */
export interface StandCandidate extends VnaBenchIdent { id: string; number: string; name: string; text: string; note: string; reversed: boolean;
  /** Уже стоит: на этом месте или на другом порту / месте. */
  standing: string }
export interface StandPort { port: 1 | 2; cables: StandPart[]; permanent: StandPart[] }
export interface StandItem extends VnaBenchIdent { title: string; ends: string; kind: "instrument" | "assembly" | "adhoc" }
export interface StandChain {
  source: "session" | "card" | "none";
  ports: [StandPort, StandPort];
  left: StandLink[]; right: StandLink[];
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
export function standBlock(plan: VnaBenchPlan | null, left: StandLink[], right: StandLink[]): StandBlock | null {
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
    const link = id ? links.find((entry) => entry.id === id && (port === null || (port === 1 ? "left" : "right") === entry.side)) ?? links.find((entry) => entry.id === id)
      : named.length ? undefined : links.find((entry) => new RegExp(`(^|[^\\p{L}\\d.])${escapeRe(entry.number)}(?![\\d])`, "u").test(part));
    if (!link) { rest.push(part); continue; }
    const own = withoutNumber(part, link.number);
    const known = faults.find((fault) => fault.key === link.key);
    if (known) known.cause = `${known.cause}; ${own}`;
    else faults.push({ key: link.key, number: link.number, side: link.side, cause: own });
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

export interface StandInput {
  state: VnaBenchState | null | undefined;
  session: VnaBenchSession | null;
  target: VnaBenchTarget | null;
  /** Название изделия на схеме (то же, что в «Что меряем»). */
  itemTitle: string;
  targetCard?: VnaBenchIdent | null;
  plan: VnaBenchPlan | null;
  fixtures: ProductionInstrument[] | null;
  suggested: { ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null;
}

/** Замер ведут по стенду: своих переходов порта у цели нет (сервер ставит выбор в цели выше стенда). */
export function withoutPorts(target: VnaBenchTarget): VnaBenchTarget {
  if (target.kind === "instrument" || (target.port1 === undefined && target.port2 === undefined)) return target;
  const next = { ...target };
  delete next.port1; delete next.port2;
  return next;
}

/** Стенд изменили — план снова выбирает сервер по стенду: прежняя цепочка цели (подбор СИ, ручная цепочка своей сборки)
 *  снимается. Паре переходов сервер цепочку не подбирает — ей отдаются звенья стенда как есть. */
export function followStand(target: VnaBenchTarget, state: VnaBenchState): VnaBenchTarget {
  const next = { ...withoutPorts(target) } as VnaBenchTarget;
  if (next.kind === "instrument") {
    delete next.left; delete next.right;
    if (next.pair_with) for (const entry of state.stand?.links ?? []) {
      next[entry.port === 2 ? "right" : "left"] = entry.links.length ? entry.links.map((link) => ({ instrument_id: link.instrument_id, reversed: link.reversed })) : null;
    }
  } else if (next.kind === "adhoc") { delete next.chain1; delete next.chain2; delete next.chain_confirmed; }
  return next;
}

/** «стоит с 14:12», прежний день — «стоит с 20.12». */
const standsSince = (moment: string | null): string => !moment ? "стоит"
  : `стоит с ${viewerDay(moment) === viewerDay(Date.now()) ? formatServerClock(moment) : formatDayMonth(serverDay(moment))}`;

/** Какой стороной звено обращено к порту: порт 1 встречает сторону 1, порт 2 — сторону 2, развёрнутое — наоборот. */
export const facingText = (port: 1 | 2, reversed: boolean, faces?: string[]): string => {
  const side = (port === 1) !== reversed ? 1 : 2;
  const face = faces?.[side - 1];
  return face ? `сторона ${side}, ${face}` : `сторона ${side}`;
};

const inputOf = (link: VnaStandLink): VnaStandLinkInput => ({ instrument_id: link.instrument_id, reversed: link.reversed, source: link.source });

/** Почему стоящее звено не годится: реестр, частота, ресурс, контроль, файл снятия — словами сервера. */
const linkReasons = (link: VnaStandLink): string[] => {
  const status = link.status;
  return [link.problem ? withoutNumber(link.problem, link.number) : "",
    ...(status ? [status.frequency_ok ? "" : status.frequency_text, status.resource_left === 0 ? status.resource_text : "",
      status.control_overdue ? status.control_text : "", !status.has_file || status.file_problem ? status.file_text : ""] : [])].filter(Boolean);
};

/** Схема стенда и таблица «что стоит на портах»: стоящее — из `state.stand`, цепочка замера — из плана. */
export function buildStandChain(input: StandInput): StandChain {
  const { state, session, target, plan, fixtures, suggested } = input;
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
  type Drawn = StandPart & { id: string; reversed?: boolean };
  /** Цепочка, через которую пойдёт замер: у СИ — цепочка цели, у КБ и своей сборки — переходы плана. */
  const plannedOf = (port: 1 | 2): Drawn[] => {
    if (!target || !plan) return [];
    if (target.kind === "instrument") return fixtureChain(target[port === 1 ? "left" : "right"]).map((fixture) => ({ id: fixture.instrument_id, ...nameOf(fixture.instrument_id), reversed: fixture.reversed }));
    const walked = plan.chain?.ports.find((entry) => entry.port === port)?.adapters;
    return (plan.adapters ?? []).filter((adapter) => adapter.end === (port === 1 ? "A" : "B")).map((adapter) => ({ id: adapter.instrument_id, number: adapter.number,
      name: adapter.name, text: adapter.text || adapter.name, article: adapter.article, serial_number: adapter.serial_number, grn: adapter.grn,
      reversed: walked?.find((entry) => entry.instrument_id === adapter.instrument_id)?.reversed }));
  };
  const planned = { 1: plannedOf(1), 2: plannedOf(2) };
  // Плана нет (изделие не выбрано, план считается) или отказ не назвал ни одного перехода — рисуем то, что стоит.
  const byPlan = Boolean(target && plan && (!plan.refusal || planned[1].length || planned[2].length));
  const drawn = (port: 1 | 2): StandLink[] => (byPlan ? planned[port] : declaredOf(port).map((link): Drawn => ({ ...nameOf(link.instrument_id), id: link.instrument_id })))
    .map(({ reversed: _reversed, ...link }, index) => { const side = port === 1 ? "left" as const : "right" as const; return { ...link, key: `${side}-${link.id}-${index}`, side, index }; });
  const leftDrawn = drawn(1), rightDrawn = drawn(2);
  const block = target ? standBlock(plan, leftDrawn, rightDrawn) : null;
  const faultOf = (port: 1 | 2, id: string): string => block?.faults?.find((fault) => fault.side === (port === 1 ? "left" : "right") && fault.key.startsWith(`${fault.side}-${id}-`))?.cause ?? "";
  const ready = byPlan && !plan?.refusal;
  const warningOf = (port: 1 | 2, id: string, number: string): string => {
    const one = plan?.resource_warnings?.find((entry) => entry.instrument_id === id && entry.port === port);
    return one ? withoutNumber(one.text, number) : "";
  };

  const viewOf = (port: 1 | 2): StandPortView => {
    const entry = standLinks?.find((one) => one.port === port);
    const declared = declaredOf(port);
    const chain = planned[port];
    const line = entry?.unused ?? "";
    const reasons = declared.map((link) => [...new Set([...linkReasons(link), faultOf(port, link.instrument_id)].filter(Boolean))]);
    const rows = declared.map((link, index): StandRow => {
      const inPlan = ready && chain.some((one) => one.id === link.instrument_id), extra = ready && !inPlan;
      const rowState: StandRowState = reasons[index].length ? "unfit" : link.carried_over ? "carried" : inPlan || !(extra || line) ? "kept" : "unused";
      const broken = declared.find((_, at) => at !== index && reasons[at].length);
      return { key: `${port}-${index}-${link.instrument_id}`, id: link.instrument_id, port, index, number: link.number, name: link.name, article: link.article,
        serial_number: link.serial_number, grn: link.grn, state: rowState, carried: link.carried_over, extra,
        text: rowState === "unfit" ? `не годится: ${reasons[index].join("; ")}`
          : rowState === "carried" ? `из прошлого раза${link.set_at ? `, ${standsSince(link.set_at)}` : ""}`
            : rowState === "kept" ? standsSince(link.set_at)
              : extra ? chain.length ? "в замер не берётся: по плану другой переход" : "в замер не берётся: изделие подключается без перехода"
                : broken ? `в замер не берётся: рядом не годится ${broken.number}` : "в замер не берётся",
        fMax: link.f_max_ghz, used: link.resource_used, limit: link.resource_limit, resourceOut: link.status?.resource_left === 0,
        due: link.control_due, dueBad: Boolean(link.status?.control_overdue), facing: facingText(port, link.reversed, link.status?.faces),
        warning: warningOf(port, link.instrument_id, link.number) };
    });
    const missing = byPlan ? chain.filter((one) => !declared.some((link) => link.instrument_id === one.id)) : [];
    for (const one of missing) {
      const fault = faultOf(port, one.id);
      rows.push({ key: `${port}-plan-${one.id}`, id: one.id, port, index: null, number: one.number, name: one.name || "", article: one.article, serial_number: one.serial_number,
        grn: one.grn, state: fault ? "unfit" : "proposed", carried: false, text: fault ? `не годится: ${fault}` : "по плану — поставьте", extra: false, fMax: null, used: null, limit: null,
        resourceOut: false, due: null, dueBad: false, facing: one.reversed === undefined ? "" : facingText(port, one.reversed),
        warning: warningOf(port, one.id, one.number) });
    }
    return { port, line, rows, links: declared.map(inputOf),
      proposal: ready && missing.length ? chain.map((one): VnaStandLinkInput => ({ instrument_id: one.id,
        reversed: one.reversed ?? declared.find((link) => link.instrument_id === one.id)?.reversed ?? false, source: "proposed-confirmed" })) : null };
  };
  const views = standLinks ? [viewOf(1), viewOf(2)] : null;
  const marked = (links: StandLink[], port: 1 | 2) => links.map((link) => {
    const fault = faultOf(port, link.id);
    const rowState = views?.[port - 1].rows.find((row) => row.id === link.id)?.state;
    return { ...link, ...(fault ? { fault } : {}), ...(rowState ? { state: rowState } : {}) };
  });

  function candidates(port: 1 | 2, index: number, replacing = false): StandCandidate[] | null {
    if (!target || !plan) return null;
    const before = replacing ? planned[port].map((one) => one.id) : declaredOf(port).map((link) => link.instrument_id);
    const at = before[index];
    const standing = (id: string): string => id === at && !replacing ? "стоит" : [1, 2].map((other) => {
      const place = declaredOf(other as 1 | 2).findIndex((link) => link.instrument_id === id);
      return place < 0 ? "" : other === port ? "уже на этом порту" : `стоит на порту ${other}`;
    }).find(Boolean) ?? "";
    const view = (one: VnaBenchIdent & { instrument_id: string; number: string; name: string; text: string }, note: string, reversed = false): StandCandidate => ({ id: one.instrument_id,
      number: one.number, name: one.name, text: one.text, article: one.article, serial_number: one.serial_number, grn: one.grn, note, reversed, standing: standing(one.instrument_id) });
    const single = index === 0 && before.length <= 1;   // КБ и СИ сервер подбирает по одному переходу на порт
    if (instrument) {
      const options = suggested?.choices[port === 1 ? "left" : "right"] ?? [];
      return single && options.length ? options.map((one) => view(one, one.measured ? "снят — поправка учтётся" : "померить сначала", one.reversed)) : null;
    }
    const walked = plan.chain?.ports.find((entry) => entry.port === port);
    if (walked) {
      const same = before.slice(0, index).every((id, place) => walked.adapters[place]?.instrument_id === id);
      const options = !same ? [] : walked.adapters[index]?.options ?? (index === walked.adapters.length ? walked.add_options : []);
      return options.length ? options.map((one) => view(one, `${one.usable ? "измерен" : one.characterized ? "файл не годен" : "без файла снятия"}${one.fits === false ? " · дальше не стыкуется" : ""}`)) : null;
    }
    const options = plan.adapter_choices?.[port === 1 ? "port1" : "port2"] ?? [];
    return single && options.length ? options.map((one) => view(one, "")) : null;
  }
  const item: StandItem | null = target ? {
    title: input.itemTitle, kind: target.kind,
    // У СИ стороны — его маркировка («сторона 1» в подсказке сервера и протоколе), у КБ и своей сборки — А и Б.
    ends: target.kind === "instrument" ? "сторона 1 ↔ сторона 2" : "сторона А ↔ сторона Б",
    ...(target.kind === "instrument" ? { article: input.targetCard?.article || fixtures?.find((card) => card.id === target.instrument_id)?.article || "",
      grn: input.targetCard?.grn || fixtures?.find((card) => card.id === target.instrument_id)?.warehouse_grn || "",
      serial_number: target.serial_number } : {}),
  } : null;
  return { source: base.source, ports: base.ports, left: marked(leftDrawn, 1), right: marked(rightDrawn, 2), item, block, views, candidates };
}

/** Что сделать со стендом до замера — одной фразой для строки состояния; "" — стенд такой, как нужно. */
export function standTodo(chain: StandChain): string {
  const views = chain.views ?? [];
  const list = (rows: StandRow[]) => rows.map((row) => row.number).join(", ");
  if (views.some((view) => view.rows.some((row) => row.carried))) return "Переходы стоят с прошлого раза — подтвердите их или снимите";
  if (!chain.item || chain.block) return "";
  const parts = views.flatMap((view) => {
    const extra = view.rows.filter((row) => row.extra);
    const missing = view.rows.filter((row) => row.state === "proposed");
    return [extra.length ? `снимите ${list(extra)} с порта ${view.port}` : "", missing.length ? `поставьте ${list(missing)} на порт ${view.port}` : ""];
  }).filter(Boolean);
  return parts.length ? `Перед замером ${parts.join(", ")}` : "";
}

/** Номера (СИ.xxx) в порядке чтения схемы слева направо: порт 1, его кабели и постоянные переходы, звенья слева, изделие,
 *  звенья справа (от изделия к порту 2), порт 2. Так же идёт `BenchChain`. */
export function chainNumbers(chain: StandChain): string[] {
  const port = (value: StandPort) => [...value.cables.map((entry) => entry.number), ...value.permanent.map((entry) => entry.number)];
  return [...port(chain.ports[0]), ...chain.left.map((link) => link.number), ...[...chain.right].reverse().map((link) => link.number), ...port(chain.ports[1])];
}

/* ---- строка состояния: одна, под шапкой ---- */

export type StandTone = "neutral" | "ok" | "warn" | "danger";
export interface StandStatus { tone: StandTone; text: string }

export interface StatusInput {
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
  /** Изделие коротко («FRX.990К.КБ2.3», «СИ.035»): строка не переносится. */
  targetTitle?: string;
  /** Что сделать со стендом до замера (`standTodo`): поставить, снять, подтвердить. */
  todo?: string;
  /** Отказ плана на схеме (`standBlock`): строка называет состояние, причина — на звене или у кнопки. */
  block?: StandBlock | null;
}

const tonesOf: Record<string, StandTone> = { ok: "ok", danger: "danger", warn: "warn" };

/** Одно предложение: что сейчас со стендом. Порядок — от того, что мешает всему, к тому, что мешает именно этому замеру. */
export function deriveStandStatus(input: StatusInput): StandStatus {
  const { state, session, target, plan, item, action, reason, gate, loadError, running } = input;
  const { device } = state;
  if (loadError) return { tone: "danger", text: "Нет связи с ERP — показано последнее известное состояние" };
  if (state.restore_fence) return { tone: "danger", text: "Новый сеанс не откроется: настройки прибора ещё не вернулись (подробности ниже)" };
  if (session && session.owned === false) return { tone: "neutral", text: `Сеанс ведёт ${session.operator || "другой сотрудник"} — управлять им может только он` };
  if (input.canEdit === false) return { tone: "neutral", text: "Только просмотр — управлять ВАЦ может сотрудник ОТК с правом правки" };
  if (device.refusal) return { tone: "danger", text: refusalText(device.refusal) };
  if (!device.agent_online) return { tone: "danger", text: "Нет связи с ПК ВАЦ — агент не отвечает" };
  if (device.vna_online === false) return { tone: "danger", text: "ВАЦ не подключён к ПК" };
  if (session?.state === "recovery_required") return { tone: "danger", text: "Сеанс требует внимания: ВАЦ не ответил на шаг" };
  // Идёт замер изделия: строка называет, что меряют (команда агента — та же развёртка).
  if (running && target) return { tone: "neutral", text: `Идёт замер ${input.targetTitle ?? ""}`.trim() };
  if (session?.command) return { tone: "neutral", text: `Выполняется: ${session.command.label}` };
  if (device.warmup_min !== null && device.warmup_min < 40) return { tone: "warn", text: `Идёт прогрев: ещё ${formatNumber(40 - device.warmup_min)} мин` };
  if (gate && (!session || action.kind === "wait")) return { tone: "warn", text: gate };
  if (!session) return { tone: "neutral", text: "Сеанс не открыт — откройте сеанс, затем калибровка АКМ" };
  if (action.kind === "wait") return { tone: "neutral", text: action.reason ?? action.label };
  if (action.kind === "step") {
    const base = action.label.startsWith("Откалибровать заново") ? "Калибровка недействительна — откалибруйте АКМ заново" : "Нужна калибровка АКМ";
    return { tone: "warn", text: gate ? `${base} — ${gate.charAt(0).toLowerCase()}${gate.slice(1)}` : base };
  }
  if (gate && !item?.verdict?.final) return { tone: "warn", text: gate };
  if (action.kind === "open") return { tone: "warn", text: "Калибровка не годится этому объекту — нужен новый сеанс" };
  if (!target && input.todo) return { tone: "warn", text: input.todo };
  if (!target) return { tone: "neutral", text: "Стенд готов — сканируйте изделие или выберите, что меряем" };
  if (running) return { tone: "neutral", text: `Идёт замер ${input.targetTitle ?? ""}`.trim() };
  if (plan?.refusal) {
    // Строка называет состояние; причина — один раз: на звене схемы или у кнопки «Измерить».
    const block = input.block;
    if (block?.kind === "incomplete") return { tone: "warn", text: block.side ? `Не хватает перехода на порту ${block.side === "left" ? 1 : 2}` : "Не хватает перехода" };
    const numbers = (block?.faults ?? []).map((fault) => fault.number);
    return { tone: "danger", text: numbers.length > 1 ? `Замер невозможен: переходы ${numbers.join(", ")} не годятся`
      : numbers.length ? `Замер невозможен: переход ${numbers[0]} не годится` : "Замер невозможен" };
  }
  const verdict = item?.verdict;
  if (verdict?.final) {
    const big = verdictBig(verdict, item?.target.kind === "instrument");
    // Строка называет итог и изделие; числа (КСВН, частота, норма) — один раз, в поле итога под схемой (VNA-T1b).
    // Спокойно по умолчанию: «годен» — обычное состояние (крупное слово — в поле итога), цвет — только у отклонения.
    const tone = tonesOf[big.tone] ?? "neutral";
    const word = `${big.word.charAt(0)}${big.word.slice(1).toLowerCase()}`;
    return { tone: tone === "ok" ? "neutral" : tone, text: input.targetTitle ? `${word}: ${input.targetTitle}` : word };
  }
  if (!plan) return { tone: "neutral", text: "Составляю план замера…" };
  if (reason) return { tone: "warn", text: reason };
  if (input.todo) return { tone: "warn", text: input.todo };
  return { tone: "neutral", text: "Готов к замеру" };
}

/** Доля оставшегося времени калибровки 0…1; null — калибровки нет или сроки неизвестны. */
export function calibrationLeft(calibration: VnaBenchState["calibration"], now: number): number | null {
  if (!calibration.valid || !calibration.calibrated_at || !calibration.valid_until) return null;
  const from = Date.parse(calibration.calibrated_at), to = Date.parse(calibration.valid_until);
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
  return Math.min(1, Math.max(0, (to - now) / (to - from)));
}
