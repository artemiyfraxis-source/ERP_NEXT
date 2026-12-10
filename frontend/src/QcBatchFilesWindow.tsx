import { useEffect, useRef, useState, type DragEvent } from "react";
import { productionApi, type ProductionInstrument, type VswrPreview, type VswrSerialRow, type VswrTaskOverview } from "./api";
import { formatDay, formatNumber, plural } from "./format";
import { isUsable, isVectorAnalyser } from "./instrumentKind";
import { PageWindow } from "./PageWindow";
import { RemeasurePresets } from "./RemeasureReason";
import { FILE_ACCEPT, readBase64 } from "./VswrSection";

/* «Замеры КСВН партии» (макет 03 обхода ОТК 09.12.2026): несколько файлов ВАЦ разом. Изделие берётся из имени файла
   (заводской номер или «КБ1.5»), ничего не угадывается: файл без номера, с номером двух изделий или второй файл на то же
   изделие ждёт выбора в строке и не пишется. Вердикт каждой строки — с сервера ДО записи (`/vswr/preview`: тот же путь,
   что запись, без фиксации); запись — тем же «Загрузить замер» по файлу. Прибор выбирается один раз и запоминается.
   Решения (годен / брак) окно не принимает — замер записывается, решение — в карточке изделия. */

const LOOKALIKE: Record<string, string> = { A: "А", B: "В", C: "С", E: "Е", H: "Н", K: "К", M: "М", O: "О", P: "Р", T: "Т", X: "Х", Y: "У" };
const VNA_KEY = "erp-quality-batch-vna";

/** Ключ сравнения номеров: без регистра, латиница-двойник — кириллицей («KB1» → «КБ1», как ключ кода коробки), пробелы и
 *  подчёркивания — один разделитель (граница номера). */
export function numberKey(text: string): string {
  return text.toUpperCase().replace(/[A-Z]/g, (char) => LOOKALIKE[char] ?? char).replaceAll("Ё", "Е").replace(/[\s_]+/g, " ")
    .replace(/КВ(?=\d)/g, "КБ");
}

/** Номера изделия, по которым его узнают в имени файла: заводской «FRX.830К.1.КБ1.5», его хвост «КБ1.5», номер ERP. */
function needles(row: Pick<VswrSerialRow, "factory_number" | "serial_number">): string[] {
  const list = [row.factory_number ?? "", row.serial_number];
  const tail = /(?:^|\.)(КБ\d+\.\d+)$/i.exec(row.factory_number ?? "")?.[1];
  if (tail) list.push(tail);
  return list.filter(Boolean).map(numberKey);
}

/** Изделие по имени файла: позиция, если номер одного изделия стоит в имени целиком (после него — не цифра, перед — не
 *  буква/цифра); `null` — номера нет; `"ambiguous"` — подходит к нескольким. */
export function matchFile(fileName: string, rows: Array<Pick<VswrSerialRow, "position" | "factory_number" | "serial_number">>): number | null | "ambiguous" {
  const stem = numberKey(fileName.replace(/\.[^.]+$/, ""));
  const found = new Set<number>();
  for (const row of rows) {
    for (const needle of needles(row)) {
      let at = stem.indexOf(needle);
      while (at >= 0) {
        const before = stem[at - 1] ?? "", after = stem[at + needle.length] ?? "";
        if (!/[0-9A-ZА-Я]/.test(before) && !/[0-9]/.test(after)) { found.add(row.position); break; }
        at = stem.indexOf(needle, at + 1);
      }
    }
  }
  if (found.size > 1) return "ambiguous";
  return found.size ? [...found][0] : null;
}

type Check = { state: "idle" } | { state: "checking" } | { state: "ok" | "recorded"; preview: VswrPreview } | { state: "refused"; error: string };
type Row = { key: string; file: File; position: number | null; matched: "file" | "none" | "ambiguous" | "picked"; check: Check; written?: string; failed?: string };

const vswr2 = (value: number) => formatNumber(value, { digits: 2, minDigits: 2 });
const mhz = (value: number | null | undefined) => (value == null ? "" : formatNumber(value, { digits: 0 }));
const savedVna = () => { try { return localStorage.getItem(VNA_KEY) ?? ""; } catch { return ""; } };

