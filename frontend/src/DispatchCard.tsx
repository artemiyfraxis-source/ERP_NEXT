import { NOTHING, ServerSaid, serverWords, type Result } from "./ServerSaid";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { ApiError, failureText, shippingApi, type ProjectAddressee } from "./api";
import { AddresseeSuggestion } from "./AddresseeSuggestion";
import { mainRecords, useDirectory, withRecords, type Directory } from "./CustomerPicker";
import { PICKUP_CARRIER, termsFor } from "./carriers";
import { DeliveryFields, deliveryProblems, problemSummary } from "./deliveryFields";
import { PageWindow } from "./PageWindow";
import { usePickupLoss } from "./kbOwnDelivery";
import { intakeApi, type DispatchData } from "./productionIntakeApi";
import type { DispatchStage } from "./dispatchStage";
import { PackDecision } from "./shippingCells";
import "./dispatch.css";

/* «Данные отправки» проекта (владелец 14.10): «надо только получатель, адрес, телефон, вариант УПД; если УПД бумага —
   возможность приложить УПД». Окно в «Приёмке с производства» и тот же набор полей в «Отгрузке» (`DispatchFields`).
   Окно проекта — адрес, получатель, телефон, способ доставки (владелец 20.11.2026: на любом этапе) и (с «Готово») УПД (владелец 29.10):
   комментарий для склада вносится в окне самой отправки (`ShipmentData.tsx`); план и реквизиты карточки сохраняются как были. */

const CONFLICT = "Данные отправки уже изменил другой сотрудник. Закройте окно и откройте его заново.";

export type DispatchKey = "receiver" | "contact" | "shipping_point" | "phone" | "terms" | "carrier" | "upd_type" | "upd_number" | "upd_date";
export type DispatchDraft = Record<DispatchKey, string>;
const KEYS: DispatchKey[] = ["receiver", "contact", "phone", "shipping_point", "terms", "carrier", "upd_type", "upd_number", "upd_date"];

export const dispatchDraft = (card?: Partial<ProjectAddressee> | Partial<DispatchData> | null): DispatchDraft => ({
  receiver: card?.receiver ?? "", contact: card?.contact ?? "", shipping_point: card?.shipping_point ?? "", phone: card?.phone ?? "",
  // Способ доставки — одно поле «ТК»; карточка с одними условиями САМОВЫВОЗ показывает «Самовывоз».
  carrier: card?.carrier?.trim() || (card?.terms === "САМОВЫВОЗ" ? PICKUP_CARRIER : ""), upd_type: card?.upd_type ?? "",
  terms: card?.terms || termsFor(card?.carrier?.trim() ?? "") || "",
  upd_number: card?.upd_number ?? "", upd_date: card?.upd_date ?? "",
});

/** Только изменённые поля: остальное в карточке не трогается (PUT меняет присланное, пустое стирает). Скрытое самовывозом —
 *  адрес и перевозчик — не уходит. `termsTouched` — способ доставки меняли: у старой карточки («Самовывоз» перевозчиком,
 *  условий нет) выбор того же, что показано, — тоже выбор, и условие уходит. */
export function changedDispatch(draft: DispatchDraft, card?: Partial<ProjectAddressee> | Partial<DispatchData> | null, termsTouched = false): Record<string, string | null> {
  const before = dispatchDraft(card);
  const pickup = draft.terms === "САМОВЫВОЗ";
  const changed = KEYS.filter((key) => draft[key].trim() !== before[key] && !(pickup && (key === "shipping_point" || key === "carrier")))
    .map((key): [string, string | null] => [key, key === "upd_type" || key === "upd_date" || key === "terms" ? draft[key] || null : draft[key].trim()]);
  if (termsTouched && draft.terms && draft.terms !== (card?.terms ?? "")) changed.push(["terms", draft.terms]);
  return Object.fromEntries(changed);
}

export function readFile(file: File) {
  return new Promise<{ name: string; type: string; base64: string }>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, type: file.type || "application/octet-stream", base64: String(reader.result ?? "").split(",")[1] ?? "" });
    reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
    reader.readAsDataURL(file);
  });
}

/** Получатель, адрес, телефон, тип, номер, дата и файл УПД. Файл прикладывается сразу (загрузка + правка
 *  карточки), поля сохраняет тот, кто встроил форму. `suffix` — к подписям для чтения с экрана, когда форм несколько. */
