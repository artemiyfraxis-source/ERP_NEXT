import type { ReactNode } from "react";
import type { DeliveryValues, ItemAddressee, Principal } from "./api";
import { isPickup } from "./carriers";
import { formatDay, formatNumber, toNumber } from "./format";
import { NextStep } from "./ProjectNextStep";
import type { ProjectNow } from "./projectsApi";

/* Строка фактов карточки проекта (UX-проход 09.12.2026, макет manager 02): заказчик, срок, сколько осталось, приход
   комплектующих, изготовлено / отгружено из тиража и доставка — всё, что менеджер раньше собирал по пяти разделам. */

/** Значение доставки, общее для всех КБ проекта; у КБ разное — «разное по КБ»; не задано — пусто. */
export function sharedDelivery(items: ItemAddressee[] | null, field: keyof DeliveryValues): string | null {
  if (!items?.length) return "";
  const values = [...new Set(items.map((item) => String(item.effective[field] ?? "").trim()))];
  return values.length === 1 ? values[0] : null;
}

function leftText(now: ProjectNow): string {
  const left = now.work_days_left;
  if (left === null || left === undefined) return "";
  return left < 0 ? `просрочен ${-left} раб. дн.` : `${left} раб. дн.`;
}

function Fact({ label, children, tone, wide }: { label: string; children: ReactNode; tone?: string; wide?: boolean }) {
  return <div className={`pf-fact${wide ? " pf-wide" : ""}`}>
    <span className="pf-label">{label}</span>
    <span className={`pf-value${tone ? ` tone-${tone}` : ""}`}>{children}</span>
  </div>;
}

const dash = <span className="muted">—</span>;

export function ProjectFactsStrip({ now, customer, delivery, principal, openGenerator, editDeadline, editDelivery }: {
  now: ProjectNow | null; customer: string; delivery: ItemAddressee[] | null; principal: Principal;
  /** «Дальше» = «Выпустить ТК»: генератор — вкладка этой же карточки. */
  openGenerator?: () => void;
  /** Есть — срок правится из строки фактов (окно «Дедлайн»). */
  editDeadline?: () => void;
  /** Есть — доставка правится из строки фактов (окно «Доставка»). */
  editDelivery?: () => void;
}) {
  const left = now?.work_days_left;
  // «Горит» — правило сервера (`burning`, общее со списком и главной); жёлтым — до 12 рабочих дней.
  const leftTone = left === null || left === undefined ? "" : now?.burning ? "danger" : left <= 12 ? "warn" : "";
  const of = (part: string | undefined, whole: string | undefined) => (toNumber(whole ?? "") ?? 0) > 0 ? `${formatNumber(part ?? "0")} из ${formatNumber(whole ?? "0")}` : "";
  const value = (field: keyof DeliveryValues) => {
    const shared = sharedDelivery(delivery, field);
    return shared === null ? <span className="muted">разные по КБ</span> : shared || dash;
  };
  const pickup = sharedDelivery(delivery, "terms") === "САМОВЫВОЗ" || isPickup(sharedDelivery(delivery, "carrier") ?? "");
  const deliveryCell = (label: string, field: keyof DeliveryValues, wide = false) => <Fact label={label} wide={wide}>
    {editDelivery ? <button type="button" className="link-button pf-edit" title="Изменить доставку" onClick={editDelivery}>{value(field)}</button> : value(field)}
  </Fact>;
  return <div className="pf-strip" aria-label="Факты проекта">
    <Fact label="Заказчик" wide>{customer || dash}</Fact>
    <Fact label="Дедлайн">
      {editDeadline
        ? <button type="button" className="link-button pf-edit" title="Изменить дедлайн" onClick={editDeadline}>{now?.deadline ? formatDay(now.deadline) : "задать"}</button>
        : now?.deadline ? formatDay(now.deadline) : <span className="tone-warn">не задан</span>}
    </Fact>
    <Fact label="Осталось" tone={leftTone}>{now && leftText(now) ? leftText(now) : dash}</Fact>
    <Fact label="Приход комплектующих">{now?.kit_eta ? formatDay(now.kit_eta) : dash}</Fact>
    <Fact label="Изготовлено">{now && of(now.made, now.ordered) ? of(now.made, now.ordered) : dash}</Fact>
    <Fact label="Отгружено">{now && of(now.shipped, now.ordered) ? of(now.shipped, now.ordered) : dash}</Fact>
    {/* То же действие, что в строке списка: серверный шаг и место, то же правило доступа (`ProjectNextStep`). */}
    <Fact label="Дальше">{now?.next_step
      ? <NextStep project={now.project} step={now.next_step} place={now.next_place} principal={principal} className="pf-edit"
        here={openGenerator ? { tc: openGenerator } : undefined} />
      : dash}</Fact>
    {delivery !== null && <>
      {pickup ? <Fact label="Доставка">{editDelivery ? <button type="button" className="link-button pf-edit" onClick={editDelivery}>Самовывоз</button> : "Самовывоз"}</Fact>
        : deliveryCell("Перевозчик", "carrier")}
      {!pickup && deliveryCell("Адрес", "shipping_point", true)}
      {deliveryCell("Получатель", "contact")}
      {deliveryCell("Телефон", "phone")}
    </>}
  </div>;
}
