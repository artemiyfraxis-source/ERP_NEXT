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
   — просьба перепечатать документы стоит, пока её не закроют (×) или не напечатают документы этой отправки.
   Прочитанные удачи убирает новое нажатие человека, а не чей-то ответ; удача, которой он ещё не видел (её окно было под другим),
   ждёт показа. Всё, что пишет сюда, живёт дольше окна, из которого нажали:
   закрыли его или карточку — строка встанет на странице. */

/** Отправка (или карточка проекта), о которой строка. */
export interface About { id: string; title: string; /** Номер PL: удача, где он уже назван, имени отправки не повторяет. */ pl?: string }
export interface Line extends Result { key: string; about?: About; error: string; /** Отправка, которую действие завело. */ open?: string; /** Строка уже была на экране. */ seen?: boolean;
  /** Чьи документы перепечатать, если не той отправки, о которой строка (объединили в другую). */ docs?: About; /** Когда сказано — в счёте нажатий. */ at: number }
type Told = Partial<Result> & { error?: string; open?: string; docs?: About };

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
  qty: "Заказано", head: "Взять данные КБ", unship: "Откатить отгрузку", boxes: "Короба, PL и DN", "item-fix": "Исправить позицию", scan: "Сканировать УПД", print: "Печать",
  merge: "Объединить", track: "Трек-номер", "print-pl": "Печать PL", "print-dn": "Печать DN", "print-labels": "Этикетки коробов",
};
export const actionName = (key: string) => NAMES[key.split(":")[0]] ?? "Действие";

export interface Outcomes {
  lines: Line[];
  /** Итог действия `key`: удача, отказ или и то и другое (часть сделана). `press` — номер его нажатия; нет — «сейчас»;
   *  `null` — не попытка вовсе («подождите»): порядка не меняет. */
  tell: (key: string, about: About | undefined, told: Told, press?: number | null) => void;
  /** Строки действия больше нет: человек закрыл отказ (без `press`), или оно удалось молча. Просьба перепечатать остаётся. */
  drop: (key: string, press?: number) => void;
  /** Человек закрыл слова сервера (×). */
  hush: (key: string) => void;
  /** Печать документов отправки началась; вызвать ответ — напечатаны, просьба перепечатать, стоявшая до печати, снята. */
  printing: Printing;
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
    /** Последнее нажатие каждого действия, на которое уже ответили. */
    const answered = new Map<string, number>();
    const isLate = (key: string, press: number) => { const late = press < (answered.get(key) ?? 0); if (!late) answered.set(key, press); return late; };
    /** Что от строки остаётся, когда её итог прочитан: просьба перепечатать; нет её — и строки нет. */
    const asks = (line: Line): Line[] => { const said = line.said.filter(isReprint); return said.length ? [{ ...line, done: "", error: "", open: undefined, said }] : []; };
    const drop: Outcomes["drop"] = (key, press) => {
      if (press !== undefined && isLate(key, press)) return;
      setLines((current) => current.flatMap((line) => line.key === key ? asks(line) : [line]));
    };
    const hush = (key: string) => setLines((current) => current.flatMap((line) => line.key !== key ? [line] : line.done || line.error ? [{ ...line, said: [] }] : []));
    const printing: Printing = (id) => {
      const press = nextPress();
      return () => setLines((current) => current.flatMap((line) => {
        if ((line.docs ?? line.about)?.id !== id || line.at > press || !line.said.some(isReprint)) return [line];
        const said = line.said.filter((text) => !isReprint(text));
        return line.done || line.error || said.length ? [{ ...line, said }] : [];
      }));
    };
    const tell: Outcomes["tell"] = (key, about, { done = "", said = [], error = "", open, docs }, press = nextPress()) => {
      const late = press !== null && isLate(key, press), at = nextPress();
      if (late && !done && !said.length) return;  // опоздавший отказ: на то же уже ответили позже нажатому
      setLines((current) => {
        const now = current.find((line) => line.key === key);
        if (late && now?.done && !said.some(isReprint)) return current;
        const kept = (now?.said ?? []).filter((text) => (late || isReprint(text)) && !said.includes(text));
        const next: Line = { key, about, done: (late && now?.done) || done, said: [...kept, ...said], error: late ? now?.error ?? "" : error, open, docs: docs ?? (kept.length ? now?.docs : undefined), at };
        return [...current.filter((line) => line.key !== key), next];
      });
    };
    const begin = () => setLines((current) => current.flatMap((line) => !line.seen ? [line] : line.error ? [{ ...line, done: "", said: line.said.filter(isReprint), open: undefined }] : asks(line)));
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
    return { tell, drop, hush, printing, begin, read, run };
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
  const { drop, hush, read } = outcomes;
  const lines = only === undefined ? outcomes.lines : outcomes.lines.filter((line) => line.about?.id === only);
  const fresh = lines.filter((line) => !line.seen).map((line) => line.key).join("\n");
  useEffect(() => { if (fresh) read(fresh.split("\n")); }, [fresh, read]);
  const rest = more.filter((text) => !lines.some((line) => line.said.includes(text)));
  const refusal = (key: string, name: string, text: string, close?: () => void) => <div key={key} className="act-refusal">
    <div className="error-banner" role="alert">{name && <><strong>{name}:</strong>{" "}</>}{text}</div>
    {close && <button type="button" className="act-refusal-close" aria-label={`Закрыть сообщение${name ? `: ${name}` : ""}`} onClick={close}>×</button>}
  </div>;
  /** Слова сервера без зелёной строки над ними: чьи они и о чём — сказать больше некому. */
  const named = (line: Line) => {
    const about = line.docs ?? line.about;
    return line.done ? line.said : line.said.map((text) => `${[actionName(line.key), about && about.id !== own && !names(text, about) ? about.title : ""].filter(Boolean).join(" · ")}: ${text}`);
  };
  const doneText = (line: Line) => line.done && line.about && line.about.id !== own && !names(line.done, line.about) ? `${line.about.title}: ${line.done}` : line.done;
  return <>
    {reads.map((read, index) => read.text && refusal(`read:${index}`, read.name ?? "", read.text, read.close))}
    {lines.map((line) => line.error && refusal(line.key, [actionName(line.key), line.about && line.about.id !== own ? line.about.title : ""].filter(Boolean).join(" · "), line.error, () => drop(line.key)))}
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
