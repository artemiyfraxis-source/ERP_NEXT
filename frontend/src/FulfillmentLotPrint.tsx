import { useRef, useState, type KeyboardEvent } from "react";
import { ApiError, failureText } from "./api";
import { COPIES_MAX, labelsApi, printResultText, type PrintResult } from "./LabelPrint";
import { useCanAct } from "./rights";

/* «Печать ГРН» в строке партии при выборе ГРН в наборе (владелец 24.12.2026): та же печать этикетки партии, что на
   «Складе» (маршрут, шаблон, принтер, запись в журнале — всё серверное), не выходя из набора. Партию не выбирает и набор
   не меняет. Сканер, набрав код и Enter (или Tab, Enter, пробел) в поле или на кнопке, ничего не печатает. */

/** Пауза, меньше которой пробел сразу после набранных знаков — часть скана, а не нажатие человека. */
const SCAN_PAUSE_MS = 100;

const countOf = (text: string) => (/^\d{1,2}$/.test(text.trim()) && Number(text) >= 1 && Number(text) <= COPIES_MAX ? Number(text) : null);

export function LotPrintKey({ lotId, grn }: { lotId: string; grn: string }) {
  // Право то же, что у печати этикетки на «Складе»: «Склад — правка».
  const allowed = useCanAct("warehouse");
  const [copies, setCopies] = useState("1");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ text: string; hint?: string; failed: boolean } | null>(null);
  // Ключ повтора живёт до ответа сервера: ответ потерялся — повторное нажатие получит то же задание, а не второе.
  const retry = useRef<{ count: number; key: string } | null>(null);
  const sending = useRef(false);
  const typedAt = useRef(0);
  if (!allowed) return null;

  async function print() {
    const count = countOf(copies);
    if (count === null) { setDone({ text: `Этикеток — от 1 до ${COPIES_MAX}`, failed: true }); return; }
    if (sending.current) return;
    sending.current = true;
    if (retry.current?.count !== count) retry.current = { count, key: crypto.randomUUID() };
    setBusy(true);
    setDone(null);
    try {
      const result: PrintResult = await labelsApi.printLot(lotId, count, retry.current.key);
      retry.current = null;
      const sent = result.status === "queued" || result.status === "printed";
      setDone(sent ? { text: `напечатано ${result.copies}`, hint: result.reason ?? undefined, failed: false }
        : { text: printResultText(result), failed: true });
    } catch (reason) {
      if (reason instanceof ApiError) retry.current = null;  // отказ — ответ: задания нет
      setDone({ text: failureText(reason, "Этикетка не напечатана"), failed: true });
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  const inBurst = () => Date.now() - typedAt.current < SCAN_PAUSE_MS;
  /** Enter здесь не делает ничего; Tab и пробел в хвосте скана — тоже: иначе Tab увёл бы на «Выбрать», а следующий
      Enter сканера выбрал бы партию. */
  function guardKey(event: KeyboardEvent) {
    if (event.key === "Enter" || ((event.key === " " || event.key === "Tab") && inBurst())) event.preventDefault();
    else if (event.key.length === 1 && event.key !== " ") typedAt.current = Date.now();
  }

  return <span className="lot-print">
    <input className="lot-print-copies" type="text" name="copies" inputMode="numeric" maxLength={2} autoComplete="off" spellCheck={false} value={copies}
      aria-label={`Этикеток ${grn}`} title={`Сколько этикеток, 1–${COPIES_MAX}`} aria-invalid={countOf(copies) === null}
      onFocus={(event) => event.target.select()} onChange={(event) => { setCopies(event.target.value); setDone(null); }}
      onKeyDown={guardKey} />
    <button type="button" className="secondary small lot-print-key" disabled={busy} aria-label={`Печать ГРН ${grn}`} title="Печать ГРН"
      onKeyDown={guardKey} onKeyUp={(event) => { if (event.key === " " && inBurst()) event.preventDefault(); }}
      // Фокус после нажатия на кнопке не остаётся: следующий скан не должен в неё попасть.
      onClick={(event) => { event.currentTarget.blur(); void print(); }}>
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
        <path d="M4 2h8v3H4zM2 6h12a1 1 0 0 1 1 1v5h-3v2H4v-2H1V7a1 1 0 0 1 1-1zm3 5v2h6v-2z" fill="currentColor" />
      </svg>
      <span className="lot-print-word">{busy ? "Печать…" : "Печать ГРН"}</span>
    </button>
    {done && <span className={done.failed ? "lot-print-note is-failed" : "lot-print-note"} role={done.failed ? "alert" : "status"} title={done.hint}>{done.text}</span>}
  </span>;
}
