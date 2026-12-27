import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { Fragment, useState, type ReactNode } from "react";
import { ApiError, DELIVERY_FIELDS, failureText, shippingApi, type DeliveryField, type DeliveryValues, type ItemAddressee, type ItemAddresseesResult, type ProjectAddressee } from "./api";
import { useUnsavedGuard } from "./EditSection";
import { PageWindow, type PageWindowSize } from "./PageWindow";
import { ProjectWindow } from "./ProjectWindow";
import { PICKUP_CARRIER, isPickup, termsText } from "./carriers";
import { isOwn, ownMark, usePickupLoss, type KbDelivery } from "./kbOwnDelivery";
import { updLabel } from "./ShipmentData";
import { commonRecords, inheritedRecords, useDirectory, withRecords } from "./CustomerPicker";
import { DELIVERY_FIELD_LABELS, DeliveryFields, deliveryProblems, problemSummary, type DeliveryDraft, type DeliveryKey, type OwnField } from "./deliveryFields";

/* Данные отправки проекта — карточка, которую наследуют новые отправки (владелец 14.10 и 28.10). Те же поля и тот же вид,
   что в окне данных отправки; реквизиты проекта, плановая дата и комментарий — в свёрнутом блоке, не на панели упаковки.
   Открывается из панели упаковки по «Изменить…». */

const REQUISITES: Array<[keyof ProjectAddressee, string, string]> = [
  ["po", "Заказ № (PO)", "пусто — № проекта"], ["contract", "№ договора", "если есть"], ["spec", "№ спецификации", "если есть"],
  ["invoice", "№ счёта (из УПД)", "подставится из УПД"], ["hours", "Время работы", "пн–пт 9:00–18:00"],
];

/** В окне поверх (по умолчанию) или на месте: форма заменяет тело окна карточки доски, «Отмена» возвращает к ней. */
function Shell({ embedded, label, size, close, dirty, children }: { embedded?: boolean; label: string; size: PageWindowSize; close: () => void; dirty: boolean; children: ReactNode }) {
  return embedded ? <Fragment>{children}</Fragment> : <PageWindow label={label} size={size} close={close} dirty={dirty}>{children}</PageWindow>;
}

/** Карточка → поля формы. «Самовывоз» старых записей стоит в перевозчике: форма показывает его способом доставки. */
const formOf = (card: ProjectAddressee | undefined) => ({
  delivery: (card?.terms ?? (isPickup(card?.carrier ?? "") ? "САМОВЫВОЗ" : "")) as string, carrier: isPickup(card?.carrier ?? "") ? "" : card?.carrier ?? "",
  point: card?.shipping_point ?? "", receiver: card?.receiver ?? "", phone: card?.phone ?? "", contact: card?.contact ?? "", updType: (card?.upd_type ?? "") as string,
  requisites: Object.fromEntries(REQUISITES.map(([key]) => [key, String(card?.[key] ?? "")])) as Record<string, string>,
  plan: { plan_date: card?.plan_date ?? "", note: card?.note ?? "" },
});

