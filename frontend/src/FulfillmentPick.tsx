import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, failureText, fulfillmentApi, type FulfillmentFound, type FulfillmentFoundBrief, type FulfillmentFoundPosition, type FulfillmentRequest, type FulfillmentScanResult } from "./api";
import { useScanAnywhere } from "./scanHandoff";
import "./fulfillmentBoard.css";

/* Набор по найденному (владелец 08.12.2026, макет docs/design/kitting-board-2026-12-07/v2): «Скан ГРН» ставит партию в резерв,
   «Набрать найденное» и «Назначить отмеченные» резервируют найденные на складе позиции проекта. Сервер решает, что найдено. */

/* Сканер печатает коды клавиш: при русской раскладке «PPM.26.000013» приходит как «ЗЗЬю26ю000013» (та же таблица, что
   `warehouse/scan.py::_RUSSIAN_KEYS`; сервер понимает обе записи — здесь только для сверки с ГРН на экране). */
const RU_KEYS = "ЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ.?";
const EN_KEYS = "QWERTYUIOP[]ASDFGHJKL;'ZXCVBNM,./&";
export const latinKeys = (value: string) => [...value.toLocaleUpperCase("ru")].map((char) => {
  const at = RU_KEYS.indexOf(char);
  return at >= 0 ? EN_KEYS[at] : char;
}).join("");
/** Похоже на скан: без пробелов и с цифрой. Такой ввод уходит на сервер (он и решает, ГРН ли это); слова — поиск. */
export const scanLike = (value: string) => !/\s/.test(value.trim()) && /\d/.test(value);
/** Отказ сервера «это не этикетка ГРН»: ввод остаётся поиском, без ошибки. */
export const notAGrn = (text: string) => /не этикетка ГРН/.test(text);

/** Версии заявок проекта: сервер отвечает 409, если кто-то изменил заявку раньше. */
export const versionsOf = (requests: FulfillmentRequest[]): Record<string, number> => Object.fromEntries(requests.map((request) => [request.id, request.version]));

/** «4», «1,5» — количество с сервера без хвоста нулей. */
export const qty = (value: string | number | null | undefined) => {
  const number = Number(value);
  return Number.isFinite(number) ? String(Math.round(number * 1000) / 1000).replace(".", ",") : "—";
};

export type FoundCounts = FulfillmentFound["counts"];
export type BoardFound = Record<string, FulfillmentFoundBrief>;

/** Подпись заявок для «найдено»: меняется, только когда меняется набор заявок или их версии (не при новом массиве). */
export const requestsStamp = (requests: FulfillmentRequest[]) =>
  requests.map((request) => `${request.id}:${request.version}`).sort().join(",");

/** «На складе найдено» по проектам доски: ОДИН запрос на все проекты (склад читается один раз); перечитывается, когда
    меняется набор проектов или заявки/их версии (`stamp` — после перезагрузки доски), а не при каждом новом массиве
    заявок. Устаревший ответ отменяется (AbortController) и не перезаписывает свежий. */
export function useBoardFound(projects: string[], enabled: boolean, stamp: string) {
  const [found, setFound] = useState<BoardFound>({});
  const key = projects.join("\n");
  useEffect(() => {
    if (!enabled || projects.length === 0) { setFound({}); return; }
    const controller = new AbortController();
    fulfillmentApi.foundMany(projects, controller.signal)
      .then((result) => { if (!controller.signal.aborted && result?.projects) setFound(result.projects); })
      .catch(() => undefined);
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, stamp, enabled]);
  return found;
}

/** Найденные строки карточки: только строки её заявок. */
export function cardFound(found: BoardFound, project: string, requests: FulfillmentRequest[]) {
  const ids = new Set(requests.map((request) => request.id));
  return (found[project]?.found ?? []).filter((item) => ids.has(item.request_id));
}

