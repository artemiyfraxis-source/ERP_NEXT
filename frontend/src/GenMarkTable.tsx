import { memo, useId, useRef } from "react";
import { AutoTextarea } from "./AutoTextarea";
import { Toggle } from "./GenControls";
import {
  kdMarkLen, MARK_KIND_DEFAULT, MARK_PLACES, MARK_PLACES_SHORT, MARK_PRINTERS, markIsTp80e, markIsTube, markItemText, markLenShort, markMaterialOptions,
  markMaterialShort, markMaterialSource, markPrinterName, markRowActive, markTargetIsBranch, newMarkRow, productMarkRow, type MarkMat, type MarkPlace, type MarkPrinter, type MarkRow,
} from "./tcGenMarks";
import { expandMarkSerial, hasMarkSerial, insertMarkSerial, MARK_SERIAL_WIDTHS, markSerialWidth, withMarkSerialWidth } from "./markSerial";

type CompLike = { art?: string; name?: string };

/** Штук меток на изделие (строка без «Кол-во» — одна). */
export function markTotal(rows: MarkRow[]): string {
  return String(rows.filter(markRowActive).reduce((sum, row) => sum + (Number(row.qty.replace(",", ".")) || 1), 0)).replace(".", ",");
}

/** Флажки на провод печатает маркиратор карты INS_MARK_AUTO — так он назван и в строке «что будет», и в выборе «Чем печатаем». */
const FLAG_MARKER_NAME = "маркиратор флажков ZCUT-RT430";
type PlanOp = { type: string; opKey: string; tmplHint?: string; markTube?: boolean; markPhase?: string; marks?: unknown[] };
const MARK_PLURAL = (n: number) => (n % 10 === 1 && n % 100 !== 11 ? "метка" : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? "метки" : "меток");
/** Что сделает генератор с метками (10.12, G13): «4 метки · печать: портативный принтер TP80E · надеть до монтажа разъёмов · усадка»
 *  — по операциям, что он уже построил; меток нет — "". `where` — где появится задание на печать. */
export function markPlan(ops: PlanOp[], rows: MarkRow[]): { line: string; where: string } {
  const total = Number(markTotal(rows).replace(",", "."));
  if (!total) return { line: "", where: "" };
  const print = ops.find((op) => op.opKey === "cutMark" || op.opKey === "cutKdMark" || (op.type === "insMark" && op.markPhase === "print"));
  const code = String(print?.tmplHint || "").toUpperCase();
  const lower = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
  const printer = !print ? "" : code === "PRINT_MARK" ? lower(markPrinterName("portable")) : code === "PRINT_MARK_TUBE" || code === "INS_MARK_TUBE_AUTO" ? lower(markPrinterName("tube"))
    : code === "INS_MARK_AUTO" ? FLAG_MARKER_NAME : "без печати — резка трубки";
  const fit = ops.filter((op) => op.type === "insTut" && op.markTube && /^onMark/.test(op.opKey));
  const shrink = ops.some((op) => op.type === "heatTut" && op.markTube && /^heatMark/.test(op.opKey));
  const own = ops.some((op) => op.type === "insMark" && op.markPhase !== "print" && (op.marks || []).length);
  const parts = [`${String(total).replace(".", ",")} ${MARK_PLURAL(total)}`,
    printer ? `печать: ${printer}` : own ? "печать и монтаж — операция «Маркировка»" : "",
    fit.length ? (fit.some((op) => op.opKey === "onMark") ? "надеть до монтажа разъёмов" : "надеть на ветви") : "",
    shrink ? "усадка" : ""].filter(Boolean);
  const where = printer && !printer.startsWith("без") ? `задание «Печать маркировки» появится в очереди принтера (${printer}) после запуска КБ в производство` : "";
  return { line: parts.join(" · "), where };
}

/** Вид строки: список материалов (общий у строк с одним набором — те же массивы, чтобы строка не перерисовывалась зря), подписи
 *  к нему и «нет в справочнике». Считается один раз на строку, пока она не менялась (материал, позиция состава) и не менялись
 *  справочник, состав и метки состава: на 80 метках иначе «короткие имена» считались строки × материалы² на каждую правку. */
