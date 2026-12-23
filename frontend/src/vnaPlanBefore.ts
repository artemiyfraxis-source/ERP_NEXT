import { useEffect, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { fixtureChain, refusalText, vnaBenchApi } from "./vnaBenchApi";
import { withSide } from "./vnaBenchApi";
import type { VnaBenchFixtureChoice, VnaBenchSessionInput, VnaBenchState, VnaBenchTarget, VnaPlanBefore, VnaStandLinkInput } from "./vnaBenchApi";
import { linksNamed, saidLinks } from "./vnaBenchWorkflow";
import { settledPlan, type StandChain, type StandPortChoice } from "./vnaStandModel";

/* План замера до сеанса (`POST /plan`, #1649): что поставить на порты и что мешает — пока ничего не откалибровано. Подобранное
   сервером — только показ; в сеанс едет то, что человек выбрал сам. Прибору ничего не отправляется, на сервере ничего не пишется. */

type Ports = (1 | 2)[];
type Ask = (fields: VnaBenchSessionInput, target: VnaBenchTarget) => Promise<VnaPlanBefore>;
export interface PlanBefore {
  plan: VnaPlanBefore;
  /** Цель с переходами, которые подобрал сервер, — для схемы. */
  target: VnaBenchTarget;
  /** Почему сейчас не открыть сеанс, хотя изделие меряется: ПК стенда молчит, прибор занят; "" — открыть можно. */
  closed: string;
  /** Подбор СИ: имена переходов для схемы. */
  suggested: { ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null;
}

/** План и отказ в нём — про само изделие: «ПК стенда выключен» к переходам не относится. */
export function readAhead(answer: VnaPlanBefore): Pick<PlanBefore, "plan" | "closed"> {
  if (answer.target_refusal === undefined) return { plan: settledPlan(answer), closed: "" };
  const own = answer.target_refusal, now = answer.refusal, other = now && !(own && own.code === now.code && own.message === now.message);
  return { plan: settledPlan({ ...answer, refusal: own }), closed: other ? now.message || refusalText(now) : "" };
}
/** Переходы СИ назвал прежний стенд — новому сеансу они не указ: сервер подбирает заново. */
export function bareTarget(target: VnaBenchTarget): VnaBenchTarget {
  if (target.kind !== "instrument") return target;
  const { left: _left, right: _right, ...bare } = target;
  return bare;
}
/** Конец порта стал другим — и выбранные руками переходы больше ни при чём; пара остаётся: её от портов не выбирают. */
export function unpicked(target: VnaBenchTarget): VnaBenchTarget {
  if (target.kind === "instrument") return bareTarget(target);
  const next = { ...target } as Record<string, unknown>;
  for (const key of ["port1", "port2", "chain1", "chain2", "chain_confirmed"]) delete next[key];
  return next as unknown as VnaBenchTarget;
}
/** Паре сервер переходы не подбирает, но называет, чем закрыть каждый порт, снятые — первыми: показываем с ними. null — нечего. */
function pairLinksAhead(target: VnaBenchTarget, plan: VnaPlanBefore): VnaBenchTarget | null {
  if (target.kind !== "instrument" || !target.pair_with || plan.refusal?.code !== "no_adapter") return null;
  const next = { ...target };
  for (const [port, side] of [[1, "left"], [2, "right"]] as const) {
    const met = plan.stand?.ports?.find((one) => one.port === port), one = met?.fits === false && !fixtureChain(next[side]).length ? met.adapters.find((entry) => entry.measured) : undefined;
    if (one) next[side] = saidLinks([{ instrument_id: one.instrument_id, reversed: one.reversed }]);
  }
  return next.left === target.left && next.right === target.right ? null : { ...next, left: next.left ?? null, right: next.right ?? null };
}
/** План СИ — в два вопроса, как и в сеансе: сервер подбирает переходы по разъёмам, потом считает замер через них. */
export async function planAhead(ask: Ask, target: VnaBenchTarget, fields: VnaBenchSessionInput, still: () => boolean = () => true): Promise<PlanBefore> {
  const answer = await ask(fields, target), offer = answer.fixture_suggestion, found = readAhead(answer);
  if (!still()) return { ...found, target, suggested: null };   // ответ уже не нужен — второй вопрос тоже
  const closing = pairLinksAhead(target, found.plan);
  if (closing) return { ...readAhead(await ask(fields, closing)), target: closing, suggested: null };
  if (target.kind !== "instrument" || target.pair_with || !offer) return { ...found, target, suggested: null };
  if (linksNamed(target) || !offer.left.length && !offer.right.length) return { ...found, target, suggested: { choices: offer.choices, ids: new Set() } };   // выбрано руками
  const picked: VnaBenchTarget = { ...target, left: saidLinks(offer.left), right: saidLinks(offer.right) };
  return { ...readAhead(await ask(fields, picked)), target: picked, suggested: { choices: offer.choices, ids: new Set([...offer.left, ...offer.right].map((one) => one.instrument_id)) } };
}
/** Сервер старше #1649 такого вопроса не знает — окно остаётся прежним. */
export const unknownRoute = (reason: unknown): boolean => reason instanceof ApiError && (reason.status === 405 || reason.status === 404 && reason.message === "Not Found");

/** Что из состояния стенда решает, откроется ли сеанс (`_free_station`). Своя занятость окна сюда не входит: она меняется от каждого нажатия. */
export const benchKey = ({ device, restore_fence }: VnaBenchState): string => JSON.stringify([device.bound_agent_id ?? "", device.agent_online, device.vna_online ?? null, device.s2vna_ready, device.refusal?.code ?? "", Boolean(restore_fence)]);
const looksFree = ({ device, restore_fence }: VnaBenchState) => device.agent_online && device.vna_online !== false && !device.refusal && !restore_fence;

/** Отказы, которые может снять другой набор переходов на портах. Нет нормы, ЭТК или карточки — порты ни при чём, и спрашивать незачем. */
const BY_PORTS = new Set(["no_adapter", "not_mating", "adapter_uncharacterized", "adapter_band", "pair_invalid", "station_setup"]);
const portsMayHelp = (target: VnaBenchTarget, plan: VnaPlanBefore): boolean => Boolean(plan.refusal && BY_PORTS.has(plan.refusal.code))
  && !(target.kind === "instrument" && !target.pair_with && plan.pair_choices?.length);   // сначала пара: чужую серию порты не закроют
const offPorts = (choice: StandPortChoice): Ports => ([1, 2] as const).filter((port) => choice.options[port] && choice.off[port]);
/** Другие наборы «на кабеле / снят», которые разрешает сервер; ближайшие к нынешнему — первыми. */
export function otherSets(choice: StandPortChoice | null): Ports[] {
  if (!choice) return [];
  const now = offPorts(choice), can = (port: 1 | 2, off: boolean) => { const card = choice.options[port]; return !card ? !off : off ? card.without.ok : card.with.ok; };
  const far = (set: Ports) => ([1, 2] as const).filter((port) => set.includes(port) !== now.includes(port)).length;
  return ([[], [1], [2], [1, 2]] as Ports[]).filter((set) => far(set) > 0 && ([1, 2] as const).every((port) => can(port, set.includes(port)))).sort((a, b) => far(a) - far(b));
}
/** Первый набор портов, на котором изделие меряется; null — порты не помогут. Не больше трёх наборов. */
async function findPorts(ask: Ask, target: VnaBenchTarget, fields: VnaBenchSessionInput, choice: StandPortChoice | null, still: () => boolean): Promise<Ports | null> {
  for (const without of otherSets(choice)) {
    const { without_port_adapter: _now, ...rest } = fields;
    const found = await planAhead(ask, unpicked(target), without.length ? { ...rest, without_port_adapter: without } : rest, still);
    if (!still()) return null;
    if (!found.plan.refusal) return without;
  }
  return null;
}
/** Что сделать с переходами портов: «Снимите переход ВО.913 с порта 2»; шагом — «Снять переход …». */
export function portsWords(choice: StandPortChoice, without: Ports, step = false): string {
  const now = offPorts(choice), [take, put] = step ? ["снять", "поставить"] : ["снимите", "поставьте"];
  const words = ([1, 2] as const).filter((port) => without.includes(port) !== now.includes(port)).map((port) => without.includes(port)
    ? `${take} переход ${choice.options[port]!.number} с порта ${port}` : `${put} переход ${choice.options[port]!.number} на порт ${port}`).join(" и ");
  return words && `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}
/** Другой переход на порту до сеанса: стенда ещё нет, выбор живёт в самой цели — сервер ставит его выше своего подбора. */
export function withChosen(target: VnaBenchTarget, port: 1 | 2, links: VnaStandLinkInput[]): VnaBenchTarget {
  const ids = links.map((link) => link.instrument_id);
  if (target.kind === "assembly") return { ...target, [port === 1 ? "port1" : "port2"]: ids[0] ?? null };
  if (target.kind === "adhoc") return { ...target, [port === 1 ? "chain1" : "chain2"]: ids, chain_confirmed: undefined };   // другой порт подбирает сервер
  const own = links.length ? links.map((link) => withSide({ instrument_id: link.instrument_id }, link.reversed)) : null;
  return { ...target, left: port === 1 ? own : target.left ?? null, right: port === 2 ? own : target.right ?? null };
}
/** Почему выбранное не берём; "" — берём. Отказ был и раньше, а теперь не стыкуется следующее место — выбор помог, это следующий шаг цепочки. */
export function refusedChoice(was: VnaPlanBefore, next: VnaPlanBefore, chosen: readonly string[]): string {
  const now = next.refusal;
  if (!now) return "";
  const step = now.code === "no_adapter" && was.refusal && was.refusal.message !== now.message && !now.problems?.some((one) => one.instrument_id && chosen.includes(one.instrument_id));
  return step ? "" : refusalText(now);
}

/** Пока сервер отвечал, изменился стенд или изделие: принять ответ нельзя, а молча закрыть окно — тоже. */
const AGAIN = "Пока сервер отвечал, состояние стенда изменилось — повторите выбор";
interface Asked { found: PlanBefore | null; error: string; at: VnaBenchState | null;
  /** Другой набор «на кабеле / снят», с которым изделие меряется. */
  ports: Ports | null;
  /** Сеанс не открылся, а план говорит, что открыть можно: переспросим ещё раз, прежде чем убрать отказ. С какого момента (0 — нет): после отказа состояние
   *  читается сразу же, и слова мелькнули бы. */
  doubt: number }
/** Сколько отказ стоит самое меньшее; следующее чтение состояния — через 10 с. */
const READ_MS = 5000;
const NOTHING: Asked = { found: null, error: "", at: null, ports: null, doubt: 0 };
/** `target` null — показывать нечего (сеанс открыт, изделие не выбрано). План спрашивается, когда выбрали изделие или сменили «на кабеле / снят»;
 *  ещё раз — когда изменилось состояние стенда или сеанс не открылся. Запись трассы с карточки прибора в состоянии не видна: пока отказ
 *  стоит, а стенд с виду свободен, он перепроверяется вместе с чтением состояния; на скрытой странице — нет. `freed` — отказ снят.
 *  `chosen` — переходы или пару в `target` выбрал человек: так и спрашиваем. */
export function usePlanBefore(target: VnaBenchTarget | null, chosen: boolean, fields: VnaBenchSessionInput, choice: StandPortChoice | null, state: VnaBenchState, openError: string, freed: () => void) {
  const [seen, setSeen] = useState<Asked>(NOTHING), [known, setKnown] = useState(true), [attempt, setAttempt] = useState(0), [hidden, setHidden] = useState(() => document.hidden);
  const about = target && known ? chosen ? target : bareTarget(target) : null, bench = benchKey(state), keyOf = (one: VnaBenchTarget) => JSON.stringify([one, fields, attempt]);
  const now = { key: about ? keyOf(about) : "", bench, openError, tick: (seen.found?.closed || seen.doubt && openError && Date.now() - seen.doubt >= READ_MS) && !hidden && looksFree(state) && state !== seen.at ? state : null };
  const was = useRef<typeof now>({ ...now, key: "" }), request = useRef(0), waiting = useRef(false), advising = useRef(false);
  useEffect(() => () => { request.current += 1; }, []);
  useEffect(() => { const look = () => setHidden(document.hidden); document.addEventListener("visibilitychange", look); return () => document.removeEventListener("visibilitychange", look); }, []);
  /** Изделие на этих портах не меряется — с другим набором меряется? Спрашиваем один раз на план; совет — не отказ: не вышло — его просто нет.
   *  `advising` остаётся, пока ответа нет: прервали — следующий вопрос спросит и о портах. */
  async function advise({ target: asked, plan }: PlanBefore, still: () => boolean) {
    advising.current = portsMayHelp(asked, plan);
    if (!advising.current) return;
    const ports = await findPorts(vnaBenchApi.planBefore, asked, fields, choice, still).catch(() => null);
    if (!still()) return;
    advising.current = false;
    if (ports) setSeen((now) => ({ ...now, ports }));
  }
  /** План с выбором человека. `take` — выбор принят: цель окна меняется вместе с планом; ответ — почему не принят ("" — принят), и тогда на
   *  схеме всё как было. `open` — окно выбора ещё открыто: закрыли его раньше ответа — человек передумал. */
  async function choose(next: VnaBenchTarget, ids: readonly string[], open: () => boolean, take: (found: PlanBefore) => void): Promise<string> {
    const old = seen.found, mine = ++request.current, still = () => mine === request.current;
    if (!old) return AGAIN;
    waiting.current = true;
    let refused = "";
    try {
      const found = await planAhead(vnaBenchApi.planBefore, next, fields, () => still() && open());
      if (!still()) return AGAIN;
      refused = open() ? refusedChoice(old.plan, found.plan, ids) : AGAIN;
      if (!refused) {
        was.current = { ...was.current, key: keyOf(next) };   // этот вопрос уже задан
        setSeen({ found, error: "", at: state, ports: null, doubt: 0 }); take(found);
        void advise(found, still);
        return "";
      }
    } catch (reason) {
      if (!still()) return AGAIN;
      refused = planLost(failureText(reason, "Не удалось составить план замера"));
    } finally { if (still()) waiting.current = false; }
    if (advising.current) void advise(old, still);   // этот вопрос прервал прежний
    return refused;
  }
  useEffect(() => {
    const before = was.current;
    was.current = now;
    if (!about) { request.current += 1; waiting.current = false; setSeen(NOTHING); return; }
    const fresh = now.key !== before.key, changed = now.bench !== before.bench || Boolean(now.openError) && now.openError !== before.openError;
    if (!fresh && !changed && !(now.tick && !waiting.current && !advising.current)) return;
    const mine = ++request.current, still = () => mine === request.current, old = fresh ? null : seen.found;
    waiting.current = true;
    if (!old) setSeen(NOTHING);
    // Тот же вопрос ещё раз: прежний план остаётся на экране, пока нет нового ответа.
    (old ? vnaBenchApi.planBefore(fields, old.target).then((answer): PlanBefore => ({ ...old, ...readAhead(answer) })) : planAhead(vnaBenchApi.planBefore, about, fields, still)).then((found) => {
      if (!still()) return;
      setSeen((shown) => ({ found, error: "", at: state, ports: old ? shown.ports : null, doubt: !found.closed && changed && now.openError ? Date.now() : 0 }));
      if (!found.closed && (old?.closed || !fresh && !changed && seen.doubt)) freed();
      if (!old || advising.current) void advise(found, still);
    }, (reason) => {
      if (!still()) return;
      if (unknownRoute(reason)) setKnown(false);
      // Ответа нет, план об изделии прежний. Стенд другой — прежняя причина уже ни при чём; тот же — она стоит, и следующее чтение переспросит.
      else setSeen((shown) => old ? { ...shown, found: { ...old, closed: changed ? "" : old.closed }, at: state } : { ...NOTHING, error: failureText(reason, "Не удалось составить план замера") });
      if (old && advising.current) void advise(old, still);
    }).finally(() => { if (still()) waiting.current = false; });
  }, [now.key, now.bench, now.openError, now.tick]);
  return { found: about ? seen.found : null, error: about ? seen.error : "", ports: about ? seen.ports : null, known, choose, retry: () => setAttempt((value) => value + 1) };
}

/** Чего плану не хватает и из чего выбрать; null — выбирать нечего. `port` — первый порт, которому нужен переход. */
export function needAhead(plan: VnaPlanBefore, chain: StandChain): { take: string; put: string; pair: boolean; port: 1 | 2 | null } | null {
  if (plan.refusal && plan.refusal.code !== "no_adapter") return null;
  const numbers = (list: { number: string }[]) => `${list.slice(0, 3).map((one) => one.number).join(", ")}${list.length > 3 ? ` и ещё ${list.length - 3}` : ""}`;
  if (chain.pair?.gap) return chain.pair.choices.length ? { take: `парный переход (подойдут ${numbers(chain.pair.choices)})`, put: "Выбрать парный переход", pair: true, port: null } : null;
  const drawn = new Set([...chain.drawn[1], ...chain.drawn[2]].map((row) => row.id));
  const ports = chain.wanted.map((port) => ({ port, fit: (chain.candidates(port, 0) ?? []).filter((one) => !drawn.has(one.id)) }));
  if (!ports.length || ports.some((one) => !one.fit.length)) return null;
  return { take: ports.map(({ port, fit }) => `переход на порт ${port} ${fit[0].text} (${numbers(fit.filter((one) => one.text === fit[0].text))})`).join(", "),
    put: `переход на порт ${ports.map((one) => one.port).join(" и на порт ")}`, pair: false, port: ports[0].port };
}

/** «План замера не прочитан: сервер не ответил»: после двоеточия — со строчной, «ERP» и «ВАЦ» — как есть. */
export const planLost = (reason: string): string => `План замера не прочитан: ${/^[А-ЯЁA-Z][а-яёa-z]/u.test(reason) ? reason.charAt(0).toLowerCase() + reason.slice(1) : reason}`;

export interface AheadWords { text: string; tone?: "warn" | "danger" }
/** Поправка на переходы, когда о ней есть что сказать: «с поправкой» у каждого перехода уже стоит на схеме. */
export function correctionAhead(target: VnaBenchTarget, plan: VnaPlanBefore, numberOf: (id: string) => string): AheadWords | null {
  if (plan.refusal) return null;
  const used = target.kind === "instrument" ? [...fixtureChain(target.left), ...fixtureChain(target.right)].map((one) => ({ number: numberOf(one.instrument_id), taken: true }))
    : (plan.adapters ?? []).map((one) => ({ number: one.number, taken: one.corrected ?? one.characterized }));
  const list = (taken: boolean) => used.filter((one) => Boolean(one.taken) === taken).map((one) => one.number).filter(Boolean).join(", ");
  if (!used.length) return { text: `Не нужна: ${target.kind === "instrument" && target.pair_with ? "пара" : "изделие"} встаёт на порты без переходов` };
  const none = list(false), some = list(true);
  return none ? { tone: "warn", text: `${some ? `Учтётся на ${some}. ` : ""}Без поправки ${none}: отражение перехода войдёт в результат` } : null;
}
