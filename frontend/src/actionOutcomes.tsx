import { useEffect, useMemo, useState } from "react";
import { failureText } from "./api";
import { ServerSaid, serverWords, type Result } from "./ServerSaid";
import type { Mutate } from "./ShipmentCard";
import "./intakeCardWindow.css";

/* Чем кончились действия «Приёмки с производства» и карточки отправки — одно хранилище на экран, как у карточки проекта (#1720).
   Итог принадлежит СВОЕМУ действию:
   — удача пишет только свою строку и снимает только свой прежний отказ;
   — отказ уходит лишь со своей удачей или когда его закрыл человек (×);
   — поздний ответ чужих строк не трогает: два отказа стоят рядом, каждый назван своим действием;
   — у одного действия прав тот ответ, чьё нажатие позже, а не тот, что позже пришёл: опоздавший отказ не встаёт поверх «Отгружено»,
     опоздавшая удача нового отказа не стирает, а встаёт рядом;
   — отказ не стирает удачу того же действия: «изменилась» без «Отгружено» рядом читалось бы как «не уехала»;
   — просьба перепечатать документы стоит, пока её не закроют (×) или не напечатают документы этой отправки.
   Прочитанные удачи убирает новое нажатие человека, а не чей-то ответ; удача, которой он ещё не видел (её окно было под другим),
   ждёт показа. Всё, что пишет сюда, живёт дольше окна, из которого нажали:
   закрыли его или карточку — строка встанет на странице. */

/** Отправка (или карточка проекта), о которой строка. */
export interface About { id: string; title: string; /** Номер PL: удача, где он уже назван, имени отправки не повторяет. */ pl?: string }
export interface Line extends Result { key: string; about?: About; error: string; /** Отправка, которую действие завело. */ open?: string; /** Строка уже была на экране. */ seen?: boolean;
  /** Чьи документы перепечатать, если не той отправки, о которой строка (объединили в другую). */ docs?: About; /** Когда сказано — в счёте нажатий. */ at: number }
type Told = Partial<Result> & { error?: string; open?: string; docs?: About };

/** Делается один раз: «Отгружено» верно и прочитанным, поэтому любой новый отказ встаёт рядом с ним. Остальное повторяют (короба,
 *  набор, упаковка): прочитанная удача прошлого раза о новом отказе ничего не говорит. */
const ONCE = ["ship", "bare", "cancel", "merge"];
/** Эти удачи верны, только пока отправка уехала: данные доски важнее памяти хранилища (откатить могли на другом ПК). */
const LEFT = ["ship", "bare"], SHIPPED = ["Отгружена", "Закрыта"];
/** Удача действия отменяет удачу других той же отправки: откатили — «Отгружено» больше не так. */
const UNDOES: Record<string, string[]> = { unship: LEFT };

let presses = 0;
/** Номер нажатия: берут, когда запрос уходит, и отдают вместе с его ответом. Счёт один на все окна: одно действие жмут из разных. */
export const nextPress = () => (presses += 1);
/** Просьба перепечатать («перепечатайте PL, DN и этикетки коробов») — не новость, а дело: новое нажатие её не убирает. */
const isReprint = (text: string) => /перепечатайте/i.test(text);
/** Начало печати документов отправки → что вызвать, когда они напечатаны. */
export type Printing = (shipmentId: string) => () => void;

/** Ключ действия «cancel:<id>» → как его зовёт кнопка: имя стоит первым в отказе. */
const NAMES: Record<string, string> = {
  bare: "Отметить отгруженной без данных", noupd: "Отгрузить без УПД", ship: "Отгрузить", pack: "Упаковать", accept: "Принять на склад", rollback: "Откатить приёмку",
  pl: "Сформировать PL", dn: "Сформировать DN", request: "Заявка на отгрузку", cancel: "Отменить заявку", pick: "Набрать со склада", unpick: "Вернуть на склад",
  qty: "Заказано", head: "Взять данные КБ", unship: "Откатить отгрузку", boxes: "Короба, PL и DN", "item-fix": "Исправить позицию", scan: "Сканировать УПД", "upd-file": "Загрузить УПД", print: "Печать",
  merge: "Объединить", track: "Трек-номер", "print-pl": "Печать PL", "print-dn": "Печать DN", "print-labels": "Этикетки коробов",
};
export const actionName = (key: string) => NAMES[key.split(":")[0]] ?? "Действие";

