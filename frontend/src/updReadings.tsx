import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { nextPress } from "./actionOutcomes";
import { ApiError, failureText, shippingApi, type Shipment } from "./api";
import { useUnsavedGuard } from "./EditSection";
import { intakeApi, type DispatchShipment } from "./productionIntakeApi";
import { ReadingDropped, type AttachedUpd, type LateUpd } from "./ShipmentData";
import { shipmentTitle } from "./shipmentTitle";
import { attachedOf, attachUpdSheets, heldWords, laySeenAnswer, seenUpd, StaleShipment, type AskNumber } from "./updSheets";
import { useConfirm, type ConfirmQuestion } from "./useConfirm";

/* Загруженный файл УПД читается до 4 минут, и хозяин чтения — страница, а не окно, из которого его загрузили:
   — карточку или таблицу закрыли — чтение идёт дальше, прочитанное ложится в отправку, а чем кончилось, говорит строка итога;
   — то, что за это время внесли в отправку, без вопроса «было → станет» не заменяется: вопрос задаёт страница и называет отправку;
   — ушли со страницы — ни вопросов серверу, ни записи: показать итог уже негде. Уйти молча не даёт общий вопрос о несохранённом. */

export interface UpdReadings {
  /** Что с чтением файла этой отправки: «Лист 2 из 3…», «Распознаём…»; пусто — не читается. */
  state: (shipmentId: string) => string;
  /** Файлы → отправка. `open` — на экране ли ещё окно, из которого загрузили: пока да, спрашивает (`ask`) и отвечает оно; `null` —
   *  окна уже нет, итог сказала страница. */
  attach: (shipment: Shipment, files: File[], from: { ask: AskNumber; open: () => boolean }) => Promise<AttachedUpd | null>;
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

function useReadings(page?: ReadingsPage): [UpdReadings, ReactNode] {
  const [running, setRunning] = useState<Record<string, string>>({});
  const [confirm, question] = useConfirm();
  const latest = useRef({ page, confirm });
  latest.current = { page, confirm };
  const life = useRef(new AbortController());
  useEffect(() => {
    if (life.current.signal.aborted) life.current = new AbortController();
    return () => life.current.abort();
  }, []);
  useUnsavedGuard(Boolean(page) && Object.keys(running).length > 0, "Файл УПД ещё читается", "upd-reading");

  const attach = useMemo(() => {
    const busy = new Set<string>();
    let asked: Promise<unknown> = Promise.resolve();
    /** Два поздних вопроса встают в очередь: второй поверх открытого `useConfirm` ответил бы «нет» за человека. */
    const ask = (next: ConfirmQuestion) => { const answer = asked.then(() => latest.current.confirm(next)); asked = answer; return answer; };
    return async (shipment: Shipment, files: File[], from: { ask: AskNumber; open: () => boolean }): Promise<AttachedUpd | null> => {
      const { id } = shipment, { signal } = life.current, title = shipmentTitle(shipment);
      if (busy.has(id)) throw new Error("Файл УПД этой отправки уже читается — дождитесь ответа");
      const say = (text: string) => { if (!signal.aborted) setRunning((current) => ({ ...current, [id]: text })); };
      /** Отправка, какой она стала, пока читали: пишем поверх неё, а заменённое сервер сверит с тем, что было при загрузке. */
      const now = async () => {
        const found = await intakeApi.shipments(id).then((answer) => (answer.shipments ?? []).find((item) => item.id === id), () => undefined);
        if (signal.aborted) throw new ReadingDropped();
        return found ?? shipment;
      };
      const askNumber: AskNumber = (typed, found) => ask({ title: `Заменить № УПД на «${found}»?`, text: `${title}. № УПД: ${typed} → ${found}. «Отмена» оставит «${typed}».`, action: `Заменить на «${found}»` });
      /** Вопрос окна: окно закрыли, не ответив, — «нет» сказал не человек, и спрашивает страница; ушли и с неё — не пишем ничего. */
      const askOpen: AskNumber = async (typed, found) => {
        const yes = await from.ask(typed, found);
        if (signal.aborted) throw new ReadingDropped();
        if (yes || from.open()) return yes;
        const said = await askNumber(typed, found);
        if (signal.aborted) throw new ReadingDropped();
        return said;
      };
      const late: LateUpd = {
        lay: async (answer, edo) => {
          const laid = await laySeenAnswer(await now(), answer, seenUpd(shipment), askNumber,
            (changes) => ask({ title: "Заменить то, что внесли, пока читался файл УПД?", text: <><p>{title}</p>{changes.map((change) => <div key={change.field}>{heldWords(change)}</div>)}</>, action: "Заменить", danger: true }),
            () => !signal.aborted, edo);
          if (signal.aborted) throw new ReadingDropped();
          if (!laid) throw new Error("УПД из файла не внесена: документы отправки остались как есть");
          return attachedOf(laid, answer);
        },
        keep: async (file) => {
          const current = await now();
          if (current.upd_url !== shipment.upd_url) throw new Error("файл УПД не прочитан и не приложен: в отправке уже другой файл");
          return (await shippingApi.uploadUpd(id, current.version, file)).shipment;
        },
      };
      const press = nextPress();
      busy.add(id); say("Распознаём…");
      try {
        const result = await attachUpdSheets(shipment, files, askOpen, (index) => say(index ? `Лист ${index} из ${files.length}…` : "Склеиваем…"), { signal, takeOver: () => (from.open() ? null : late) });
        if (signal.aborted) return null;
        if (from.open()) return result;
        latest.current.page?.onShipment(result.shipment as DispatchShipment);
        await latest.current.page?.report(shipment, { result }, press);
        return null;
      } catch (reason) {
        if (signal.aborted || reason instanceof ReadingDropped) return null;
        if (from.open()) throw reason;
        const stale = reason instanceof StaleShipment || (reason instanceof ApiError && reason.status === 409);
        await latest.current.page?.report(shipment, { error: stale ? "УПД из файла не внесена: отправку изменили — загрузите файл ещё раз" : failureText(reason, "Файл УПД не загружен") }, press);
        return null;
      } finally {
        busy.delete(id);
        if (!signal.aborted) setRunning(({ [id]: _done, ...rest }) => rest);
      }
    };
  }, []);
  const readings = useMemo<UpdReadings>(() => ({ state: (id) => running[id] ?? "", attach }), [running, attach]);
  return [readings, question];
}

/** Удача строкой итога: что из файла легло в отправку. */
export const landedWords = (result: AttachedUpd) => result.remark ? "Файл УПД приложен, № и дата не внесены" : !result.recognised ? "Файл УПД приложен, № и дату распознать не удалось — внесите их вручную"
  : result.fresh ? `УПД № ${result.number} внесён из файла` : "Файл УПД приложен, № отправки не менялся";
