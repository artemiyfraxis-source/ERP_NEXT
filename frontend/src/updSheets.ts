import { api, shippingApi, type Shipment, type WarehouseReceiptScan } from "./api";
import { formatDate } from "./format";
import { formatServerMoment } from "./serverTime";
import { applyUpdAnswer, attachUpdFile, hasForeign, pause, ReadingDropped, readUpdFile, type AttachedUpd, type ReadingOwner } from "./ShipmentData";
import { isEdoFile, sheetsRefusal } from "./useUpdScan";

/* УПД отправки из нескольких листов и общая запись прочитанного: карточка («Загрузить») и «Сканировать УПД…». */

const POLL_MS = 1500;
const MERGE_WAIT_MS = 240_000;
export type AskNumber = (typed: string, found: string) => boolean | Promise<boolean>;

/** Отправку за это время изменили: прочитанное цело, его вносят ещё раз поверх свежих данных. */
export class StaleShipment extends Error {
  constructor() { super("Отгрузка изменилась — данные обновлены, повторите"); }
}

/** Прочитанное → отправка. Другой уже внесённый № меняется только с ответа человека (`ask`), и когда его вписали, пока документ
 *  читался, тоже. */
export async function layUpdAnswer(shipment: Shipment, answer: WarehouseReceiptScan, ask: AskNumber, edo = false) {
  const found = (answer.recognised.upd_number ?? "").trim(), typed = shipment.upd_number.trim();
  let number: "replace" | "keep" = hasForeign(answer) || found && typed && typed !== found && !await ask(typed, found) ? "keep" : "replace";
  let saved = await applyUpdAnswer(shipment, answer, number, edo);
  if (saved.status === "conflict") {
    number = await ask(saved.current, saved.found) ? "replace" : "keep";
    saved = await applyUpdAnswer(shipment, answer, number, edo);
  }
  if (saved.status === "conflict") throw new StaleShipment();
  return { shipment: saved.shipment, invoice: saved.invoice, found, kept: number === "keep", remark: saved.remark };
}

/** Тип, №, дата и файл УПД, какими они были в отправке, когда начали сканировать. */
export type SeenUpd = Pick<Shipment, "upd_type" | "upd_number" | "upd_date" | "upd_url">;
export const seenUpd = ({ upd_type, upd_number, upd_date, upd_url }: Shipment): SeenUpd => ({ upd_type, upd_number, upd_date, upd_url });
/** Что документ заменил бы: было → станет; `changed` — это изменили, пока сканировали, `by` / `at` — кто и когда правил последним. */
export interface HeldValue { field: "type" | "number" | "date" | "file"; before: string; after: string | null; changed: boolean; by: string; at: string | null }
const FIELD = { type: "Тип УПД", number: "№", date: "Дата", file: "Файл" } as const;
export function heldWords({ field, before, after, changed, by, at }: HeldValue): string {
  const was = field === "file" ? (before ? "приложенный" : "нет файла") : (field === "date" ? formatDate(before) : before) || "пусто";
  const next = field === "file" ? "этот скан" : (field === "date" ? formatDate(after) : after) || "пусто";
  return `${FIELD[field]}: ${was} → ${next}${changed && by ? ` · изменено, последняя правка — ${by}${at ? `, ${formatServerMoment(at)}` : ""}` : changed ? " · изменено" : ""}`;
}

/** То же с карточки, открытой на сканировании: `seen` — с чем начали. Решает сервер, спрашивает экран: изменённое с тех пор на
 *  другом ПК (`held`) и просто другой № (`conflict`) заменяются только ответом человека, и «заменить» уходит лишь с тем, что ему
 *  показали. `null` — человек оставил как есть или ответа уже не ждут (`alive`): ничего не записано. */
