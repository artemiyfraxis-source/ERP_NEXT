import { useEffect, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { fixtureChain, refusalText, vnaBenchApi } from "./vnaBenchApi";
import type { VnaBenchFixtureChoice, VnaBenchSessionInput, VnaBenchState, VnaBenchTarget, VnaPlanBefore } from "./vnaBenchApi";
import { saidLinks } from "./vnaBenchWorkflow";
import { settledPlan, type StandChain } from "./vnaStandModel";

/* План замера до сеанса (`POST /plan`, #1649): что поставить на порты и что мешает — пока ничего не откалибровано. Только показ: цель, план и
   выбор окна он не трогает, в сеанс ничего не уносит, прибору ничего не отправляется, на сервере ничего не пишется. */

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
/** План СИ — в два вопроса, как и в сеансе: сервер подбирает переходы по разъёмам, потом считает замер через них. */
export async function planAhead(ask: Ask, target: VnaBenchTarget, fields: VnaBenchSessionInput): Promise<PlanBefore> {
  const answer = await ask(fields, target), offer = answer.fixture_suggestion;
  if (target.kind !== "instrument" || target.pair_with || !offer || !offer.left.length && !offer.right.length) return { ...readAhead(answer), target, suggested: null };
  const picked: VnaBenchTarget = { ...target, left: saidLinks(offer.left), right: saidLinks(offer.right) };
  return { ...readAhead(await ask(fields, picked)), target: picked, suggested: { choices: offer.choices, ids: new Set([...offer.left, ...offer.right].map((one) => one.instrument_id)) } };
}
/** Сервер старше #1649 такого вопроса не знает — окно остаётся прежним. */
export const unknownRoute = (reason: unknown): boolean => reason instanceof ApiError && (reason.status === 405 || reason.status === 404 && reason.message === "Not Found");

/** Что из состояния стенда решает, откроется ли сеанс (`_free_station`). Своя занятость окна сюда не входит: она меняется от каждого нажатия. */
export const benchKey = ({ device, restore_fence }: VnaBenchState): string => JSON.stringify([device.bound_agent_id ?? "", device.agent_online, device.vna_online ?? null, device.s2vna_ready, device.refusal?.code ?? "", Boolean(restore_fence)]);
const looksFree = ({ device, restore_fence }: VnaBenchState) => device.agent_online && device.vna_online !== false && !device.refusal && !restore_fence;

interface Asked { found: PlanBefore | null; error: string; at: VnaBenchState | null;
  /** Сеанс не открылся, а план говорит, что открыть можно: переспросим ещё раз, прежде чем убрать отказ. С какого момента (0 — нет): сразу
   *  после отказа состояние читается вне очереди, и без паузы слова мелькнули бы на долю секунды. */
  doubt: number }
/** Сколько отказ стоит самое меньшее; следующее чтение состояния — через 10 с. */
const READ_MS = 5000;
const NOTHING: Asked = { found: null, error: "", at: null, doubt: 0 };
/** `target` null — показывать нечего (сеанс открыт, изделие не выбрано). План спрашивается, когда выбрали изделие или сменили «на кабеле / снят»;
 *  ещё раз — когда изменилось состояние стенда или сеанс не открылся. Запись трассы с карточки прибора в состоянии не видна: пока отказ
 *  стоит, а стенд с виду свободен, он перепроверяется вместе с чтением состояния; на скрытой странице — нет. `freed` — отказ снят. */
export function usePlanBefore(target: VnaBenchTarget | null, fields: VnaBenchSessionInput, state: VnaBenchState, openError: string, freed: () => void) {
  const [seen, setSeen] = useState<Asked>(NOTHING), [known, setKnown] = useState(true), [attempt, setAttempt] = useState(0), [hidden, setHidden] = useState(() => document.hidden);
  const about = target && known ? bareTarget(target) : null, bench = benchKey(state);
  const now = { key: about ? JSON.stringify([about, fields, attempt]) : "", bench, openError, tick: (seen.found?.closed || seen.doubt && openError && Date.now() - seen.doubt >= READ_MS) && !hidden && looksFree(state) && state !== seen.at ? state : null };
  const was = useRef<typeof now>({ ...now, key: "" }), request = useRef(0), waiting = useRef(false);
  useEffect(() => () => { request.current += 1; }, []);
  useEffect(() => { const look = () => setHidden(document.hidden); document.addEventListener("visibilitychange", look); return () => document.removeEventListener("visibilitychange", look); }, []);
  useEffect(() => {
    const before = was.current;
    was.current = now;
    if (!about) { request.current += 1; waiting.current = false; setSeen(NOTHING); return; }
    const fresh = now.key !== before.key, changed = now.bench !== before.bench || Boolean(now.openError) && now.openError !== before.openError;
    if (!fresh && !changed && !(now.tick && !waiting.current)) return;
    const mine = ++request.current, still = () => mine === request.current, old = fresh ? null : seen.found;
    waiting.current = true;
    if (!old) setSeen(NOTHING);
    // Тот же вопрос ещё раз: прежний план остаётся на экране, пока нет нового ответа.
    (old ? vnaBenchApi.planBefore(fields, old.target).then((answer): PlanBefore => ({ ...old, ...readAhead(answer) })) : planAhead(vnaBenchApi.planBefore, about, fields)).then((found) => {
      if (!still()) return;
      setSeen({ found, error: "", at: state, doubt: !found.closed && changed && now.openError ? Date.now() : 0 });
      if (!found.closed && (old?.closed || !fresh && !changed && seen.doubt)) freed();
    }, (reason) => {
      if (!still()) return;
      if (unknownRoute(reason)) setKnown(false);
      // Ответа нет, план об изделии прежний. Стенд другой — прежняя причина уже ни при чём; тот же — она стоит, и следующее чтение переспросит.
      else setSeen((shown) => old ? { ...shown, found: { ...old, closed: changed ? "" : old.closed }, at: state } : { ...NOTHING, error: failureText(reason, "Не удалось составить план замера") });
    }).finally(() => { if (still()) waiting.current = false; });
  }, [now.key, now.bench, now.openError, now.tick]);
  return { found: about ? seen.found : null, error: about ? seen.error : "", known, retry: () => setAttempt((value) => value + 1) };
}

/** Чего плану не хватает и что выбирают уже в сеансе; null — выбирать нечего. */
export function needAhead(plan: VnaPlanBefore, chain: StandChain): { take: string; put: string; pair: boolean } | null {
  if (plan.refusal && plan.refusal.code !== "no_adapter") return null;
  const numbers = (list: { number: string }[]) => `${list.slice(0, 3).map((one) => one.number).join(", ")}${list.length > 3 ? ` и ещё ${list.length - 3}` : ""}`;
  if (chain.pair?.gap) return chain.pair.choices.length ? { take: `парный переход (подойдут ${numbers(chain.pair.choices)})`, put: "Выбрать парный переход", pair: true } : null;
  const drawn = new Set([...chain.drawn[1], ...chain.drawn[2]].map((row) => row.id));
  const ports = chain.wanted.map((port) => ({ port, fit: (chain.candidates(port, 0) ?? []).filter((one) => !drawn.has(one.id)) }));
  if (!ports.length || ports.some((one) => !one.fit.length)) return null;
  return { take: ports.map(({ port, fit }) => `переход на порт ${port} ${fit[0].text} (${numbers(fit.filter((one) => one.text === fit[0].text))})`).join(", "),
    put: `переход на порт ${ports.map((one) => one.port).join(" и на порт ")}`, pair: false };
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