export interface Outcomes {
  lines: Line[];
  /** Итог действия `key`: удача, отказ или и то и другое (часть сделана). `press` — номер его нажатия, взятый до запроса;
   *  `null` — не попытка вовсе («подождите»): порядка не меняет. */
  tell: (key: string, about: About | undefined, told: Told, press: number | null) => void;
  /** Действие удалось молча: его прежнего отказа больше нет. `done` — чем удалось, если об этом сказано в другой строке. */
  drop: (key: string, press: number, done?: string) => void;
  /** Человек закрыл отказ (×). */
  close: (key: string) => void;
  /** Человек закрыл слова сервера (×). */
  hush: (key: string) => void;
  /** Печать документов отправки началась; вызвать ответ — напечатаны, просьба перепечатать, стоявшая до печати, снята. */
  printing: Printing;
  /** Доску перечитали: у отправок, которые по её данным не уехали, «Отгружено», сказанное до начала чтения, больше не так.
   *  `press` — номер, взятый до запроса доски. */
  board: (press: number, shipments: Array<{ id: string; status: string }>) => void;
  /** Человек начал новое: прочитанные удачи уходят, отказы и просьбы перепечатать стоят. */
  begin: () => void;
  /** Эти строки человек увидел. */
  read: (keys: string[]) => void;
  /** Действие целиком: запрос → его строка → перечитать. `true` — сделано всё. */
  run: (key: string, about: About | undefined, operation: () => Promise<unknown>, message: Parameters<Mutate>[2], reload: () => Promise<void> | void) => Promise<boolean>;
}

