/*
 * Таблица «Распиновка и сростки» «Сложной сборки» (владелец 25.10: «настройка распиновки сростков — не всё удобно настраивается»):
 * строка — одна жила (провод кабельной строки), в ней оба конца: куда приходит конец А и конец В. Конец — контакт разъёма
 * своей стороны, сросток (первый класс: выбрать тот же «С1» — значит соединить концы), хвост (свободный конец) или «не задан».
 * Состояние формы то же (контакты разъёмов `pins`, `splices`, `tails`) — таблица лишь второй способ править его,
 * черновики и собранные карты открываются как раньше. Логика правок — pinoutCheck.ts и tcGenSplices.ts.
 */
import { assignPhysicalPin, doublePin, pinUnits, unassignPin, type PinoutEnd, type PinUnit } from "./pinoutCheck";
import { assignPinJoined, joinSplice, leaveJoin, setTail, spliceLabel } from "./tcGenSplices";
import { endJoined, endLetterRu_, endLettersAB_, makeGen, parsePinList_, type GenData, type GenState, type Side, type WireEnd } from "./tcGenLogic";

/** Значение выбора конца: "" — не задан, "tail", "new" (новый сросток), "sp:<id>", "pin:<разъём>:<контакт>", "pin:<разъём>:auto". */
export type EndValue = string;

export type PinCell = {
  side: Side;
  /** Выбранное значение для поля выбора. */
  value: EndValue;
  /** Куда ещё идёт этот конец (ответвление на второй разъём той же стороны): «XS2·3». Только показ. */
  extra: string[];
  /** Короткий текст итога: «XS1·1», «С1», «хвост», «—». */
  text: string;
};
export type PinRow = {
  key: string; idx: number; unit: number; num: string; name: string; colorName: string; color: string | null; stripe: string | null;
  /** Длина, мм (0 — не задана); правится в строке первой жилы кабеля. */
  length: number; first: boolean;
  cells: Record<Side, PinCell>;
  /** Что не так со строкой — по-русски, рядом со строкой. */
  problems: string[];
  /** «Конец … не задан» — текст этой строки по стороне: форма снимает его у конца с наконечником по стороне, не по тексту
   *  (буква конца в тексте — по правилам карты, «Б» с правил 7). */
  endProblems?: Partial<Record<Side, string>>;
  /** Пояснения без ошибки: «2 провода в чашке X5·3». */
  notes?: string[];
};

/** Откуда число контактов разъёма: задано технологом, из базы разъёмов, по названию (подсказка — проверить), не известно. */
export type PinCountFrom = "own" | "base" | "name" | "";
/** `key` — ключ конца («В1», для поиска), `name` — имя для людей («Б1» по правилам 7). */
export type PinConn = { id: string; key: string; name?: string; side: Side; designation: string; conn: string;
  /** Контактов в корпусе (0 — не известно). */
  count: number;
  countFrom?: PinCountFrom;
  /** Число контактов, набранное технологом (поле разъёма), как есть. */
  own?: string;
  /** Самый большой занятый контакт. */
  used?: number;
  /** Паяльный разъём: два провода в чашке — не ошибка (1462). */
  solder?: boolean };

/** Число контактов по названию разъёма (e1, 17.12) — только когда название говорит его однозначно: «50 конт.», «78 pin»,
 *  «DHS-78M», «MF-6F» (число перед M/F/P/S в конце артикула), «2РМТ42КПН50Г2В1В» (2РМ: число контактов перед Г/Ш).
 *  Разные числа в названии или ни одного — null: подсказки нет. */
