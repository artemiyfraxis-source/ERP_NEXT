import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { useState } from "react";
import { ApiError, DELIVERY_FIELDS, failureText, shippingApi, type DeliveryField, type DeliveryValues, type ItemAddressee, type ProjectAddressee } from "./api";
import { Fragment, type ReactNode } from "react";
import { PageWindow, type PageWindowSize } from "./PageWindow";
import { ProjectWindow } from "./ProjectWindow";
import { PICKUP_CARRIER, isPickup } from "./carriers";
import { commonRecords, inheritedRecords, useDirectory, withRecords } from "./CustomerPicker";
import { DELIVERY_FIELD_LABELS, DeliveryFields, deliveryProblems, problemSummary, type DeliveryDraft, type DeliveryKey } from "./deliveryFields";

/* Данные отправки проекта — карточка, которую наследуют новые отправки (владелец 14.10 и 28.10). Те же поля и тот же вид,
   что в окне данных отправки; реквизиты проекта, плановая дата и комментарий — в свёрнутом блоке, не на панели упаковки.
   Открывается из панели упаковки по «Изменить…». */

const REQUISITES: Array<[keyof ProjectAddressee, string, string]> = [
  ["po", "Заказ № (PO)", "пусто — № проекта"], ["contract", "№ договора", "если есть"], ["spec", "№ спецификации", "если есть"],
  ["invoice", "№ счёта (из УПД)", "подставится из УПД"], ["hours", "Время работы", "пн–пт 9:00–18:00"],
];

/** В окне поверх (по умолчанию) или на месте: форма заменяет тело окна карточки доски, «Отмена» возвращает к ней. */
function Shell({ embedded, label, size, close, children }: { embedded?: boolean; label: string; size: PageWindowSize; close: () => void; children: ReactNode }) {
  return embedded ? <Fragment>{children}</Fragment> : <PageWindow label={label} size={size} close={close}>{children}</PageWindow>;
}