export function useOutcomes(): Outcomes {
  const [lines, setLines] = useState<Line[]>([]);
  // Функции не меняются от рендера к рендеру и состояния из него не держат: ответ, пришедший через минуту, пишет в то, что есть сейчас.
  const acts = useMemo(() => {
    /** На что у каждого действия уже ответили: последнее удавшееся и последнее отказанное нажатие; слова удачи, пришедшей последней, и когда она пришла. */
    const book = new Map<string, { ok: number; refused: number; done: string; at: number }>();
    const bookOf = (key: string) => book.get(key) ?? { ok: 0, refused: 0, done: "", at: 0 };
    /** Нажатие, которым действие отменили: удача нажатого раньше него уже не так, даже если ответ ещё в пути. */
    const undone = new Map<string, number>();
    const undo = (key: string, press: number) => {
      const [action, ...id] = key.split(":");
      for (const other of UNDOES[action] ?? []) {
        const gone = [other, ...id].join(":"), was = bookOf(gone);
        undone.set(gone, Math.max(undone.get(gone) ?? 0, press));
        if (was.ok <= press) forget(gone);
      }
    };
    /** Удачи больше нет — ни в строке, ни в памяти; отказ рядом остаётся. */
    const forget = (key: string) => {
      book.set(key, { ...bookOf(key), done: "" });
      change(key, (line) => line.error ? [{ ...line, done: "", open: undefined }] : asks(line));
    };
    const board: Outcomes["board"] = (press, shipments) => {
      for (const shipment of shipments) if (!SHIPPED.includes(shipment.status)) {
        for (const action of LEFT) { const key = `${action}:${shipment.id}`, was = book.get(key); if (was?.done && was.at < press) forget(key); }
      }
    };
    /** Что от строки остаётся, когда её итог прочитан: просьба перепечатать; нет её — и строки нет. */
    const asks = (line: Line): Line[] => { const said = line.said.filter(isReprint); return said.length ? [{ ...line, done: "", error: "", open: undefined, said }] : []; };
    /** Отказа больше нет; удача, стоявшая рядом, остаётся. */
    const pardon = (line: Line): Line[] => line.done ? [{ ...line, error: "" }] : asks(line);
    const change = (key: string, next: (line: Line) => Line[]) => setLines((current) => current.flatMap((line) => line.key === key ? next(line) : [line]));
    const close = (key: string) => change(key, pardon);
    const drop: Outcomes["drop"] = (key, press, done = "") => {
      const was = bookOf(key), at = nextPress();
      book.set(key, { ...was, ok: Math.max(was.ok, press), ...(done ? { done, at } : {}) });
      if (press >= was.refused) change(key, pardon);
      undo(key, press);
    };
    const hush = (key: string) => change(key, (line) => line.done || line.error ? [{ ...line, said: [] }] : []);
    const printing: Printing = (id) => {
      const press = nextPress();
      return () => setLines((current) => current.flatMap((line) => {
        if ((line.docs ?? line.about)?.id !== id || line.at > press || !line.said.some(isReprint)) return [line];
        const said = line.said.filter((text) => !isReprint(text));
        return line.done || line.error || said.length ? [{ ...line, said }] : [];
      }));
    };
    const tell: Outcomes["tell"] = (key, about, { done = "", said = [], error = "", open, docs }, press) => {
      if (done && press !== null && press < (undone.get(key) ?? 0)) done = "";  // пока ответ шёл, это уже откатили
      if (!done && !error && !said.length) return;
      const was = bookOf(key), at = nextPress();
      const good = !error || Boolean(done);  // удалось, хотя бы частью
      const newest = press === null || press >= was.ok;
      const stale = press !== null && press < Math.max(was.ok, was.refused);  // на нажатое позже уже ответили: этот отказ запоздал
      if (stale && !good && !said.some(isReprint)) return;
      if (press !== null) book.set(key, { ok: good ? Math.max(was.ok, press) : was.ok, refused: error ? Math.max(was.refused, press) : was.refused,
        ...(done ? { done, at } : { done: was.done, at: was.at }) });
      if (good && press !== null) undo(key, press);
      const once = ONCE.includes(key.split(":")[0]), before = press !== null && press < was.at;
      setLines((current) => {
        const now = current.find((line) => line.key === key);
        const stood = now?.done ?? "";
        // Рядом с отказом удача стоит, если дело делается один раз, если нажали до её прихода или если её ещё не видели;
        // прочитанная удача прошлого раза повторяемого дела рядом с новым отказом читалась бы как удача этого.
        const beside = once || before ? stood || was.done : press === null || !now?.seen ? stood : "";
        const shown = good ? (newest ? done || stood : stood || done) : beside;
        const kept = (now?.said ?? []).filter((text) => (isReprint(text) || stale || (stood !== "" && shown === stood)) && !said.includes(text));
        const next: Line = { key, about: about ?? now?.about, done: shown, said: [...kept, ...said], at,
          error: (stale ? "" : error) || (now?.error && press !== null && press < was.refused ? now.error : ""),
          open: open ?? (stood && shown === stood ? now?.open : undefined), docs: docs ?? (kept.length ? now?.docs : undefined) };
        return [...current.filter((line) => line.key !== key), next];
      });
    };
    const begin = () => setLines((current) => current.flatMap((line) => !line.seen ? [line] : line.error ? [{ ...line, said: line.said.filter(isReprint) }] : asks(line)));
    const read = (keys: string[]) => setLines((current) => current.map((line) => !line.seen && keys.includes(line.key) ? { ...line, seen: true } : line));
    const run: Outcomes["run"] = async (key, about, operation, message, reload) => {
      begin();
      const press = nextPress();
      let answer: unknown;
      try { answer = await operation(); }
      catch (reason) { tell(key, about, { error: failureText(reason, "не выполнено") }, press); return false; }
      const outcome = typeof message === "function" ? message(answer) : message;
      const partial = typeof outcome === "object" && "partial" in outcome;
      if (partial && !outcome.partial) drop(key, press);
      else tell(key, about, partial ? { error: outcome.partial } : typeof outcome === "string" ? { done: outcome, said: serverWords(answer) } : outcome, press);
      await reload();
      return !partial;
    };
    return { tell, drop, close, hush, printing, board, begin, read, run };
  }, []);
  return { lines, ...acts };
}