type RowView = { missing: boolean; listed: string[]; labels: Map<string, string> };
type MarkViewCache = { mats: MarkMat[]; comps: CompLike[]; kitSig: string; tp80e: boolean; views: WeakMap<MarkRow, RowView>; lists: Map<string, { listed: string[]; labels: Map<string, string> }> };

function useMarkRowViews(kitMarks: CompLike[], comps: CompLike[], mats: MarkMat[], tp80e: boolean) {
  const cache = useRef<MarkViewCache | null>(null);
  const kitSig = kitMarks.map((comp) => `${comp.art || ""}\u0001${comp.name || ""}`).join("\u0002");
  if (!cache.current || cache.current.mats !== mats || cache.current.comps !== comps || cache.current.kitSig !== kitSig || cache.current.tp80e !== tp80e) {
    cache.current = { mats, comps, kitSig, tp80e, views: new WeakMap(), lists: new Map() };
  }
  const current = cache.current;
  return (row: MarkRow): RowView => {
    const known = current.views.get(row);
    if (known) return known;
    const options = markMaterialOptions(row, kitMarks, mats, tp80e);
    const listed = options.includes(row.material) ? options : [...options, row.material];
    const listKey = listed.join("\u0001");
    let list = current.lists.get(listKey);
    if (!list) {
      list = { listed, labels: new Map(listed.filter((name) => name && !markIsTp80e(name)).map((name) => [name, markMaterialShort(name, listed)])) };
      current.lists.set(listKey, list);
    }
    const view = { missing: markMaterialSource(row.material, mats, comps, row.kit) === null, listed: list.listed, labels: list.labels };
    current.views.set(row, view);
    return view;
  };
}

type MarkRowApi = {
  set: (index: number, patch: Partial<MarkRow>) => void;
  setTarget: (index: number, target: string) => void;
  remove: (index: number) => void;
  insertSerial: (index: number) => void;
  box: (index: number, node: HTMLTextAreaElement | null) => void;
  caret: (index: number, at: number) => void;
};

/** Строка таблицы меток. Перерисовывается, только когда изменилась она сама (объект строки), её список материалов, Ø TP80E,
 *  «не помещается» или номер: правка одной метки не трогает остальные 79. */