export function ProjectDataWindow({ project, customer, stored, canManage, close, onSaved, embedded = false }: {
  project: string; customer: string; stored: ProjectAddressee | undefined; canManage: boolean; close: () => void; onSaved: () => Promise<void> | void;
  embedded?: boolean;
}) {
  const [delivery, setDelivery] = useState<string>(stored?.terms ?? (isPickup(stored?.carrier ?? "") ? "САМОВЫВОЗ" : ""));
  const [carrier, setCarrier] = useState(isPickup(stored?.carrier ?? "") ? "" : stored?.carrier ?? "");
  const [point, setPoint] = useState(stored?.shipping_point ?? "");
  const [receiver, setReceiver] = useState(stored?.receiver ?? "");
  const [phone, setPhone] = useState(stored?.phone ?? "");
  const [contact, setContact] = useState(stored?.contact ?? "");
  const [updType, setUpdType] = useState<string>(stored?.upd_type ?? "");
  const [requisites, setRequisites] = useState<Record<string, string>>(() => Object.fromEntries(REQUISITES.map(([key]) => [key, String(stored?.[key] ?? "")])));
  const [plan, setPlan] = useState({ plan_date: stored?.plan_date ?? "", note: stored?.note ?? "" });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);  // ответ сервера: самовывоз не хранит перевозчика и адрес — окно остаётся и говорит об этом
  const pickup = delivery === "САМОВЫВОЗ";
  const carrierTrip = delivery === "ДОСТАВКА ТК";
  // Окно остаётся открытым, когда сервер что-то сказал: дальше правят то, что он сохранил, а не набранное раньше.
  // Карточка — какой её открыли: изменил её за это время другой — сервер откажет (409), а не примет старый текст поверх.
  const [card, setCard] = useState(stored);
  const directory = useDirectory({ project, stored: card });
  const adopt = (next: ProjectAddressee) => {
    setCard(next); directory.reset();
    setDelivery(next.terms ?? (isPickup(next.carrier ?? "") ? "САМОВЫВОЗ" : "")); setCarrier(isPickup(next.carrier ?? "") ? "" : next.carrier ?? ""); setPoint(next.shipping_point ?? "");
    setReceiver(next.receiver ?? ""); setContact(next.contact ?? ""); setPhone(next.phone ?? ""); setUpdType(next.upd_type ?? "");
    setRequisites(Object.fromEntries(REQUISITES.map(([key]) => [key, String(next[key] ?? "")]))); setPlan({ plan_date: next.plan_date ?? "", note: next.note ?? "" });
  };

  const save = async () => {
    const records = directory.changes(pickup);
    const summary = records.contact_id ? "" : problemSummary(deliveryProblems({ phone }, { phone: card?.phone ?? "" }));
    if (summary) { setError(summary); return; }
    setSaving(true); setError(""); setResult(NOTHING);
    try {
      const fields: Record<string, unknown> = {};
      const was = (key: keyof ProjectAddressee) => String(card?.[key] ?? "").trim();
      const text: Array<[keyof ProjectAddressee, string]> = [["receiver", receiver], ["phone", phone], ["contact", contact]];
      for (const [key, value] of text) if (value.trim() !== was(key)) fields[key] = value.trim();
      if (!pickup && point.trim() !== was("shipping_point")) fields.shipping_point = point.trim();
      if (delivery !== (card?.terms ?? "")) fields.terms = delivery || null;
      const wantedCarrier = pickup ? PICKUP_CARRIER : carrier.trim();
      if (delivery && (delivery !== (card?.terms ?? "") || (carrierTrip && wantedCarrier !== was("carrier")))) fields.carrier = wantedCarrier;
      if (updType !== (card?.upd_type ?? "")) fields.upd_type = updType || null;
      if (canManage) for (const [key] of REQUISITES) if (requisites[key].trim() !== was(key)) fields[key] = requisites[key].trim();
      if (plan.plan_date !== (card?.plan_date ?? "")) fields.plan_date = plan.plan_date || null;
      if (plan.note.trim() !== (card?.note ?? "").trim()) fields.note = plan.note.trim();
      const changed = withRecords(fields, records);
      const answer = Object.keys(changed).length ? await shippingApi.saveAddressee({ project, version: card?.version ?? 0, ...changed }) : null;
      if (answer) adopt(answer.addressee);
      await onSaved();
      const said = serverWords(answer);
      if (said.length) { setResult({ done: "Сохранено", said }); return; }
      close();
    } catch (reason) {
      directory.refused(reason);
      setError(failureText(reason, "Не удалось сохранить данные отправки"));
    } finally { setSaving(false); }
  };

  return <Shell embedded={embedded} label={`Данные отправки проекта ${project}`} size="m" close={close}>
    <form className="panel ship-data" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <h2>Данные отправки · {project}</h2>
      <p className="ship-data-sub">{customer || "Заказчик не указан"} · доставка по умолчанию для КБ проекта</p>
      <div>
        <DeliveryFields className="delivery-wide" values={{ receiver, contact, phone, shipping_point: point, terms: delivery, carrier, upd_type: updType }}
          stored={{ phone: card?.phone ?? "" }} directory={directory}
          onChange={(patch) => {
            if (patch.receiver !== undefined) setReceiver(patch.receiver);
            if (patch.contact !== undefined) setContact(patch.contact);
            if (patch.phone !== undefined) setPhone(patch.phone);
            if (patch.shipping_point !== undefined) setPoint(patch.shipping_point);
            if (patch.terms !== undefined) setDelivery(patch.terms);
            if (patch.carrier !== undefined) setCarrier(patch.carrier === PICKUP_CARRIER ? "" : patch.carrier);
            if (patch.upd_type !== undefined) setUpdType(patch.upd_type);
          }} />
      </div>
      <details className="ship-more" open={embedded || undefined}><summary>Реквизиты проекта</summary>
        <div className="ship-form">
          {canManage && REQUISITES.map(([key, label, placeholder]) => <label key={key}>{label}
            <input aria-label={label} placeholder={placeholder} value={requisites[key]} onChange={(event) => setRequisites({ ...requisites, [key]: event.target.value })} /></label>)}
          <label>Срок<input type="date" className="ship-narrow" aria-label="Срок" value={plan.plan_date} onChange={(event) => setPlan({ ...plan, plan_date: event.target.value })} /></label>
          <label className="ship-span2">Комментарий для склада<input aria-label="Комментарий для склада" placeholder="попадёт в новые отправки" value={plan.note} onChange={(event) => setPlan({ ...plan, note: event.target.value })} /></label>
        </div>
      </details>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid {...result} />
      <div className="ship-actions"><span className="ship-actions-end">
        <button type="button" className="secondary" onClick={close}>{result.done ? "Закрыть" : "Отмена"}</button>
        <button className="primary" disabled={saving}>{saving ? "Сохраняем…" : "Сохранить"}</button>
      </span></div>
    </form>
  </Shell>;
}