/** Итоги для экрана, поверх которого стоит другой с теми же строками: каждая — на верхнем и один раз. */
export const covered = (outcomes: Outcomes): Outcomes => ({ ...outcomes, lines: [] });

/** Удача уже называет отправку — заголовком или номером PL целым словом («PL1-1» — не «PL1-10»). */
const names = (done: string, about: About) => done.includes(about.title) || Boolean(about.pl && done.split(/[\s,;:«»]+|\.(?=\s|$)/).includes(about.pl));

/** Строки итогов. `only` — окно одной отправки: чужих строк в нём нет, они ждут на странице. `own` — карточка, в которой они
 *  стоят: о ней имя не повторяют. `more` — слова сервера о самой отправке; `reads` — не прочиталось или не напечаталось: у чтения
 *  и печати своё место, действия его не занимают. */
export function OutcomeLines({ outcomes, own, only, more = [], reads = [], onOpen }: {
  outcomes: Outcomes; own?: string; only?: string; more?: string[]; reads?: Array<{ name?: string; text: string; close?: () => void }>; onOpen?: (id: string) => void;
}) {
  const { close, hush, read } = outcomes;
  const lines = only === undefined ? outcomes.lines : outcomes.lines.filter((line) => line.about?.id === only);
  const fresh = lines.filter((line) => !line.seen).map((line) => line.key).join("\n");
  useEffect(() => { if (fresh) read(fresh.split("\n")); }, [fresh, read]);
  const rest = more.filter((text) => !lines.some((line) => line.said.includes(text)));
  const refusal = (key: string, name: string, text: string, shut?: () => void) => <div key={key} className="act-refusal">
    <div className="error-banner" role="alert">{name && <><strong>{name}:</strong>{" "}</>}{text}</div>
    {shut && <button type="button" className="act-refusal-close" aria-label={`Закрыть сообщение${name ? `: ${name}` : ""}`} onClick={shut}>×</button>}
  </div>;
  /** Слова сервера без зелёной строки над ними: чьи они и о чём — сказать больше некому. */
  const named = (line: Line) => {
    const about = line.docs ?? line.about;
    return line.done ? line.said : line.said.map((text) => `${[actionName(line.key), about && about.id !== own && !names(text, about) ? about.title : ""].filter(Boolean).join(" · ")}: ${text}`);
  };
  const doneText = (line: Line) => line.done && line.about && line.about.id !== own && !names(line.done, line.about) ? `${line.about.title}: ${line.done}` : line.done;
  return <>
    {reads.map((read, index) => read.text && refusal(`read:${index}`, read.name ?? "", read.text, read.close))}
    {lines.map((line) => line.error && refusal(line.key, [actionName(line.key), line.about && line.about.id !== own ? line.about.title : ""].filter(Boolean).join(" · "), line.error, () => close(line.key)))}
    {lines.map((line) => (line.done || line.said.length > 0) && <div key={line.key}>
      {line.said.some(isReprint)
        ? <><ServerSaid done={doneText(line)} /><div className="act-refusal act-ask"><ServerSaid said={named(line)} />
          <button type="button" className="act-refusal-close" aria-label={`Закрыть слова сервера: ${actionName(line.key)}`} onClick={() => hush(line.key)}>×</button></div></>
        : <ServerSaid done={doneText(line)} said={named(line)} />}
      {line.open && onOpen && <p className="icw-made"><button type="button" className="link-button" onClick={() => onOpen(line.open!)}>Открыть {line.about?.title}</button></p>}
    </div>)}
    <ServerSaid said={rest} />
  </>;
}
