import { useEffect, useState, type ReactNode } from "react";
import { shippingApi, type DeliveryField, type DeliveryValues, type ItemAddressee } from "./api";

/* Доставка КБ бывает своей: груз едет по ней, а не по карточке проекта (обход 26.12.2026, INT-01 и INT-26). Где она своя, решает
   сервер (`overrides`); экран её называет и даёт вернуть «как в проекте». */

/** Ответ нового сервера: что было бы у КБ без своего. Прежний сервер и сохранённый ответ этого поля не знают. */
export type KbDelivery = ItemAddressee & { project_values?: Partial<DeliveryValues> };

export const isOwn = (item: ItemAddressee, key: DeliveryField) => key in (item.overrides ?? {});

/** «своё у КБ», а у выбранных нескольких — у каких именно. */
export function ownMark(items: ItemAddressee[], key: DeliveryField): string {
  const own = items.filter((item) => isOwn(item, key));
  if (own.length === items.length) return "своё у КБ";
  return own.length > 3 ? `своё у ${own.length} из ${items.length} КБ` : `своё у ${own.map((item) => item.item_index).join(", ")}`;
}

/** Проект переводят на самовывоз: свои адрес и перевозчик КБ, у которых условие проекта, сервер уберёт. Говорим об этом до
 *  сохранения; пока не знаем — `checking`, сохранять рано. */
export function usePickupLoss(project: string, terms: string, stored: string): { checking: boolean; note: ReactNode } {
  const turning = terms === "САМОВЫВОЗ" && stored !== "САМОВЫВОЗ";
  const [items, setItems] = useState<ItemAddressee[] | "failed" | null>(null);
  useEffect(() => {
    if (!turning) return;
    let live = true;
    setItems(null);
    shippingApi.itemAddressees(project).then((answer) => { if (live) setItems(answer.items ?? []); }).catch(() => { if (live) setItems("failed"); });
    return () => { live = false; };
  }, [project, turning]);
  if (!turning) return { checking: false, note: null };
  if (items === null) return { checking: true, note: null };
  if (items === "failed") return { checking: false, note: <p className="warning-inline kb-loss" role="status">Не удалось проверить доставку КБ: свои адрес и перевозчик при самовывозе будут убраны</p> };
  const losing = items.filter((item) => !isOwn(item, "terms") && (item.overrides?.shipping_point || item.overrides?.carrier));
  if (!losing.length) return { checking: false, note: null };
  const what = losing.every((item) => !item.overrides.carrier) ? "свой адрес" : losing.every((item) => !item.overrides.shipping_point) ? "свой перевозчик" : "свои адрес и перевозчик";
  return { checking: false, note: <p className="warning-inline kb-loss" role="status">
    У {losing.map((item) => item.item_index).join(", ")} {what} — при самовывозе {what === "свои адрес и перевозчик" ? "они будут убраны" : "он будет убран"}</p> };
}