export function QcBatchFilesWindow({ taskId, label, instruments, close, onSaved }: {
  taskId: string;
  /** «830К.1 · КБ1» — заголовок окна. */
  label: string;
  instruments: ProductionInstrument[];
  close: () => void;
  /** Записано: строка итога для рабочего места и перечитать КБ. */
  onSaved: (message: string) => Promise<void> | void;
}) {
  const analysers = instruments.filter((item) => item.kind === "Средство измерений" && isVectorAnalyser(item) && isUsable(item));
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  const [loadError, setLoadError] = useState("");
  // Прибор — только явный выбор контролёра (запомненный с прошлой партии); «первый в списке» не подставляется (QUALITY-01).
  const [instrumentId, setInstrumentId] = useState(() => { const id = savedVna(); return analysers.some((item) => item.id === id) ? id : ""; });
  const [rows, setRows] = useState<Row[]>([]);
  const [reason, setReason] = useState("");
  const [writing, setWriting] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  const checkSeq = useRef<Record<string, number>>({});

  useEffect(() => {
    let live = true;
    productionApi.vswrTask(taskId).then((value) => { if (live) setOverview(value); })
      .catch((reason) => { if (live) setLoadError(reason instanceof Error ? reason.message : "Изделия задания не загрузились"); });
    return () => { live = false; };
  }, [taskId]);

  const serials = overview?.serials ?? [];
  const serialAt = (position: number | null) => serials.find((row) => row.position === position);
  const taken = new Map<number, number>();
  for (const row of rows) if (row.position != null && !row.written) taken.set(row.position, (taken.get(row.position) ?? 0) + 1);
  const duplicate = (row: Row) => row.position != null && (taken.get(row.position) ?? 0) > 1;
  const needsReason = (row: Row) => (serialAt(row.position)?.attempts ?? 0) > 0;
  const reasonNeeded = rows.some((row) => row.position != null && !row.written && needsReason(row));

  const patch = (key: string, change: Partial<Row>) => setRows((current) => current.map((row) => (row.key === key ? { ...row, ...change } : row)));

  async function check(row: Row) {
    const serial = serialAt(row.position);
    if (row.written) return;
    if (!overview || !serial || !instrumentId || duplicate(row)) { patch(row.key, { check: { state: "idle" } }); return; }
    const mine = (checkSeq.current[row.key] ?? 0) + 1;
    checkSeq.current[row.key] = mine;
    patch(row.key, { check: { state: "checking" }, failed: undefined });
    try {
      const answer = await productionApi.previewVswr(await payloadOf(row, serial));
      if (checkSeq.current[row.key] !== mine) return;
      patch(row.key, { check: { state: answer.recorded ? "recorded" : "ok", preview: answer.measurement } });
    } catch (reasonError) {
      if (checkSeq.current[row.key] !== mine) return;
      patch(row.key, { check: { state: "refused", error: reasonError instanceof Error ? reasonError.message : "Файл не проверен" } });
    }
  }
  async function payloadOf(row: Row, serial: VswrSerialRow) {
    const band = overview?.norm.band_mhz;
    return {
      task_id: taskId, position: serial.position, instrument_id: instrumentId, file_name: row.file.name, file_base64: await readBase64(row.file),
      band_from_mhz: band?.[0] ?? null, band_to_mhz: band?.[1] ?? null,
      ...(serial.attempts > 0 && reason.trim() ? { remeasure_reason: reason.trim() } : {}),
    };
  }

  // Проверка заново, когда сменился прибор, причина повторного измерения или изделие строки (и набор строк).
  // Во время записи не перепроверяем: записанная строка сохраняет свой вердикт, у следующих запись идёт по проверенному.
  const signature = rows.map((row) => `${row.key}:${row.position}`).join("|");
  useEffect(() => {
    if (!overview || writing) return;
    for (const row of rows) if (!row.written) void check(row);
  }, [overview, instrumentId, reasonNeeded ? reason.trim() : "", signature, writing]);

  function addFiles(list: FileList | File[] | null) {
    if (!list) return;
    const added: Row[] = Array.from(list).map((file) => {
      const found = matchFile(file.name, serials);
      return { key: `f${++seq.current}`, file, position: typeof found === "number" ? found : null,
        matched: found === "ambiguous" ? "ambiguous" : found == null ? "none" : "file", check: { state: "idle" } };
    });
    setRows((current) => [...current, ...added]);
  }
  function drop(event: DragEvent) {
    event.preventDefault(); setDragging(false);
    addFiles(event.dataTransfer?.files ?? null);
  }
  function pickInstrument(id: string) {
    setInstrumentId(id);
    if (id) { try { localStorage.setItem(VNA_KEY, id); } catch { /* the choice still works without storage */ } }
  }

  const ready = rows.filter((row) => !row.written && row.check.state === "ok" && !duplicate(row));
  const checking = rows.some((row) => row.check.state === "checking");
  const pending = rows.filter((row) => !row.written);
  const matchedCount = pending.filter((row) => row.position != null && !duplicate(row)).length;
  const good = ready.filter((row) => row.check.state === "ok" && row.check.preview.verdict === "pass").length;
  const bad = ready.length - good;
  const skipped = pending.length - ready.length;

  async function writeAll() {
    if (writing || checking || !ready.length) return;
    setWriting(true);
    let written = 0;
    for (const row of ready) {
      const serial = serialAt(row.position);
      if (!serial) continue;
      try {
        await productionApi.uploadVswr(await payloadOf(row, serial));
        written += 1;
        patch(row.key, { written: "записан" });
      } catch (reasonError) {
        patch(row.key, { failed: reasonError instanceof Error ? reasonError.message : "Замер не записан" });
      }
    }
    setWriting(false);
    if (written) await onSaved(`Записано ${written} ${plural(written, ["замер", "замера", "замеров"])} КСВН · ${label}`);
    if (written === ready.length && written === pending.length) close();
  }

  const tryClose = () => { if (writing) return; if (pending.length) setConfirmClose(true); else close(); };
  const norm = overview?.norm;
  const normText = norm && norm.status === "ok" && norm.vswr_max != null
    ? `норма ≤ ${vswr2(norm.vswr_max)}${norm.band_mhz?.[0] != null && norm.band_mhz[1] != null ? ` в полосе ${mhz(norm.band_mhz[0])}–${mhz(norm.band_mhz[1])} МГц` : ""}`
    : norm ? `норма не установлена${norm.reason ? ` (${norm.reason})` : ""}` : "";
  const chosen = analysers.find((item) => item.id === instrumentId);

  return <PageWindow label={`Замеры КСВН партии · ${label}`} width={1280} close={tryClose}>
    <div className="panel qcbf" onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={drop}>
      <header className="qcw-head">
        <h2>Замеры КСВН партии · {label}</h2>
        <span className="qcw-sub">{normText}</span>
        <button type="button" className="secondary qcw-x" aria-label="Закрыть" disabled={writing} onClick={tryClose}>×</button>
      </header>
      <div className="qcw-body">
        {loadError && <p className="error-banner" role="alert">{loadError}</p>}
        <div className="qcbf-bar">
          <label className="qcbf-instrument">Прибор
            <select value={instrumentId} disabled={writing} onChange={(event) => pickInstrument(event.target.value)}>
              <option value="">— выберите ВАЦ —</option>
              {analysers.map((item) => <option key={item.id} value={item.id}>{item.inventory_number} · {item.name.split(/\s+[—–]\s+/)[0]}</option>)}
            </select>
          </label>
          {chosen && <span className="muted qcbf-due">поверка до {formatDay(chosen.verification_due) || "—"}</span>}
          {!analysers.length && <span className="tone-warn">Нет действующего ВАЦ в реестре СИ</span>}
          <span className="sp" />
          <div className={`qcbf-drop${dragging ? " on" : ""}`}>
            Перетащите файлы замеров сюда или <button type="button" className="link-button" disabled={writing || !overview} onClick={() => fileInput.current?.click()}>выберите</button>
            <input ref={fileInput} type="file" multiple hidden accept={FILE_ACCEPT} aria-label="Файлы замеров партии"
              onChange={(event) => { addFiles(event.target.files); event.target.value = ""; }} />
          </div>
        </div>
        {reasonNeeded && <div className="qcbf-reason">
          <label>Причина повторного измерения (изделия, у которых замер уже есть)
            <input value={reason} maxLength={500} autoComplete="off" disabled={writing} onChange={(event) => setReason(event.target.value)} /></label>
          <RemeasurePresets reason={reason} onPick={setReason} />
        </div>}
        {!rows.length ? <p className="empty qcbf-empty">Файлы ещё не выбраны. Изделие берётся из имени файла: «FRX.830К.1.КБ1.5.s1p» или «КБ1.5.csv».</p>
          : <div className="qcp-table qcbf-table"><table aria-label="Файлы замеров партии">
            <colgroup><col className="c-file" /><col className="c-item" /><col className="c-num" /><col className="c-num" /><col className="c-verdict" /><col /><col className="c-x" /></colgroup>
            <thead><tr><th scope="col">Файл</th><th scope="col">Изделие</th><th scope="col" className="num">Макс. КСВН</th><th scope="col" className="num">на частоте, МГц</th>
              <th scope="col">Вердикт</th><th scope="col">Что будет записано</th><th scope="col" aria-label="Убрать" /></tr></thead>
            <tbody>{rows.map((row) => {
              const preview = row.check.state === "ok" || row.check.state === "recorded" ? row.check.preview : null;
              const twice = duplicate(row);
              let what: string;
              let tone = "";
              if (row.written) { what = "записан"; tone = "tone-ok"; }
              else if (row.failed) { what = `не записан: ${row.failed}`; tone = "tone-danger"; }
              else if (row.position == null) { what = row.matched === "ambiguous" ? "номер подходит к нескольким изделиям — выберите изделие" : "номера изделия в имени файла нет — выберите изделие"; tone = "tone-warn"; }
              else if (twice) { what = "второй файл на это изделие — выберите другое или уберите строку"; tone = "tone-warn"; }
              else if (!instrumentId) { what = "выберите прибор"; tone = "tone-warn"; }
              else if (row.check.state === "checking" || row.check.state === "idle") what = "проверяю…";
              else if (row.check.state === "refused") { what = `не запишется: ${row.check.error}`; tone = "tone-danger"; }
              else if (row.check.state === "recorded") { what = "этот файл уже записан — повторно не пишется"; tone = "muted"; }
              else what = `замер, попытка ${preview!.attempt}${preview!.verdict === "fail" ? " · решение «Брак…» — в карточке изделия" : ""}`;
              const verdictTone = preview?.verdict === "pass" ? "ok" : preview?.verdict === "fail" ? "bad" : "wait";
              return <tr key={row.key} className={row.written ? "qcbf-done" : undefined}>
                <td className="file" title={row.file.name}>{row.file.name}</td>
                <td>{row.written ? <b>{serialAt(row.position)?.factory_number ?? serialAt(row.position)?.serial_number}</b>
                  : <select aria-label={`Изделие для файла ${row.file.name}`} value={row.position ?? ""} disabled={writing}
                    className={row.position == null || twice ? "bad" : undefined}
                    onChange={(event) => patch(row.key, { position: event.target.value ? Number(event.target.value) : null, matched: "picked", check: { state: "idle" } })}>
                    <option value="">— выберите изделие —</option>
                    {serials.map((serial) => <option key={serial.serial_id} value={serial.position}>{serial.factory_number || serial.serial_number}</option>)}
                  </select>}</td>
                <td className="num tabular">{preview ? vswr2(preview.max_vswr) : ""}</td>
                <td className="num tabular">{preview ? mhz(preview.max_vswr_mhz) : ""}</td>
                <td>{preview && <span className={`qcb-tag ${verdictTone}`}>{preview.verdict_name.toLocaleLowerCase("ru")}</span>}</td>
                <td className={`note ${tone}`} title={what}>{what}</td>
                <td className="act">{!row.written && <button type="button" className="secondary small" aria-label={`Убрать ${row.file.name}`} disabled={writing}
                  onClick={() => setRows((current) => current.filter((entry) => entry.key !== row.key))}>×</button>}</td>
              </tr>;
            })}</tbody>
          </table></div>}
      </div>
      <footer className="qcw-foot">
        <span className="muted qcbf-sum" role="status">{rows.length ? [`${pending.length} ${plural(pending.length, ["файл", "файла", "файлов"])}`, `сопоставлено ${matchedCount}`,
          ready.length ? `годных ${good}` : "", bad ? `не годных ${bad}` : "", skipped ? `не запишется ${skipped}` : ""].filter(Boolean).join(" · ") : ""}</span>
        <span className="sp" />
        <button type="button" className="secondary" disabled={writing} onClick={tryClose}>Отмена</button>
        <button type="button" className="primary" disabled={writing || checking || !ready.length} onClick={() => void writeAll()}>
          {writing ? "Записываю…" : ready.length ? `Записать ${ready.length} ${plural(ready.length, ["замер", "замера", "замеров"])}` : "Записать"}</button>
      </footer>
    </div>
    {confirmClose && <PageWindow label="Закрыть без записи?" width={560} close={() => setConfirmClose(false)}>
      <section className="panel qcbf-confirm"><h2>Закрыть без записи?</h2>
        <p>{pending.length} {plural(pending.length, ["файл", "файла", "файлов"])} ещё не {pending.length === 1 ? "записан" : "записаны"}: замеры не сохранятся.</p>
        <div className="qcw-foot"><span className="sp" />
          <button type="button" className="secondary" onClick={() => setConfirmClose(false)}>Вернуться</button>
          <button type="button" className="primary" onClick={close}>Закрыть без записи</button></div>
      </section>
    </PageWindow>}
  </PageWindow>;
}