export async function laySeenAnswer(shipment: Shipment, answer: WarehouseReceiptScan, seen: SeenUpd, ask: AskNumber,
  askHeld: (changes: HeldValue[]) => boolean | Promise<boolean>, alive: () => boolean, edo = false) {
  const found = (answer.recognised.upd_number ?? "").trim();
  type Said = { status: "applied"; shipment: Shipment; invoice: string; remark?: string } | { status: "held"; changes: HeldValue[] } | { status: "conflict"; current: string; found: string };
  const send = (said: { agreed?: true; number?: "replace" | "keep"; asked?: string }) => api<Said>(
    `/api/shipping/shipments/${encodeURIComponent(shipment.id)}/upd-scan/apply`, { method: "POST", body: JSON.stringify({
      version: shipment.version, scan_file: answer.scan_file, upd_number: found, upd_date: answer.recognised.upd_date || null,
      invoice_number: (answer.recognised.invoice_number ?? "").trim(), seen, ...(edo ? { edo } : {}), ...said,
    }) });
  let kept = false;
  let saved = await send({});
  if (saved.status === "held") {
    if (!await askHeld(saved.changes) || !alive()) return null;
    saved = await send({ agreed: true, number: "replace" });
  } else if (saved.status === "conflict") {
    kept = !await ask(saved.current, saved.found);
    if (!alive()) return null;
    saved = await send({ number: kept ? "keep" : "replace", asked: saved.current });
  }
  if (saved.status !== "applied") throw new StaleShipment();
  return { shipment: saved.shipment, invoice: saved.invoice, found, kept, remark: saved.remark };
}

/** Записанное → что сказать о файле. */
export function attachedOf(laid: { shipment: Shipment; found: string; kept: boolean; remark?: string }, answer: WarehouseReceiptScan): AttachedUpd {
  if (laid.remark) return { shipment: laid.shipment, recognised: false, number: "", date: "", fresh: false, remark: laid.remark };
  const fresh = !laid.kept && Boolean(laid.found);
  return { shipment: laid.shipment, recognised: true, number: fresh ? laid.found : "", date: fresh ? answer.recognised.upd_date ?? "" : "", fresh };
}

/** «Загрузить» УПД карточки: один файл — как раньше; несколько — листы одного документа: читаются по порядку, сервер склеивает
 *  их в один PDF, и в отправку ложится он. Лист не прочитан или не склеен — не приложено ничего: половина документа хуже отказа. */
export async function attachUpdSheets(shipment: Shipment, files: File[], ask: AskNumber, onSheet: (index: number) => void = () => undefined, owner?: ReadingOwner): Promise<AttachedUpd> {
  if (files.length === 1) return attachUpdFile(shipment, files[0], ask, owner);
  if (files.some(isEdoFile)) throw new Error("Файл ЭДО — целый документ: выберите один файл");
  const refusal = sheetsRefusal(0, files.length);
  if (refusal) throw new Error(refusal);
  const sheets: string[] = [];
  for (const [index, file] of files.entries()) {
    onSheet(index + 1);
    try { sheets.push((await readUpdFile(shipment.id, file, owner?.signal)).scan_file); }
    catch (reason) { if (reason instanceof ReadingDropped) throw reason; throw new Error(`Лист ${index + 1} из ${files.length} «${file.name}»: ${reason instanceof Error ? reason.message : String(reason)}. Файл не приложен`, { cause: reason }); }
  }
  onSheet(0);
  const api = shippingApi.updScan(shipment.id);
  let job = await api.mergeScans(sheets);
  for (const deadline = Date.now() + MERGE_WAIT_MS; !job.result;) {
    if (job.status === "failed") throw new Error(`${job.error || "Не удалось склеить листы УПД"}. Файл не приложен`);
    if (Date.now() >= deadline) throw new Error("Листы УПД не склеены за 4 минуты. Файл не приложен");
    await pause(POLL_MS, owner?.signal);
    job = await api.scanJob(job.id);
  }
  if (owner?.signal.aborted) throw new ReadingDropped();
  const answer = job.result, edo = shipment.upd_type === "ЭДО";
  owner?.read?.(answer, edo);
  const late = owner?.takeOver();
  return late ? late.lay(answer, edo) : attachedOf(await layUpdAnswer(shipment, answer, ask, edo), answer);
}
