import { createContext, useContext, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { nextPress } from "./actionOutcomes";
import { ApiError, failureText, shippingApi, type Shipment, type WarehouseReceiptScan } from "./api";
import { useUnsavedGuard, type Loss } from "./EditSection";
import { formatDate } from "./format";
import { PageWindow } from "./PageWindow";
import { intakeApi, type DispatchShipment } from "./productionIntakeApi";
import { ReadingDropped, updLabel, type AttachedUpd, type LateUpd } from "./ShipmentData";
import { shipmentTitle } from "./shipmentTitle";
import { attachedOf, attachUpdSheets, heldWords, laySeenAnswer, seenUpd, StaleShipment, type AskNumber } from "./updSheets";
import { HandKey } from "./VnaHandKey";

/* Загруженный файл УПД читается до 4 минут, и хозяин чтения — страница, а не окно, из которого его загрузили:
   — карточку или таблицу закрыли — чтение идёт дальше, прочитанное ложится в отправку, а чем кончилось, говорит строка итога;
   — то, что за это время внесли в отправку, без вопроса «было → станет» не заменяется: вопрос задаёт страница и называет отправку;
     изменили, пока он стоял, — спрашивает заново, уже о новом;
   — прочитанное платное: не внесли («Отмена», нет связи) — оно ждёт на странице с «Внести ещё раз», пока с неё не ушли;
   — файл, который не прочитался, прикладывается, только если в отправке не изменилось ничего: спросить тут не о чем;
   — ушли со страницы — ни вопросов серверу, ни записи: показать итог уже негде. Уйти молча не даёт вопрос о потере. */

/** Прочитанное, которое не легло в отправку: `why` — почему. */
export interface KeptUpd { id: string; title: string; number: string; why: string; lay: () => void; drop: () => void }
export interface UpdReadings {
  /** Что с чтением файла этой отправки: «Лист 2 из 3…», «Распознаём…»; пусто — не читается. */
  state: (shipmentId: string) => string;
  /** Файлы → отправка. `open` — на экране ли ещё окно, из которого загрузили: пока да, спрашивает (`ask`) и отвечает оно; `null` —
   *  окна уже нет (или прочитанное осталось ждать), итог говорит страница. */
  attach: (shipment: Shipment, files: File[], from: { ask: AskNumber; open: () => boolean }) => Promise<AttachedUpd | null>;
  kept: KeptUpd[];
}
const PageReadings = createContext<UpdReadings | null>(null);
export const UpdReadingsProvider = PageReadings.Provider;

/** Чтения этой страницы; окно само по себе (без страницы) — своё: закрыли его — закончилось и чтение. */
export function useUpdReadings(): UpdReadings {
  const [own] = useReadings();
  return useContext(PageReadings) ?? own;
}

/** Хозяин чтений — страница: `onShipment` — отправка из ответа, `report` — чем кончилось, когда окна загрузки уже нет: строка итога и
 *  перечитать. Второе — окно вопроса. */
export function usePageUpdReadings(page: ReadingsPage): [UpdReadings, ReactNode] { return useReadings(page); }

export type Landed = { result: AttachedUpd; error?: undefined } | { result?: undefined; error: string };
interface ReadingsPage { onShipment: (next: DispatchShipment) => void; report: (shipment: Shipment, landed: Landed, press: number) => Promise<void> | void }

/** «Да», «приложить файл, а № оставить» и «Отмена» — не вносить ничего, прочитанное подождёт. */
type Said = "yes" | "keep" | "no";
interface LateQuestion { /** Свой у каждого вопроса: следующий — новое окно, а не те же кнопки с другими словами. */ key: string; title: string; text: ReactNode; action: string; danger?: boolean;
  /** Средний ответ, где он есть. */ keep?: string; settle: (said: Said) => void }
/** Столько после появления вопроса нажатия не считаются: второй щелчок двойного или щелчок, начатый до него, ответил бы за человека. */
const FRESH_QUESTION_MS = 400;
/** «Отмена» и Esc: прочитанное остаётся ждать, а не пропадает. */
class NotLaid extends Error {}
/** Отправку меняют прямо под рукой: столько раз подряд берём свежую сами, без ответа человека между ними. */
const FRESH_TRIES = 5;
const isStale = (reason: unknown) => reason instanceof StaleShipment || (reason instanceof ApiError && reason.status === 409);
/** Сервер отверг сам документ или отправку: повторять то же незачем. Сеанс кончился (401) — не отказ: войдут и внесут. */
const isRefused = (reason: unknown) => reason instanceof ApiError && reason.status >= 400 && reason.status < 500 && ![401, 408, 409, 429].includes(reason.status);

/** Что в отправке стало другим с тех пор, как загрузили файл; пусто — ничего. */
function changedSince(before: Shipment, now: Shipment): string {
  if (["Закрыта", "Отменена"].includes(now.status)) return `отправка уже «${now.status}»`;
  const was = seenUpd(before), is = seenUpd(now);
  const word = (text: string | null) => text || "пусто";
  return [now.status !== before.status && `этап стал «${now.status}»`, (was.upd_type ?? "") !== (is.upd_type ?? "") && `тип УПД — ${word(updLabel(is.upd_type))}`,
    was.upd_number.trim() !== is.upd_number.trim() && `№ — ${word(is.upd_number.trim())}`, (was.upd_date ?? "") !== (is.upd_date ?? "") && `дата — ${word(is.upd_date && formatDate(is.upd_date))}`,
    was.upd_url !== is.upd_url && (is.upd_url ? "приложен другой файл" : "файл убрали")].filter(Boolean).join(", ");
}

function useReadings(page?: ReadingsPage): [UpdReadings, ReactNode] {
  /** Читается или вносится: отправка → её имя и что сейчас. */
  const [running, setRunning] = useState<Record<string, { title: string; text: string }>>({});
  const [kept, setKept] = useState<KeptUpd[]>([]);
  /** Поздние вопросы — по одному, остальные ждут: ни один не получает «нет» без человека. */
  const [questions, setQuestions] = useState<LateQuestion[]>([]);
  const latest = useRef(page);
  latest.current = page;
  const life = useRef(new AbortController());
  useEffect(() => {
    if (life.current.signal.aborted) life.current = new AbortController();
    return () => life.current.abort();
  }, []);
  const names = Object.values(running).map((item) => item.title), waits = kept.map((item) => item.title);
  const loss: Loss | undefined = names.length ? { title: `Файл УПД по ${names.join(", ")} ещё читается — уйти?`, text: "Чтение прервётся, файл придётся загрузить заново." }
    : waits.length ? { title: `УПД по ${waits.join(", ")} прочитана, но не внесена — уйти?`, text: "Прочитанное пропадёт, файл придётся загрузить заново." } : undefined;
  useUnsavedGuard(Boolean(page && loss), "Файл УПД", "upd-reading", loss);

  const attach = useMemo(() => {
    const busy = new Set<string>();
    let asked = 0;
    return async (shipment: Shipment, files: File[], from: { ask: AskNumber; open: () => boolean }): Promise<AttachedUpd | null> => {
      const { id } = shipment, { signal } = life.current, title = shipmentTitle(shipment);
      if (busy.has(id)) throw new Error("Файл УПД этой отправки уже читается — дождитесь ответа");
      let press = nextPress();
      const alive = () => { if (signal.aborted) throw new ReadingDropped(); };
      const say = (text: string) => { if (!signal.aborted) setRunning((current) => ({ ...current, [id]: { title, text } })); };
      const forget = () => setKept((current) => current.filter((item) => item.id !== id));
      /** Вопрос страницы. Ответ — новое нажатие: записанное после него новее всего, что сказано, пока вопрос стоял. */
      const ask = async (question: Omit<LateQuestion, "settle" | "key">) => {
        const said = await new Promise<Said>((resolve, reject) => {
          if (signal.aborted) { reject(new ReadingDropped()); return; }
          const gone = () => reject(new ReadingDropped());
          const next: LateQuestion = { ...question, key: `${id}:${asked += 1}`, settle: (answer) => { signal.removeEventListener("abort", gone); setQuestions((current) => current.filter((item) => item !== next)); resolve(answer); } };
          signal.addEventListener("abort", gone, { once: true });
          setQuestions((current) => [...current, next]);
        });
        press = nextPress();
        return said;
      };
      const askNumber: AskNumber = (typed, found) => ask({ title: `Заменить № УПД на «${found}»?`, text: `${title}. № УПД: ${typed} → ${found}. «Отмена» — не вносить ничего: прочитанное подождёт на странице.`, keep: "Приложить файл, № оставить", action: `Заменить на «${found}»` })
        .then((said) => { if (said === "no") throw new NotLaid(`в отправке остался № ${typed}`); return said === "yes"; });
      /** Вопрос окна: окно закрыли, не ответив, — «нет» сказал не человек, и спрашивает страница; ушли и с неё — не пишем ничего. */
      const askOpen: AskNumber = async (typed, found) => {
        const yes = await from.ask(typed, found);
        alive();
        return yes || from.open() ? yes : askNumber(typed, found);
      };
      /** Отправка, какой она стала, пока читали. Не прочиталась — это нет связи, а не «отправку изменили». */
      const now = async () => {
        const answer = await intakeApi.shipments(id);
        alive();
        const found = (answer.shipments ?? []).find((item) => item.id === id);
        if (!found) throw new Error("отправка не найдена");
        return found;
      };
      /** Поверх свежей отправки; изменили между чтением и записью — ещё раз, со своими вопросами заново. */
      const onFresh = async <Done,>(write: (current: Shipment) => Promise<Done>): Promise<Done> => {
        for (let tries = 1; ; tries += 1) {
          const current = await now(), before = press;
          try { const done = await write(current); alive(); return done; }
          catch (reason) {
            alive();
            if (!isStale(reason)) throw reason;
            if (press !== before) tries = 0;  // между попытками человек отвечал
            else if (tries >= FRESH_TRIES) throw new Error("отправку всё время меняют");
          }
        }
      };
      let read: { answer: WarehouseReceiptScan; edo: boolean } | null = null;
      const lay = (answer: WarehouseReceiptScan, edo: boolean) => onFresh(async (current) => {
        const laid = await laySeenAnswer(current, answer, seenUpd(shipment), askNumber,
          (changes) => ask({ title: "Заменить то, что внесли, пока читался файл УПД?", text: <><p>{title}</p>{changes.map((change) => <div key={change.field}>{heldWords(change)}</div>)}<p>«Отмена» — оставить как есть: прочитанное подождёт на странице.</p></>, action: "Заменить", danger: true }).then((said) => said === "yes"),
          () => !signal.aborted, edo);
        alive();
        if (!laid) throw new NotLaid("документы отправки остались как есть");
        return attachedOf(laid, answer);
      });
      const late: LateUpd = {
        lay,
        keep: (file) => onFresh(async (current) => {
          const changed = changedSince(shipment, current);
          if (changed) throw new Error(`файл не прочитан и не приложен: пока он читался, ${changed}`);
          return (await shippingApi.uploadUpd(id, current.version, file)).shipment;
        }),
      };
      const told = async (landed: Landed) => {
        if (landed.result) { forget(); latest.current?.onShipment(landed.result.shipment as DispatchShipment); }
        await latest.current?.report(shipment, landed, press);
      };
      /** Что осталось, когда не вышло: прочитанное — ждать, остальное — строка отказа. */
      const failed = async (reason: unknown) => {
        if (read && !isRefused(reason)) {
          const { answer, edo } = read;
          const again = async () => {
            if (busy.has(id) || signal.aborted) return;
            press = nextPress(); busy.add(id); say("Вносим…");
            try { await told({ result: await lay(answer, edo) }); }
            catch (next) { if (!signal.aborted && !(next instanceof ReadingDropped)) await failed(next); }
            finally { busy.delete(id); done(); }
          };
          const item: KeptUpd = { id, title, number: (answer.recognised.upd_number ?? "").trim(), why: failureText(reason, "не внесена"), lay: () => void again(), drop: forget };
          setKept((current) => [...current.filter((other) => other.id !== id), item]);
          return;
        }
        if (isRefused(reason)) forget();
        await told({ error: failureText(reason, "Файл УПД не загружен") });
      };
      const done = () => { if (!signal.aborted) setRunning(({ [id]: _gone, ...rest }) => rest); };
      busy.add(id); say("Распознаём…");
      try {
        let result: AttachedUpd;
        try {
          result = await attachUpdSheets(shipment, files, askOpen, (index) => say(index ? `Лист ${index} из ${files.length}…` : "Склеиваем…"),
            { signal, takeOver: () => (from.open() ? null : late), read: (answer, edo) => { read = { answer, edo }; } });
        } catch (reason) {
          // Окно ещё на экране, а отправку изменили, пока читали: прочитанное вносится поверх свежей, а не читается за деньги второй раз.
          const known = read as { answer: WarehouseReceiptScan; edo: boolean } | null;
          if (!latest.current || !known || !isStale(reason)) throw reason;
          alive();
          result = await lay(known.answer, known.edo);
        }
        if (signal.aborted) return null;
        if (from.open()) { forget(); return result; }
        await told({ result });
        return null;
      } catch (reason) {
        if (signal.aborted || reason instanceof ReadingDropped) return null;
        if (from.open() && (!latest.current || !read || isRefused(reason))) throw reason;
        await failed(reason);
        return null;
      } finally { busy.delete(id); done(); }
    };
  }, []);
  const readings = useMemo<UpdReadings>(() => ({ state: (id) => running[id]?.text ?? "", attach, kept }), [running, attach, kept]);
  return [readings, questions[0] && <Question {...questions[0]} key={questions[0].key} />];
}

/** Вопрос встаёт сам, пока человек печатает в другом месте: ни одна кнопка не в фокусе, его Enter и Enter сканера ничего не нажмут.
 *  Щелчок сразу после появления — тоже не ответ на него. */
function Question({ title, text, action, danger, keep, settle }: LateQuestion) {
  const [shown] = useState(() => performance.now());
  const press = (said: Said) => (event: MouseEvent) => { if (event.detail < 2 && performance.now() - shown >= FRESH_QUESTION_MS) settle(said); };
  return <PageWindow label={title} size="confirm" close={() => settle("no")}><div className="panel confirm-panel">
    <h2>{title}</h2>
    <div>{text}</div>
    <div className="form-actions">
      {keep && <button type="button" className="secondary" onClick={press("keep")}>{keep}</button>}
      <button type="button" className="secondary" onClick={press("no")}>Отмена</button>
      <button type="button" className={danger ? "primary danger" : "primary"} onClick={press("yes")}>{action}</button>
    </div>
  </div></PageWindow>;
}

/** Прочитанное и не внесённое: `only` — карточка этой отправки, `except` — страница под ней. Это не отказ, а дело, которое ждёт
 *  человека, — жёлтым, как «Перепечатайте…». */
export function KeptUpds({ readings, only, except }: { readings: UpdReadings; only?: string; except?: string }) {
  return <>{readings.kept.filter((item) => only ? item.id === only : item.id !== except).map((item) => <div key={item.id} className="act-refusal upd-kept">
    <div className="warning-inline" role="status"><strong>{only ? "Загрузить УПД:" : `Загрузить УПД · ${item.title}:`}</strong> {item.number ? `УПД № ${item.number} прочитана` : "файл прочитан"}, но не внесена — {item.why}{" "}
      <HandKey className="secondary small" disabled={Boolean(readings.state(item.id))} onPress={item.lay}>{readings.state(item.id) || "Внести ещё раз"}</HandKey></div>
    <button type="button" className="act-refusal-close" aria-label={`Не вносить УПД: ${item.title}`} title="Не вносить: прочитанное пропадёт" onClick={item.drop}>×</button>
  </div>)}</>;
}

/** Удача строкой итога: что из файла легло в отправку. */
export const landedWords = (result: AttachedUpd) => result.remark ? "Файл УПД приложен, № и дата не внесены" : !result.recognised ? "Файл УПД приложен, № и дату распознать не удалось — внесите их вручную"
  : result.fresh ? `УПД № ${result.number} внесён из файла` : "Файл УПД приложен, № отправки не менялся";
