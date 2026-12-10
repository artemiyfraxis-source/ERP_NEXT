import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError, failureText, fulfillmentApi, type FulfillmentFound, type FulfillmentFoundBrief, type FulfillmentFoundPosition, type FulfillmentRequest, type FulfillmentScanResult } from "./api";
import { kbName } from "./fulfillmentBoardModel";
import "./fulfillmentBoard.css";

/* Набор по найденному (владелец 08.12.2026, макет docs/design/kitting-board-2026-12-07/v2): «Скан ГРН» ставит партию в резерв,
   «Набрать найденное» и «Назначить отмеченные» резервируют найденные на складе позиции проекта. Сервер решает, что найдено. */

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
export function ScanGrnField({ project, requests, onChanged, compact = false }: {
  /** Пусто — скан с доски: проект и текущие версии берёт сервер. */
  project?: string; requests: FulfillmentRequest[]; onChanged: () => void | Promise<void>; compact?: boolean;
}) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<FulfillmentScanResult | null>(null);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const busyRef = useRef(false);
  const queue = useRef<string[]>([]);
  const refocus = () => { input.current?.focus(); };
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
      setResult(done);
      await onChanged();
    } catch (reason) {
      setResult(null); setError(failureText(reason, "Не удалось поставить ГРН в резерв"));
      if (reason instanceof ApiError && reason.status === 409) await onChanged();
    } finally {
      busyRef.current = false; setBusy(false);
      next();
    }
  }
  function scan(event: FormEvent) {
    event.preventDefault();
    const value = code.trim();
    setCode("");
    if (!value) return;
    if (busyRef.current) { queue.current.push(value); return; }
    void run(value);
  }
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
  return <div className={`fb-scan${compact ? " is-compact" : ""}`}>
    <form className="fb-scan-form" onSubmit={scan}>
      <label><span className="fb-scan-lbl">Скан ГРН</span>
        {/* Поле сканера: пистолет печатает сюда без клика, поэтому фокус сразу в нём. */}
        <input ref={input} value={code} onChange={(event) => setCode(event.target.value)} placeholder="Сканируйте ГРН с этикетки" autoComplete="off"
          autoFocus aria-busy={busy} /></label>
    </form>
    {result && <div className="fb-scan-res" role="status"><span>{result.message}</span>
      {result.scan_id && <button type="button" className="link-button" disabled={busy} onClick={() => void undo()}>отменить</button>}</div>}
    {error && <div className="fb-scan-err" role="alert"><FulfillmentErrorText text={error} /></div>}
  </div>;
}

/** Найденное по проекту; перечитывается, когда меняются версии заявок. Ошибка — null: окно остаётся с прежней таблицей. */
export function useFound(project: string, versionKey: string, enabled: boolean) {
  const [found, setFound] = useState<FulfillmentFound | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    fulfillmentApi.found(project).then((result) => { if (alive && Array.isArray(result?.positions)) setFound(result); }).catch(() => { if (alive) setFound(null); });
    return () => { alive = false; };
  }, [project, versionKey, enabled]);
  return found;
}

/** Строки одной заявки с группами «найдено / похоже / нет / набрано» (окно заявки: «есть на складе: место, ГРН»). Ошибка —
    пусто: строка пишет прежнее «Ждём поставки», выбор ГРН работает и без этого. */
export function useRequestFound(requestId: string, versionKey: string, enabled: boolean) {
  const [found, setFound] = useState<Map<string, FulfillmentFoundPosition>>(() => new Map());
  useEffect(() => {
    if (!enabled) { setFound(new Map()); return; }
    let alive = true;
    Promise.resolve().then(() => fulfillmentApi.requestFound(requestId))
      .then((result) => { if (alive && Array.isArray(result?.positions)) setFound(new Map(result.positions.map((item) => [item.line_id, item]))); })
      .catch(() => { if (alive) setFound(new Map()); });
    return () => { alive = false; };
  }, [requestId, versionKey, enabled]);
  return found;
}

