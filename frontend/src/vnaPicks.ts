import { fixtureChain, withSide } from "./vnaBenchApi";
import type { VnaBenchFixture, VnaBenchFixtureChoice, VnaBenchState, VnaBenchTarget, VnaPlanParts, VnaStandLinkInput } from "./vnaBenchApi";
import { benchTargetKey, saidLinks } from "./vnaBenchWorkflow";
import type { StandChosen } from "./vnaStandModel";

/* Переходы, которые человек выбрал до сеанса, — предложение для стенда, по портам. Что стоит на самом деле, говорит стенд сеанса (и «из
   прошлого раза» тоже): то же — подтвердить, другое — снять и поставить, пусто — поставить. Сервер меряет по показанному плану, а не по
   стенду, поэтому выбор сам по себе не теряется: его отпускает человек или окно говорит, что он сброшен. */

export type Port = 1 | 2;
/** `ids` — что выбрано, `rows` — вся цепочка порта с ним. */
export interface PortPick { ids: string[]; rows: StandChosen[] }
export interface Picks { key: string; ports: Partial<Record<Port, PortPick>>;
  /** СИ: что подобрано порту, которого человек не трогал. */
  rest: { left: VnaBenchFixture[] | null; right: VnaBenchFixture[] | null } }
const PORTS = [1, 2] as const, sideOf = (port: Port) => port === 1 ? "left" as const : "right" as const;
const linksOf = (state: VnaBenchState | null | undefined, port: Port) => state?.session?.status === "open" ? state.stand?.links?.find((entry) => entry.port === port)?.links ?? [] : [];
const has = (links: readonly { instrument_id: string }[], ids: readonly string[]) => ids.every((id) => links.some((link) => link.instrument_id === id));

/** Порты, на которых выбранное ещё не стоит: не подтверждённое «из прошлого раза» — не стоит. */
export function pendingPicks(picks: Picks | null, state: VnaBenchState | null | undefined): Partial<Record<Port, PortPick>> {
  const open: Partial<Record<Port, PortPick>> = {};
  for (const port of PORTS) { const pick = picks?.ports[port], links = linksOf(state, port);
    if (pick && !(has(links, pick.ids) && !links.some((link) => link.carried_over))) open[port] = pick; }
  return open;
}
/** Выбор поверх цели, которая уже следует стенду. Порт, где выбранное стоит, ведёт стенд; своя сборка называет переход и дальше — без его
 *  файла сервер сам такой не возьмёт. `offer` — подбор СИ: что поставить на порт, которого человек не трогал. */