export function pinCountFromName(text: string): number | null {
  const s = String(text || "");
  const found = new Set<number>();
  const add = (n: number) => { if (n > 0 && n <= 400) found.add(n); };
  const unit = "(?:-?\\s*конт|-?\\s*pin\\b|-?\\s*pins\\b|-?\\s*pos\\b|-?\\s*way\\b|-?\\s*полюс)";
  // «2x20 pin», «2×25 конт.» — ряды × контактов в ряду (1462: было «20»).
  for (const m of s.matchAll(new RegExp(`(?:^|[^\\d.,])(\\d{1,2})\\s*[xх×*]\\s*(\\d{1,3})\\s*${unit}`, "giu"))) add(Number(m[1]) * Number(m[2]));
  // Число сразу после «x» — уже взято произведением.
  for (const m of s.matchAll(new RegExp(`(?:^|[^\\d.,xх×*\\s])\\s*(\\d{1,3})\\s*${unit}`, "giu"))) add(Number(m[1]));
  // «DHS-78M», «MF-6F»: число перед M/F/P/S в конце артикула. Не у коаксиальных серий («BNC-50-3F»: 50 Ом, 3 — исполнение)
  // и не когда до него в артикуле есть ещё «-число-» — что значит число, не ясно.
  if (!/\b(?:BNC|TNC|SMA|SMB|SMC|SMP|MCX|MMCX|FAKRA|HFM|U\.?FL|N)[-\s]/i.test(s)) {
    for (const m of s.matchAll(/-(\d{1,3})\s*[MFPS](?![\p{L}\d])/giu)) {
      if (/-\d+-/.test(s.slice(0, m.index! + 1))) continue;
      add(Number(m[1]));
    }
  }
  for (const m of s.matchAll(/2РМ[А-ЯЁ]{0,2}\d{2}[А-ЯЁ]{1,3}(\d{1,2})[ГШ]/giu)) add(Number(m[1]));
  return found.size === 1 ? [...found][0] : null;
}

const sameEnd = (a: WireEnd, b: WireEnd) => a.idx === b.idx && a.unit === b.unit && a.side === b.side;

/** Разъёмы таблицы по сторонам: позиционное обозначение («XS1») или ключ («А1»). `counts` — контактов в корпусе по базе
 *  разъёмов (0/нет — не известно); главнее — число, заданное технологом у разъёма (`pinCount`), запасное — по названию
 *  (`names`: артикул и название разъёма, подсказка). Не известно — 0: список контактов идёт до занятых + свободные строки
 *  (до 17.12 число контактов было «максимум занятых», и разъём не из базы давал только «контакт 1», e1). */
export function pinConns(ends: PinoutEnd[], S: Pick<GenState, "endpoints">, counts: Record<string, number | null | undefined>, names: Record<string, string> = {}): PinConn[] {
  return ends.map((end) => {
    const ep = S.endpoints.find((e) => e.id === end.id);
    const used = Math.max(0, ...end.wires.flatMap((w) => w.pins));
    const ownText = (ep?.pinCount || "").trim();
    const own = /^\d+$/.test(ownText) ? Number(ownText) : 0;
    const base = counts[end.id] || 0;
    const hint = own || base ? 0 : pinCountFromName(names[end.id] ?? end.conn) || 0;
    const [count, countFrom]: [number, PinCountFrom] = own > 0 ? [own, "own"] : base > 0 ? [base, "base"] : hint > 0 ? [hint, "name"] : [0, ""];
    return { id: end.id, key: end.key, ...(end.name && end.name !== end.key ? { name: end.name } : {}), side: end.side, designation: (ep?.label || "").trim(), conn: end.conn, count, countFrom, own: ownText, used,
      ...(ep?.method === "solder" ? { solder: true } : {}) };
  });
}

/** Сколько контактов предлагать в списке конца: известное число, иначе до занятых и ещё по строке на каждую жилу. */
export const pinSpan = (conn: Pick<PinConn, "count" | "used">, rows: number) => (conn.count > 0 ? conn.count : Math.max((conn.used || 0) + 1, rows));

export const connName = (c: Pick<PinConn, "key" | "designation" | "name">) => c.designation || c.name || c.key;

