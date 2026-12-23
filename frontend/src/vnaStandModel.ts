import type { ProductionInstrument } from "./api";
import { formatNumber } from "./format";
import { verdictBig } from "./vswrLegacyBorder";
import {
  fixtureChain, refusalText,
  type VnaBenchCablePart, type VnaBenchFixture, type VnaBenchFixtureChoice, type VnaBenchIdent, type VnaBenchItem, type VnaBenchPlan,
  type VnaBenchSession, type VnaBenchState, type VnaBenchTarget,
} from "./vnaBenchApi";
import type { BenchAction } from "./vnaBenchWorkflow";
import { parseServerTime } from "./serverTime";

/* Модель окна «Стенд» (VNA-T1): что нарисовано на схеме и что пишет строка состояния. Только данные, без вёрстки —
   сервер остаётся хозяином команд и вердиктов, здесь выводится лишь то, что оператор видит. */

/** Звено или блок стенда: номер, артикул, зав. №, ГРН и настоящая серия («3,5 мм розетка», не ключ стыковки). */
export interface StandPart extends VnaBenchIdent { number: string; text: string; name?: string }

export interface ReplaceItem { key: string; number: string; text: string; note: string; on: boolean; pick: () => void; ident?: VnaBenchIdent }
/** «заменить ▾» у звена или «добавить переход» в пустом месте. */
export interface ReplaceSpec { label: string; summary: string; items: ReplaceItem[] }

export interface StandLink extends StandPart { key: string; id: string; side: "left" | "right"; index: number; auto: boolean; replace: ReplaceSpec | null;
  /** Тихая причина вместо «заменить ▾», когда менять не на что: оператор не гадает, почему управления нет; рядом — ссылка
   *  на реестр СИ (следующее настоящее действие, а не мёртвая строка). */
  note?: string;
  /** Звено, из-за которого замер невозможен: причина словами сервера («годен только до 4 ГГц, а норма изделия — до 6 ГГц»). */
  fault?: string }
export interface StandPort { port: 1 | 2; cables: StandPart[]; permanent: StandPart[] }
export interface StandItem extends VnaBenchIdent { title: string; ends: string; kind: "instrument" | "assembly" | "adhoc" }
export interface StandChain {
  source: "session" | "card" | "none";
  ports: [StandPort, StandPort];
  left: StandLink[]; right: StandLink[];
  /** Пустая сторона: «добавить переход» (только у СИ) или null. */
  direct: { left: ReplaceSpec | null; right: ReplaceSpec | null };
  item: StandItem | null;
  /** «⇄ поменять порты местами»: есть, когда оба порта стоят на переходах, подходящих и другому порту. */
  swap: (() => void) | null;
  /** Что мешает замеру на самой схеме: звено с причиной или незаполненное место; null — ничего. */
  block: StandBlock | null;
}

/** Отказ плана, привязанный к схеме. `incomplete` — на порту не хватает перехода (жёлтое: место ещё не заполнено);
 *  `block` — настоящая помеха (красное): звенья `faults` не годятся (у каждого — своя причина) или (без звеньев) причина у кнопки. */
export interface StandFault { key: string; number: string; side: "left" | "right"; cause: string }
export interface StandBlock { kind: "incomplete" | "block"; cause: string; faults?: StandFault[]; side?: "left" | "right";
  /** Части отказа, которые не назвали ни одно звено схемы: их говорит строка у кнопки. */
  rest?: string }

/** Ссылка на реестр СИ — когда заменить звено нечем. */
export const REGISTRY_HREF = "?section=references&tab=ob_measuring";

const escapeRe = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Отказ плана → место на схеме. Сервер называет звено номером («Переход СИ.027 годен только до 4 ГГц…»), несколько звеньев —
 *  через «; » (`adapter_uncharacterized`): каждое названное звено красное со своей частью причины, без повтора своего номера.
 *  «no_adapter» — место ещё не заполнено. */
