import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError, failureText, fulfillmentApi, type FulfillmentCandidate, type FulfillmentFound, type FulfillmentFoundLot, type FulfillmentFoundPosition, type FulfillmentLine, type FulfillmentLot, type FulfillmentRequest, type FulfillmentScanResult } from "./api";
import { matchesWords } from "./DataTable";
import { absentMark, absentPosition, absentTargets, bindPosition, bulkApi, BulkLotsPanel, isOffBook, OffBookQtyPopover, type BulkPosition } from "./FulfillmentBulkLots";
import { latinKeys, notAGrn, qty, scanLike, versionsOf } from "./FulfillmentPick";
import { matchLabelText } from "./stockCandidates";
import { CorrectUnitWindow, canCorrectUnit } from "./FulfillmentUnitFix";
import { CardMenu } from "./IntakeBoardView";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { kbName } from "./fulfillmentBoardModel";
import { LotPicker, projectOf } from "./FulfillmentPage";
import "./fulfillmentBoard.css";

/* Набор проекта одной таблицей (обход склада 09.12.2026, макет 02-nabor-proekta): строки по местам хранения — как идти
   по складу; найденное с тем же артикулом уже отмечено; одна кнопка «Взять отмеченные (N)» в закреплённой строке; скан
   ГРН в единственное поле отмечает строку. Строка, где нужен выбор, открывает выбор партии; редкое — в «⋯» строки.
   Склад двигают только команды сервера: «Взять отмеченные» — `take-lines` (всё или с отчётом), выбор ГРН — `bind`,
   отметки — `off-book` / `absent`, «ГРН на все КБ» — `bind-lots`. */

export interface KitRow {
  position: FulfillmentFoundPosition;
  request: FulfillmentRequest;
  line: FulfillmentLine | undefined;
  place: string;
  /** Площадка (ЦАР / ЖУК): «2B4» без неё неоднозначно. */
  site: string;
  /** Состояние строки одним словом и его тон («найдено», «похоже — проверьте», «не хватает: есть 10 шт», …). */
  state: string;
  /** Тихая вторая часть состояния — почему так: «по наименованию», «тот же артикул», «похожий артикул». */
  why: string;
  tone: Tone;
  /** Можно отметить для «Взять отмеченные»: сервер нашёл точные партии. */
  takeable: boolean;
  /** Порядок обхода: 0 — найдено/похоже (по месту), 1 — ждёт, 2 — набрано. */
  order: number;
}

const byPlace = (a: string, b: string) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b, "ru", { numeric: true });

/** Строки таблицы из ответа «найдено» и заявок: место, слово состояния, порядок обхода. */
export function kitRows(found: FulfillmentFound, requests: FulfillmentRequest[]): KitRow[] {
  const requestOf = new Map(requests.map((request) => [request.id, request]));
  const rows: KitRow[] = [];
  for (const position of found.positions) {
    const request = requestOf.get(position.request_id);
    if (!request) continue;
    const line = request.lines.find((item) => item.id === position.line_id);
    const lot = position.lots[0];
    let state = "ждёт поставки"; let why = ""; let tone: Tone = "neutral"; let order = 1;
    // Чип — СОСТОЯНИЕ, причина — тихой второй частью (координатор RD3): «найдено · по наименованию», «похоже — проверьте ·
    // похожий артикул»; «не хватает: есть 10 шт» и «другая единица» — сами состояния.
    if (position.group === "found") { state = "найдено"; why = matchLabelText(position.match ?? lot?.match); tone = "success"; order = 0; }
    else if (position.group === "similar") {
      const note = position.note || "похожий артикул";
      const own = /^(не хватает|другая единица)/.test(note);
      state = own ? note : "похоже — проверьте"; why = own ? "" : note; tone = "warning"; order = 0;
    }
    else if (position.group === "picked") { state = line && isOffBook(line) ? "есть, не заведено" : "взято"; tone = "info"; order = 2; }
    else if (line && absentMark(line)) { state = "нет на складе"; tone = "danger"; }
    const place = lot?.place ?? (line?.lot?.storage_location ?? "");
    const site = lot?.warehouse ?? line?.lot?.warehouse ?? "";
    rows.push({
      position, request, line, place, site, state, why, tone,
      takeable: position.group === "found", order,
    });
  }
  return rows.sort((a, b) => a.order - b.order || byPlace(a.place, b.place)
    || kbName(a.request).localeCompare(kbName(b.request), "ru", { numeric: true }) || a.position.name.localeCompare(b.position.name, "ru"));
}