/** Строки таблицы — все жилы (экраны не берём: их контакт по желанию). */
export function pinRows(conns: PinConn[], units: PinUnit[], S: Pick<GenState, "splices" | "tails" | "topology" | "genRules" | "endLetters">, pinoutEnds: PinoutEnd[]): PinRow[] {
  const seen = new Set<number>();
  const letter = (side: Side) => endLetterRu_(side, endLettersAB_(S));
  const dupBy = new Map<string, number[]>(pinoutEnds.map((e) => [e.id, e.dups]));
  return units.filter((u) => !u.shield).map((u): PinRow => {
    const first = !seen.has(u.idx);
    seen.add(u.idx);
    const cells = {} as Record<Side, PinCell>;
    const problems: string[] = [];
    const endProblems: Partial<Record<Side, string>> = {};
    const notes: string[] = [];
    (["A", "B"] as const).forEach((side) => {
      const sideConns = conns.filter((c) => c.side === side);
      const pins = u.endPins ? u.endPins.filter((p) => p.end.side === side).flatMap((p) => {
        const conn = conns.find((c) => c.id === p.epId);
        return conn ? [{ conn, pin: p.pin }] : [];
      }) : sideConns.filter((c) => u.at[c.id] != null).map((conn) => ({ conn, pin: u.at[conn.id]! }));
      const end: WireEnd = { idx: u.idx, unit: u.unit, side };
      const spliceId = (S.splices || []).find((sp) => sp.ends.some((e) => sameEnd(e, end)))?.id;
      const joined = endJoined(S, u.idx, u.unit, side);
      let cell: PinCell;
      if (pins.length) {
        const [head, ...rest] = pins;
        cell = { side, value: `pin:${head.conn.id}:${head.pin}`, extra: rest.map((p) => `${connName(p.conn)}·${p.pin}`), text: `${connName(head.conn)}·${head.pin}` };
        pins.forEach(({ conn, pin }) => {
          if (!(dupBy.get(conn.id) || []).includes(pin)) return;
          if (conn.solder) notes.push(`2 провода в чашке ${connName(conn)}·${pin}`);
          else problems.push(`Контакт ${pin} разъёма ${connName(conn)} занят и другим проводом`);
        });
      } else if (spliceId) cell = { side, value: `sp:${spliceId}`, extra: [], text: spliceLabel(S, spliceId) };
      else if (joined === "tail" || S.topology?.ends?.some((e) => sameEnd(e.end, end) && e.at.kind === "free")) cell = { side, value: "tail", extra: [], text: "хвост" };
      else {
        cell = { side, value: "", extra: [], text: "—" };
        // Сторона с разъёмами ждёт контакта; сторона без разъёмов — свободный конец, это не ошибка.
        if (sideConns.length) {
          endProblems[side] = `Конец ${letter(side)} не задан: выберите контакт, сросток или свободный конец`;
          problems.push(endProblems[side]!);
        }
      }
      cells[side] = cell;
    });
    if (cells.A.value.startsWith("sp:") && cells.A.value === cells.B.value) problems.push("Оба конца провода в одном сростке");
    if (!cells.A.value && !cells.B.value && !problems.length) problems.push("Провод никуда не идёт");
    return { key: u.key, idx: u.idx, unit: u.unit, num: u.num, name: u.name, colorName: u.colorName, color: u.color, stripe: u.stripe, length: u.length, first, cells, problems,
      ...(Object.keys(endProblems).length ? { endProblems } : {}), ...(notes.length ? { notes } : {}) };
  });
}

/** Занятые контакты разъёма: контакт → номера жил (для подсказки «занят: № 3» в списке). */
export function occupiedPins(conn: PinConn, units: PinUnit[]): Map<number, string[]> {
  const map = new Map<number, string[]>();
  units.filter((u) => !u.shield).forEach((u) => {
    const pins = u.endPins ? u.endPins.filter((p) => p.epId === conn.id).map((p) => p.pin)
      : u.at[conn.id] != null ? [u.at[conn.id]!] : [];
    pins.forEach((pin) => map.set(pin, [...(map.get(pin) || []), u.num]));
  });
  return map;
}

/** Первый свободный контакт разъёма; корпус без известного числа контактов — следующий за занятыми. null — все заняты. */
export function firstFreePin(conn: PinConn, units: PinUnit[], doubled = false): number | null {
  const busy = occupiedPins(conn, units);
  const limit = conn.count > 0 ? conn.count : Math.max(0, ...busy.keys()) + 1;
  for (let pin = 1; pin <= limit; pin += 1) if (!busy.has(pin) || (doubled && (busy.get(pin) || []).length < 2)) return pin;
  return null;
}

