import type { FulfillmentRequest } from "./api";
import { basePurpose, extraReason, kbName, stateWord } from "./fulfillmentBoardModel";
import { positionKey, positionStats } from "./fulfillmentShared";
import { countLabel, EMPTY, formatDateTime, formatMoment, formatQty } from "./format";
import { projectOf } from "./FulfillmentPage";
import { parseServerTime, serverDay } from "./serverTime";

/* «История» карточки КБ (обход 26.12.2026, KIT-13; рендер walk-1226/kitting/nabor): кто выдал, кто получил, сколько и
   когда, что вернули и что в браке, довыдачи, закрытый остаток, отмена. Всё — из заявки, которую экран уже прочитал.
   Возврат и брак заявка хранит итогом по строке, без даты и имени: так они и показаны, а не под чужой датой. */

export interface HistoryRow {
  key: string;
  /** Момент сервера; пусто — в заявке его нет. */
  at: string;
  what: string;
  quantity: string;
  who: string;
  receiver: string;
  note: string;
}

const issuedAny = (request: FulfillmentRequest) => (request.lines ?? []).some((line) => Number(line.issued) > 0);
const timeOf = (value?: string | null) => parseServerTime(value)?.getTime() ?? 0;

/** Кто получал комплект — каждый один раз, по порядку выдач; пусто — выдач с получателем нет. */
export function receiversOf(request: FulfillmentRequest): string {
  return [...new Set((request.handouts ?? []).map((handout) => handout.receiver?.name?.trim() ?? "").filter(Boolean))].join(", ");
}

/** «Выдана» в шапке карточки: одна выдача — её дата, несколько — сколько их и последняя. */
export function issuedText(request: FulfillmentRequest): string {
  const list = request.handouts ?? [];
  if (list.length < 2) return request.at_issued ? formatDateTime(request.at_issued) : "";
  const last = list.reduce((a, b) => (timeOf(b.issued_at) > timeOf(a.issued_at) ? b : a));
  return `${countLabel(list.length, ["выдача", "выдачи", "выдач"])}, последняя ${formatDateTime(last.issued_at)}`;
}

/** Довыдачи к этой КБ — открытые и закрытые. КБ отправляли заново: довыдача — к последней выданной до неё заявке. */
export function extrasOf(request: FulfillmentRequest, all: FulfillmentRequest[]): FulfillmentRequest[] {
  if (request.kind === "extra" || !issuedAny(request)) return [];
  const sameKit = (other: FulfillmentRequest) => basePurpose(other) === basePurpose(request)
    || (Boolean(projectOf(other)) && projectOf(other) === projectOf(request) && kbName(other) === kbName(request));
  const mains = all.filter((item) => item.kind !== "extra" && issuedAny(item) && sameKit(item));
  return all.filter((item) => {
    if (item.kind !== "extra" || !sameKit(item)) return false;
    const before = mains.filter((main) => timeOf(main.created_at) <= timeOf(item.created_at));
    const owner = before.reduce<FulfillmentRequest | undefined>((a, b) => (a && timeOf(a.created_at) >= timeOf(b.created_at) ? a : b), undefined);
    return (owner?.id ?? request.id) === request.id;
  });
}

