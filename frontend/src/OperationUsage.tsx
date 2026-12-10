import { useEffect, useState } from "react";
import { failureText } from "./api";
import { operationCardApi, type OperationUsage } from "./operationCardApi";
import { StatusChip } from "./StatusChip";
import "./operationUsage.css";

const plural = (n: number, one: string, few: string, many: string) => {
  const tail = n % 100;
  const last = n % 10;
  return tail >= 11 && tail <= 14 ? many : last === 1 ? one : last >= 2 && last <= 4 ? few : many;
};
const etk = (n: number) => `${n} ${plural(n, "выданной ЭТК", "выданных ЭТК", "выданных ЭТК")}`;

/** Что сделает сохранение шаблона — одной фразой, до сохранения («Сохранить» в правке и шапка блока «Где используется»). */
const remain = (n: number) => plural(n, "останется", "останутся", "останутся");

export function usageEffect(usage: OperationUsage): string {
  if (!(usage.cards_count ?? usage.cards.length)) return "Шаблон не используется ни одной ЭТК — сохранение изменит только библиотеку.";
  const reach = usage.auto_revision === false ? "при их пересборке" : "новой ревизией";
  const parts = [usage.issued_follow ? `дойдёт до ${etk(usage.issued_follow)} ${reach}` : "выданных ЭТК не изменит"];
  if (usage.drafts_follow) parts.push(`обновит ${usage.drafts_follow} ${plural(usage.drafts_follow, "черновик", "черновика", "черновиков")}`);
  const kept = usage.issued_edited ? `; ${usage.issued_edited} ЭТК с ручной правкой операции ${remain(usage.issued_edited)} как есть` : "";
  const hand = usage.issued_hand_built ? `; ${usage.issued_hand_built} ЭТК, собранных вручную, не пересобираются` : "";
  return `Изменение ${parts.join(" и ")}${kept}${hand}.`;
}

export type UsageState = { data: OperationUsage | null; error: string; loading: boolean };

/** «Где используется» шаблона: читается при открытии карточки. */
export function useOperationUsage(templateId: string | undefined): UsageState {
  const [state, setState] = useState<UsageState>({ data: null, error: "", loading: Boolean(templateId) });
  useEffect(() => {
    if (!templateId) { setState({ data: null, error: "", loading: false }); return undefined; }
    let live = true;
    setState({ data: null, error: "", loading: true });
    operationCardApi.usage(templateId)
      .then((data) => { if (live) setState({ data, error: "", loading: false }); })
      .catch((reason) => { if (live) setState({ data: null, error: failureText(reason, "Где используется — не прочитано"), loading: false }); });
    return () => { live = false; };
  }, [templateId]);
  return state;
}

/** Подпись строки «Сохранить» правки шаблона: что сделает сохранение — до нажатия. */
export function usageSaveNote(state: UsageState): string {
  if (state.loading) return "Сохранение — в библиотеку; считаю, до каких ЭТК дойдёт изменение…";
  if (!state.data) return "Сохранение — в библиотеку; до каких ЭТК дойдёт изменение, прочитать не удалось.";
  return `Сохранение — в библиотеку. ${usageEffect(state.data)}`;
}

/** Блок «Где используется»: ЭТК и проекты, чьи операции берут этот шаблон; строка открывает ЭТК (в новой вкладке —
 *  карточка операции остаётся открытой). */
export function OperationUsageBlock({ state }: { state: UsageState }) {
  const { data, error, loading } = state;
  return <section className="tr-block op-usage" aria-label="Где используется">
    <h4>Где используется {data && <span>{data.cards_count ?? data.cards.length}</span>}</h4>
    {loading && <p className="empty">Загрузка…</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {data && <p className={`op-usage-effect${data.issued_follow ? " is-reach" : ""}`} role="status">{usageEffect(data)}</p>}
    {data?.restricted && <p className="muted">Список ЭТК виден тем, у кого открыт раздел «Техкарты проектов».</p>}
    {data && data.cards.length > 0 && <div className="op-usage-wrap"><table className="op-usage-table">
      <thead><tr><th>Проект</th><th>КБ</th><th>Изделие</th><th>Статус</th><th className="num">Ревизия</th><th>Операции</th><th>Правка шаблона</th><th aria-label="Открыть ЭТК" /></tr></thead>
      <tbody>{data.cards.map((card) => <tr key={card.card_id}>
        <td className="key">{card.project}</td>
        <td>{card.item_index}</td>
        <td className="op-usage-name" title={card.product_name}>{card.product_name}</td>
        <td><StatusChip status={card.status} /></td>
        <td className="num">{card.revision || "—"}</td>
        <td title={card.operations.map((op) => `${op.position} ${op.label}`).join("\n")}>{card.operations.map((op) => `оп. ${op.position}`).join(", ")}</td>
        <td>{card.hand_built ? <span className="muted">собрана вручную — не пересобирается</span> : card.follows ? (card.status === "Выдана" ? "новая ревизия" : "черновик обновится")
          : <span className="muted">правлена вручную — останется</span>}</td>
        <td><a className="op-usage-open" href={`?section=techcards&card=${encodeURIComponent(card.card_id)}`} target="_blank" rel="noopener"
          title="Откроется в новой вкладке">Открыть ЭТК</a></td>
      </tr>)}</tbody>
    </table></div>}
  </section>;
}
