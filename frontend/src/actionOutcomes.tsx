import { useMemo, useState } from "react";
import { failureText } from "./api";
import { ServerSaid, serverWords, type Result } from "./ServerSaid";
import type { Mutate } from "./ShipmentCard";
import "./intakeCardWindow.css";

/* Чем кончились действия «Приёмки с производства» и карточки отправки — одно хранилище на экран, как у карточки проекта (#1720).
   Итог принадлежит СВОЕМУ действию:
   — удача пишет только свою строку и снимает только свой прежний отказ;
   — отказ уходит лишь со своей удачей или когда его закрыл человек (×);
   — поздний ответ чужих строк не трогает: два отказа стоят рядом, каждый назван своим действием.
   Прочитанные удачи убирает новое нажатие человека, а не чей-то ответ. Всё, что пишет сюда, живёт дольше окна, из которого нажали:
   закрыли его или карточку — строка встанет на странице. */

/** Отправка (или карточка проекта), о которой строка. */
export interface About { id: string; title: string }
export interface Line extends Result { key: string; about?: About; error: string; /** Отправка, которую действие завело. */ open?: string }
type Told = Partial<Result> & { error?: string; open?: string };

/** Ключ действия «cancel:<id>» → как его зовёт кнопка: имя стоит первым в отказе. */
const NAMES: Record<string, string> = {
  bare: "Отметить отгруженной без данных", noupd: "Отгрузить без УПД", ship: "Отгрузить", pack: "Упаковать", accept: "Принять на склад", rollback: "Откатить приёмку",
  pl: "Сформировать PL", dn: "Сформировать DN", request: "Заявка на отгрузку", cancel: "Отменить заявку", pick: "Набрать со склада", unpick: "Вернуть на склад",
  qty: "Заказано", head: "Взять данные КБ", unship: "Откатить отгрузку", boxes: "Короба, PL и DN", "item-fix": "Исправить позицию", scan: "Сканировать УПД", print: "Печать",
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
    const begin = () => setLines((current) => current.flatMap((line) => line.error ? [{ ...line, done: "", said: [], open: undefined }] : []));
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
    return { tell, drop, begin, run };
  }, []);
  return { lines, ...acts };
}

/** Строки итогов. `own` — карточка, в которой они стоят: о ней имя не повторяют. `more` — слова сервера о самой отправке; `reads` —
 *  не прочиталось или не напечаталось: у чтения и печати своё место, действия его не занимают. */
export function OutcomeLines({ outcomes, own, more = [], reads = [], onOpen }: {
  outcomes: Outcomes; own?: string; more?: string[]; reads?: Array<{ name?: string; text: string; close?: () => void }>; onOpen?: (id: string) => void;
}) {
  const { lines, drop } = outcomes;
  const rest = more.filter((text) => !lines.some((line) => line.said.includes(text)));
  const refusal = (key: string, name: string, text: string, close?: () => void) => <div key={key} className="act-refusal">
    <div className="error-banner" role="alert">{name && <><strong>{name}:</strong>{" "}</>}{text}</div>
    {close && <button type="button" className="act-refusal-close" aria-label={`Закрыть сообщение${name ? `: ${name}` : ""}`} onClick={close}>×</button>}
  </div>;
  return <>
    {reads.map((read, index) => read.text && refusal(`read:${index}`, read.name ?? "", read.text, read.close))}
    {lines.map((line) => line.error && refusal(line.key, [actionName(line.key), line.about && line.about.id !== own ? line.about.title : ""].filter(Boolean).join(" · "), line.error, () => drop(line.key)))}
    {lines.map((line) => (line.done || line.said.length > 0) && <div key={line.key}>
      <ServerSaid done={line.done && line.about && line.about.id !== own && !line.done.includes(line.about.title) ? `${line.about.title}: ${line.done}` : line.done} said={line.said} />
      {line.open && onOpen && <p className="icw-made"><button type="button" className="link-button" onClick={() => onOpen(line.open!)}>Открыть {line.about?.title}</button></p>}
    </div>)}
    <ServerSaid said={rest} />
  </>;
}
