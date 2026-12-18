/*
 * Заливка компаундом и одинаковые концы «× N» (389К.3, G3, 17.12.2026). Только по правилам генератора 3 (`genRules`).
 *
 * Компаунд и герметик различаются по строке состава целиком — тип, наименование, артикул и название из справочника
 * («ЭЗК-6» с названием «Компаунд»): компаунд — заливка (карта POT_COMPOUND, операция `pot` контракта сборщика ЭТК: места и
 * компаунд — строка состава целиком, нормы расхода нет); герметик — «Герметизация» (SEAL), как было. Места заливки — концы
 * с выбранными разъёмами (по умолчанию паяные одноконтактные: бананы, наконечники).
 *
 * Одинаковые концы одного ПФ (тот же разъём, монтаж, карта, терминал или провод, зачистка, контакты, те же операции) —
 * одна операция «× N» на каждый шаг конца (`epIds`, `units`, `groupEnds` — таблица «обозначение, провод, контакт»).
 * Концы, что отличаются хоть чем-то, остаются отдельными операциями. Метки и маркировка — по концам, как были.
 * Копия разъёма в форме (d3): «Копировать разъём…» с числом копий — независимые концы с тем же разъёмом и настройками.
 */
import { normalizeArt_, type Comp, type Endpoint, type GenState, type OpSpec } from "./tcGenLogic";

export const POT_CODE_ = "POT_COMPOUND";
/** Типы операций, которые сборщик ЭТК умеет «× N» (контракт T2: `epIds`). */
export const GROUP_TYPES_ = new Set(["solderConn", "insTerm", "prsTerm", "insHousing"]);

const COMPOUND_RE_ = /компаунд|compound|(?<![а-яёa-z])эзк[\s-]?\d|заливочн|potting/i;
const SEALANT_RE_ = /герметик|силагерм|sealant/i;
const text_ = (c: Comp) => `${c.type || ""} ${c.name || ""} ${c.art || ""} ${c.title || ""}`;
const artOf_ = (c: Comp) => c.art || c.name || "";

/** Строка состава — компаунд для заливки (по любому из полей, включая название из справочника). */
export const isCompound_ = (c: Comp) => COMPOUND_RE_.test(text_(c)) && !/провод|кабель|wire|cable/i.test(c.type || "");
/** Герметик (клей-герметик, «Герметизация»): не компаунд. */
export const isSealant_ = (c: Comp) => SEALANT_RE_.test(text_(c)) && !isCompound_(c);
export const compoundRows_ = (comps: Comp[]) => comps.filter(isCompound_);

/** «Заливка компаундом» формы. `mat` — артикул строки состава (пусто — первая строка компаунда); `conns` — артикулы
 *  разъёмов, концы которых заливаются (null — сам: паяные одноконтактные). Нет поля — заливка включена, если в составе
 *  есть компаунд. */
export type PotState = { on: boolean; mat: string; conns: string[] | null };

export function potMaterial_(comps: Comp[], pot: PotState): { comp: Comp | null; gone: boolean } {
  const rows = compoundRows_(comps);
  if (pot.mat.trim()) {
    const key = normalizeArt_(pot.mat);
    const comp = comps.find((c) => normalizeArt_(artOf_(c)) === key) || null;
    return { comp, gone: !comp };
  }
  return { comp: rows[0] || null, gone: false };
}

/** Концы, что заливаются: по выбранным артикулам разъёмов; не выбраны — `auto` (паяные одноконтактные). */
export function potEnds_(eps: Endpoint[], pot: PotState, connArt: (ep: Endpoint) => string, auto: (ep: Endpoint) => boolean): Endpoint[] {
  if (pot.conns === null) return eps.filter(auto);
  const keys = new Set(pot.conns.map(normalizeArt_));
  return eps.filter((ep) => !!ep.connId && keys.has(normalizeArt_(connArt(ep))));
}

