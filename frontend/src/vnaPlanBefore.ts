import { ApiError } from "./api";
import { fixtureChain, withSide } from "./vnaBenchApi";
import type { VnaBenchPlan, VnaBenchRefusal, VnaBenchSessionInput, VnaBenchTarget, VnaStandLinkInput } from "./vnaBenchApi";
import { saidLinks } from "./vnaBenchWorkflow";
import { settledPlan, type StandPortChoice } from "./vnaStandModel";

/* План замера до калибровки (`POST /plan`, #1649): что поставить на порты и что мешает — пока на кабелях ещё ничего не поздно поменять.
   Спрашивается только по действию человека; прибору ничего не отправляется, на сервере ничего не пишется. */

type Ask = (fields: VnaBenchSessionInput, target: VnaBenchTarget) => Promise<VnaBenchPlan>;
type Ports = (1 | 2)[];
export interface PlanAhead {
  plan: VnaBenchPlan;
  /** Цель с переходами, которые подобрал сервер. */
  target: VnaBenchTarget;
  /** Почему сейчас не открыть сеанс, хотя изделию этот набор подходит: ПК стенда молчит, прибор занят; null — открыть можно. */
  closed: VnaBenchRefusal | null;
}

/** План и отказ в нём — про само изделие: «ПК стенда выключен» к выбору переходов не относится. */
export function readAhead(answer: VnaBenchPlan): { plan: VnaBenchPlan; closed: VnaBenchRefusal | null } {
  if (answer.target_refusal === undefined) return { plan: settledPlan(answer), closed: null };
  const own = answer.target_refusal, now = answer.refusal;
  return { plan: settledPlan({ ...answer, refusal: own }), closed: now && !(own && own.code === now.code && own.message === now.message) ? now : null };
}
/** Паре сервер переходы не подбирает, но называет, чем закрыть каждый порт, снятые — первыми: берём их, как у одиночного СИ. null — нечего. */
export function pairLinksAhead(target: VnaBenchTarget, plan: VnaBenchPlan): VnaBenchTarget | null {
  if (target.kind !== "instrument" || !target.pair_with || plan.refusal?.code !== "no_adapter") return null;
  const next = { ...target };
  for (const [port, side] of [[1, "left"], [2, "right"]] as const) {
    const met = plan.stand?.ports?.find((one) => one.port === port), one = met?.fits === false && !fixtureChain(next[side]).length ? met.adapters.find((entry) => entry.measured) : undefined;
    if (one) next[side] = saidLinks([{ instrument_id: one.instrument_id, reversed: one.reversed }]);
  }
  return next.left === target.left && next.right === target.right ? null : { ...next, left: next.left ?? null, right: next.right ?? null };
}
/** План СИ — в два вопроса, как и в сеансе: сервер подбирает переходы по разъёмам, потом считает замер через них. */
export async function planAhead(ask: Ask, target: VnaBenchTarget, fields: VnaBenchSessionInput): Promise<PlanAhead> {
  const answer = await ask(fields, target), found = readAhead(answer), offer = answer.fixture_suggestion;
  const closing = pairLinksAhead(target, found.plan);
  if (closing) return { ...readAhead(await ask(fields, closing)), target: closing };
  if (target.kind !== "instrument" || target.pair_with || target.left !== undefined || target.right !== undefined || !offer || !offer.left.length && !offer.right.length) return { ...found, target };
  const picked: VnaBenchTarget = { ...target, left: saidLinks(offer.left), right: saidLinks(offer.right) };
  return { ...readAhead({ ...await ask(fields, picked), fixture_suggestion: offer }), target: picked };
}
/** Сервер старше #1649 такого вопроса не знает — окно остаётся прежним. */
export const unknownRoute = (reason: unknown): boolean => reason instanceof ApiError && (reason.status === 405 || reason.status === 404 && reason.message === "Not Found");

/** Отказы, которые может снять другой набор переходов на портах. Нет нормы, ЭТК или карточки — порты ни при чём, и спрашивать незачем. */
const BY_PORTS = new Set(["no_adapter", "not_mating", "adapter_uncharacterized", "adapter_band", "pair_invalid", "station_setup"]);
export const portsMayHelp = (target: VnaBenchTarget, plan: VnaBenchPlan): boolean => Boolean(plan.refusal && BY_PORTS.has(plan.refusal.code))
  && !(target.kind === "instrument" && !target.pair_with && plan.pair_choices?.length);   // сначала пара: чужую серию порты не закроют
