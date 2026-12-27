import type { ReactNode } from "react";
import type { DeliveryValues, ProjectAddressee } from "./api";
import { isPickup, needsTrack, termsText } from "./carriers";
import { formatDay, formatDayMonth } from "./format";
import { updLabel } from "./ShipmentData";
import "./deliveryFields.css";

/* Те же четыре блока «Документы · Доставка · Получатель · Срок и комментарии», что у отправки (`IntakeShipmentInfo`), для
   карточек доски, где отправки ещё нет («Производство», «Принято»; владелец 10.12.2026: «почему нет везде нижней таблицы
   с данными?»). Показывают доставку, которая уже есть у проекта и его КБ; правятся теми же окнами («Доставка КБ»,
   данные проекта). Чего ещё не может быть (PL, DN, № и файл УПД, трек) — честно написано, полей-пустышек нет. */

const dash = <span className="muted">—</span>;

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <div className="intake-field"><span className="intake-field-label">{label}</span><span className="intake-field-value" data-label={label}>{children}</span></div>;
}
function Panel({ title, onEdit, children, className = "intake-panel" }: { title: string; onEdit?: () => void; children: ReactNode; className?: string }) {
  return <section className={`${className} edit-section`} aria-label={title}>
    <header className="edit-section-head"><h4>{title}</h4>
      {onEdit && <span className="edit-section-actions"><button type="button" className="link-button edit-section-start" aria-label={`Редактировать: ${title}`} onClick={onEdit}>Редактировать</button></span>}
    </header>
    {children}
  </section>;
}

export interface DeliveryGroup { delivery: DeliveryValues; items: string[] }

export function IntakeProjectBlocks({ groups, projectCard, projectDeadline, canEdit, onEditDelivery, onEditPlan }: {
  groups: DeliveryGroup[];
  projectCard: ProjectAddressee | null | undefined;
  /** Срок проекта: показывается, пока своего срока отправки не задали. */
  projectDeadline?: string | null;
  canEdit: boolean;
  /** `items` — КБ группы: «Доставка КБ» открывается на них. */
  onEditDelivery: (items: string[]) => void;
  onEditPlan: () => void;
}) {
  const several = groups.length > 1;
  const edit = (items: string[]) => (canEdit ? () => onEditDelivery(items) : undefined);
  const rows = groups.map((group) => {
    const d = group.delivery;
    const pickup = d.terms === "САМОВЫВОЗ" || isPickup(d.carrier ?? "");
    // Самовывоз, наш курьер, Яндекс Доставка уезжают без трека; перевозчик не выбран — трек может понадобиться.
    const track = !pickup && needsTrack({ terms: "ДОСТАВКА ТК", carrier: d.carrier });
    return { group, d, pickup, track };
  });
  const plan = <Panel title="Срок и комментарии" className="intake-panel intake-strip-section" onEdit={canEdit ? onEditPlan : undefined}>
    <div className="intake-strip">
      <Field label="Срок">{projectCard?.plan_date ? formatDay(projectCard.plan_date)
        : projectDeadline ? <span title={`Срок проекта ${formatDay(projectDeadline)}; свой срок отправки не задан`}>{formatDayMonth(projectDeadline)} (проект)</span> : dash}</Field>
      <Field label="Комментарий для склада">{projectCard?.note?.trim() || dash}</Field>
      <Field label="Для перевозчика"><span className="muted">после упаковки</span></Field>
    </div>
  </Panel>;
  const three = (item: typeof rows[number]) => <>
    <Panel title="Документы" onEdit={edit(item.group.items)}>
      <div className="intake-fields">
        <Field label="Тип УПД">{item.d.upd_type ? updLabel(item.d.upd_type) : dash}</Field>
        <Field label="№, дата и файл УПД"><span className="muted">после упаковки</span></Field>
        <Field label="PL и DN"><span className="muted">после упаковки</span></Field>
      </div>
    </Panel>
    <Panel title="Доставка" onEdit={edit(item.group.items)}>
      <div className="intake-fields">
        <Field label="Способ доставки">{termsText(item.d.terms) || (item.pickup ? "Самовывоз" : "") || dash}</Field>
        <Field label="Перевозчик">{item.pickup ? dash : item.d.carrier?.trim() || dash}</Field>
        <Field label="Трек-номер"><span className="muted">{item.track ? "после УПД" : "не нужен"}</span></Field>
      </div>
    </Panel>
    <Panel title="Получатель" onEdit={edit(item.group.items)}>
      <div className="intake-fields">
        <Field label="Организация">{item.d.receiver?.trim() || dash}</Field>
        <Field label="Получатель">{item.d.contact?.trim() || dash}</Field>
        <Field label="Телефон">{item.d.phone?.trim() || dash}</Field>
        <div className="intake-field wide"><span className="intake-field-label">Адрес</span>
          <span className="intake-field-value" data-label="Адрес">{item.pickup ? <span className="muted">самовывоз</span> : item.d.shipping_point?.trim() || dash}</span></div>
      </div>
    </Panel>
  </>;
  if (!several) return <div className="intake-info" aria-label="Данные отправки"><div className="intake-panels">{rows[0] ? three(rows[0]) : null}{plan}</div></div>;
  return <div className="intake-info" aria-label="Данные отправки">
    {rows.map((item) => <section key={item.group.items.join(",")} className="intake-group" aria-label={`Доставка ${item.group.items.join(", ")}`}>
      <h3 className="intake-group-title">{item.group.items.join(", ")}</h3>
      <div className="intake-panels intake-panels-three">{three(item)}</div>
    </section>)}
    <div className="intake-panels">{plan}</div>
  </div>;
}