const MarkRowView = memo(function MarkRowView({ row, index, listId, view, mm, tp80eOn, shortNeed, api }: {
  row: MarkRow; index: number; listId: string; view: RowView; mm: number; tp80eOn: boolean; shortNeed: number | null; api: MarkRowApi;
}) {
  const n = index + 1;
  const { missing, listed, labels } = view;
  const label = (name: string) => (name ? (markIsTp80e(name) ? markMaterialShort(name, listed, mm) : labels.get(name) ?? name) : "— не задан —");
  return <tr>
    <td className="num">{n}</td>
    <td><input aria-label={`Что маркируем ${n}`} list={`${listId}-targets`} value={row.target} title={row.target || undefined} placeholder="ветвь, разъём, провод, жгут" onChange={(event) => api.setTarget(index, event.target.value)} /></td>
    <td><AutoTextarea aria-label={`Надпись ${n}`} value={row.text} placeholder="как в КД" title="Флажок с разным текстом на половинах — через «|»: X1 | X2" onChange={(text) => api.set(index, { text })}
        ref={(node) => api.box(index, node)}
        onSelect={(event) => api.caret(index, event.currentTarget.selectionStart)} />
      {/* «№ изделия»: у надписи с номером — разрядность и пример всегда; у остальных кнопка видна в строке с фокусом. */}
      {hasMarkSerial(row.text) ? <span className="gen-marks-serial on">
        <select aria-label={`Цифр в номере ${n}`} value={markSerialWidth(row.text)} onChange={(event) => api.set(index, { text: withMarkSerialWidth(row.text, Number(event.target.value)) })}>
          {MARK_SERIAL_WIDTHS.map((width) => <option key={width} value={width}>{width ? `${width} цифры, ${"1".padStart(width, "0")}` : "без нулей, 1"}</option>)}
        </select>
        <small title="Номер изделия ставит задание: на каждом изделии свой">{expandMarkSerial(row.text, 1)}, {expandMarkSerial(row.text, 2)} …</small>
      </span> : <span className="gen-marks-serial">
        <button type="button" className="gen-marks-serial-add" aria-label={`Вставить № изделия в надпись ${n}`}
          title="Номер изделия в партии: на каждом изделии задания свой — 1, 2, 3…" onClick={() => api.insertSerial(index)}>+ № изделия</button>
      </span>}</td>
    {/* Одно значение в ячейке (ревью 10.12): материал коротко, полное наименование, позиция состава, Ø TP80E и «нет в
        справочнике» — в подсказке; пропуск — рамка. */}
    <td><select aria-label={`Материал ${n}`} className={missing ? "is-warn" : undefined} value={row.material}
      title={[row.material, row.kit ? `расходует позицию состава ${row.kit}` : "", tp80eOn && markIsTp80e(row.material) ? "Ø трубки по тому, что под меткой" : "",
        missing ? "нет в справочнике БД.МАТ и в составе" : ""].filter(Boolean).join(" — ") || undefined}
      onChange={(event) => api.set(index, { material: event.target.value })}>
      {listed.map((name) => <option key={name} value={name} title={name}>{label(name)}</option>)}
    </select></td>
    <td><span className="gen-marks-place">
      <select aria-label={`Где ${n}`} value={row.place} title={MARK_PLACES.find(([key]) => key === row.place)?.[1]} onChange={(event) => api.set(index, { place: event.target.value as MarkPlace })}>
        {MARK_PLACES.map(([key, full]) => <option key={key} value={key} title={full}>{MARK_PLACES_SHORT[key]}</option>)}
      </select>
      {row.place === "dist" && <span className="gunit" data-unit="мм"><input aria-label={`Расстояние от конца ${n}`} inputMode="decimal" value={row.mm} placeholder="—" onChange={(event) => api.set(index, { mm: event.target.value })} /></span>}
      {row.place === "body" && <span className="gunit" data-unit="мм"><input aria-label={`Расстояние от корпуса ${n}`} inputMode="decimal" value={row.mm} placeholder="—" title="Расстояние от корпуса разъёма, мм; пусто — по КД" onChange={(event) => api.set(index, { mm: event.target.value })} /></span>}
      {row.place === "free" && <AutoTextarea aria-label={`Место ${n}`} value={row.where} placeholder="где по КД" onChange={(where) => api.set(index, { where })} />}
    </span></td>
    <td><input aria-label={`На изделие ${n}`} title="Штук на изделие" className="num" inputMode="decimal" value={row.qty} onChange={(event) => api.set(index, { qty: event.target.value })} /></td>
    <td>{markIsTube(row.material) && <input aria-label={`Длина трубки ${n}`} title={shortNeed !== null ? `Надпись не помещается — нужно ${shortNeed} мм` : "Длина отрезка трубки, мм"}
      className={shortNeed !== null ? "num is-warn" : "num"} inputMode="decimal" value={row.len ?? ""} placeholder={markIsTp80e(row.material) ? String(kdMarkLen({ text: row.text })) : "—"}
      onChange={(event) => api.set(index, { len: event.target.value })} />}</td>
    <td><button type="button" className="btn-x" aria-label={`Удалить метку ${n}`} onClick={() => api.remove(index)}>×</button></td>
  </tr>;
});

/** «Маркировка жгута» генератора: таблица меток (что, надпись, материал, где, сколько на изделие) и быстрое
 *  заполнение — по разъёмам формы и из чертежа жгута позиции. Материал — из состава или БД.МАТ; чужой помечен. */