const kbSort = (a: string, b: string) => a.localeCompare(b, "ru", { numeric: true });
const shelf = (position: FulfillmentFoundPosition) => position.lots.reduce((sum, lot) => sum + (Number(lot.free) || 0), 0);
const placeOf = (position: FulfillmentFoundPosition) => position.lots[0]?.place || "";
const byPlace = (a: FulfillmentFoundPosition, b: FulfillmentFoundPosition) => placeOf(a).localeCompare(placeOf(b), "ru", { numeric: true }) || kbSort(a.kb, b.kb);
const lotText = (position: FulfillmentFoundPosition) => {
  const first = position.lots[0];
  if (!first) return "—";
  return <>{first.grn}{first.package ? ` · пакет ${first.package}` : ""}{position.lots.length > 1 && <small>ещё партий: {position.lots.length - 1}</small>}</>;
};
const Name = ({ position }: { position: FulfillmentFoundPosition }) => <td><b>{position.name}</b>{position.article && <small>{position.article}</small>}</td>;
const Need = ({ position }: { position: FulfillmentFoundPosition }) => <td><span className="kbq">{position.kb} {qty(position.need)} {position.unit}</span></td>;

function Section({ tone, title, count, hint, action, children }: {
  tone: "ok" | "warn" | "danger" | "done"; title: string; count: number; hint?: string; action?: React.ReactNode; children: React.ReactNode;
}) {
  return <section className={`fb-sec s-${tone}`} aria-label={title}>
    <div className="fb-sec-head"><h3>{title}</h3><span className="fb-sec-cnt">{count} поз.</span>{hint && <span className="muted">— {hint}</span>}<span className="fb-sp" />{action}</div>
    {children}
  </section>;
}

/** Разделы окна проекта: найдено / похожее или не хватает / нет на складе / набрано / спишется. Отметки — только у «найдено»:
    похожее кладовщик подбирает сам в общей таблице позиций ниже. */