export function DispatchFields({ project, draft, onChange, editable, card, onCardSaved, suffix = "", hideAddress = false, hideUpd = false, directory }: {
  project: string; draft: DispatchDraft; onChange: (draft: DispatchDraft) => void; editable: boolean;
  card: Partial<ProjectAddressee> | Partial<DispatchData> | null | undefined;
  onCardSaved: (card: ProjectAddressee, result: Result) => void; suffix?: string;
  /** Адрес можно скрыть там, где он не нужен; в карточке остаётся как было. */
  hideAddress?: boolean;
  /** «В ожидании» / «В производстве» (29.10): менеджер вносит только адрес, получателя, телефон — УПД позже. */
  hideUpd?: boolean;
  directory: Directory;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const url = card?.upd_url ?? "";
  const fileName = card?.upd_file_name || "файл";

  async function saveFile(nextUrl: string, message: string, file?: File) {
    if (busy) return;
    setBusy(true); setProblem("");
    try {
      let link = nextUrl;
      if (file) link = (await shippingApi.uploadCardUpd(project, await readFile(file))).file.url;
      const answer = await shippingApi.saveAddressee({
        project, version: card?.version ?? 0, upd_url: link, ...(link ? { upd_type: draft.upd_type } : {}),
      });
      onCardSaved(answer.addressee, { done: message, said: serverWords(answer) });
    } catch (reason) {
      setProblem(reason instanceof ApiError && reason.status === 409 ? CONFLICT : failureText(reason, "Файл УПД не сохранён"));
    } finally { setBusy(false); }
  }

  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void saveFile("", "УПД приложена", file);
  };
  const fileInput = <input ref={input} type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" hidden
    aria-label={`Приложить УПД${suffix}`} disabled={busy} onChange={pick} />;

  return <>
    <DeliveryFields className="wide-grid" values={draft} stored={{ phone: card?.phone ?? "" }} disabled={!editable} suffix={suffix} noUpd directory={directory}
      hide={[...(hideAddress ? ["shipping_point" as const] : []), ...(hideUpd ? ["upd_type" as const] : [])]}
      // «Самовывоз» перевозчиком — метка общего поля: выбранный раньше перевозчик ждёт в черновике и возвращается со способом.
      onChange={(patch) => onChange({ ...draft, ...patch, ...(patch.carrier === PICKUP_CARRIER && draft.carrier ? { carrier: draft.carrier } : {}) })} />
    {!hideUpd && draft.upd_type && draft.upd_type !== "БЕЗ УПД" && <div className="delivery-fields wide-grid dispatch-upd-fields">
      <div className="delivery-field"><label><span className="delivery-label">№ УПД</span><input aria-label={`№ УПД${suffix}`} maxLength={255} value={draft.upd_number} disabled={!editable} onChange={(event) => onChange({ ...draft, upd_number: event.target.value })} /></label></div>
      <div className="delivery-field"><label><span className="delivery-label">Дата УПД</span><input aria-label={`Дата УПД${suffix}`} type="date" value={draft.upd_date} disabled={!editable} onChange={(event) => onChange({ ...draft, upd_date: event.target.value })} /></label></div>
    </div>}
    {!hideUpd && (draft.upd_type === "БУМАГА" || draft.upd_type === "ЭДО") && <div className="dispatch-upd">
      {url
        ? <>УПД: <a href={url} target="_blank" rel="noreferrer">{fileName}</a></>
        : <span className={editable ? "muted" : "tone-warn"}>{draft.upd_type === "БУМАГА" ? "Файл бумажной УПД не приложен" : "Файл УПД не приложен"}</span>}
      {editable && <>
        {fileInput}
        <button type="button" className={url ? "link-button" : "secondary small"} disabled={busy} onClick={() => input.current?.click()}>
          {busy ? "Загружаем…" : url ? "Заменить" : "Приложить УПД"}</button>
        {url && <button type="button" className="link-button danger-link" disabled={busy} onClick={() => void saveFile("", "УПД убрана")}>Убрать</button>}
      </>}
      {problem && <span className="tone-danger" role="alert">{problem}</span>}
    </div>}
  </>;
}