const offPorts = (choice: StandPortChoice): Ports => ([1, 2] as const).filter((port) => choice.options[port] && choice.off[port]);
/** Другие наборы «на кабеле / снят», которые разрешает сервер; ближайшие к нынешнему — первыми. */
export function otherSets(choice: StandPortChoice | null): Ports[] {
  if (!choice) return [];
  const now = offPorts(choice), can = (port: 1 | 2, off: boolean) => { const card = choice.options[port]; return !card ? !off : choice.locked || (off ? card.without.ok : card.with.ok); };
  const far = (set: Ports) => ([1, 2] as const).filter((port) => set.includes(port) !== now.includes(port)).length;
  return ([[], [1], [2], [1, 2]] as Ports[]).filter((set) => far(set) > 0 && ([1, 2] as const).every((port) => can(port, set.includes(port)))).sort((a, b) => far(a) - far(b));
}
/** Изделие без переходов: для другого набора портов сервер подбирает их заново; пара — выбор человека, она остаётся. */
export function bareTarget(target: VnaBenchTarget): VnaBenchTarget {
  const next = { ...target } as Record<string, unknown>;
  for (const key of ["left", "right", "port1", "port2", "chain1", "chain2", "chain_confirmed"]) delete next[key];
  return next as unknown as VnaBenchTarget;
}
/** Первый набор портов, на котором изделие меряется; null — порты не помогут. */
export async function findPorts(ask: Ask, target: VnaBenchTarget, fields: VnaBenchSessionInput, choice: StandPortChoice | null, still: () => boolean): Promise<Ports | null> {
  for (const without of otherSets(choice)) {
    const { without_port_adapter: _now, ...rest } = fields;
    const found = await planAhead(ask, bareTarget(target), without.length ? { ...rest, without_port_adapter: without } : rest);
    if (!still()) return null;
    if (!found.plan.refusal) return without;
  }
  return null;
}
/** Что сделать с переходами портов: «Снимите переход ВО.913 с порта 2». */
export function portsWords(choice: StandPortChoice, without: Ports): string {
  const now = offPorts(choice);
  const words = ([1, 2] as const).filter((port) => without.includes(port) !== now.includes(port)).map((port) => without.includes(port)
    ? `снимите переход ${choice.options[port]!.number} с порта ${port}` : `поставьте переход ${choice.options[port]!.number} на порт ${port}`).join(" и ");
  return words && `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** Другой переход на порту до калибровки: стенда ещё нет, выбор живёт в самой цели — сервер ставит его выше своего подбора. После калибровки
 *  окно предложит поставить именно его. */
export function withChosen(target: VnaBenchTarget, plan: VnaBenchPlan | null, port: 1 | 2, links: VnaStandLinkInput[]): VnaBenchTarget {
  const ids = links.map((link) => link.instrument_id), planned = (end: "A" | "B") => (plan?.adapters ?? []).filter((one) => one.end === end).map((one) => one.instrument_id);
  if (target.kind === "assembly") return { ...target, [port === 1 ? "port1" : "port2"]: ids[0] ?? null };
  if (target.kind === "adhoc") return { ...target, chain1: port === 1 ? ids : target.chain1 ?? planned("A"), chain2: port === 2 ? ids : target.chain2 ?? planned("B"), chain_confirmed: undefined };
  const own = links.length ? links.map((link) => withSide({ instrument_id: link.instrument_id }, link.reversed)) : null;
  return { ...target, left: port === 1 ? own : target.left ?? null, right: port === 2 ? own : target.right ?? null };
}

/** «План замера не прочитан: сервер не ответил»: после двоеточия — со строчной, «ERP» и «ВАЦ» — как есть. */
export const planLost = (reason: string): string => `План замера не прочитан: ${/^[А-ЯЁA-Z][а-яёa-z]/u.test(reason) ? reason.charAt(0).toLowerCase() + reason.slice(1) : reason}`;

export interface AheadWords { text: string; tone?: "warn" | "danger" }
/** Поправка на переходы, когда о ней есть что сказать: «с поправкой» у каждого перехода уже стоит на схеме. */
export function correctionAhead(target: VnaBenchTarget, plan: VnaBenchPlan, numberOf: (id: string) => string): AheadWords | null {
  if (plan.refusal) return null;
  const used = target.kind === "instrument" ? [...fixtureChain(target.left), ...fixtureChain(target.right)].map((one) => ({ number: numberOf(one.instrument_id), taken: true }))
    : (plan.adapters ?? []).map((one) => ({ number: one.number, taken: one.corrected ?? one.characterized }));
  const list = (taken: boolean) => used.filter((one) => Boolean(one.taken) === taken).map((one) => one.number).filter(Boolean).join(", ");
  if (!used.length) return { text: `Не нужна: ${target.kind === "instrument" && target.pair_with ? "пара" : "изделие"} встаёт на порты без переходов` };
  const none = list(false), some = list(true);
  return none ? { tone: "warn", text: `${some ? `Учтётся на ${some}. ` : ""}Без поправки ${none}: отражение перехода войдёт в результат` } : null;
}