const PLACES_ = (n: number) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? "место" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "места" : "мест"}`;

/** Операция заливки (`pot`): места — концы, компаунд — строка состава целиком на изделие; `where` — куда льют («во вход провода
 *  собранных корпусов штекеров»: КБ4 СБ п.8 — выноска на ввод провода в собранный корпус вилки; чтение чертежа, ОСТ 92-8589 в
 *  репозитории нет). */
/** Связь жилы с одного контакта на другой (`Connection` генератора, только нужные поля). */
export type OtherLink = { wire: string; shield?: boolean; from: { end: string; label: string; pin: number }; to: { end: string; label: string; pin: number } };
/** Строка таблицы концов одного конца: провод (как в строке), контакт(ы) этого конца («1» или «1, 2») и `sig` — всё, чем эта жила отличается от
 *  другой на листе (артикул, сечение, цвет, длина, маркировка): строки с одинаковым `sig` неразличимы. */
export type OtherRow = { wire: string; pin: string; sig?: string };
const SHIELD_WORD_ = "Экран ";

/** Что известно о жиле строки таблицы концов: поля провода (`plain` — как на листе, без номера строки и числа), ветвь-источник, число жил кабеля,
 *  цвета и цепи по жилам и жила(ы), чей контакт стоит в этой строке (`coreAtPin`: null — не определить; не одна — несколько жил на контакте). */
export type CoreInfo = { plain: Record<string, unknown>; source: string; cores: number; coreColors: string[]; nets: string[]; coreAtPin: number[] | null };

/** Подпись жилы для общей чашки: жилы взаимозаменяемы, только если равны и известны цвет, цепь, длина и ветвь-источник. Провод в одну жилу — по
 *  своим полям; многожильный кабель — по цвету и цепи именно этой жилы (общее поле `coreColors` кабеля у всех его строк одно и то же, оно не
 *  различает). Жилу или её цвет не определить — подпись каждый раз новая (`fresh`): «любой из …» не говорится. */
export function coreSig_(info: CoreInfo, fresh: () => string): string {
  if (info.cores <= 1 && !info.coreColors.length) return JSON.stringify({ ...info.plain, source: info.source, net: info.nets[0] || "" });
  if (!info.coreAtPin || info.coreAtPin.length !== 1) return fresh();
  const k = info.coreAtPin[0], colour = info.coreColors[k] || "";
  return colour ? JSON.stringify({ art: info.plain.art, name: info.plain.name, length: info.plain.length, colour, net: info.nets[k] || "", source: info.source }) : fresh();
}

/** Другой конец провода для каждой строки таблицы одного конца (правила 5): по связи именно этого провода и этого контакта, не по контакту
 *  одному — в одной чашке может сходиться несколько проводов. Экран сравнивается по флагу связи `shield` и имени провода отдельно (в режиме
 *  топологии у связи экрана имя без « · экран»). Одна связь на строку — её; жила на двух концах и одна строка — оба через запятую;
 *  связей нет — пусто (конец без пары, не ошибка). Общая чашка (строк на контакте несколько): если жилы неразличимы на листе (один `sig`) — каждая
 *  строка называет «любой из …» (какая жила куда, по листу не отличить и не нужно); различимы (длина, цвет, маркировка) — по связям
 *  порядок не прочитать: пусто и `unclear`, сборщик предупредит, а не угадает. Не решить (число связей не сходится, провод связи не найден,
 *  контакт не число) — то же. `show` называет дальний конец («X7:3», со стороной, если обозначение то же). */
export function resolveOtherEnds_(endKey: string, rows: OtherRow[], links: OtherLink[], show: (far: { end: string; label: string; pin: number }) => string): Array<{ other: string; unclear: boolean }> {
  const near = (link: OtherLink, pin: number) => (link.from.end === endKey && link.from.pin === pin ? link.to : link.to.end === endKey && link.to.pin === pin ? link.from : null);
  const matches = (link: OtherLink, wire: string) => {
    if (wire.startsWith(SHIELD_WORD_)) {
      const base = wire.slice(SHIELD_WORD_.length);
      return !!link.shield && (link.wire === base || link.wire === `${base} · экран`);
    }
    return !link.shield && (link.wire === wire || link.wire.startsWith(`${wire} · `));
  };
  const cells = rows.map((row) => ({ row, pins: row.pin.split(/,\s*/).filter(Boolean) }));
  const result = cells.map(() => ({ others: [] as string[], unclear: false }));
  const total = new Map<string, number>(), sigs = new Map<string, Set<string>>();
  cells.forEach(({ row, pins }) => pins.forEach((pin) => {
    const key = `${row.wire}|${pin}`;
    total.set(key, (total.get(key) || 0) + 1);
    sigs.set(key, (sigs.get(key) || new Set<string>()).add(row.sig ?? ""));
  }));
  cells.forEach(({ row, pins }, at) => {
    pins.forEach((text) => {
      if (!/^\d+$/.test(text)) { result[at].unclear = true; return; }
      const pin = Number(text), key = `${row.wire}|${text}`;
      const mine = links.filter((link) => !!near(link, pin) && matches(link, row.wire));
      const any = links.some((link) => !!near(link, pin));
      const count = total.get(key) || 1;
      if (!mine.length) { if (any) result[at].unclear = true; return; }
      const ends = mine.map((link) => show(near(link, pin)!));
      if (count === 1) { result[at].others.push(ends.join(", ")); return; }
      if (count === mine.length && (sigs.get(key)?.size || 0) === 1) { result[at].others.push(`любой из ${ends.join(", ")}`); return; }
      result[at].unclear = true;
    });
  });
  return result.map((item) => (item.unclear ? { other: "", unclear: true } : { other: item.others.join("; "), unclear: false }));
}

const BARE_COMPOUND_ = /^\s*компаунд\s*$/i;
const grade_ = (comp: Comp | null): string => {
  if (!comp) return "";
  const art = artOf_(comp);
  if (art && !BARE_COMPOUND_.test(art)) return art;
  const name = (comp.name || "").replace(/^\s*компаунд\s+/i, "").trim();
  return name && !BARE_COMPOUND_.test(comp.name || "") ? name : "";
};
export function potOp_(comp: Comp | null, ends: string[], qty: number, where = "", listText = ""): OpSpec {
  const art = comp ? artOf_(comp) : "";
  return {
    type: "pot", opKey: "pot", tmplHint: POT_CODE_, cat: "Герметизация", places: Math.max(1, ends.length),
    ...(comp ? { material: { art, name: comp.name || art, qty, unit: comp.unit || "" } } : {}),
    // Марка — как в шаге листа (сборщик называет компаунд по наименованию строки): артикул «Компаунд» без марки, а наименование
    // «Компаунд ЭЗК-6» — марка в название операции тоже.
    label: `Заливка компаундом${grade_(comp) ? ` ${grade_(comp)}` : ""}${where ? ` ${where}` : ""} — ${PLACES_(ends.length)}${ends.length ? `: ${listText || rangeText_(ends)}` : ""}`,
  };
}

/** «X1…X10» для подряд идущих номеров с одной приставкой, иначе через запятую; «X1…X10, X12». */
export function rangeText_(names: string[]): string {
  const out: string[] = [];
  let run: Array<{ pre: string; n: number; text: string }> = [];
  const flush = () => {
    if (run.length >= 3) out.push(`${run[0].text}…${run[run.length - 1].text}`);
    else out.push(...run.map((x) => x.text));
    run = [];
  };
  names.forEach((text) => {
    const m = /^(.*?)(\d+)$/.exec(text);
    const item = m ? { pre: m[1], n: Number(m[2]), text } : null;
    const last = run[run.length - 1];
    if (item && last && last.pre === item.pre && item.n === last.n + 1) { run.push(item); return; }
    flush();
    if (item) run.push(item); else out.push(text);
  });
  flush();
  return out.join(", ");
}

/** Группировка концов: чья операция (id конца или null — не конца), подпись конца (null — конец в группу не входит),
 *  подпись операции (карта, время, детали — всё, кроме ключа, названия и самого конца), имя конца для названия. */
export type GroupCtx = {
  ownerOf: (op: OpSpec) => string | null;
  endSig: (epId: string) => string | null;
  opSig: (op: OpSpec) => string;
  nameOf: (epId: string) => string;
  sideWord: (op: OpSpec) => string;
};

/** Одинаковые концы одного ПФ — операцией «× N» на каждый шаг; первая операция группы стоит на месте первой из своих. */
export function groupEndOps_(ops: OpSpec[], ctx: GroupCtx): OpSpec[] {
  const owned = new Map<string, number[]>();
  ops.forEach((op, i) => {
    const id = ctx.ownerOf(op);
    if (id) owned.set(id, [...(owned.get(id) || []), i]);
  });
  const buckets = new Map<string, string[]>();
  owned.forEach((idxs, id) => {
    const list = idxs.map((i) => ops[i]);
    if (!list.every((op) => GROUP_TYPES_.has(op.type)) || new Set(list.map((op) => op.pf || "")).size !== 1) return;
    const sig = ctx.endSig(id);
    if (sig === null) return;
    const key = JSON.stringify([list[0].pf || "", list[0].side || "", sig, list.map(ctx.opSig)]);
    buckets.set(key, [...(buckets.get(key) || []), id]);
  });
  const replace = new Map<number, OpSpec>(), drop = new Set<number>();
  buckets.forEach((ids) => {
    if (ids.length < 2) return;
    const steps = owned.get(ids[0])!.length;
    for (let k = 0; k < steps; k++) {
      const at = ids.map((id) => owned.get(id)![k]);
      const first = ops[at[0]];
      const names = ids.map(ctx.nameOf);
      const tag = rangeText_(names);
      const own = ctx.nameOf(ids[0]);
      const pos = first.label.indexOf(own);
      // Имя одиночной операции уже может нести сторону («X1 (сторона А)», правила 5): второй раз её не пишем.
      const named = pos >= 0 && first.label.slice(pos + own.length).startsWith(" (сторона ");
      const side = named ? "" : ctx.sideWord(first);
      const head = `${tag} × ${ids.length}${side ? ` (${side})` : ""}`;
      const label = pos >= 0 ? `${first.label.slice(0, pos)}${head}${first.label.slice(pos + own.length)}` : `${first.label} — ${head}`;
      const { epId: _epId, ...rest } = first;
      replace.set(Math.min(...at), { ...rest, opKey: `${first.opKey}G`, tmplFrom: first.opKey, epIds: ids, units: ids.length, label,
        ...(at.some((i) => ops[i].firstTerm) ? { firstTerm: true } : {}) });
      at.forEach((i) => { if (i !== Math.min(...at)) drop.add(i); });
    }
  });
  if (!replace.size) return ops;
  return ops.flatMap((op, i) => (drop.has(i) ? [] : [replace.get(i) || op]));
}

/** Следующие свободные обозначения по образцу «X1» (приставка и номер), пропуская занятые; без номера — пусто. */
export function nextDesignations_(label: string, taken: string[], count: number): string[] {
  const m = /^(.*?)(\d+)$/.exec(label.trim());
  if (!m) return Array.from({ length: count }, () => "");
  const busy = new Set(taken.map((t) => t.trim().toLowerCase()));
  const out: string[] = [];
  let n = Number(m[2]);
  while (out.length < count) {
    n++;
    const name = `${m[1]}${n}`;
    if (busy.has(name.toLowerCase())) continue;
    busy.add(name.toLowerCase());
    out.push(name);
  }
  return out;
}

/** Копии разъёма (d3): тот же разъём, монтаж, карта, терминал, зачистка, ТУТ и детали корпуса — независимые концы в конце
 *  своей стороны (порядковые номера остальных не сдвигаются). Провода, контакты и обозначение не копируются: обозначение —
 *  следующее свободное по образцу на СВОЕЙ стороне («X1» → X2, X3…; КД «Xn → Xn»: те же X2… есть и на другой стороне),
 *  контакты задаются в распиновке. */
export function copyEndpoint_(S: GenState, id: string, count: number): GenState {
  const src = S.endpoints.find((e) => e.id === id);
  const n = Math.max(0, Math.min(200, Math.floor(count)));
  if (!src || !n) return S;
  const { pins: _pins, pinChecked: _checked, doublePins: _double, kdBranch: _branch, label: _label, ...keep } = src;
  const names = nextDesignations_(src.label || "", S.endpoints.filter((e) => e.side === src.side).map((e) => e.label || ""), n);
  const copies: Endpoint[] = names.map((label, i) => ({ ...keep, id: `e${S.nextEndpointId + i}`, wireIdxs: [], label,
    ...(src.housingParts ? { housingParts: src.housingParts.map((p) => ({ ...p })) } : {}) }));
  return { ...S, endpoints: [...S.endpoints, ...copies], nextEndpointId: S.nextEndpointId + n };
}
