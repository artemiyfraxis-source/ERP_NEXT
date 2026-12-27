import { useEffect, useState, type ReactNode } from "react";
import type { DeliveryValues, ItemAddressee, Principal } from "./api";
import { isPickup } from "./carriers";
import { customersApi } from "./customersApi";
import { formatDay, formatNumber, toNumber } from "./format";
import { NextSteps } from "./ProjectNextStep";
import { canSee } from "./navigation";
import { nextSteps, type ProjectNow } from "./projectsApi";
import { goToSection } from "./projectsShared";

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

function Fact({ label, children, tone, wide, wrap }: { label: string; children: ReactNode; tone?: string; wide?: boolean; wrap?: boolean }) {
  return <div className={`pf-fact${wide ? " pf-wide" : ""}${wrap ? " pf-wrap" : ""}`}>
    <span className="pf-label">{label}</span>
    <span className={`pf-value${tone ? ` tone-${tone}` : ""}`}>{children}</span>
  </div>;
}

const dash = <span className="muted">—</span>;

/** Карточка заказчика справочника, если название на проекте к ней ведёт и раздел «Заказчики» читателю открыт; иначе — текст. */
function CustomerFact({ project, customer, principal }: { project: string; customer: string; principal: Principal }) {
  const [found, setFound] = useState<{ key: string; id: string } | null>(null);
  const allowed = canSee(principal, "shipping") || canSee(principal, "shipping_goods");  // право раздела «Заказчики»
  const key = JSON.stringify([project, customer]);
  useEffect(() => {
    if (!allowed || !project || !customer) return;
    let live = true;
    customersApi.ofProject(project).then((owner) => { if (live) setFound(owner?.customer ? { key, id: owner.customer.id } : null); })
      .catch(() => { if (live) setFound(null); });  // не ответили — название остаётся текстом
    return () => { live = false; };
  }, [allowed, project, customer, key]);
  if (allowed && found?.key === key) return <button type="button" className="link-button pf-edit" title={`${customer} — открыть карточку заказчика`}
    onClick={() => goToSection("customers", { customer: found.id })}>{customer}</button>;
  return <span title={customer}>{customer}</span>;
}

export function ProjectFactsStrip({ project, now, customer, delivery, principal, openGenerator, editDeadline, editDelivery }: {
  project: string; now: ProjectNow | null; customer: string; delivery: ItemAddressee[] | null; principal: Principal;
  /** «Дальше» = «Выпустить ТК»: генератор — вкладка этой же карточки. */
  openGenerator?: () => void;
  /** Есть — срок правится из строки фактов (окно «Дедлайн»). */
  editDeadline?: () => void;
  /** Есть — доставка правится из строки фактов (окно «Доставка»). */
  editDelivery?: () => void;
}) {
  const left = now?.work_days_left;
  const over = toNumber(now?.over_shipped ?? "") ?? 0;
  // «Горит» — правило сервера (`burning`, общее со списком и главной); жёлтым — до 12 рабочих дней.
  const leftTone = left === null || left === undefined ? "" : now?.burning ? "danger" : left <= 12 ? "warn" : "";
  const of = (part: string | undefined, whole: string | undefined) => (toNumber(whole ?? "") ?? 0) > 0 ? `${formatNumber(part ?? "0")} из ${formatNumber(whole ?? "0")}` : "";
  const pickup = sharedDelivery(delivery, "terms") === "САМОВЫВОЗ" || isPickup(sharedDelivery(delivery, "carrier") ?? "");
  // Доставка — одна ячейка (одна строка фактов и на 16″, ревью 17.12): коротко «СДЭК · Москва, …», всё остальное — в подсказке и в окне по нажатию.
  const deliveryParts = (["carrier", "shipping_point", "contact", "phone"] as const).map((field) => ({ field, text: sharedDelivery(delivery, field) }));
  const differs = deliveryParts.some((part) => part.text === null);
  const [carrier, address] = deliveryParts;
  const shortText = pickup ? "Самовывоз" : differs ? "разная по КБ" : [carrier.text, address.text].filter(Boolean).join(" · ") || "только получатель";  // есть лишь имя или телефон — ячейка не пустая
  const fullText = pickup ? "Самовывоз" : [["Перевозчик", carrier.text], ["Адрес", address.text], ["Получатель", deliveryParts[2].text], ["Телефон", deliveryParts[3].text]]
    .map(([label, text]) => `${label}: ${text === null ? "разные по КБ" : text || "—"}`).join("\n");
  const deliveryEmpty = !pickup && !differs && !deliveryParts.some((part) => part.text);
  return <div className="pf-strip" aria-label="Факты проекта">
    <Fact label="Заказчик" wide>{customer ? <CustomerFact project={project} customer={customer} principal={principal} /> : dash}</Fact>
    <Fact label="Дедлайн">
      {editDeadline
        ? <button type="button" className="link-button pf-edit" title="Изменить дедлайн" onClick={editDeadline}>{now?.deadline ? formatDay(now.deadline) : "задать"}</button>
        : now?.deadline ? formatDay(now.deadline) : <span className="tone-warn">не задан</span>}
    </Fact>
    <Fact label="Осталось" tone={leftTone}>{now && leftText(now) ? leftText(now) : dash}</Fact>
    <Fact label="Приход комплектующих">{now?.kit_eta ? formatDay(now.kit_eta) : dash}</Fact>
    <Fact label="Изготовлено">{now && of(now.made, now.ordered) ? of(now.made, now.ordered) : dash}</Fact>
    <Fact label="Отгружено">{now && of(now.shipped, now.ordered) ? <>{of(now.shipped, now.ordered)}
      {over > 0 && <span className="now-over" title={`Сверх тиража уехало ${formatNumber(over)} шт`}>+{formatNumber(over)}</span>}</> : dash}</Fact>
    {/* То же действие, что в строке списка: серверный шаг и место, то же правило доступа (`ProjectNextStep`). */}
    <Fact label="Дальше" wrap>{now?.next_step
      ? <NextSteps project={now.project} steps={nextSteps(now)} principal={principal} className="pf-edit"
        here={openGenerator ? { tc: openGenerator } : undefined} />
      : dash}</Fact>
    {delivery !== null && <Fact label="Доставка" wide>
      {editDelivery
        ? <button type="button" className="link-button pf-edit" title={deliveryEmpty ? "Задать доставку" : fullText} onClick={editDelivery}>{deliveryEmpty ? "не задана" : shortText}</button>
        : <span title={deliveryEmpty ? undefined : fullText}>{deliveryEmpty ? <span className="muted">не задана</span> : shortText}</span>}
    </Fact>}
  </div>;
}