export function MarkTable({ enabled, onEnabled, hint, rows, onChange, targets, kitMarks, comps, mats, productDesignation, onByConnectors, onFromDrawing, drawingBusy, note, tp80eMm,
  title = "Маркировка жгута", printer, onPrinter, plan }: {
  enabled: boolean;
  onEnabled: (on: boolean) => void;
  /** Серая подсказка под переключателем: счёт меток или бирки из состава. */
  hint: string;
  rows: MarkRow[];
  onChange: (rows: MarkRow[]) => void;
  targets: string[];
  /** Маркировочные позиции состава: в выборе вида после Термотрубки и Хлястика, первая — по умолчанию у новых меток. */
  kitMarks: CompLike[];
  /** Обозначение изделия для «Маркировать изделие»; пусто — кнопки нет. */
  productDesignation?: string;
  comps: CompLike[];
  mats: MarkMat[];
  onByConnectors?: () => void;
  onFromDrawing?: () => void;
  drawingBusy?: boolean;
  note?: string;
  /** Печать на трубке TP80E (владелец 07.12): есть — в выборе материала «Термотрубка TP80E (авто Ø)», у такой строки виден Ø
   *  трубки, подобранный по тому, что под меткой. */
  tp80eMm?: (row: MarkRow) => number;
  /** Подпись переключателя. */
  title?: string;
  /** «Чем печатаем» (10.12): есть — выбор в шапке блока. */
  printer?: MarkPrinter;
  onPrinter?: (printer: MarkPrinter) => void;
  /** Строка «что будет» (markPlan): под шапкой включённого блока. */
  plan?: { line: string; where: string };
}) {
  const flagMarker = !!plan && plan.line.includes(`печать: ${FLAG_MARKER_NAME}`);
  const id = useId();
  // Поле «Надпись» строки и где в нём стоял курсор: «№ изделия» встаёт туда, иначе в конец.
  const textBoxes = useRef(new Map<number, HTMLTextAreaElement>());
  const carets = useRef(new Map<number, number>());
  // Обработчики строк — одни и те же между отрисовками (читают свежие строки через ссылку): иначе строки не удержать от перерисовки.
  const live = useRef({ rows, onChange });
  live.current = { rows, onChange };
  const api = useRef<MarkRowApi | null>(null);
  if (!api.current) {
    // Набранное заново (цель или надпись) «Вернуть прежние» не возвращает — из памяти о строке до перевода (`old`) оно уходит.
    const set = (index: number, patch: Partial<MarkRow>) => live.current.onChange(live.current.rows.map((row, i) => {
      if (i !== index) return row;
      const { old, ...own } = row, kept = { ...old };
      if ("target" in patch) delete kept.target;
      if ("text" in patch) delete kept.text;
      return { ...own, ...patch, ...(Object.keys(kept).length ? { old: kept } : {}) };
    }));
    api.current = {
      set,
      setTarget: (index, target) => set(index, { target, ...(markTargetIsBranch(target) && live.current.rows[index]?.place === "conn" ? { place: "body" as MarkPlace } : {}) }),
      remove: (index) => live.current.onChange(live.current.rows.filter((_, i) => i !== index)),
      insertSerial: (index) => {
        const inserted = insertMarkSerial(live.current.rows[index].text, carets.current.get(index));
        set(index, { text: inserted.text });
        carets.current.set(index, inserted.caret);
        requestAnimationFrame(() => {
          const box = textBoxes.current.get(index);
          box?.focus();
          box?.setSelectionRange(inserted.caret, inserted.caret);
        });
      },
      box: (index, node) => { if (node) textBoxes.current.set(index, node); else textBoxes.current.delete(index); },
      caret: (index, at) => { carets.current.set(index, at); },
    };
  }
  const rowApi = api.current;
  const viewOf = useMarkRowViews(kitMarks, comps, mats, !!tp80eMm);
  // Позиции состава с надписью («Маркировка "A6" 4/2мм») — не материал: их строки привязаны к позиции (`kit`).
  const kitNames = kitMarks.filter((comp) => !markItemText(comp)).map((comp) => comp.art || comp.name || "").filter(Boolean);
  const hasProductRow = rows.some((row) => row.place === "item");
  // Надпись длиннее отрезка трубки (ревью 10.12): строка помечена, над таблицей — сколько нужно и кнопка поставить.
  const shortLens = rows.map((row, index) => ({ index, need: markLenShort(row) })).filter((item): item is { index: number; need: number } => item.need !== null);
  const shortOf = new Map(shortLens.map((item) => [item.index, item.need]));
  const set = rowApi.set;
  return <div className="gen-marks" aria-label="Маркировка по КД">
    <div className="gen-marks-bar">
      <Toggle checked={enabled} onChange={onEnabled} title={title} hint={hint} />
      {enabled && printer && onPrinter && (flagMarker
        // Флажки на провод печатает маркиратор карты INS_MARK_AUTO — выбор принтера для трубок здесь не при чём: называем тот, что в операции.
        ? <span className="gen-marks-printer"><span>Чем печатаем</span><b>{FLAG_MARKER_NAME}</b></span>
        : <label className="gen-marks-printer"><span>Чем печатаем</span>
          <select aria-label="Чем печатаем метки" value={printer} onChange={(event) => onPrinter(event.target.value as MarkPrinter)}>
            {MARK_PRINTERS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>)}
      {enabled && <span className="gen-marks-actions">
        {onByConnectors && <button type="button" className="secondary small" onClick={onByConnectors}>По разъёмам</button>}
        {onFromDrawing && <button type="button" className="secondary small" disabled={drawingBusy} onClick={onFromDrawing}>{drawingBusy ? "Читаю чертёж…" : "Из чертежа жгута"}</button>}
        <button type="button" className="secondary small" onClick={() => onChange([...rows, newMarkRow({ material: kitNames[0] || MARK_KIND_DEFAULT })])}>+ Метка</button>
        {productDesignation !== undefined && <button type="button" className="secondary small" disabled={hasProductRow} title={hasProductRow ? "Метка изделия уже в таблице" : undefined}
          onClick={() => onChange([...rows, productMarkRow(productDesignation)])}>Маркировать изделие</button>}
      </span>}
    </div>
    {enabled && plan?.line && <div className="gen-marks-plan" role="status"><b>{plan.line}</b>{plan.where && <span>{plan.where}</span>}</div>}
    {enabled && note && <div className="warning-inline">{note}</div>}
    {enabled && shortLens.map(({ index, need }) => <div className="warning-inline gen-marks-short" key={index}>
      <span>Метка {index + 1}: надпись «{rows[index].text.trim()}» не помещается на {markIsTp80e(rows[index].material) ? kdMarkLen(rows[index]) : rows[index].len} мм — нужно {need} мм</span>
      <button type="button" className="secondary small" onClick={() => set(index, { len: String(need) })}>Поставить {need} мм</button>
    </div>)}
    {enabled && <>
    <datalist id={`${id}-targets`}>{targets.map((item) => <option key={item} value={item} />)}</datalist>
    {rows.length ? <div className="gtable-wrap"><table className="gtable">
      <colgroup><col className="c-n" /><col className="c-target" /><col className="c-text" /><col className="c-mat" /><col className="c-place" /><col className="c-qty" /><col className="c-len" /><col className="c-x" /></colgroup>
      <thead><tr><th>№</th><th>Что маркируем</th><th>Надпись</th><th>Вид / материал</th><th>Где</th><th className="num" title="Штук на изделие">Шт.</th><th className="num" title="Длина отрезка трубки, мм">Длина</th><th aria-label="Удалить" /></tr></thead>
      <tbody>{rows.map((row, index) => <MarkRowView key={index} row={row} index={index} listId={id} view={viewOf(row)} tp80eOn={!!tp80eMm}
        mm={tp80eMm && markIsTp80e(row.material) ? tp80eMm(row) : 0} shortNeed={shortOf.get(index) ?? null} api={rowApi} />)}</tbody>
    </table></div> : <div className="gempty">Метки не заданы — в маркировку пойдут бирки из состава. Заполните по разъёмам, из чертежа жгута или добавьте метку.</div>}
  </>}
  </div>;
}