/** «в резерв: 24 м · 200 шт» — отмеченное по единицам. */
export function takeTotals(rows: KitRow[]) {
  const sums = new Map<string, number>();
  for (const row of rows) sums.set(row.position.unit, (sums.get(row.position.unit) ?? 0) + (Number(row.position.need) || 0));
  return [...sums.entries()].map(([unit, sum]) => `${qty(sum)} ${unit}`.trim()).join(" · ");
}

/** Партия строки, чей ГРН — отсканированный код (регистр, пробелы и русская раскладка сканера не важны; «ГРН/пакет» — тоже). */
const scannedLot = (code: string, row: KitRow): FulfillmentFoundLot | undefined => {
  const raw = code.trim().toLocaleUpperCase("ru").replace(/\s+/g, "");
  const wanted = new Set([raw, latinKeys(raw)]);
  return row.position.lots.find((lot) => {
    const grn = lot.grn.toLocaleUpperCase("ru");
    return wanted.has(grn) || (lot.package ? wanted.has(`${grn}/${lot.package}`.toLocaleUpperCase("ru")) : false);
  });
};

/** Найденные партии строки как кандидаты «ГРН на все КБ» (отмечены «найдено для строки» с причиной совпадения). */
const asCandidates = (lots: FulfillmentFoundLot[]) => lots.map((lot) => ({
  lot_id: lot.lot_id, match: lot.match ?? "", kind: String(lot.match).startsWith("exact") ? "exact" : "fuzzy",
  by: /^\w+-name/.test(String(lot.match)) || lot.match === "exact-name_article" ? "name" : "article",
}) as unknown as FulfillmentCandidate);

type Run = (operation: () => Promise<{ message: string } | unknown>) => void;

