import { ApiError } from "./api";
import { formatNumber } from "./format";
import { PageWindow } from "./PageWindow";

/* Заявка или упаковка больше остатка заказа — предупреждение сервера (409, `kind: "beyond_order"`), не запрет:
   окно ERP говорит, сколько заказано, сколько осталось и сколько просят; «Отгрузить больше заказа» повторяет запрос
   с `confirm_beyond_order: true`, «Вернуться» ничего не меняет. */

export type BeyondOrderRow = { good_id: string; project: string; item_index: string; ordered: string; remainder: string; requested: string };
export type BeyondOrder = { message: string; rows: BeyondOrderRow[] };

/** Ответ сервера «сверх заказа» → строки для окна; любая другая ошибка — null. */
export function beyondOrder(reason: unknown): BeyondOrder | null {
  if (!(reason instanceof ApiError) || reason.status !== 409) return null;
  const body = reason.body as { kind?: string; detail?: string; rows?: BeyondOrderRow[] } | undefined;
  if (body?.kind !== "beyond_order" || !body.rows?.length) return null;
  return { message: String(body.detail ?? reason.message), rows: body.rows };
}

const n = (value: string) => formatNumber(Number(String(value).replace(",", ".")));

export function BeyondOrderWindow({ info, busy = false, confirm, back }: { info: BeyondOrder; busy?: boolean; confirm: () => void; back: () => void }) {
  return <PageWindow label="Больше заказа" size="m" close={back}>
    <div className="panel">
      <header className="page-head"><h2>Больше, чем осталось по заказу</h2></header>
      <div className="table-scroll"><table className="pw-table">
        <thead><tr><th>КБ</th><th className="num">В заказе</th><th className="num">Осталось</th><th className="num">Просят</th></tr></thead>
        <tbody>{info.rows.map((row) => <tr key={row.good_id}>
          <td><strong>{row.project} · {row.item_index}</strong></td>
          <td className="num">{n(row.ordered)}</td><td className="num">{n(row.remainder)}</td><td className="num"><strong>{n(row.requested)}</strong></td>
        </tr>)}</tbody>
      </table></div>
      <div className="form-actions">
        <button type="button" className="primary" disabled={busy} onClick={confirm}>Отгрузить больше заказа</button>
        <button type="button" className="secondary" disabled={busy} onClick={back}>Вернуться</button>
      </div>
    </div>
  </PageWindow>;
}