/** Поставить конец жилы туда, что выбрано в таблице; всё прежнее у этого конца (контакт, сросток, хвост) снимается. */
export function applyEnd(D: GenData, S: GenState, conns: PinConn[], units: PinUnit[], row: Pick<PinRow, "idx" | "unit">, side: Side, value: EndValue): GenState {
  const end: WireEnd = { idx: row.idx, unit: row.unit, side };
  if (S.tab === "complex" && S.topology) {
    if (value === "") return leaveJoin(D, S, end);
    if (value === "tail") return setTail(D, S, end);
    if (value === "new") return joinSplice(D, S, end, "new");
    if (value.startsWith("sp:")) return joinSplice(D, S, end, value.slice(3));
    const [, epId, pinText] = value.split(":");
    const conn = conns.find((c) => c.id === epId);
    if (!conn) return S;
    const pin = pinText === "auto" ? firstFreePin(conn, units) : Number(pinText);
    return pin ? assignPhysicalPin(D, S, end, epId, pin) : S;
  }
  const unit = units.find((u) => u.idx === row.idx && u.unit === row.unit);
  const sideConns = conns.filter((c) => c.side === side);
  // Контакты этой жилы на разъёмах стороны, кроме выбранного, снимаются: конец стоит в одном месте.
  const clearPins = (state: GenState, keep: string | null) => sideConns.reduce((acc, c) => (c.id !== keep && unit?.at[c.id] != null ? unassignPin(D, acc, c.id, row.idx, row.unit) : acc), state);
  if (value === "") return clearPins(leaveJoin(D, S, end), null);
  if (value === "tail") return clearPins(setTail(D, S, end), null);
  if (value === "new") return clearPins(joinSplice(D, S, end, "new"), null);
  if (value.startsWith("sp:")) return clearPins(joinSplice(D, S, end, value.slice(3)), null);
  const [, epId, pinText] = value.split(":");
  const conn = sideConns.find((c) => c.id === epId);
  if (!conn) return S;
  const pin = pinText === "auto" ? firstFreePin(conn, units) : Number(pinText);
  if (!pin) return S;
  return clearPins(assignPinJoined(D, S, epId, row.idx, row.unit, pin), epId);
}

/** Сростки таблицы: «С1», его концы (подписи «№ 3 · конец В»), число концов, замечание. */
export type SpliceLine = { id: string; label: string; /** Своё название (пусто — «С1» по порядку). */ name: string; ends: Array<{ end: WireEnd; num: string; text: string; where: string }>; problem: string };
export function spliceLines(S: Pick<GenState, "splices">, units: PinUnit[], conns: PinConn[]): SpliceLine[] {
  return (S.splices || []).map((sp) => {
    const ends = sp.ends.map((end) => {
      const u = units.find((x) => x.idx === end.idx && x.unit === end.unit);
      const other = (["A", "B"] as const).filter((s) => s !== end.side)[0];
      const to = u?.endPins ? u.endPins.filter((p) => p.end.side === other).map((p) => `${connName(conns.find((c) => c.id === p.epId) || { key: "", designation: "" })}·${p.pin}`)
        : u ? conns.filter((c) => c.side === other && u.at[c.id] != null).map((c) => `${connName(c)}·${u.at[c.id]}`) : [];
      return { end, num: u?.num ?? "?", text: `${u?.name || "провод"}${u?.colorName ? ` · ${u.colorName}` : ""}`, where: to.length ? `→ ${to.join(", ")}` : "" };
    });
    return { id: sp.id, label: spliceLabel(S, sp.id), name: sp.name ?? "", ends, problem: sp.ends.length < 2 ? "В сростке меньше двух концов" : "" };
  });
}

/** Сводка над таблицей: «9 жил · сростков 2 · хвостов 2 · замечаний 1». */
export function pinSummary(rows: PinRow[], S: Pick<GenState, "splices" | "tails">): string {
  const bad = rows.filter((r) => r.problems.length).length;
  const tails = (S.tails || []).length;
  return `${rows.length} жил · сростков ${(S.splices || []).length} · свободных концов ${tails}${bad ? ` · замечаний ${bad}` : ""}`;
}

/** Строка «Контакты по порядку» разъёма (e1/d2, 17.12) — как поле «Контакты» «Межплатной», тем же разбором (`parsePinList_`):
 *  «1-48», «2, 5, 3, 7», «6-1». Контакты встают по порядку на жилы таблицы, у которых конец этой стороны ещё не задан или
 *  стоит на этом разъёме; жилы этого разъёма сверх списка снимаются. Таблица из чертежа в две колонки («№ провода → контакт»,
 *  строки через перевод строки, колонки — табуляцией, «;» или пробелом) ставит каждую жилу на свой контакт. Порядок
 *  «провод → контакт» и дальше правится в строках. Ошибка (контакт вне корпуса, дважды, занят другой жилой) — ничего не меняется. */