export function KitTable({ project, requests, found, lots, busy, canEdit, run, reload, onCancel, initialScan }: {
  project: string;
  requests: FulfillmentRequest[];
  found: FulfillmentFound;
  lots: FulfillmentLot[];
  busy: boolean;
  canEdit: boolean;
  /** Через `mutate` страницы: одна блокировка, баннер с ответом, перечитка; 409 — перечитка и причина. */
  run: Run;
  reload?: () => void | Promise<void>;
  /** «Отмена» слева от главной кнопки: закрывает окно (отметки не сохраняются — их нечего сохранять). */
  onCancel?: () => void;
  /** Скан с доски, который открыл это окно: строка ответа с «отменить» — здесь, а не под окном. */
  initialScan?: FulfillmentScanResult;
}) {
  // Заявки страница отдаёт новым массивом на каждой отрисовке: строки и отметки пересчитываются только с новыми данными
  // (ответ «найдено» или версии заявок), иначе любая отрисовка снимала бы отметки кладовщика.
  const stamp = requests.map((request) => `${request.id}:${request.version}`).join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => kitRows(found, requests), [found, stamp]);
  const many = requests.length > 1;
  // Найденное отмечено сразу, в той же отрисовке, что и строки (без промежуточного «ничего не отмечено»); новые данные
  // (после действия) отмечают заново.
  const defaults = useMemo(() => new Set(rows.filter((row) => row.takeable).map((row) => row.position.line_id)), [rows]);
  // Скан коробки закрепляет её партию за строкой (строка → партия): «Взять отмеченные» берёт именно её (ревью RD3).
  const noPins = useMemo(() => new Map<string, FulfillmentFoundLot>(), [defaults]);
  const [picked, setPicked] = useState<{ base: Set<string>; ids: Set<string>; pins: Map<string, FulfillmentFoundLot> }>(
    () => ({ base: defaults, ids: defaults, pins: noPins }));
  const fresh = picked.base === defaults;
  const checked = fresh ? picked.ids : defaults;
  const pins = fresh ? picked.pins : noPins;
  const setChecked = (next: Set<string> | ((current: Set<string>) => Set<string>), pin?: Map<string, FulfillmentFoundLot>) => setPicked((current) => {
    const same = current.base === defaults;
    const ids = same ? current.ids : defaults;
    return { base: defaults, ids: typeof next === "function" ? next(ids) : next, pins: pin ?? (same ? current.pins : noPins) };
  });
  // Отказ или «частично» — в строке до следующей удачной перечитки (первая перечитка — сразу после «Взять» — их и показывает).
  const [outcome, setOutcome] = useState<{ map: Map<string, string>; base: FulfillmentFound | null }>({ map: new Map(), base: null });
  useEffect(() => {
    setOutcome((current) => current.map.size === 0 ? current : current.base === null ? { ...current, base: found }
      : current.base === found ? current : { map: new Map(), base: null });
  }, [found]);
  const refused = outcome.map;
  const [query, setQuery] = useState("");
  const [scanNote, setScanNote] = useState<{ text: string; tone: "ok" | "err"; scan?: FulfillmentScanResult } | null>(
    () => initialScan ? { tone: "ok", text: initialScan.message, scan: initialScan } : null);
  const [picker, setPicker] = useState<{ kind: "lot" | "bulk"; lineId: string } | null>(null);
  // «Сколько есть?» у строки или у позиции на все КБ (`all`).
  const [offBookAt, setOffBookAt] = useState<{ lineId: string; anchor: HTMLElement; all: boolean } | null>(null);
  const [fixing, setFixing] = useState<KitRow | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const scanning = useRef(false);
  const queue = useRef<string[]>([]);

  const shown = rows.filter((row) => matchesWords([row.place, row.site, row.position.name, row.position.article, row.position.kb, row.state,
    ...row.position.lots.map((lot) => lot.grn)], query));
  const takeable = rows.filter((row) => row.takeable);
  const marked = takeable.filter((row) => checked.has(row.position.line_id));
  const allOn = takeable.length > 0 && marked.length === takeable.length;
  const toggle = (id: string) => setChecked((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });

  /** «Взять» строки (координатор RD3: действие строки — в её ячейке): тот же `take-lines` с одной строкой и её партией со скана. */
  function takeOne(row: KitRow) { send([row]); }
  function take() { if (marked.length) send(marked); }
  function send(chosenRows: KitRow[]) {
    const lines = chosenRows.map((row) => {
      const pin = pins.get(row.position.line_id);
      return { request_id: row.request.id, line_id: row.position.line_id, ...(pin ? { lots: [{ lot_id: pin.lot_id }] } : {}) };
    });
    run(async () => {
      const result = await fulfillmentApi.takeLines(lines, versionsOf(requests));
      // Отказ и «частично» — в строке, у которой они случились (сервер называет причину); остальные строки взяты.
      setOutcome({ base: null, map: new Map(result.lines.flatMap((line): Array<[string, string]> =>
        line.refused ? [[line.line_id, `не взято: ${line.refused}`]]
          : Number(line.short) > 0 ? [[line.line_id, `взято частично: ${qty(line.taken)} из ${qty(Number(line.taken) + Number(line.short))}`]] : [])) });
      return result;
    });
  }

  /** Скан или ввод в единственное поле. ГРН найденной строки этого проекта (в любой раскладке) ставит её галочку и
      закрепляет за ней отсканированную партию. Любой другой код без пробелов с цифрой — на сервер, как скан с доски: партия
      встаёт в резерв там, где её ждут (в этом проекте или другом — ответ называет проект, есть «отменить»); сервер ответил
      «не этикетка ГРН» — ввод остаётся поиском. Слова — поиск. */
  async function submit(event: FormEvent) {
    event.preventDefault();
    const code = query.trim();
    if (!code) return;
    const hits = takeable.flatMap((row) => { const lot = scannedLot(code, row); return lot ? [{ row, lot }] : []; });
    if (hits.length) {
      const nextPins = new Map(pins);
      for (const { row, lot } of hits) nextPins.set(row.position.line_id, lot);
      setChecked((current) => new Set([...current, ...hits.map(({ row }) => row.position.line_id)]), nextPins);
      setScanNote({ tone: "ok", text: `Отмечено: ${hits.map(({ row, lot }) => `${row.position.name}${many ? ` (${kbName(row.request)})` : ""} — ${lot.grn}`).join(", ")}` });
      setQuery("");
      return;
    }
    if (!scanLike(code)) return;
    setQuery("");
    // Как поле «Скан ГРН» доски: коды уходят по одному, каждый после ответа на предыдущий — два быстрых скана не идут
    // параллельно и ответ одного (в т.ч. 409) не затирается ответом другого.
    if (scanning.current) { queue.current.push(code); return; }
    await serverScan(code);
  }
  async function serverScan(code: string) {
    scanning.current = true;
    try {
      const result = await fulfillmentApi.scanGrnAny(code);
      const elsewhere = result.project && result.project !== project ? `Проект ${result.project}: ` : "";
      setScanNote({ tone: "ok", text: `${elsewhere}${result.message}`, scan: result });
      await reload?.();
    } catch (reason) {
      const text = failureText(reason, "Не удалось поставить ГРН в резерв");
      if (notAGrn(text)) { setQuery(code); setScanNote(null); return; }
      setScanNote({ tone: "err", text });
      if (reason instanceof ApiError && reason.status === 409) await reload?.();
    } finally {
      scanning.current = false;
      const next = queue.current.shift();
      if (next) await serverScan(next);
      else field.current?.focus();
    }
  }
  async function undoScan() {
    const scan = scanNote?.scan;
    if (!scan?.scan_id) return;
    try {
      await fulfillmentApi.undoScan(scan.project || project, scan.scan_id, scan.versions);
      setScanNote(null);
      await reload?.();
    } catch (reason) {
      // 409 — скан уже не отменить целиком: «отменить» уходит, данные перечитываются, причина остаётся.
      setScanNote({ tone: "err", text: failureText(reason, "Не удалось отменить") });
      if (reason instanceof ApiError && reason.status === 409) await reload?.();
    }
  }

  /** Позиция на все КБ проекта («ГРН на все КБ», «есть, не заведено» и «нет на складе» сразу по всем КБ): что ещё ждёт по
      каждой КБ — сумма её открытых строк этой позиции. */
  const bulkOf = (row: KitRow): BulkPosition => {
    const kbs = new Map<string, { request: FulfillmentRequest; label: string; remaining: number }>();
    for (const item of rows) {
      if (item.position.group === "picked" || item.position.article !== row.position.article || item.position.name !== row.position.name) continue;
      const kb = kbs.get(item.request.id) ?? { request: item.request, label: kbName(item.request), remaining: 0 };
      kb.remaining = Math.round((kb.remaining + (Number(item.position.need) || 0)) * 1000) / 1000;
      kbs.set(item.request.id, kb);
    }
    return { article: row.position.article, name: row.position.name, unit: row.position.unit,
      kbs: [...kbs.values()].sort((a, b) => a.label.localeCompare(b.label, "ru", { numeric: true })) };
  };
  /** Партии, найденные для этой позиции по всем КБ (без повторов) — предложение «ГРН на все КБ». */
  const suggestedFor = (row: KitRow) => [...new Map(rows.filter((item) => item.position.group !== "picked"
    && item.position.article === row.position.article && item.position.name === row.position.name)
    .flatMap((item) => item.position.lots).map((lot) => [lot.lot_id, lot])).values()];
  const popAt = (lineId: string, all: boolean) => {
    const anchor = document.querySelector<HTMLElement>(`[data-kit-line="${lineId}"] .board-menu-btn`);
    if (anchor) setOffBookAt({ lineId, anchor, all });
  };

  function menu(row: KitRow) {
    const { request, line } = row;
    if (!canEdit || !line || Number(line.issued) > 0) return [];
    const items: Array<{ label: string; run: () => void }> = [];
    const open = row.position.group !== "picked";
    if (line.lot) items.push({ label: "Снять резерв", run: () => run(() => fulfillmentApi.unbind(request.id, line.id, request.version)) });
    if (isOffBook(line)) items.push({ label: "Снять отметку «есть, не заведено»", run: () => run(() => bulkApi.offBook(request.id, line.id, request.version, false)) });
    if (open) {
      items.push({ label: row.takeable ? "Другой ГРН…" : "Выбрать ГРН…", run: () => setPicker({ kind: "lot", lineId: line.id }) });
      items.push({ label: "Есть, не заведено…", run: () => popAt(line.id, false) });
      items.push(absentMark(line)
        ? { label: "Снять отметку «нет на складе»", run: () => run(() => bulkApi.absent(request.id, line.id, request.version, false)) }
        : { label: "Нет на складе", run: () => run(() => bulkApi.absent(request.id, line.id, request.version, true)) });
      const bulk = bulkOf(row);
      if (many && bulk.kbs.length > 1) {
        items.push({ label: "ГРН на все КБ…", run: () => setPicker({ kind: "bulk", lineId: line.id }) });
        items.push({ label: "Есть, не заведено на все КБ…", run: () => popAt(line.id, true) });
        if (absentTargets(bulk).length) items.push({ label: "Нет на складе на все КБ", run: () => run(() => absentPosition(bulk)) });
      }
    }
    if (canCorrectUnit(line)) items.push({ label: "Исправить единицу позиции…", run: () => setFixing(row) });
    return items;
  }

  const cols = many ? 11 : 10;
  return <div className="kit-table">
    <form className="kit-scan" onSubmit={(event) => void submit(event)}>
      <input ref={field} type="search" value={query} autoFocus autoComplete="off" aria-label="Скан ГРН или поиск по набору"
        placeholder="Сканируйте ГРН с коробки — строка отметится сама; или ищите позицию, артикул, место"
        onChange={(event) => { setQuery(event.target.value); setScanNote(null); }} />
    </form>
    {scanNote && <div className={scanNote.tone === "ok" ? "fb-scan-res" : "fb-scan-err"} role={scanNote.tone === "ok" ? "status" : "alert"}>
      <span>{scanNote.text}</span>
      {scanNote.scan?.scan_id && <button type="button" className="link-button" disabled={busy} onClick={() => void undoScan()}>отменить</button>}</div>}
    <div className="table-wrap"><table className="grid kit-grid">
      <thead><tr>
        <th className="chk">{canEdit && <label className="kit-hit"><input type="checkbox" aria-label="Отметить все найденные" checked={allOn} disabled={!takeable.length}
          onChange={(event) => setChecked(event.target.checked ? new Set(takeable.map((row) => row.position.line_id)) : new Set())} /></label>}</th>
        <th>Место</th>{many && <th>КБ</th>}<th>Позиция</th><th className="kit-art">Артикул КД</th><th className="num">Нужно</th><th className="num kit-take">Берём</th><th className="kit-unit">Ед.</th>
        <th>ГРН</th><th className="num">На месте</th><th>Состояние</th><th aria-label="Действия" />
      </tr></thead>
      <tbody>
        {shown.map((row) => {
          const id = row.position.line_id;
          const lot = row.position.lots[0];
          const why = refused.get(id);
          const pin = pins.get(id);
          const items = menu(row);
          const taking = row.position.group === "found" ? row.position.need : row.position.group === "picked" && row.line ? (Number(row.line.issued) > 0 ? row.line.issued : row.line.reserved) : null;
          return <FragmentRow key={id}>
            <tr data-kit-line={id} className={`kit-row is-${row.position.group}${checked.has(id) ? " is-on" : ""}`}>
              <td className="chk">{canEdit && row.takeable && <label className="kit-hit"><input type="checkbox" aria-label={`Взять: ${row.position.name}${many ? `, ${kbName(row.request)}` : ""}`}
                checked={checked.has(id)} disabled={busy} onChange={() => toggle(id)} /></label>}</td>
              <td className="loc" title={row.site ? `Площадка ${row.site}` : undefined}>{row.place ? `${row.place}${row.site ? ` · ${row.site}` : ""}` : "—"}</td>
              {many && <td>{kbName(row.request)}</td>}
              <td className="kit-name" title={row.position.name}>{row.position.name}</td>
              <td className="mono kit-art">{row.position.article || "—"}</td>
              <td className="num">{qty(row.position.need)}<span className="kit-unit-inline"> {row.position.unit}</span></td>
              <td className="num kit-take">{canEdit && row.takeable
                ? <button type="button" className="secondary small kit-take-one" disabled={busy} aria-label={`Взять ${qty(taking)} ${row.position.unit}: ${row.position.name}${many ? `, ${kbName(row.request)}` : ""}`}
                  onClick={() => takeOne(row)}>Взять {qty(taking)}</button>
                // Строка, где нужен выбор, — «Выбрать…» в той же ячейке, где у найденной «Взять» (действие строки — в её ячейке).
                : canEdit && row.position.group === "similar" ? <button type="button" className="secondary small" disabled={busy}
                  onClick={() => setPicker(picker?.lineId === id ? null : { kind: "lot", lineId: id })} aria-expanded={picker?.lineId === id}>Выбрать…</button>
                : taking == null ? "—" : qty(taking)}</td>
              <td className="kit-unit">{row.position.unit}</td>
              <td className="mono">{pin ? <span title="Партия со скана — её возьмут первой">{pin.grn} · скан</span>
                : lot ? `${lot.grn}${lot.package ? ` · ${lot.package}` : ""}${row.position.lots.length > 1 ? ` +${row.position.lots.length - 1}` : ""}` : row.line?.lot?.grn ?? "—"}</td>
              <td className="num">{lot && row.position.group !== "picked" ? qty(lot.free) : "—"}</td>
              <td>{why ? <StatusChip tone={why.startsWith("взято") ? "warning" : "danger"} title={why}>{why}</StatusChip> : <StatusChip tone={row.tone} title={row.why ? `${row.state} · ${row.why}` : row.state}>{row.state}{row.why && <span className="kit-why"> · {row.why}</span>}</StatusChip>}</td>
              <td className="kit-act">
                <CardMenu items={items} label={row.position.name} />
                {offBookAt?.lineId === id && row.line && (() => {
                  const bulk = offBookAt.all ? bulkOf(row) : null;
                  const max = bulk ? bulk.kbs.reduce((sum, kb) => sum + kb.remaining, 0) : Number(row.position.need) || 0;
                  return <OffBookQtyPopover anchor={offBookAt.anchor} name={row.position.name} unit={row.position.unit} max={max}
                    scope={bulk ? `по ${bulk.kbs.length} КБ` : undefined} busy={busy} onCancel={() => setOffBookAt(null)}
                    onConfirm={(quantity) => {
                      const line = row.line!; setOffBookAt(null);
                      run(() => bulk ? bindPosition(project, bulk, [], true, quantity) : bulkApi.offBook(row.request.id, line.id, row.request.version, true, quantity));
                    }} />;
                })()}
              </td>
            </tr>
            {picker?.lineId === id && row.line && <tr className="detail"><td colSpan={cols + 1}>
              {picker.kind === "lot"
                ? <LotPicker line={row.line} lots={lots} busy={busy} suggested={row.position.group === "picked" ? [] : row.position.lots}
                  reason={row.position.group === "similar" ? row.state : ""}
                  onPick={(lotId) => { setPicker(null); run(() => fulfillmentApi.bind(row.request.id, id, row.request.version, lotId)); }} />
                : <BulkLotsPanel project={project} position={bulkOf(row)} versionKey={stamp} suggested={asCandidates(suggestedFor(row))}
                  busy={busy} run={(operation) => run(operation)} onClose={() => setPicker(null)} />}
            </td></tr>}
          </FragmentRow>;
        })}
        {!shown.length && <tr><td colSpan={cols + 1} className="empty">{rows.length ? "По запросу ничего нет — сотрите слова." : "Позиций нет."}</td></tr>}
      </tbody>
    </table></div>
    {canEdit && <div className="kit-foot">
      <span className="kit-sum">Отмечено <b>{marked.length}</b> из {rows.filter((row) => row.position.group !== "picked").length}
        {marked.length > 0 && <> · в резерв: <b>{takeTotals(marked)}</b></>}</span>
      {onCancel && <button type="button" className="secondary" onClick={onCancel}>Отмена</button>}
      <button type="button" className="primary" disabled={busy || !marked.length} onClick={take}>Взять отмеченные ({marked.length})</button>
    </div>}
    {fixing?.line && <CorrectUnitWindow request={fixing.request} line={fixing.line} project={projectOf(fixing.request)} close={() => setFixing(null)}
      done={(message) => run(async () => ({ message }))} />}
  </div>;
}

function FragmentRow({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
