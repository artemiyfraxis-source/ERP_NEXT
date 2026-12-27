import { useEffect, useMemo, useState } from "react";
import { failureText } from "./api";
import { ServerSaid, serverWords, type Result } from "./ServerSaid";
import type { Mutate } from "./ShipmentCard";
import "./intakeCardWindow.css";

/* Чем кончились действия «Приёмки с производства» и карточки отправки — одно хранилище на экран, как у карточки проекта (#1720).
   Итог принадлежит СВОЕМУ действию:
   — удача пишет только свою строку и снимает только свой прежний отказ;
   — отказ уходит лишь со своей удачей или когда его закрыл человек (×);
   — поздний ответ чужих строк не трогает: два отказа стоят рядом, каждый назван своим действием.
   Прочитанные удачи убирает новое нажатие человека, а не чей-то ответ; удача, которой он ещё не видел (её окно было под другим),
   ждёт показа. Всё, что пишет сюда, живёт дольше окна, из которого нажали:
   закрыли его или карточку — строка встанет на странице. */

/** Отправка (или карточка проекта), о которой строка. */
export interface About { id: string; title: string; /** Номер PL: удача, где он уже назван, имени отправки не повторяет. */ pl?: string }
export interface Line extends Result { key: string; about?: About; error: string; /** Отправка, которую действие завело. */ open?: string; /** Строка уже была на экране. */ seen?: boolean }
type Told = Partial<Result> & { error?: string; open?: string };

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
  /** Итог действия `key`: удача, отказ или и то и другое (часть сделана). */
  tell: (key: string, about: About | undefined, told: Told) => void;
  /** Строки действия больше нет: человек закрыл отказ, или то же сделано другой кнопкой. */
  drop: (key: string) => void;
  /** Человек начал новое: прочитанные удачи уходят, отказы стоят. */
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
    const drop = (key: string) => setLines((current) => current.filter((line) => line.key !== key));
    const tell: Outcomes["tell"] = (key, about, { done = "", said = [], error = "", open }) =>
      setLines((current) => [...current.filter((line) => line.key !== key), { key, about, done, said, error, open }]);
    const begin = () => setLines((current) => current.flatMap((line) => !line.seen ? [line] : line.error ? [{ ...line, done: "", said: [], open: undefined }] : []));
    const read = (keys: string[]) => setLines((current) => current.map((line) => !line.seen && keys.includes(line.key) ? { ...line, seen: true } : line));
    const run: Outcomes["run"] = async (key, about, operation, message, reload) => {
      begin();
      let answer: unknown;
      try { answer = await operation(); }
      catch (reason) { tell(key, about, { error: failureText(reason, "не выполнено") }); return false; }
      const outcome = typeof message === "function" ? message(answer) : message;
      const partial = typeof outcome === "object" && "partial" in outcome;
      if (partial && !outcome.partial) drop(key);
      else tell(key, about, partial ? { error: outcome.partial } : typeof outcome === "string" ? { done: outcome, said: serverWords(answer) } : outcome);
      await reload();
      return !partial;
    };
    return { tell, drop, begin, read, run };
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
  const { drop, read } = outcomes;
  const lines = only === undefined ? outcomes.lines : outcomes.lines.filter((line) => line.about?.id === only);
  const fresh = lines.filter((line) => !line.seen).map((line) => line.key).join("\n");
  useEffect(() => { if (fresh) read(fresh.split("\n")); }, [fresh, read]);
  const rest = more.filter((text) => !lines.some((line) => line.said.includes(text)));
  const refusal = (key: string, name: string, text: string, close?: () => void) => <div key={key} className="act-refusal">
    <div className="error-banner" role="alert">{name && <><strong>{name}:</strong>{" "}</>}{text}</div>
    {close && <button type="button" className="act-refusal-close" aria-label={`Закрыть сообщение${name ? `: ${name}` : ""}`} onClick={close}>×</button>}
  </div>;
  return <>
    {reads.map((read, index) => read.text && refusal(`read:${index}`, read.name ?? "", read.text, read.close))}
    {lines.map((line) => line.error && refusal(line.key, [actionName(line.key), line.about && line.about.id !== own ? line.about.title : ""].filter(Boolean).join(" · "), line.error, () => drop(line.key)))}
    {lines.map((line) => (line.done || line.said.length > 0) && <div key={line.key}>
      <ServerSaid done={line.done && line.about && line.about.id !== own && !names(line.done, line.about) ? `${line.about.title}: ${line.done}` : line.done} said={line.said} />
      {line.open && onOpen && <p className="icw-made"><button type="button" className="link-button" onClick={() => onOpen(line.open!)}>Открыть {line.about?.title}</button></p>}
    </div>)}
    <ServerSaid said={rest} />
  </>;
}