export function ProjectDataWindow({ project, customer, stored, canManage, close, onSaved, embedded = false }: {
  project: string; customer: string; stored: ProjectAddressee | undefined; canManage: boolean; close: () => void; onSaved: () => Promise<void> | void;
  embedded?: boolean;
}) {
  const [form, setForm] = useState(() => formOf(stored));
  const { delivery, carrier, point, receiver, phone, contact, updType, requisites, plan } = form;
  const put = (patch: Partial<typeof form>) => setForm((now) => ({ ...now, ...patch }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>(NOTHING);  // ответ сервера: самовывоз не хранит перевозчика и адрес — окно остаётся и говорит об этом
  const pickup = delivery === "САМОВЫВОЗ";
  const carrierTrip = delivery === "ДОСТАВКА ТК";
  // Окно остаётся открытым, когда сервер что-то сказал: дальше правят то, что он сохранил, а не набранное раньше.
  // Карточка — какой её открыли: изменил её за это время другой — сервер откажет (409), а не примет старый текст поверх.
  const [card, setCard] = useState(stored);
  const directory = useDirectory({ project, stored: card });
  // Условие шлём, только когда человек трогал это поле: у старой карточки «Самовывоз» стоит в перевозчике, и правка комментария не
  // должна ничего решать за него. Тронул — шлём и то же, что показано: иначе «условия доставки» такой карточке не записать.
  const [termsTouched, setTermsTouched] = useState(false);
  const moved = delivery !== formOf(card).delivery;
  const sendsTerms = moved || (termsTouched && delivery !== (card?.terms ?? ""));
  const loss = usePickupLoss(project, moved ? delivery : "", "");
  const dirty = sendsTerms || JSON.stringify(form) !== JSON.stringify(formOf(card)) || Object.keys(directory.changes(pickup)).length > 0;
  useUnsavedGuard(embedded && dirty, `Данные доставки проекта ${project}`);
  const adopt = (next: ProjectAddressee) => { setCard(next); directory.reset(); setForm(formOf(next)); setTermsTouched(false); };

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
      if (sendsTerms) fields.terms = delivery || null;
      if (!pickup && delivery && (moved || (carrierTrip && carrier.trim() !== was("carrier")))) fields.carrier = carrier.trim();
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

  return <Shell embedded={embedded} label={`Данные доставки проекта ${project}`} size="m" close={close} dirty={dirty}>
    <form className="panel ship-data" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <h2>Данные доставки проекта · {project}</h2>
      <p className="ship-data-sub">{customer || "Заказчик не указан"} · доставка по умолчанию для КБ проекта</p>
      <div>
        <DeliveryFields className="delivery-wide" values={{ receiver, contact, phone, shipping_point: point, terms: delivery, carrier, upd_type: updType }}
          stored={{ phone: card?.phone ?? "" }} directory={directory}
          onChange={(patch) => {
            const { terms, shipping_point, upd_type, carrier: chosen, ...person } = patch;
            if (terms !== undefined) setTermsTouched(true);
            put({ ...person, ...(terms !== undefined ? { delivery: terms } : {}), ...(shipping_point !== undefined ? { point: shipping_point } : {}), ...(upd_type !== undefined ? { updType: upd_type } : {}),
              // «Самовывоз» перевозчиком — метка общего поля: выбранный раньше перевозчик ждёт в черновике.
              ...(chosen !== undefined && chosen !== PICKUP_CARRIER ? { carrier: chosen } : {}) });
          }} />
      </div>
      {loss.note}
      <details className="ship-more" open={embedded || undefined}><summary>Реквизиты проекта</summary>
        <div className="ship-form">
          {canManage && REQUISITES.map(([key, label, placeholder]) => <label key={key}>{label}
            <input aria-label={label} placeholder={placeholder} value={requisites[key]} onChange={(event) => put({ requisites: { ...requisites, [key]: event.target.value } })} /></label>)}
          <label>Срок<input type="date" className="ship-narrow" aria-label="Срок" value={plan.plan_date} onChange={(event) => put({ plan: { ...plan, plan_date: event.target.value } })} /></label>
          <label className="ship-span2">Комментарий для склада<input aria-label="Комментарий для склада" placeholder="попадёт в новые отправки" value={plan.note} onChange={(event) => put({ plan: { ...plan, note: event.target.value } })} /></label>
        </div>
      </details>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid {...result} />
      <div className="ship-actions"><span className="ship-actions-end">
        <button type="button" className="secondary" data-window-close="" onClick={close}>{result.done ? "Закрыть" : "Отмена"}</button>
        <button className="primary" disabled={saving || loss.checking}>{saving ? "Сохраняем…" : "Сохранить"}</button>
      </span></div>
    </form>
  </Shell>;
}

/** Общее значение выбранных КБ; разное — пусто («разные»). */
const draftOf = (items: ItemAddressee[]) => Object.fromEntries(DELIVERY_FIELDS.map((key) => [
  key, items.every((item) => item.effective[key] === items[0]?.effective[key]) ? items[0]?.effective[key] ?? "" : "",
])) as Record<DeliveryField, string>;
const PICKUP_HIDDEN: DeliveryField[] = ["shipping_point", "carrier"];
const shownValue = (key: DeliveryField, value: string) => (key === "terms" ? termsText(value) : key === "upd_type" ? updLabel(value) : value);

/** One project per atomic batch; receipt rows are deduplicated by catalog KB identity. */
export function ItemDeliveryWindow({ project, items: initial, close, onSaved, embedded = false }: {
  project: string; items: ItemAddressee[]; close: () => void; onSaved: () => Promise<void> | void; embedded?: boolean;
}) {
  const [items, setItems] = useState(() => [...new Map(initial.map((item) => [item.item_index, item])).values()]);
  const [draft, setDraft] = useState(() => draftOf(initial));
  const [edited, setEdited] = useState<Partial<Record<DeliveryField, boolean>>>({});
  // «Как в проекте»: своё значение КБ снимается при сохранении; до него — можно передумать, черновик цел.
  const [returned, setReturned] = useState<Partial<Record<DeliveryField, boolean>>>({});
  const [result, setResult] = useState<Result>(NOTHING);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [refreshed, setRefreshed] = useState(false);
  const single = items.length === 1;
  const directory = useDirectory({ project, stored: commonRecords(items), prefill: false, inherited: inheritedRecords(items) });
  const inherit = DELIVERY_FIELDS.filter((key) => returned[key] && items.some((item) => isOwn(item, key)));
  const fromProject = (key: DeliveryField) => (items[0] as KbDelivery).project_values?.[key];
  const shown = { ...draft, ...Object.fromEntries(inherit.map((key) => [key, fromProject(key) ?? draft[key]])) } as Record<DeliveryField, string>;
  const pickup = shown.terms === "САМОВЫВОЗ";
  const records = Object.fromEntries(Object.entries(directory.changes(pickup))
    .filter(([key]) => !inherit.includes(key === "address_id" ? "shipping_point" : "contact"))) as ReturnType<typeof directory.changes>;
  const picked = Object.keys(records).length > 0;
  // Скрытое самовывозом не шлём: набранный адрес остаётся в черновике, «Самовывоз» — способ доставки, а не перевозчик.
  const changed = DELIVERY_FIELDS.filter((key) => edited[key] && !inherit.includes(key) && !(pickup && PICKUP_HIDDEN.includes(key)) && items.some((item) =>
    (draft[key] || "").trim() !== (item.effective[key] ?? "").trim()));
  const dirty = changed.length > 0 || picked || inherit.length > 0;
  useUnsavedGuard(embedded && dirty, `Доставка КБ ${project}`);
  const own = Object.fromEntries(DELIVERY_FIELDS.filter((key) => items.some((item) => isOwn(item, key))).map((key): [DeliveryField, OwnField] => [key, {
    mark: ownMark(items, key), inherit: Boolean(returned[key]),
    value: fromProject(key) === undefined ? "возьмётся из карточки проекта" : shownValue(key, fromProject(key) ?? "") || "в проекте не указано",
    onToggle: () => {
      // Получатель и телефон — один человек: возвращаются вместе.
      const pair = (key === "contact" || key === "phone" ? ["contact", "phone"] as const : [key]).filter((name) => items.some((item) => isOwn(item, name)));
      setReturned((now) => ({ ...now, ...Object.fromEntries(pair.map((name) => [name, !returned[key]])) }));
    },
  }]));
  const save = async () => {
    if (saving || conflict || !dirty) return;
    const summary = problemSummary(deliveryProblems(draft, { phone: items[0].effective.phone ?? "" }));
    if (summary && changed.includes("phone") && !records.contact_id) { setError(summary); return; }
    setSaving(true); setError(""); setResult(NOTHING);
    const fields = withRecords(Object.fromEntries(changed.map((key) => [
      key, key === "terms" || key === "upd_type" ? draft[key] || null : draft[key].trim(),
    ])) as Partial<DeliveryValues>, records);
    const changes = items.map((item) => ({ item_index: item.item_index, version: item.version, fields, ...(inherit.length ? { inherit } : {}) }));
    try {
      let answer: ItemAddresseesResult;
      const said = single ? serverWords(answer = await shippingApi.saveItemAddressee(project, changes[0]))
        : serverWords(answer = await shippingApi.saveItemAddressees(project, changes));
      if (said.length) {  // сервер сохранил не всё, что набрано: окно остаётся с тем, что сохранено, и его словами
        const now = answer.items.filter((item) => items.some((one) => one.item_index === item.item_index));
        if (now.length) { setItems(now); setDraft(draftOf(now)); }
        setEdited({}); setReturned({}); setRefreshed(false); directory.reset(); setResult({ done: "Сохранено", said });
        await onSaved(); return;
      }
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
      setDraft((draft) => ({ ...draftOf(current), ...Object.fromEntries(changed.map((key) => [key, draft[key]])) }));
      setItems(current); setConflict(false); setRefreshed(true); setError("Данные обновлены. Проверьте значения и сохраните ещё раз; ваш ввод сохранён.");
    } catch (reason) { setError(failureText(reason, "Не удалось обновить данные")); }
    finally { setSaving(false); }
  };
  const body = <>
    <p className="ship-data-sub">{items.map((item) => item.item_index).join(", ")}</p>
    <DeliveryFields values={shown as DeliveryDraft} own={own} stored={{ phone: items[0].effective.phone ?? "" }} disabled={saving} directory={directory}
      mixed={Object.fromEntries(DELIVERY_FIELDS.filter((key) => !edited[key] && items.some((item) => item.effective[key] !== items[0].effective[key])).map((key) => [key, true]))}
      onChange={(patch) => {
        const next = { ...patch };
        const base = { ...draft };
        if (next.terms !== undefined) {
          delete next.carrier;  // перевозчика при смене способа человек не выбирал: набранный раньше остаётся в черновике
          // Ушли с самовывоза: своих адреса и перевозчика у КБ нет — форма показывает те, что возьмутся из карточки проекта.
          if (next.terms !== "САМОВЫВОЗ") for (const key of PICKUP_HIDDEN) if (!edited[key] && !base[key].trim()) base[key] = fromProject(key) ?? "";
        }
        const moved = (Object.keys(next) as DeliveryKey[]).filter((key) => next[key] !== base[key]);
        if (!moved.length) return;
        setResult(NOTHING); setDraft({ ...base, ...next }); setEdited({ ...edited, ...Object.fromEntries(moved.map((key) => [key, true])) });
      }} />
    {refreshed && <p className="muted">{DELIVERY_FIELDS.map((key) => `${DELIVERY_FIELD_LABELS[key]}: ${items.map((item) => item.effective[key] || "—").filter((v, i, all) => all.indexOf(v) === i).join("; ")}`).join(" · ")}</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    <ServerSaid {...result} />
  </>;
  const title = `Доставка · ${project} · ${single ? items[0].item_index : `${items.length} КБ`}`;
  if (!embedded) {
    return <ProjectWindow title={title} label={`Доставка КБ · ${project}`} size="m" busy={saving} close={close} dirty={dirty} onSubmit={() => void save()}
      primary={{ label: saving ? "Сохраняю…" : "Сохранить доставку", disabled: conflict || !dirty, hint: conflict ? "данные изменились" : undefined }}>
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
        <button className="primary" disabled={saving || conflict || !dirty}>{saving ? "Сохраняем…" : "Сохранить"}</button></span>
    </div>
  </form>;
}