/** Поле «Скан ГРН»: код с этикетки → резерв; строка результата с «отменить», ошибка красным под полем. Поле не
    блокируется и держит фокус: по Enter код сразу уходит в очередь, а поле очищается — два быстрых скана не склеиваются;
    коды очереди уходят по одному, каждый после ответа на предыдущий. «Отменить» шлёт только id скана и версии: что скан
    забрал из резервов, сервер читает из своей записи. */
export function ScanGrnField({ project, requests, onChanged, compact = false, query, onQuery, onScanned }: {
  /** Пусто — скан с доски: проект и текущие версии берёт сервер. */
  project?: string; requests: FulfillmentRequest[]; onChanged: () => void | Promise<void>; compact?: boolean;
  /** Одно поле доски для поиска и скана (обход 09.12): текст — фильтр доски, Enter с кодом ГРН — скан. */
  query?: string; onQuery?: (value: string) => void;
  /** Скан прошёл: доска открывает проект, куда встала партия; true — ответ показан там, на доске его не дублируем. */
  onScanned?: (result: FulfillmentScanResult) => boolean;
}) {
  const [ownCode, setOwnCode] = useState("");
  const shared = onQuery !== undefined;
  const code = shared ? query ?? "" : ownCode;
  const setCode = (value: string) => (shared ? onQuery!(value) : setOwnCode(value));
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<FulfillmentScanResult | null>(null);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const busyRef = useRef(false);
  const queue = useRef<string[]>([]);
  // Скан открыл окно проекта — сканер дальше печатает в поле окна; поле доски под окном фокус не отбирает.
  const refocus = () => { if (!document.querySelector("[data-page-window]")) input.current?.focus(); };
  /** Следующий код из очереди, иначе фокус в поле. */
  function next() {
    const value = queue.current.shift();
    if (value) void run(value);
    else refocus();
  }
  async function run(value: string) {
    busyRef.current = true; setBusy(true); setError("");
    try {
      // Окно проекта сверяет версии своих заявок; доска — нет: скан действует на партию, а не на прежний вид доски.
      const done = project ? await fulfillmentApi.scanGrn(project, value, versionsOf(requests)) : await fulfillmentApi.scanGrnAny(value);
      // Доска открывает проект скана и показывает ответ с «отменить» в его окне (ревью RD3), а не под окном.
      setResult(onScanned?.(done) ? null : done);
      await onChanged();
    } catch (reason) {
      const text = failureText(reason, "Не удалось поставить ГРН в резерв");
      // Общее поле: сервер сказал «не этикетка ГРН» — ввод остаётся поиском («4A1», «XHP-4»), без ошибки.
      if (shared && notAGrn(text)) { setResult(null); onQuery!(value); return; }
      setResult(null); setError(text);
      if (reason instanceof ApiError && reason.status === 409) await onChanged();
    } finally {
      busyRef.current = false; setBusy(false);
      next();
    }
  }
  function scan(event: FormEvent) {
    event.preventDefault();
    const value = code.trim();
    // В общем поле слова — поиск; код без пробелов с цифрой (в любой раскладке: «ЗЗЬю26ю000013») — на сервер, он судит.
    if (shared && !scanLike(value)) return;
    enqueue(value);
  }
  function enqueue(value: string) {
    setCode("");
    if (!value) return;
    if (busyRef.current) { queue.current.push(value); return; }
    void run(value);
  }
  // Щёлкнули мимо поля — скан всё равно сюда (обход 26.12, M-1); открыто окно — сканы его.
  useScanAnywhere(enqueue, true);
  async function undo() {
    if (!result?.scan_id || busyRef.current) return;
    busyRef.current = true; setBusy(true); setError("");
    try {
      await fulfillmentApi.undoScan(result.project || project || "", result.scan_id, result.versions);
      setResult(null);
      await onChanged();
    } catch (reason) {
      setError(failureText(reason, "Не удалось отменить"));
      // 409 — скан уже не отменить целиком: строка «отменить» уходит, доска перечитывается.
      if (reason instanceof ApiError && reason.status === 409) { setResult(null); await onChanged(); }
    } finally { busyRef.current = false; setBusy(false); next(); }
  }
  return <div className={`fb-scan${compact ? " is-compact" : ""}${shared ? " is-shared" : ""}`}>
    <form className="fb-scan-form" onSubmit={scan}>
      {shared
        ? <input ref={input} data-scan-field="" type="search" className="board-search" value={code} onChange={(event) => { setCode(event.target.value); setError(""); }}
          aria-label="Поиск по доске или скан ГРН" placeholder="Проект, КБ, артикул — или скан ГРН" title="Слова — поиск по доске; скан ГРН ставит партию в резерв там, где её ждут, и открывает этот проект"
          autoComplete="off" autoFocus aria-busy={busy} />
        : <label><span className="fb-scan-lbl">Скан ГРН</span>
          {/* Поле сканера: пистолет печатает сюда без клика, поэтому фокус сразу в нём. */}
          <input ref={input} data-scan-field="" value={code} onChange={(event) => setCode(event.target.value)} placeholder="Сканируйте ГРН с этикетки" autoComplete="off"
            autoFocus aria-busy={busy} /></label>}
    </form>
    {result && <div className="fb-scan-res" role="status"><span>{result.message}</span>
      {result.scan_id && <button type="button" className="link-button" disabled={busy} onClick={() => void undo()}>отменить</button>}</div>}
    {error && <div className="fb-scan-err" role="alert"><FulfillmentErrorText text={error} /></div>}
  </div>;
}