export function standBlock(plan: VnaBenchPlan | null, left: StandLink[], right: StandLink[]): StandBlock | null {
  const refusal = plan?.refusal;
  if (!refusal || refusal.code === "other_calibration") return null;
  const cause = refusalText(refusal);
  if (refusal.code === "no_adapter") {
    const side = !left.length && right.length ? "left" : !right.length && left.length ? "right" : undefined;
    return { kind: "incomplete", cause, ...(side ? { side } : {}) };
  }
  const links = [...left, ...right].filter((entry) => entry.number);
  const faults: StandFault[] = [];
  const rest: string[] = [];
  for (const part of cause.split(/;\s+/).map((text) => text.trim()).filter(Boolean)) {
    const link = links.find((entry) => new RegExp(`(^|[^\\p{L}\\d.])${escapeRe(entry.number)}(?![\\d])`, "u").test(part));
    if (!link) { rest.push(part); continue; }
    const own = part.replace(new RegExp(`^(?:Переход\\s+|Оснастка\\s+)?${escapeRe(link.number)}\\s*[:—-]?\\s*`, "u"), "").trim() || part;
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

/** «Не используется» — переход не предлагают и не рисуют кандидатом (владелец 21.12.2026). */
export const isUnused = (fixtures: ProductionInstrument[] | null | undefined, id: string): boolean =>
  fixtures?.find((card) => card.id === id)?.status === "Не используется";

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
  locked: boolean;
  onSide: (side: "left" | "right", value: VnaBenchFixture[] | null) => void;
  onPorts: (ports: { port1?: string | null; port2?: string | null }) => void;
}

/** Схема стенда: то же, что `BenchChain` (порядок и состав звеньев), плюс кабели из скелета, когда сеанса нет. */
export function buildStandChain(input: StandInput): StandChain {
  const { state, session, target, plan, fixtures, suggested, locked, onSide, onPorts } = input;
  const base = standPorts(state, session);
  const instrument = target?.kind === "instrument";
  const choices = [...(suggested?.choices.left ?? []), ...(suggested?.choices.right ?? [])];
  const nameOf = (id: string): StandPart => {
    const choice = choices.find((entry) => entry.instrument_id === id);
    if (choice) return { number: choice.number, text: choice.text, article: choice.article, serial_number: choice.serial_number, grn: choice.grn };
    const card = fixtures?.find((entry) => entry.id === id);
    return { number: card?.inventory_number ?? "…", text: card?.name ?? "", article: card?.article, serial_number: card?.serial_number, grn: card?.warehouse_grn };
  };
  const chosenPorts = { port1: target && target.kind !== "instrument" ? target.port1 ?? session?.ports?.port1 : null,
    port2: target && target.kind !== "instrument" ? target.port2 ?? session?.ports?.port2 : null };
  const planned = (end: "A" | "B") => (plan?.adapters ?? []).find((adapter) => adapter.end === end)?.instrument_id ?? "";
  const boxesOf = (side: "left" | "right"): Omit<StandLink, "replace">[] => {
    if (!target || !plan) return [];
    if (instrument) {
      return fixtureChain(target[side]).map((fixture, index) => ({ key: `${side}-${fixture.instrument_id}-${index}`, id: fixture.instrument_id,
        ...nameOf(fixture.instrument_id), auto: Boolean(suggested?.ids.has(fixture.instrument_id)), side, index }));
    }
    return (plan.adapters ?? []).filter((adapter) => adapter.end === (side === "left" ? "A" : "B")).map((adapter, index) => ({
      key: `${side}-${adapter.instrument_id}-${index}`, id: adapter.instrument_id, number: adapter.number, text: adapter.text || adapter.name, side, index,
      article: adapter.article, serial_number: adapter.serial_number, grn: adapter.grn,
      auto: !chosenPorts[side === "left" ? "port1" : "port2"] && !plan.chain?.manual }));
  };
  function replaceOf(box: { side: "left" | "right"; id: string | null }, count: number): ReplaceSpec | null {
    if (locked || !target || !plan) return null;
    if (instrument) {
      const options = (suggested?.choices[box.side] ?? []).filter((option) => option.instrument_id === box.id || !isUnused(fixtures, option.instrument_id));
      if (!options.length || count > 1) return null;
      return { label: box.id ? `Заменить ${nameOf(box.id).number}` : `Переход ${box.side === "left" ? "слева" : "справа"}`,
        summary: box.id ? "заменить" : "добавить переход", items: [
          ...options.map((option) => ({ key: option.instrument_id, number: option.number, text: option.text, ident: option, on: option.instrument_id === box.id,
            note: option.measured ? "снят — поправка учтётся" : "померить сначала",
            pick: () => onSide(box.side, [{ instrument_id: option.instrument_id, reversed: option.reversed }]) })),
          { key: "", number: "напрямую", text: "без перехода", on: !box.id, note: "", pick: () => onSide(box.side, null) },
        ] };
    }
    const port = box.side === "left" ? "port1" : "port2";
    const options = (plan.adapter_choices?.[port] ?? []).filter((option) => option.instrument_id === box.id || !isUnused(fixtures, option.instrument_id));
    // Пустой порт с подходящими переходами — «добавить переход» (так же, как раньше выбирали из списка порта).
    if (options.length < (box.id ? 2 : 1)) return null;
    const port1 = planned("A"), port2 = planned("B");
    return { label: box.id ? `Заменить ${options.find((option) => option.instrument_id === box.id)?.number ?? "переход"}` : `Переход ${box.side === "left" ? "порта 1" : "порта 2"}`,
      summary: box.id ? "заменить" : "добавить переход",
      items: options.map((option) => ({ key: option.instrument_id, number: option.number, text: option.text, ident: option, on: option.instrument_id === box.id, note: "",
        pick: () => onPorts(port === "port1" ? { port1: option.instrument_id, port2 } : { port1, port2: option.instrument_id }) })) };
  }
  const withReplace = (side: "left" | "right"): StandLink[] => {
    const boxes = boxesOf(side);
    return boxes.map((box) => { const replace = replaceOf(box, boxes.length);
      return { ...box, replace, ...(!replace && !locked ? { note: "другого подходящего нет" } : {}) }; });
  };
  const block = target ? standBlock(plan, withReplace("left"), withReplace("right")) : null;
  const marked = (side: "left" | "right") => withReplace(side).map((link) => {
    const fault = block?.faults?.find((entry) => entry.key === link.key);
    return fault ? { ...link, fault: fault.cause } : link;
  });
  const left = marked("left"), right = marked("right");
  const item: StandItem | null = target ? {
    title: input.itemTitle, kind: target.kind,
    // У СИ стороны — его маркировка («сторона 1» в подсказке сервера и протоколе), у КБ и своей сборки — А и Б.
    ends: target.kind === "instrument" ? "сторона 1 ↔ сторона 2" : "сторона А ↔ сторона Б",
    ...(target.kind === "instrument" ? { article: input.targetCard?.article || fixtures?.find((card) => card.id === target.instrument_id)?.article || "",
      grn: input.targetCard?.grn || fixtures?.find((card) => card.id === target.instrument_id)?.warehouse_grn || "",
      serial_number: target.serial_number } : {}),
  } : null;
  const choices1 = plan?.adapter_choices?.port1 ?? [], choices2 = plan?.adapter_choices?.port2 ?? [];
  const mounted1 = planned("A"), mounted2 = planned("B");
  const swappable = !locked && target !== null && !instrument && Boolean(mounted1 && mounted2)
    && choices1.some((entry) => entry.instrument_id === mounted2) && choices2.some((entry) => entry.instrument_id === mounted1);
  return { source: base.source, ports: base.ports, left, right, item, block, swap: swappable ? () => onPorts({ port1: mounted2, port2: mounted1 }) : null,
    direct: { left: left.length ? null : replaceOf({ side: "left", id: null }, 0), right: right.length ? null : replaceOf({ side: "right", id: null }, 0) } };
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
  /** Отказ плана на схеме (`standBlock`): строка называет состояние, причина — на звене или у кнопки. */
  block?: StandBlock | null;
}

const tonesOf: Record<string, StandTone> = { ok: "ok", danger: "danger", warn: "warn" };

/** Одно предложение: что сейчас со стендом. Порядок — от того, что мешает всему, к тому, что мешает именно этому замеру. */
/** Последняя еженедельная или ежемесячная проверка ВАЦ не пройдена; чем именно и что делать — справа в той же строке. */
export const MEASUREMENTS_STOPPED = "Замеры остановлены";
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
  if (session?.state === "recovery_required") return session.can_retry
    ? { tone: "warn", text: "Последний шаг не выполнен" } : { tone: "danger", text: "Сеанс остановлен — его нужно прервать" };
  // Идёт замер изделия: строка называет, что меряют (команда агента — та же развёртка).
  if (running && target) return { tone: "neutral", text: `Идёт замер ${input.targetTitle ?? ""}`.trim() };
  if (session?.command) return { tone: "neutral", text: `Выполняется: ${session.command.label}` };
  if (device.warmup_min !== null && device.warmup_min < 40) return { tone: "warn", text: `Идёт прогрев: ещё ${formatNumber(40 - device.warmup_min)} мин` };
  if (gate && (!session || action.kind === "wait")) return { tone: "warn", text: gate };
  if (!session) return { tone: "neutral", text: "Сеанс не открыт — откройте сеанс, затем калибровка АКМ" };
  if (action.kind === "wait") return { tone: "neutral", text: action.reason ?? action.label };
  if (action.kind === "check") return { tone: "warn", text: "Проверка ВАЦ не закончена — ждёт подключения меры" };
  if (action.kind === "step") {
    const base = action.label.startsWith("Откалибровать заново") ? "Калибровка недействительна — откалибруйте АКМ заново" : "Нужна калибровка АКМ";
    return { tone: "warn", text: gate ? `${base} — ${gate.charAt(0).toLowerCase()}${gate.slice(1)}` : base };
  }
  if (gate && !item?.verdict?.final) return { tone: "warn", text: gate };
  // Сервер откажет любому замеру: «Стенд готов» было бы неправдой. Итог уже сделанного замера остаётся на месте.
  if (state.due?.some((due) => due.status === "failed") && !item?.verdict?.final) return { tone: "danger", text: MEASUREMENTS_STOPPED };
  if (action.kind === "open") return { tone: "warn", text: "Калибровка не годится этому объекту — нужен новый сеанс" };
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
  return { tone: "neutral", text: "Готов к замеру" };
}

/** Доля оставшегося времени калибровки 0…1; null — калибровки нет или сроки неизвестны. */
export function calibrationLeft(calibration: VnaBenchState["calibration"], now: number): number | null {
  if (!calibration.valid || !calibration.calibrated_at || !calibration.valid_until) return null;
  const from = parseServerTime(calibration.calibrated_at)?.getTime() ?? Number.NaN, to = parseServerTime(calibration.valid_until)?.getTime() ?? Number.NaN;
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
  return Math.min(1, Math.max(0, (to - now) / (to - from)));
}