export function requestHistory(request: FulfillmentRequest, all: FulfillmentRequest[] = []): HistoryRow[] {
  const rows: HistoryRow[] = [{ key: "created", at: request.created_at, what: "Заявка создана", quantity: "", who: request.requester, receiver: "", note: "" }];
  const total = request.remainder_closed?.kb_quantity ?? request.kb_quantity ?? null;
  const pieces = (count: number) => (total === null ? formatQty(count, "шт") : `${formatQty(count, "шт")} из ${total}`);
  const handouts = request.handouts ?? [];
  for (const handout of handouts) rows.push({
    key: `handout:${handout.seq}`, at: handout.issued_at, what: "Выдано в цех",
    quantity: handout.pieces != null ? pieces(handout.pieces) : handout.kind === "picked" ? "набранное" : handout.kind === "extra" ? "вся довыдача" : total !== null ? pieces(request.pieces_issued || total) : "весь комплект",
    who: handout.issued_by, receiver: handout.receiver?.name ?? "",
    note: handout.kind === "picked" ? "остальное ушло в довыдачу" : "",
  });
  // Выдачи до того, как получателя стали записывать: остаётся первая дата и сколько штук ушло без записи.
  const recorded = handouts.reduce((sum, handout) => sum + (handout.pieces ?? 0), 0);
  const unrecorded = handouts.every((handout) => handout.pieces != null) ? (request.pieces_issued ?? 0) - recorded : 0;
  if (unrecorded > 0 || (!handouts.length && issuedAny(request))) rows.push({
    key: "handout:old", at: request.at_issued ?? "", what: "Выдано в цех", quantity: unrecorded > 0 ? pieces(unrecorded) : "", who: "", receiver: "",
    note: "кто выдал и кто получил, не записано",
  });
  const back = new Map<string, HistoryRow & { sum: number; unit: string }>();
  for (const line of request.lines ?? []) {
    for (const [what, value] of [["Вернули на склад", line.returned_good], ["Брак возвращён", line.defective_returned], ["Брак не возвращён", line.defective_missing]] as const) {
      const amount = Number(value ?? 0);
      if (!(amount > 0)) continue;
      const key = `${what}|${positionKey(line)}|${line.lot?.id ?? ""}`;
      const row = back.get(key) ?? { key, at: request.at_returned ?? "", what, quantity: "", who: "", receiver: "", sum: 0, unit: line.unit,
        note: [line.name || line.article, line.lot?.grn].filter(Boolean).join(" · ") };
      row.sum += amount;
      row.quantity = formatQty(row.sum, row.unit);
      back.set(key, row);
    }
  }
  rows.push(...back.values());
  for (const extra of extrasOf(request, all)) rows.push({
    key: `extra:${extra.id}`, at: extra.created_at, what: "Довыдача", who: extra.requester, receiver: receiversOf(extra),
    quantity: countLabel(positionStats(extra.lines ?? []).total, ["позиция", "позиции", "позиций"]),
    note: [extra.number, stateWord(extra).toLocaleLowerCase("ru"), extraReason(extra)].filter(Boolean).join(" · "),
  });
  const closed = request.remainder_closed;
  if (closed) rows.push({ key: "remainder", at: closed.at ?? "", what: "Остаток закрыт", quantity: pieces(Math.max(closed.kb_quantity - (request.pieces_issued ?? 0), 0)),
    who: closed.by, receiver: "", note: closed.reason });
  if (request.status === "Отменена") rows.push({ key: "cancelled", at: request.at_closed ?? "", what: "Заявка отменена", quantity: "", who: "", receiver: "", note: "" });
  // По времени; без даты — в конце, в своём порядке.
  return rows.map((row, index) => ({ row, index, at: timeOf(row.at) || Number.MAX_SAFE_INTEGER }))
    .sort((a, b) => a.at - b.at || a.index - b.index).map(({ row }) => row);
}

/** «26.12 20:52»; прошлый год — датой целиком. */
const moment = (value: string, now: Date) => !parseServerTime(value) ? EMPTY
  : serverDay(value).slice(0, 4) === serverDay(now).slice(0, 4) ? formatMoment(value) : formatDateTime(value);

export function RequestHistory({ request, all, now }: { request: FulfillmentRequest; all: FulfillmentRequest[]; now: Date }) {
  const rows = requestHistory(request, all);
  const undated = rows.some((row) => !row.at && /^(Вернули|Брак)/.test(row.what));
  return <div className="fb-history">
    <div className="table-wrap"><table className="grid wide fb-cards" aria-label="История"><thead><tr><th>Когда</th><th>Что</th><th className="num">Количество</th><th>Кто</th><th>Получил</th><th>Примечание</th></tr></thead><tbody>
      {rows.map((row) => <tr key={row.key}>
        <td className="fb-when" data-label="Когда">{moment(row.at, now)}</td><td className="text">{row.what}</td>
        <td className="num" data-label="Количество">{row.quantity || EMPTY}</td><td data-label="Кто">{row.who || EMPTY}</td>
        <td data-label="Получил">{row.receiver || EMPTY}</td><td data-label="Примечание">{row.note || EMPTY}</td>
      </tr>)}
    </tbody></table></div>
    {undated && <p className="muted fb-history-note">Возврат и брак показаны итогом по заявке — без даты и без того, кто вернул.</p>}
  </div>;
}