/** Найденное по проекту; перечитывается, когда меняются версии заявок. Отказ сервера не прячется: `error` — текст для окна
    (вместо вечного «Загружаю…»), `retry` читает снова. Прежняя таблица остаётся, пока идёт повторное чтение. */
export function useFound(project: string, versionKey: string, enabled: boolean) {
  const [found, setFound] = useState<FulfillmentFound | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const key = `${project}|${versionKey}|${attempt}`;
  // На какой вопрос склад уже ответил (и отказом): пока не на этот — «ищем», прежний ответ устарел.
  const [settled, setSettled] = useState("");
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    setError("");
    fulfillmentApi.found(project)
      .then((result) => {
        if (!alive) return;
        if (Array.isArray(result?.positions)) setFound(result);
        else { setFound(null); setError("Сервер ответил не так, как ждали"); }
      })
      .catch((reason) => { if (alive) { setFound(null); setError(failureText(reason, "Не удалось прочитать, что найдено на складе")); } })
      .finally(() => { if (alive) setSettled(key); });
    return () => { alive = false; };
  }, [project, versionKey, enabled, attempt]);  // eslint-disable-line react-hooks/exhaustive-deps
  return { found, loading: enabled && settled !== key, error, retry: () => setAttempt((value) => value + 1) };
}

const NOTHING_FOUND: Map<string, FulfillmentFoundPosition> = new Map();
/** Строки одной заявки с группами «найдено / похоже / нет / набрано» (окно заявки: «есть на складе: место, ГРН»). Ошибка —
    пусто: строка пишет «ждёт ГРН», выбор ГРН работает и без этого. */
export function useRequestFound(requestId: string, versionKey: string, enabled: boolean) {
  const key = `${requestId}|${versionKey}`;
  const [answer, setAnswer] = useState<{ key: string; found: Map<string, FulfillmentFoundPosition> }>(() => ({ key: "", found: new Map() }));
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const settle = (found: Map<string, FulfillmentFoundPosition>) => { if (alive) setAnswer({ key, found }); };
    Promise.resolve().then(() => fulfillmentApi.requestFound(requestId))
      .then((result) => settle(Array.isArray(result?.positions) ? new Map(result.positions.map((item) => [item.line_id, item])) : new Map()))
      .catch(() => settle(new Map()));
    return () => { alive = false; };
  }, [key, enabled]);  // eslint-disable-line react-hooks/exhaustive-deps
  const found = answer.key === key ? answer.found : NOTHING_FOUND;
  // `loading` — ответа по этой версии заявки ещё нет: строка не предлагает действие, которое ответ заменит другим.
  return { found, loading: enabled && answer.key !== key };
}