export function PickSections({ requests, found, busy, canEdit, onBind }: {
  requests: FulfillmentRequest[]; found: FulfillmentFound; busy: boolean; canEdit: boolean; onBind: (lineIds: string[]) => void;
}) {
  const groups = useMemo(() => {
    const pick = (group: FulfillmentFoundPosition["group"]) => found.positions.filter((position) => position.group === group);
    return { found: pick("found").sort(byPlace), similar: pick("similar").sort(byPlace), absent: pick("absent"), picked: pick("picked") };
  }, [found]);
  // Найденное отмечено сразу: типичный путь — «Назначить отмеченные» одним кликом; отметки сбрасываются при новых данных.
  const [checked, setChecked] = useState<Set<string>>(new Set());
  useEffect(() => { setChecked(new Set(groups.found.map((position) => position.line_id))); }, [groups]);
  const [showPicked, setShowPicked] = useState(false);
  const [showWriteOff, setShowWriteOff] = useState(false);
  const toggle = (id: string) => setChecked((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const toggleAll = (list: FulfillmentFoundPosition[], on: boolean) => setChecked((current) => {
    const next = new Set(current);
    list.forEach((position) => (on ? next.add(position.line_id) : next.delete(position.line_id)));
    return next;
  });
  const writeOff = useMemo(() => requests.flatMap((request) => (request.lines ?? [])
    .filter((line) => line.lot && Number(line.reserved) > 0)
    .map((line) => ({ id: line.id, place: line.lot!.storage_location, name: line.name, grn: line.lot!.grn, kb: kbName(request), qty: line.reserved, unit: line.unit })))
    .sort((a, b) => a.place.localeCompare(b.place, "ru", { numeric: true }) || kbSort(a.kb, b.kb)), [requests]);
  const selected = groups.found.filter((position) => checked.has(position.line_id)).map((position) => position.line_id);
  const checkTable = (list: FulfillmentFoundPosition[], rows: (position: FulfillmentFoundPosition) => React.ReactNode, head: React.ReactNode) => {
    const all = list.length > 0 && list.every((position) => checked.has(position.line_id));
    return <table className="grid fb-grid"><thead><tr>
      <th className="chk"><input type="checkbox" aria-label="Отметить все" checked={all} disabled={!canEdit} onChange={(event) => toggleAll(list, event.target.checked)} /></th>{head}</tr></thead>
      <tbody>{list.map((position) => <tr key={position.line_id}>
        <td className="chk"><input type="checkbox" aria-label={`Отметить: ${position.name}, ${position.kb}`} checked={checked.has(position.line_id)} disabled={!canEdit} onChange={() => toggle(position.line_id)} /></td>{rows(position)}</tr>)}</tbody></table>;
  };
  return <div className="fb-sections">
    <Section tone="ok" title="Найдено на складе" count={groups.found.length} hint="по местам хранения, как идти по складу"
      action={canEdit && <button type="button" className="primary small" disabled={busy || selected.length === 0} onClick={() => onBind(selected)}>Назначить отмеченные · {selected.length}</button>}>
      {groups.found.length === 0 ? <div className="fb-sec-empty muted">Найденных позиций нет.</div>
        : checkTable(groups.found, (position) => {
          const take = Math.min(Number(position.need) || 0, shelf(position));
          return <><td className="loc">{placeOf(position) || "—"}</td><Name position={position} /><Need position={position} /><td>{lotText(position)}</td>
            <td className="num">{qty(take)} {position.unit}</td><td className="num">{qty(shelf(position))} {position.unit}</td></>;
        }, <><th>Место</th><th>Позиция</th><th>Кому</th><th>ГРН</th><th className="num">Возьмём</th><th className="num">На полке</th></>)}
    </Section>
    <Section tone="warn" title="Похожее или не хватает" count={groups.similar.length} hint="проверить глазами">
      {groups.similar.length === 0 ? <div className="fb-sec-empty muted">Нет позиций для проверки.</div>
        : <table className="grid fb-grid"><thead><tr><th>Позиция</th><th>Нужно</th><th>Что есть</th><th className="num">На полке</th></tr></thead>
          <tbody>{groups.similar.map((position) => <tr key={position.line_id}><Name position={position} /><Need position={position} />
            <td>{lotText(position)}<small>{placeOf(position)}</small></td><td className="num">{qty(shelf(position))} {position.unit}</td></tr>)}</tbody></table>}
    </Section>
    <Section tone="danger" title="Нет на складе" count={groups.absent.length} hint="снабжение уведомлено">
      {groups.absent.length === 0 ? <div className="fb-sec-empty muted">Всё нужное есть на складе.</div>
        : <table className="grid fb-grid"><thead><tr><th className="chk" /><th>Позиция</th><th>Нужно</th></tr></thead>
          <tbody>{groups.absent.map((position) => <tr key={position.line_id}><td className="chk" /><Name position={position} /><Need position={position} /></tr>)}</tbody></table>}
    </Section>
    <Section tone="done" title="Набрано" count={groups.picked.length}
      action={groups.picked.length > 0 && <button type="button" className="link-button" aria-expanded={showPicked} onClick={() => setShowPicked(!showPicked)}>{showPicked ? "скрыть" : "показать"}</button>}>
      {showPicked && <table className="grid fb-grid"><thead><tr><th>Позиция</th><th>Кому</th><th>ГРН</th></tr></thead>
        <tbody>{groups.picked.map((position) => <tr key={position.line_id}><Name position={position} /><Need position={position} /><td>{lotText(position)}</td></tr>)}</tbody></table>}
    </Section>
    <Section tone="done" title="Спишется со склада" count={writeOff.length} hint="по местам хранения"
      action={writeOff.length > 0 && <button type="button" className="link-button" aria-expanded={showWriteOff} onClick={() => setShowWriteOff(!showWriteOff)}>{showWriteOff ? "скрыть" : "показать"}</button>}>
      {showWriteOff && <table className="grid fb-grid"><thead><tr><th>Место</th><th>Позиция</th><th>ГРН</th><th>КБ</th><th className="num">Спишется</th></tr></thead>
        <tbody>{writeOff.map((row) => <tr key={row.id}><td className="loc">{row.place || "—"}</td><td><b>{row.name}</b></td><td>{row.grn}</td><td>{row.kb}</td><td className="num">{qty(row.qty)} {row.unit}</td></tr>)}</tbody></table>}
    </Section>
  </div>;
}