/** One project per atomic batch; receipt rows are deduplicated by catalog KB identity. */
export function ItemDeliveryWindow({ project, items: initial, close, onSaved, embedded = false }: {
  project: string; items: ItemAddressee[]; close: () => void; onSaved: () => Promise<void> | void; embedded?: boolean;
}) {
  const [items, setItems] = useState(() => [...new Map(initial.map((item) => [item.item_index, item])).values()]);
  const [draft, setDraft] = useState<Record<DeliveryField, string>>(() => Object.fromEntries(DELIVERY_FIELDS.map((key) => [
    key, initial.every((item) => item.effective[key] === initial[0]?.effective[key]) ? initial[0]?.effective[key] ?? "" : "",
  ])) as Record<DeliveryField, string>);
  const [edited, setEdited] = useState<Partial<Record<DeliveryField, boolean>>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [refreshed, setRefreshed] = useState(false);
  const single = items.length === 1;
  const directory = useDirectory({ project, stored: commonRecords(items), prefill: false, inherited: inheritedRecords(items) });
  const records = directory.changes(draft.terms === "САМОВЫВОЗ");
  const picked = Object.keys(records).length > 0;
  const changed = DELIVERY_FIELDS.filter((key) => edited[key] && items.some((item) =>
    (draft[key] || "").trim() !== (item.effective[key] ?? "").trim()));
  const save = async () => {
    if (saving || conflict || (!changed.length && !picked)) return;
    const summary = problemSummary(deliveryProblems(draft, { phone: items[0].effective.phone ?? "" }));
    if (summary && changed.includes("phone") && !records.contact_id) { setError(summary); return; }
    setSaving(true); setError("");
    const fields = withRecords(Object.fromEntries(changed.map((key) => [
      key, key === "terms" || key === "upd_type" ? draft[key] || null : draft[key].trim(),
    ])) as Partial<DeliveryValues>, records);
    const changes = items.map((item) => ({ item_index: item.item_index, version: item.version, fields }));
    try {
      if (single) await shippingApi.saveItemAddressee(project, changes[0]);
      else await shippingApi.saveItemAddressees(project, changes);
      await onSaved(); close();
    } catch (reason) {
      directory.refused(reason);
      setError(failureText(reason, "Доставка КБ не сохранена"));
      setConflict(reason instanceof ApiError && reason.status === 409);
    } finally { setSaving(false); }
  };
  const refresh = async () => {
    setSaving(true);
    try {
      const result = await shippingApi.itemAddressees(project);
      const wanted = new Set(items.map((item) => item.item_index));
      const current = result.items.filter((item) => wanted.has(item.item_index));
      if (current.length !== items.length) throw new Error("Состав КБ изменился. Откройте доставку заново.");
      setEdited(Object.fromEntries(changed.map((key) => [key, true])));
      setDraft((draft) => ({ ...draft, ...Object.fromEntries(DELIVERY_FIELDS.filter((key) => !changed.includes(key)).map((key) => [
        key, current.every((item) => item.effective[key] === current[0]?.effective[key]) ? current[0]?.effective[key] ?? "" : "",
      ])) }));
      setItems(current); setConflict(false); setRefreshed(true); setError("Данные обновлены. Проверьте значения и сохраните ещё раз; ваш ввод сохранён.");
    } catch (reason) { setError(failureText(reason, "Не удалось обновить данные")); }
    finally { setSaving(false); }
  };
  const body = <>
    <p className="ship-data-sub">{items.map((item) => item.item_index).join(", ")}</p>
    <DeliveryFields values={draft as DeliveryDraft} stored={{ phone: items[0].effective.phone ?? "" }} disabled={saving} directory={directory}
      mixed={Object.fromEntries(DELIVERY_FIELDS.filter((key) => !edited[key] && items.some((item) => item.effective[key] !== items[0].effective[key])).map((key) => [key, true]))}
      onChange={(patch) => {
        const moved = (Object.keys(patch) as DeliveryKey[]).filter((key) => patch[key] !== draft[key]);
        if (!moved.length) return;
        setDraft({ ...draft, ...patch }); setEdited({ ...edited, ...Object.fromEntries(moved.map((key) => [key, true])) });
      }} />
    {refreshed && <p className="muted">{DELIVERY_FIELDS.map((key) => `${DELIVERY_FIELD_LABELS[key]}: ${items.map((item) => item.effective[key] || "—").filter((v, i, all) => all.indexOf(v) === i).join("; ")}`).join(" · ")}</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </>;
  const title = `Доставка · ${project} · ${single ? items[0].item_index : `${items.length} КБ`}`;
  if (!embedded) {
    return <ProjectWindow title={title} label={`Доставка КБ · ${project}`} size="m" busy={saving} close={close} dirty={changed.length > 0 || picked} onSubmit={() => void save()}
      primary={{ label: saving ? "Сохраняю…" : "Сохранить доставку", disabled: conflict || (!changed.length && !picked), hint: conflict ? "данные изменились" : undefined }}>
      {body}
      {conflict && <div><button type="button" className="secondary" disabled={saving} onClick={() => void refresh()}>Обновить данные</button></div>}
    </ProjectWindow>;
  }
  return <form className="panel ship-data item-delivery-editor" onSubmit={(event) => { event.preventDefault(); void save(); }}>
    <h2>{title}</h2>
    {body}
    <div className="ship-actions">
      {conflict && <button type="button" className="secondary" disabled={saving} onClick={() => void refresh()}>Обновить данные</button>}
      <span className="ship-actions-end"><button type="button" className="secondary" onClick={close}>Отмена</button>
        <button className="primary" disabled={saving || conflict || (!changed.length && !picked)}>{saving ? "Сохраняем…" : "Сохранить"}</button></span>
    </div>
  </form>;
}