export function withPicks(target: VnaBenchTarget, picks: Picks, state: VnaBenchState | null | undefined, offer: Record<"left" | "right", VnaBenchFixtureChoice[]> | null = null): VnaBenchTarget {
  const open = pendingPicks(picks, state);
  if (target.kind === "assembly") return { ...target, ...(open[1] ? { port1: open[1].ids[0] } : {}), ...(open[2] ? { port2: open[2].ids[0] } : {}) };
  if (target.kind === "adhoc") { const next = { ...target, ...(picks.ports[1] ? { chain1: picks.ports[1].rows.map((row) => row.id) } : {}), ...(picks.ports[2] ? { chain2: picks.ports[2].rows.map((row) => row.id) } : {}) };
    delete next.chain_confirmed; return next; }
  if (!open[1] && !open[2] && !target.pair_with) return target;   // паре сервер не подбирает: показанное ей для другого порта остаётся предложением
  const next = { ...target }, taken = new Set(PORTS.flatMap((port) => open[port]?.rows.map((row) => row.id) ?? []));
  for (const port of PORTS) { const side = sideOf(port), pick = open[port];
    if (pick) { next[side] = pick.rows.map((row) => withSide({ instrument_id: row.id }, row.reversed)); continue; }
    // Один переход на два порта не поставить: выбранный здесь занят другим портом.
    const free = (list: readonly VnaBenchFixture[]) => list.length > 0 && !list.some((one) => taken.has(one.instrument_id));
    const own = fixtureChain(next[side]), other = offer?.[side].find((one) => one.measured && !taken.has(one.instrument_id));
    next[side] = free(own) ? saidLinks(own) : free(picks.rest[side] ?? []) ? picks.rest[side] : other ? saidLinks([{ instrument_id: other.instrument_id, reversed: other.reversed }]) : null; }
  return next;
}
/** Выбор на порту: `next` — цель с ним, `found` — принятый план, из него — чем переход назван. */
export function pickPort(was: Picks | null, next: VnaBenchTarget, plan: VnaPlanParts, port: Port, links: readonly VnaStandLinkInput[], stood: ReadonlySet<string>): Picks {
  const planned = (plan.adapters ?? []).filter((one) => one.end === (port === 1 ? "A" : "B")), known = (id: string): StandChosen => { const one = planned.find((entry) => entry.instrument_id === id);
    return { id, number: one?.number ?? "…", name: one?.name, text: one?.text ?? "", article: one?.article, serial_number: one?.serial_number, grn: one?.grn, reversed: one?.reversed ?? links.find((link) => link.instrument_id === id)?.reversed ?? null }; };
  const fresh = links.map((link) => link.instrument_id).filter((id) => !stood.has(id)), ids = fresh.length ? fresh : links.map((link) => link.instrument_id);
  // КБ: сервер может поставить перед выбранным ещё один — цепочка порта та, что в плане.
  const rows = next.kind === "assembly" && planned.length ? planned.map((one) => known(one.instrument_id)) : links.map((link) => known(link.instrument_id));
  const key = benchTargetKey(next), before = was?.key === key ? was.ports : {};
  return { key, ports: { ...before, [port]: { ids: [...new Set([...ids, ...(before[port]?.ids ?? []).filter((id) => rows.some((row) => row.id === id))])], rows } },
    rest: next.kind === "instrument" ? { left: saidLinks(next.left), right: saidLinks(next.right) } : { left: null, right: null } };
}
/** Свою цепочку правят списком: порт, где выбранное осталось, — по списку, остальное человек заменил сам. */
export function withLists(picks: Picks, lists: readonly [string[], string[]] | null, known: (id: string) => StandChosen): Picks | null {
  const ports: Picks["ports"] = {};
  for (const port of PORTS) { const pick = picks.ports[port], list = lists?.[port - 1];
    if (pick && list && pick.ids.every((id) => list.includes(id))) ports[port] = { ...pick, rows: list.map((id) => pick.rows.find((row) => row.id === id) ?? known(id)) }; }
  return ports[1] || ports[2] ? { ...picks, ports } : null;
}
/** Порты записаны на стенд. Поставили выбранное — дальше ведёт стенд; сняли — выбранное ещё впереди; поставили другое — человек передумал,
 *  и окно говорит об этом (`said`). */
export function afterWrite(picks: Picks, target: VnaBenchTarget, written: ReadonlyMap<Port, readonly { instrument_id: string }[]>): { picks: Picks | null; said: string } {
  const ports = { ...picks.ports }, said: string[] = [];
  for (const [port, links] of written) { const pick = ports[port];
    if (!pick || !links.length || has(links, pick.ids) && target.kind === "adhoc") continue;
    if (!has(links, pick.ids)) said.push(`порт ${port}: вместо выбранного до сеанса ${numbersOf(pick)} — то, что записано на стенде`);
    delete ports[port]; }
  return { picks: ports[1] || ports[2] || target.kind === "instrument" && target.pair_with ? { ...picks, ports } : null, said: capital(said.join("; ")) };
}
const numbersOf = (pick: PortPick) => pick.rows.filter((row) => pick.ids.includes(row.id)).map((row) => row.number).join(", ");
const capital = (text: string) => text && `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
/** «Выбор сброшен: ВО.946 на порту 1 — …»; "" — сбрасывать было нечего. */
export const dropped = (ports: Partial<Record<Port, PortPick>> | undefined, why: string): string => { const list = PORTS.filter((port) => ports?.[port]).map((port) => `${numbersOf(ports![port]!)} на порту ${port}`);
  return list.length ? `Выбор сброшен: ${list.join(", ")} — ${why}` : ""; };