export type QuickPinsResult = { state: GenState; note: string; error: boolean;
  /** Один контакт у двух проводов: нужен ответ человека — двойной обжим (паяльная чашка — второй провод) или ошибка
   *  (повтор с `doubles`); `confirm` — подпись кнопки согласия. */
  confirm?: string };
export function quickPins(D: GenData, S: GenState, conns: PinConn[], rows: PinRow[], epId: string, text: string, opts: { doubles?: boolean } = {}): QuickPinsResult {
  const conn = conns.find((c) => c.id === epId);
  const fail = (note: string, confirm = ""): QuickPinsResult => ({ state: S, note, error: true, ...(confirm ? { confirm } : {}) });
  if (!conn) return fail("Разъём не найден");
  const name = connName(conn);
  const side = conn.side;
  const mine = (row: PinRow) => row.cells[side].value.startsWith(`pin:${epId}:`);
  const lines = String(text || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const table = lines.length > 1 || /\t/.test(text);
  let plan: Array<{ row: PinRow; pin: number }> = [];
  let clear: PinRow[] = [];
  let header = "";
  if (table) {
    // Таблица из чертежа — всё или ничего (1462): сначала вся разбирается и сверяется, потом пишется. Шапка (первая строка
    // без цифр) пропускается и называется; любая другая непрочитанная строка («GND 6») — отказ со списком таких строк.
    const data: Array<{ num: string; pin: number }> = [];
    const bad: string[] = [];
    lines.forEach((line, i) => {
      const cells = line.split(/[\t;]+|\s+/).map((x) => x.trim()).filter(Boolean);
      if (i === 0 && !/\d/.test(line)) { header = line; return; }
      if (cells.length !== 2 || !/^\d+(?:\.\d+)?$/.test(cells[0]) || !/^\d+$/.test(cells[1]) || Number(cells[1]) <= 0) { bad.push(line); return; }
      data.push({ num: cells[0], pin: Number(cells[1]) });
    });
    if (bad.length) return fail(`Не прочитаны строки: «${bad.join("», «")}» — нужны две колонки: № провода и номер контакта. Ничего не расставлено.`);
    if (!data.length) return fail("В таблице нет строк «№ провода — контакт»");
    // Один способ сопоставления на всю таблицу: по № провода, как в таблице («1», «1.2»), а если так находятся не все —
    // по номеру строки таблицы (жилы одного кабеля — «1.1…1.48», а в чертеже 1…48). Смешивать нельзя.
    const byNum = data.every((d) => rows.some((r) => r.num === d.num));
    const byPos = data.every((d) => /^\d+$/.test(d.num) && Number(d.num) >= 1 && Number(d.num) <= rows.length);
    if (!byNum && !byPos) {
      const missing = data.filter((d) => !rows.some((r) => r.num === d.num)).map((d) => d.num);
      return fail(`Проводов № ${missing.join(", ")} нет в таблице (и строк с такими номерами нет). Ничего не расставлено.`);
    }
    plan = data.map((d) => ({ row: byNum ? rows.find((r) => r.num === d.num)! : rows[Number(d.num) - 1], pin: d.pin }));
    const twice = plan.find((p, i) => plan.findIndex((q) => q.row.key === p.row.key) !== i);
    if (twice) return fail(`Провод № ${twice.row.num} в таблице дважды (контакты ${plan.filter((p) => p.row.key === twice.row.key).map((p) => p.pin).join(" и ")}). Ничего не расставлено.`);
  } else {
    const pins = parsePinList_(text);
    if (!pins.length) return fail("Контакты не прочитаны: напишите «1-48» или «2, 5, 3»");
    const targets = rows.filter((row) => row.cells[side].value === "" || mine(row));
    plan = targets.slice(0, pins.length).map((row, k) => ({ row, pin: pins[k] }));
    clear = targets.slice(pins.length).filter(mine);
    if (pins.length > targets.length) return fail(`Свободных жил на стороне ${endLetterRu_(side, endLettersAB_(S))} — ${targets.length}, контактов в строке — ${pins.length}`);
  }
  if (!plan.length) return fail("Нечего расставлять");
  const out = plan.find((p) => conn.count > 0 && p.pin > conn.count);
  if (out) return fail(`Контакт ${out.pin} вне разъёма ${name}: контактов ${conn.count}`);
  // Провода по контактам: этой строкой и уже стоящие здесь жилы, что строка не трогает.
  const moving = new Set(plan.map((p) => p.row.key));
  const staying = rows.filter((row) => !moving.has(row.key) && !clear.includes(row) && mine(row));
  const at = new Map<number, string[]>();
  staying.forEach((row) => { const pin = Number(row.cells[side].value.split(":")[2]); at.set(pin, [...(at.get(pin) || []), row.num]); });
  plan.forEach((p) => at.set(p.pin, [...(at.get(p.pin) || []), p.row.num]));
  // 1462: больше двух проводов в одном контакте — нельзя; два — в паяльной чашке можно («2 провода в чашке», без отметки
  // двойного обжима), в обжимном контакте — только двойной обжим, и его подтверждает человек.
  const solder = S.endpoints.find((e) => e.id === epId)?.method === "solder";
  const crowded = [...at.entries()].find(([, nums]) => nums.length > 2);
  if (crowded) return fail(`Контакт ${crowded[0]} разъёма ${name}: ${crowded[1].length} провода (№ ${crowded[1].join(", ")}) — больше двух в один контакт нельзя. Ничего не расставлено.`);
  // Спрашивается только о парах, где хотя бы один провод — из этой строки: пара, что уже стояла (и была согласована), — не вопрос.
  const pasted = new Set(plan.map((p) => p.row.num));
  const pairs = [...at.entries()].filter(([, nums]) => nums.length === 2 && nums.some((n) => pasted.has(n)));
  if (pairs.length && !solder && !opts.doubles) {
    const [pin, nums] = pairs[0];
    return fail(`Контакт ${pin} дважды: № ${nums.join(" и № ")} — если это двойной обжим, подтвердите. Ничего не расставлено.`, "Да, двойной обжим");
  }
  // Паяльная чашка, где уже стоит провод не из этой строки: второй провод туда — только с согласия (1462), иначе прежний отказ.
  const stayingNums = new Set(staying.map((row) => row.num));
  const onTaken = solder ? pairs.filter(([, nums]) => nums.some((n) => stayingNums.has(n))) : [];
  if (onTaken.length && !opts.doubles) {
    const text = onTaken.map(([pin, nums]) => `${pin} (№ ${nums.find((n) => stayingNums.has(n))})`).join(", ");
    return fail(`${onTaken.length > 1 ? "Чашки" : "Чашка"} ${text} разъёма ${name} ${onTaken.length > 1 ? "заняты проводами" : "занята проводом"} — второй провод в чашку? Подтвердите. Ничего не расставлено.`, "Да, два провода в чашке");
  }
  let state = S;
  const step = (row: PinRow, value: EndValue) => {
    const g = makeGen(D, state);
    state = applyEnd(D, state, conns, pinUnits(g, state), row, side, value);
  };
  clear.forEach((row) => step(row, ""));
  const placed = new Set<number>(staying.map((row) => Number(row.cells[side].value.split(":")[2])));
  plan.forEach((p) => {
    // Подтверждённый двойной обжим: второй провод в тот же контакт — отметкой двойного (без топологии; с ней — просто контакт).
    // Паяльная чашка — просто второй провод в контакт.
    if (placed.has(p.pin) && !state.topology) {
      state = doublePin(D, state, epId, p.row.idx, p.row.unit, p.pin);
      // Чашка — не двойной обжим: отметки двойного у паяльного контакта нет.
      if (solder) state = { ...state, endpoints: state.endpoints.map((e) => (e.id === epId && e.doublePins ? { ...e, doublePins: e.doublePins.filter((x) => x !== p.pin) } : e)) };
    } else step(p.row, `pin:${epId}:${p.pin}`);
    placed.add(p.pin);
  });
  const nums = plan.map((p) => p.row.num);
  const pinsText = plan.map((p) => p.pin);
  const range = (list: Array<string | number>) => (list.length > 2 ? `${list[0]}…${list[list.length - 1]}` : list.join(", "));
  const cups = solder && pairs.length ? `; 2 провода в чашке: ${pairs.map(([pin]) => pin).join(", ")}` : "";
  return { state, note: `Расставлено ${plan.length}: № ${range(nums)} → контакты ${range(pinsText)}${clear.length ? `, снято ${clear.length}` : ""}${cups}${header ? `; строка «${header}» пропущена — шапка` : ""}`, error: false };
}
