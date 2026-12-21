/* ТК / способ отгрузки (владелец 22.10.2026): выбор из фиксированного списка, условия доставки выводятся из него.
   В базе `carrier` остаётся свободной строкой: старое значение вне списка показывается и сохраняется как есть. */
export const PICKUP_CARRIER = "Самовывоз";
export const OWN_COURIER = "Курьер (наш)";
export const CARRIERS: readonly string[] = ["СДЭК", "Деловые линии", "Почта России", OWN_COURIER, "Яндекс Доставка"];

/** Без трек-номера уезжают самовывоз, наш курьер и Яндекс Доставка (владелец 20.11.2026); сервер шлёт `track_required` сам. */
const NO_TRACK_CARRIERS: readonly string[] = [PICKUP_CARRIER, OWN_COURIER, "Яндекс Доставка"];
export const needsTrack = (shipment: { terms: string | null; carrier: string | null; track_required?: boolean }) =>
  shipment.track_required ?? (shipment.terms === "ДОСТАВКА ТК" && !NO_TRACK_CARRIERS.includes((shipment.carrier ?? "").trim()));

export type DeliveryTerms = "САМОВЫВОЗ" | "ДОСТАВКА ТК";
const TERMS_TEXT: Record<DeliveryTerms, string> = { "САМОВЫВОЗ": "Самовывоз", "ДОСТАВКА ТК": "Доставка ТК" };
export const termsText = (terms: string | null | undefined) => (terms ? TERMS_TEXT[terms as DeliveryTerms] ?? terms : "");

/** Условия по способу: самовывоз — САМОВЫВОЗ, любой другой из списка — ДОСТАВКА ТК; пусто и старый текст — не выводятся. */
export function termsFor(carrier: string | null): DeliveryTerms | null {
  const value = (carrier ?? "").trim();
  if (value === PICKUP_CARRIER) return "САМОВЫВОЗ";
  return (CARRIERS as readonly string[]).includes(value) ? "ДОСТАВКА ТК" : null;
}
/** Самовывоз — только когда способ выбран явно: старые карточки с одними условиями САМОВЫВОЗ адрес не теряют из вида. */
export const isPickup = (carrier: string | null | undefined) => (carrier ?? "").trim() === PICKUP_CARRIER;

/** Самовывоз отправки: по условиям или по прежнему «Самовывоз» в ТК. Сервер для самовывоза шлёт ТК и адрес пустой строкой (не null). */
export const isPickupShipment = (shipment: { terms?: string | null; carrier?: string | null }) => shipment.terms === "САМОВЫВОЗ" || isPickup(shipment.carrier);

/** ТК отправки для показа и Excel: у самовывоза и без выбора — «—»; единственное правило для таблицы, карточки, «Все позиции» и журнала. */
export const shipmentCarrierText = (shipment: { terms?: string | null; carrier?: string | null }): string =>
  isPickupShipment(shipment) ? "—" : (shipment.carrier ?? "").trim() || "—";

/** Выпадашка ТК. Значение вне списка (старый свободный текст) — отдельная строка «… (прежнее)», выбранная как есть. */
export function CarrierSelect({ value, onChange, disabled, label, empty = "не выбрано" }: {
  value: string; onChange: (value: string) => void; disabled?: boolean; label: string; empty?: string;
}) {
  const current = value.trim();
  const legacy = current && !(CARRIERS as readonly string[]).includes(current) ? current : "";
  return <select aria-label={label} value={current} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
    <option value="">{empty}</option>
    {CARRIERS.map((name) => <option key={name} value={name}>{name}</option>)}
    {legacy && <option value={legacy}>{legacy} (прежнее)</option>}
  </select>;
}