export function DispatchCard({ project, customer, canEdit, close, onSaved, stage }: {
  project: string; customer?: string; canEdit: boolean; close: () => void; onSaved?: () => void;
  /** Этап проекта на общей лестнице: до «Готово» — только адрес; «Готово»/«Принято» — ещё УПД и «Упаковывать». Без этапа — как раньше. */
  stage?: DispatchStage;
}) {
  const early = stage === "waiting" || stage === "production";
  const deciding = stage === "ready" || stage === "accepted";
  const [data, setData] = useState<DispatchData | null>(null);
  const [draft, setDraft] = useState<DispatchDraft>(dispatchDraft(null));
  const [termsTouched, setTermsTouched] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<Result>(NOTHING);
  const [busy, setBusy] = useState(false);
  const directory = useDirectory({ project, stored: data, enabled: loaded && !loadFailed && canEdit });

  const loss = usePickupLoss(project, loaded && !loadFailed ? draft.terms : "", dispatchDraft(data).terms);
  const dirty = loaded && !loadFailed && canEdit
    && Object.keys({ ...changedDispatch(draft, data, termsTouched), ...directory.changes(draft.terms === "САМОВЫВОЗ") }).length > 0;

  useEffect(() => {
    let live = true;
    intakeApi.dispatch(project)
      .then((result) => { if (live) { setData(result.addressee); setDraft(dispatchDraft(result.addressee)); } })
      .catch((reason) => { if (live) { setLoadFailed(true); setError(failureText(reason, "Не удалось загрузить данные отправки")); } })
      .finally(() => { if (live) setLoaded(true); });
    return () => { live = false; };
  }, [project]);

  async function save() {
    if (busy) return;
    const records = directory.changes(draft.terms === "САМОВЫВОЗ");
    const summary = records.contact_id ? "" : problemSummary(deliveryProblems(draft, { phone: data?.phone ?? "" }));
    if (summary) { setError(summary); return; }
    setBusy(true); setError(""); setSaved(NOTHING);
    try {
      const result = await intakeApi.saveDispatch({ project, version: data?.version ?? 0, ...withRecords(changedDispatch(draft, data, termsTouched), records) });
      directory.reset();
      setData(result.addressee); setDraft(dispatchDraft(result.addressee)); setTermsTouched(false); setSaved({ done: "Данные доставки сохранены", said: serverWords(result) });
      onSaved?.();
    } catch (reason) {
      directory.refused(reason);
      setError(reason instanceof ApiError && reason.status === 409 ? CONFLICT : failureText(reason, "Данные отправки не сохранены"));
    } finally { setBusy(false); }
  }

  // Карточка пуста — предлагаем прошлые данные заказчика (01.12.2026); без клика ничего не меняется и не сохраняется.
  const cardEmpty = loaded && !loadFailed && canEdit && !(["receiver", "contact", "shipping_point", "phone"] as const)
    .some((key) => draft[key].trim());
  const useSuggestion = (card: ProjectAddressee) => {
    const next = dispatchDraft(card);
    setDraft((current) => ({
      ...current, receiver: next.receiver, contact: next.contact, shipping_point: next.shipping_point, phone: next.phone,
      carrier: next.carrier, terms: next.terms, ...(early ? {} : { upd_type: next.upd_type }),
    }));
    setSaved(NOTHING);
  };

  /** «Подставить» основные записи справочника — тот же выбор руками, что из списков. */
  const main = mainRecords(directory);
  const useMain = () => {
    if (!main) return;
    const taken = { ...(main.address ? directory.pick("address", main.address, draft) : {}), ...(main.contact ? directory.pick("contact", main.contact, draft) : {}) };
    setDraft((current) => ({ ...current, ...taken }));
    setSaved(NOTHING);
  };

  // Файл УПД сохранён сразу: новая версия карточки, набранное в полях остаётся.
  const fileSaved = (card: ProjectAddressee, result: Result) => {
    setData(card as DispatchData); setDraft((current) => ({ ...current, upd_type: card.upd_type ?? current.upd_type })); setSaved(result);
    onSaved?.();
  };

  return <PageWindow label={`Данные доставки проекта ${project}`} close={close} size="m" dirty={dirty}>
    <section className="panel dispatch-card">
      <header className="page-head"><h2>Данные доставки проекта · {project}{customer ? ` · ${customer}` : ""}</h2>
        <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p className="muted">Доставка по умолчанию для КБ проекта</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <ServerSaid {...saved} />
      {!loaded ? <div className="empty">Загрузка…</div> : loadFailed ? <div className="empty">Закройте окно и откройте заново, чтобы загрузить данные.</div> : <>
        <AddresseeSuggestion project={project} customer={customer} active={cardEmpty && draft.terms !== "САМОВЫВОЗ"} apply={useSuggestion} main={main} applyMain={useMain} />
        <DispatchFields project={project} draft={draft} onChange={(next) => { if (next.terms !== draft.terms) setTermsTouched(true); setDraft(next); setSaved(NOTHING); }} editable={canEdit}
          card={data} onCardSaved={fileSaved} hideUpd={early} directory={directory} />
        {loss.note}
        {deciding && <PackDecision project={project} editable={canEdit} onReload={async () => { await onSaved?.(); }} />}
        <div className="dispatch-actions">
          {canEdit
            ? <button type="button" className="primary" disabled={busy || loss.checking} onClick={() => void save()}>{busy ? "Сохраняем…" : "Сохранить"}</button>
            : <span className="muted">Только просмотр</span>}
        </div>
      </>}
    </section>
  </PageWindow>;
}
