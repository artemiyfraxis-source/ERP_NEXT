import { createContext, Fragment, useContext, useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { requestsApi, warehouseApi, type WarehouseDestination, type WarehouseJournal, type WarehouseLot, type WarehouseLotPassport, type WarehouseRowEdit } from "./api";
import { parseDecimal } from "./decimalInput";
import { changedValues, useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { countLabel, formatNumber } from "./format";
import { LotLabel, labelsApi } from "./LabelPrint";
import { LotQuality } from "./MaterialOwners";
import { MisreceiptToFinishedWindow } from "./MisreceiptToFinished";
import { PageWindow } from "./PageWindow";
import { purposeCode, purposeLabel, PURPOSE_LABELS, usePurposeLabel } from "./purposeLabels";
import { VIA_LABELS, purchasingItemsApi, type ItemBrief, type ItemRow } from "./purchasingItemsApi";
import { parseServerTime } from "./serverTime";
import { StockLinkDialog } from "./StockLinkDialog";
import { SuggestInput } from "./SuggestInput";
import { stockQuantity, UndoLast } from "./WarehouseScan";
import { lotDocuments, shortDate } from "./warehouseReceiptLogic";
import "./warehouseLot.css";

/* The lot window (product walk 08.12, lane ST-3; window standard of 09.12): a row of the stock opens the lot in a modal
   window — facts on top, documents and history below, the actions in one pinned row at the bottom («Списать…» the main one,
   the rare ones behind «Ещё ▾»). Every action opens INSTEAD of the lot window (never a window on a window) and hands back to
   it when done. «Правка…» is one form over every field of the row and one save (`PUT /api/stock/batches/{id}/row`). */

type Mutate = (key: string, operation: () => Promise<unknown>) => Promise<void>;

/** Номенклатура на партиях (a failing read = no chip, no action). */
export const LotItems = createContext<{ items: Record<string, ItemBrief>; reload: () => void }>({ items: {}, reload: () => undefined });

/** Lot passport as one line of the lot window (SK-6); empty fields are left out, the maker stands in the window's title. */
function passportLine(lot: WarehouseLot) {
  return passportParts(lot.unit_mass_g ? `Масса 1 шт: ${formatNumber(lot.unit_mass_g, { digits: 6 })} г` : "", { ...lot, manufacturer: "" });
}

function passportParts(mass: string, fields: Partial<Omit<WarehouseLotPassport, "mass_1" | "mass_10" | "mass_100">>) {
  return [
    mass,
    fields.expiry_date ? `Годен до ${fields.expiry_date.split("-").reverse().join(".")}` : "",
    fields.manufacturer ? `Производитель: ${fields.manufacturer}` : "",
    fields.description ? `Описание: ${fields.description}` : "",
    fields.storage_conditions ? `Условия хранения: ${fields.storage_conditions}` : "",
    fields.datasheet ? `Техническое описание: ${fields.datasheet}` : "",
    fields.certificate ? `Сертификат: ${fields.certificate}` : "",
  ].filter(Boolean).join(" · ");
}

/** «Ещё ▾»: the reference tools of the page behind one button; every item is a plain button of the menu. */
export function MoreMenu({ items }: { items: Array<{ label: string; disabled?: boolean; run: () => void }> }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    // A tap outside, or the focus leaving the menu, closes it (a blur handler would eat the click on Safari/iPad).
    const leave = (event: Event) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", leave);
    document.addEventListener("focusin", leave);
    return () => {
      document.removeEventListener("pointerdown", leave);
      document.removeEventListener("focusin", leave);
    };
  }, [open]);
  if (!items.length) return null;

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape" && open) {
      event.stopPropagation();
      setOpen(false);
      root.current?.querySelector<HTMLButtonElement>(".more-menu-trigger")?.focus();
    } else if (open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      const buttons = [...(root.current?.querySelectorAll<HTMLButtonElement>("[role='menuitem']:not(:disabled)") ?? [])];
      const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const step = event.key === "ArrowDown" ? 1 : -1;
      buttons[(at + step + buttons.length) % buttons.length]?.focus();
    }
  }

  return <div className="more-menu" ref={root} onKeyDown={onKeyDown}>
    <button type="button" className="secondary more-menu-trigger" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((value) => !value)}>Ещё ▾</button>
    {open && <div className="more-menu-list" role="menu">
      {items.map((item) => <button key={item.label} type="button" role="menuitem" disabled={item.disabled} onClick={() => { setOpen(false); item.run(); }}>{item.label}</button>)}
    </div>}
  </div>;
}

export function lotLine(lot: WarehouseLot) {
  return `${lot.name || lot.article || "—"} · ${lot.balance} ${lot.unit} · ${lot.warehouse}${lot.storage_location ? `, место ${lot.storage_location}` : ", без места"}`;
}

// SUPPLYMAP wh05Writeoff / wh05Return: the basis is picked from a list — it tells later whether the stock went to
// production, was scrapped or recounted. A return basis starts with «Возврат» (return_reason on the server).
// Scrap, loss and inventory take stock out: the server fixes the destination by the reason, the typed purpose is not used.
const DISPOSAL_DESTINATIONS: Record<string, string> = { "Брак": "Утилизация — брак", "Порча": "Утилизация — порча", "Недостача": "Недостача", "Инвентаризация": "Инвентаризация" };
const WRITEOFF_REASONS = ["Выдача в производство", "Выдача по заявке", "Брак", "Недостача", "Порча", "Инвентаризация"];
const RETURN_REASONS = ["Возврат: не израсходовано", "Возврат: ошибочное списание", "Возврат: замена позиции", "Возврат: из брака (годное)"];

/** Open projects for the «Назначение» / «Откуда» suggestions; a surname is still typed by hand. */
function useProjectChoices() {
  const [projects, setProjects] = useState<string[]>([]);
  useEffect(() => {
    let cancelled = false;
    requestsApi.schema().then((schema) => { if (!cancelled) setProjects(Array.isArray(schema?.projects) ? schema.projects : []); }, () => undefined);
    return () => { cancelled = true; };
  }, []);
  return projects;
}

/** One window for every lot action — the same overlay and panel as «Переместить», 560 wide; ×, Esc and a click outside
 *  hand back to the lot. With something typed (`dirty`) they ask first in an ERP window. */
function LotDialog({ title, lot, dirty = false, onClose, children }: {
  title: string;
  lot: WarehouseLot;
  dirty?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const [asking, setAsking] = useState(false);
  useUnsavedGuard(dirty, title, `lot-dialog:${lot.id}`);
  const attempt = () => { if (dirty) setAsking(true); else onClose(); };
  const latest = useRef({ asking, attempt });
  latest.current = { asking, attempt };
  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing) return;
      // Esc on the question goes back to the form; on the form it closes or asks.
      if (latest.current.asking) setAsking(false);
      else latest.current.attempt();
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, []);
  return createPortal(<div className="dialog-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) attempt(); }}>
    <div className="panel move-dialog lot-dialog" role="dialog" aria-label={title}>
      <div className="lot-dialog-head"><h2>{title}</h2>
        <button type="button" className="lot-window-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={attempt}>×</button></div>
      <div className="move-lot" aria-label="Партия">
        <strong>ГРН {lot.grn}{lot.package ? ` / пакет ${lot.package}` : ""}</strong>
        <span>{lotLine(lot)}{Number(lot.written_off) > 0 ? ` · списано ${lot.written_off}` : ""}</span>
      </div>
      {children}
    </div>
    {asking && <PageWindow label="Несохранённые правки" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2>
      <p>Набранное в окне «{title}» будет потеряно.</p>
      <div className="form-actions">
        <button type="button" className="secondary danger-text" onClick={() => { setAsking(false); onClose(); }}>Закрыть без сохранения</button>
        <button type="button" className="primary" onClick={() => setAsking(false)}>Вернуться</button>
      </div>
    </div></PageWindow>}
  </div>, document.body);
}

/** A refusal of a lot operation; a lot changed by someone else says that its numbers were read again. */
function operationError(reason: unknown, fallback: string) {
  const text = dialogError(reason, fallback);
  return (reason as { status?: number } | null)?.status === 409 ? `${text}. Данные партии прочитаны заново — проверьте остаток и повторите.` : text;
}

/** «Позиция номенклатуры…»: search the item master and link the lot by hand (overrides the receiving chain), or unlink. */
function LotItemDialog({ lot, brief, onClose, onChanged }: { lot: WarehouseLot; brief?: ItemBrief; onClose: () => void; onChanged: () => void }) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<ItemRow[]>([]);
  // What the list below says about the search: typing/waiting, answered (the rows or «nothing»), or failed.
  const [search, setSearch] = useState<"idle" | "searching" | "done" | "failed">("idle");
  const [error, setError] = useState("");
  useEffect(() => {
    if (!query.trim()) { setFound([]); setSearch("idle"); return; }
    let live = true;
    setSearch("searching");
    const timer = window.setTimeout(() => {
      purchasingItemsApi.list({ q: query, category: "", hasPrice: false, page: 1 })
        .then((next) => { if (live) { setFound(next.items); setSearch("done"); } })
        .catch(() => { if (live) { setFound([]); setSearch("failed"); } });
    }, 200);
    return () => { live = false; window.clearTimeout(timer); };
  }, [query]);
  async function run(action: () => Promise<unknown>) {
    setError("");
    try {
      await action();
      onChanged();
      onClose();
    } catch (reason) {
      setError(dialogError(reason, "Не удалось сохранить связь"));
    }
  }
  return <LotDialog title="Позиция номенклатуры" lot={lot} onClose={onClose}>
    <p className="muted">{brief ? `Сейчас: ${brief.name} (${VIA_LABELS[brief.via]})` : "Позиция не назначена."}</p>
    <input aria-label="Найти позицию номенклатуры" placeholder="Название, артикул" value={query} onChange={(event) => setQuery(event.target.value)} />
    <p className="page-sub" role="status">
      {search === "searching" ? "Ищем…"
        : search === "failed" ? "Поиск не выполнен — повторите."
        : search === "done" && !found.length ? `Ничего не найдено по «${query.trim()}» — проверьте название или артикул.`
        : ""}
    </p>
    {found.map((row) => <div key={row.id} className="move-lot">
      <strong>{row.name}</strong>
      <span>{row.part_number ?? "без артикула"} · {row.unit}</span>
      <button type="button" className="secondary small" onClick={() => void run(() => purchasingItemsApi.linkLot(lot.id, row.id))}>Связать</button>
    </div>)}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {brief && brief.via !== "chain" && <div className="move-actions">
      <button type="button" className="link-button danger-text" onClick={() => void run(() => purchasingItemsApi.unlinkLot(lot.id))}>Снять связь</button>
    </div>}
  </LotDialog>;
}

function dialogError(reason: unknown, fallback: string) {
  return reason instanceof Error ? reason.message : fallback;
}

/** «2026-12-09» of a moment, by the viewer's calendar (the value of a date input). */
function localDay(moment: Date) {
  return moment.toLocaleDateString("sv-SE");
}

/** «2026-12-09» → «09.12.2026». */
function formatDayText(day: string) {
  return day.split("-").reverse().join(".");
}

/** The rows of the stock journal that belong to this lot (its ГРН and package), newest first. */
function lotJournalRows(journal: WarehouseJournal | null, lot: WarehouseLot) {
  return (journal?.rows ?? []).filter((row) => {
    const [grn, pkg = ""] = row.lot.split(" / ");
    return grn.trim().toUpperCase() === lot.grn.toUpperCase() && (!pkg || !lot.package || pkg.trim() === lot.package);
  });
}

/** The day the lot came to the stock — its oldest journal row; "" when unknown (journal unreadable or cut short).
 *  The lot payload carries no receipt date, so the write-off window reads the lot's history once. */
function useReceiptDay(lot: WarehouseLot) {
  const [day, setDay] = useState("");
  useEffect(() => {
    let live = true;
    warehouseApi.journal(lot.grn).then((journal) => {
      if (!live || journal?.truncated) return;
      const rows = lotJournalRows(journal, lot);
      const first = rows.length ? parseServerTime(rows[rows.length - 1].occurred_at) : null;
      if (first) setDay(localDay(first));
    }, () => undefined);
    return () => { live = false; };
  }, [lot.id]);
  return day;
}

function WriteoffDialog({ lot, disabled, mutate, onClose }: {
  lot: WarehouseLot;
  disabled: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  onClose: () => void;
}) {
  const projects = useProjectChoices();
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState(WRITEOFF_REASONS[0]);
  const [purpose, setPurpose] = useState("");
  const today = localDay(new Date());
  const [date, setDate] = useState(today);
  const received = useReceiptDay(lot);
  const [error, setError] = useState("");
  const fixedDestination = DISPOSAL_DESTINATIONS[reason];

  function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    const typed = stockQuantity(quantity);
    if ("error" in typed) { setError(typed.error); return; }
    // The window does not let the date run past today or before the lot came; the server checks the same and its
    // refusal (422) is shown as it is.
    if (date && date > today) { setError("Дата списания — не позже сегодняшней."); return; }
    if (date && received && date < received) { setError(`Дата списания — не раньше прихода партии ${formatDayText(received)}.`); return; }
    mutate(lot.id, () => warehouseApi.writeOff(lot.id, lot.version, typed.text, fixedDestination ? "" : purpose.trim(), reason, date || undefined))
      .then(onClose, (reason) => setError(operationError(reason, "Списание не выполнено")));
  }

  return <LotDialog title="Списать" lot={lot} dirty={Boolean(quantity.trim() || purpose.trim())} onClose={onClose}>
    <form className="dialog-form" aria-label="Списание" onSubmit={submit}>
      <div className="move-grid two">
        <label>Количество, {lot.unit || "шт"}<input aria-label="Количество" inputMode="decimal" autoComplete="off" required autoFocus placeholder={`остаток ${lot.balance}`} value={quantity} onChange={(event) => { setError(""); setQuantity(event.target.value); }} /></label>
        <label>Основание<select aria-label="Основание" value={reason} onChange={(event) => setReason(event.target.value)}>{WRITEOFF_REASONS.map((item) => <option key={item}>{item}</option>)}</select></label>
        {fixedDestination ? <label>Назначение<input aria-label="Назначение списания" readOnly value={fixedDestination} title="Назначение задаёт основание: списание не является выдачей" /></label> : <label>Назначение<SuggestInput aria-label="Назначение списания" options={projects} placeholder="проект или фамилия" required pattern=".*\S.*" title="Номер проекта или фамилия ответственного" value={purpose} onChange={setPurpose} /></label>}
        <label>Дата<input aria-label="Дата списания" type="date" max={today} min={received || undefined} value={date} onChange={(event) => { setError(""); setDate(event.target.value); }} /></label>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions">
        <button type="button" className="secondary" onClick={onClose}>Отмена</button>
        <button className="primary" disabled={disabled}>Списать</button>
      </div>
    </form>
  </LotDialog>;
}

function ReturnDialog({ lot, disabled, mutate, onClose }: {
  lot: WarehouseLot;
  disabled: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  onClose: () => void;
}) {
  const projects = useProjectChoices();
  const [destinations, setDestinations] = useState<WarehouseDestination[]>([]);
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState(RETURN_REASONS[0]);
  const [source, setSource] = useState("");

  // «Откуда» offers where this very lot went; one destination is taken at once. No history (a lot imported
  // from SUPPLYMAP) → the field stays free text over the project list.
  useEffect(() => {
    let cancelled = false;
    warehouseApi.issuedTo(lot.id).then((result) => {
      const list = Array.isArray(result?.destinations) ? result.destinations : [];
      if (cancelled) return;
      setDestinations(list);
      if (list.length === 1) setSource((current) => current || list[0].name);
    }, () => undefined);
    return () => { cancelled = true; };
  }, [lot.id]);
  const chosen = destinations.find((item) => item.name.trim().toLocaleLowerCase("ru") === source.trim().toLocaleLowerCase("ru"));
  const limit = chosen ? String(Math.min(Number(chosen.outstanding), Number(lot.written_off))) : lot.written_off;
  const sourceOptions = [...destinations.map((item) => item.name), ...projects.filter((name) => !destinations.some((item) => item.name.toLocaleLowerCase("ru") === name.toLocaleLowerCase("ru")))];
  const [error, setError] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    const typed = stockQuantity(quantity);
    if ("error" in typed) { setError(typed.error); return; }
    if (typed.value > Number(limit)) { setError(`Вернуть можно не больше ${formatNumber(limit, { digits: 6 })} ${lot.unit || "шт"}.`); return; }
    mutate(lot.id, () => warehouseApi.returnWriteOff(lot.id, lot.version, typed.text, source.trim(), reason))
      .then(onClose, (reason) => setError(operationError(reason, "Возврат не выполнен")));
  }

  return <LotDialog title="Вернуть на склад" lot={lot} dirty={Boolean(quantity.trim())} onClose={onClose}>
    <form className="dialog-form" aria-label="Возврат на склад" onSubmit={submit}>
      <div className="move-grid two">
        <label>Вернуть, {lot.unit || "кол-во"}<input aria-label="Количество возврата" inputMode="decimal" autoComplete="off" required autoFocus placeholder={`не больше ${formatNumber(limit, { digits: 6 })}`} title={chosen ? `Ушло на ${chosen.name}: ${limit} ${lot.unit}` : `Списано ${lot.written_off} ${lot.unit}`} value={quantity} onChange={(event) => { setError(""); setQuantity(event.target.value); }} /></label>
        <label>Основание<select aria-label="Основание возврата" value={reason} onChange={(event) => setReason(event.target.value)}>{RETURN_REASONS.map((item) => <option key={item}>{item}</option>)}</select></label>
        <label>Откуда<SuggestInput aria-label="Откуда возврат" options={sourceOptions} placeholder="проект или фамилия" required pattern=".*\S.*" value={source} onChange={setSource} /></label>
      </div>
      {destinations.length > 0 && <div className="return-from" role="group" aria-label="Куда выдавали">
        {destinations.map((item) => <button type="button" key={item.name} className={`secondary small${item === chosen ? " on" : ""}`} aria-pressed={item === chosen} onClick={() => setSource(item.name)}>{item.name} · осталось {item.outstanding} {item.unit || lot.unit}</button>)}
      </div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions">
        <button type="button" className="secondary" onClick={onClose}>Отмена</button>
        <button className="primary" disabled={disabled}>Вернуть</button>
      </div>
    </form>
  </LotDialog>;
}

/** «Документы» of a lot, read-only: the supplier, the УПД, invoice and payment document of its delivery, the names they
 *  give it, the stored УПД. Nothing known — nothing shown (old lots entered before «Поставка»). */
function LotDocuments({ lot }: { lot: WarehouseLot }) {
  const supplier = lot.receipt?.supplier?.trim();
  const rows = [...(supplier ? [{ label: "Поставщик", value: supplier, href: undefined }] : []), ...lotDocuments(lot)];
  if (!rows.length) return null;
  return <section className="lot-docs" aria-label="Документы">
    <h3>Документы</h3>
    <dl>{rows.map((row) => <Fragment key={row.label}>
      <dt>{row.label}</dt>
      <dd>{row.href ? <a href={row.href} target="_blank" rel="noreferrer">{row.value}</a> : row.value}</dd>
    </Fragment>)}</dl>
  </section>;
}

/** «История» of the lot inside its window (SUPPLYMAP openStock05Log(grn)): the stock journal of this ГРН and package,
 *  newest first. Read once per opened window. */
function LotHistory({ lot }: { lot: WarehouseLot }) {
  const [journal, setJournal] = useState<WarehouseJournal | null>(null);
  const [error, setError] = useState("");
  // prints made before every print was journaled: from the print queue, this lot only (no record — no row otherwise)
  const [queued, setQueued] = useState<WarehouseJournal["rows"]>([]);
  useEffect(() => {
    let live = true;
    warehouseApi.journal(lot.grn).then(
      (loaded) => { if (live) setJournal(loaded); },
      (reason) => { if (live) setError(dialogError(reason, "Не удалось загрузить историю")); },
    );
    labelsApi.lotHistory(lot.id).then((answer) => { if (live) setQueued(Array.isArray(answer?.rows) ? answer.rows : []); }, () => undefined);
    return () => { live = false; };
  }, [lot.grn, lot.id, lot.version]);
  const rows = [...lotJournalRows(journal, lot), ...queued].sort((a, b) => (parseServerTime(b.occurred_at)?.getTime() ?? 0) - (parseServerTime(a.occurred_at)?.getTime() ?? 0));
  return <section className="lot-window-history" aria-label="История партии">
    <h3>История</h3>
    {error ? <p className="error-banner" role="alert">{error}</p>
      : !journal ? <p className="empty">Загрузка…</p>
      : !rows.length ? <p className="empty">По этой партии записей нет.</p>
      : <div className="table-wrap"><table className="grid compact">
        <thead><tr><th>Когда</th><th>Что</th><th>Подробно</th><th>Склад</th><th>Кто</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}>
          <td className="lot-window-when">{parseServerTime(row.occurred_at)?.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).replace(",", "") ?? row.occurred_at}</td>
          <td>{row.kind}</td><td className="text">{row.event}</td><td>{row.warehouse}</td><td>{row.who}</td>
        </tr>)}</tbody>
      </table></div>}
  </section>;
}

type EditField = Exclude<keyof WarehouseRowEdit, "inbound" | "written_off" | "reserved" | "expiry_required">;

/** «Правка партии»: every field of the row once, in the order the storekeeper reads a lot. `span` — grid columns of four. */
const EDIT_GROUPS: Array<{ title: string; fields: Array<{ field: EditField; label: string; span?: 2 | 3 | 4; required?: boolean }> }> = [
  { title: "Позиция и хранение", fields: [
    { field: "article", label: "Артикул номенклатуры", required: true }, { field: "name", label: "Наименование", span: 3 },
    { field: "item_type", label: "Тип" }, { field: "unit", label: "Ед. изм.", required: true },
    { field: "series", label: "Партия поставщика" }, { field: "manufacturer", label: "Производитель" },
    { field: "maker_article", label: "Артикул производителя" }, { field: "supplier_article", label: "Артикул поставщика" },
    { field: "purpose", label: "Назначение", required: true }, { field: "storage_location", label: "Место хранения" },
  ] },
  { title: "Паспорт", fields: [
    { field: "unit_mass_g", label: "Масса 1 шт, г" }, { field: "expiry_date", label: "Срок годности" },
    { field: "certificate", label: "Сертификат", span: 2 },
    { field: "description", label: "Описание", span: 2 }, { field: "storage_conditions", label: "Условия хранения", span: 2 },
    { field: "datasheet", label: "Техническое описание", span: 4 },
  ] },
];
const EDIT_FIELDS = EDIT_GROUPS.flatMap((group) => group.fields);

function editValues(lot: WarehouseLot): Record<EditField, string> {
  // The mass is shown with a Russian comma, as it is typed («2,75»); a coded purpose in full words, as the lot window shows it.
  return Object.fromEntries(EDIT_FIELDS.map(({ field }) => [field,
    field === "unit_mass_g" ? String(lot[field] ?? "").replace(".", ",")
    : field === "purpose" ? purposeLabel(lot.purpose)
    : String(lot[field] ?? "")])) as Record<EditField, string>;
}

/** The field a server refusal is about: a 422 names it, the domain's words name the rest; null — a refusal of the whole form. */
export function refusedField(reason: unknown): EditField | null {
  const detail = (reason as { detail?: unknown } | null)?.detail;
  if (Array.isArray(detail)) {
    const named = detail.map((item) => (item as { loc?: unknown[] })?.loc?.[1]).find((key) => EDIT_FIELDS.some(({ field }) => field === key));
    if (named) return named as EditField;
  }
  const text = reason instanceof Error ? reason.message : String(reason ?? "");
  const words: Array<[RegExp, EditField]> = [
    [/^Артикул обязателен/, "article"], [/Назначение/, "purpose"], [/Единица/, "unit"], [/^Тип «/, "item_type"],
    // Whole words only: «вместо» is not «место».
    [/Масс[аы]/, "unit_mass_g"], [/Срок годности/, "expiry_date"], [/(?:^|[^а-яё])[Мм]ест[оа](?![а-яё])/, "storage_location"],
  ];
  return words.find(([pattern]) => pattern.test(text))?.[1] ?? null;
}

/** «Правка…» of a lot: one form, one save. The lot is read when the window opens; the save sends that version, so a lot
 *  changed meanwhile is refused by the server («Партия изменилась…»), never overwritten. Quantities are not here: they move
 *  by operations only. The place typed here corrects the record as it is; a lot carried to another shelf goes through
 *  «Переместить…» (its own history line). */
export function LotEditWindow({ lot, disabled, mutate, typeChoices = [], onClose, onSaved }: {
  lot: WarehouseLot;
  disabled: boolean;
  mutate: Mutate;
  typeChoices?: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  // The row the form edits: the lot as read when the form opened, or as read again after someone else changed it.
  const [base, setBase] = useState(lot);
  const initial = editValues(base);
  const [values, setValues] = useState(initial);
  const [expiryRequired, setExpiryRequired] = useState(Boolean(base.expiry_required));
  const [errors, setErrors] = useState<Partial<Record<EditField, string>>>({});
  const [refusal, setRefusal] = useState("");
  const [behind, setBehind] = useState<string[] | null>(null);
  // Fields both the person and someone else changed: the colleague's value. Saving the person's own value over it takes
  // its own button («Сохранить поверх чужих правок»), so an overwrite is never a click on the usual «Сохранить».
  const [conflicts, setConflicts] = useState<Partial<Record<EditField, string>>>({});
  const note = useRef<HTMLDivElement>(null);
  const [saving, setSaving] = useState(false);
  const typed = useRef({ values, expiryRequired, base });
  typed.current = { values, expiryRequired, base };
  // A newer version of the lot (the page read it again after a refusal, or after an operation): the untouched fields take
  // the new values, the typed ones stay, and the form says what changed. The next save sends the new version.
  useEffect(() => {
    if (lot.id !== base.id || lot.version <= base.version) return;
    const was = editValues(base);
    const now = editValues(lot);
    const lines: string[] = [];
    const next = { ...typed.current.values };
    const clash: Partial<Record<EditField, string>> = {};
    for (const { field, label } of EDIT_FIELDS) {
      if (was[field] === now[field]) continue;
      const mine = typed.current.values[field];
      const kept = mine !== was[field];
      const both = kept && mine.trim() !== now[field].trim();
      if (both) clash[field] = now[field];
      lines.push(`${label}: «${was[field] || "—"}» → «${now[field] || "—"}»${both ? " — вы тоже правили это поле, решите ниже" : ""}`);
      if (!kept) next[field] = now[field];
    }
    if (Boolean(base.expiry_required) !== Boolean(lot.expiry_required)) {
      lines.push(`Срок годности обязателен: ${lot.expiry_required ? "да" : "нет"}`);
      if (typed.current.expiryRequired === Boolean(base.expiry_required)) setExpiryRequired(Boolean(lot.expiry_required));
    }
    setValues(next);
    setBase(lot);
    setBehind(lines);
    setConflicts(clash);
    setRefusal("");
  }, [lot]);
  // Fields where the person's value still stands over the colleague's.
  const open = (Object.entries(conflicts) as Array<[EditField, string]>).filter(([field, theirs]) => values[field].trim() !== theirs.trim());
  // A clash is shown where the person looks: the note is scrolled into view and takes the focus.
  useEffect(() => {
    if (!behind || !Object.keys(conflicts).length) return;
    note.current?.scrollIntoView?.({ block: "nearest" });
    note.current?.focus();
  }, [behind, conflicts]);
  const projects = useProjectChoices();
  const changed = changedValues(values, initial) as Partial<Record<EditField, string>>;
  const count = Object.keys(changed).length + (expiryRequired !== Boolean(base.expiry_required) ? 1 : 0);
  const scope = `lot-edit:${base.id}`;
  useUnsavedGuard(count > 0 && !saving, "Правка партии", scope);
  const [leave, askWindow] = useLeaveAsk();
  const close = () => { if (!saving) leave(onClose, scope); };

  function set(field: EditField, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
    setErrors((current) => ({ ...current, [field]: undefined }));
    setRefusal("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!count || saving) return;
    const found: Partial<Record<EditField, string>> = {};
    const changes: WarehouseRowEdit = {};
    for (const [field, raw] of Object.entries(changed) as Array<[EditField, string]>) changes[field] = field === "purpose" ? purposeCode(raw) : raw.trim();
    for (const { field, label, required } of EDIT_FIELDS) if (required && field in changes && !changes[field]) found[field] = `${label} — обязательное поле.`;
    // The mass is a number like every number of the ERP: «2,75» and «2.75» are the same; anything else is refused here.
    if (changes.unit_mass_g) {
      const mass = parseDecimal(changes.unit_mass_g);
      if (mass === null || mass < 0) found.unit_mass_g = "Масса 1 шт — число, например 2,75.";
      else changes.unit_mass_g = changes.unit_mass_g.replace(/[\s\u00a0\u202f]/g, "").replace(",", ".");
    }
    if (Object.keys(found).length) { setErrors(found); return; }
    if (expiryRequired !== Boolean(base.expiry_required)) changes.expiry_required = expiryRequired;
    const sent = base.version;
    setSaving(true);
    setBehind(null);
    try {
      await mutate(base.id, () => warehouseApi.editRow(base.id, sent, changes));
      setSaving(false);
      onSaved();
    } catch (reason) {
      setSaving(false);
      const text = dialogError(reason, "Правка не сохранена");
      // A lot changed by someone else: the page reads it again; the form keeps what was typed and, when the new row comes,
      // lists what changed (the effect above).
      const stale = (reason as { status?: number } | null)?.status === 409;
      const field = stale ? null : refusedField(reason);
      if (field) setErrors({ [field]: text });
      // Already read again (the page re-reads before it answers): the note of what changed says it all.
      else if (!stale || typed.current.base.version === sent) setRefusal(stale ? `${text}. Читаем партию заново…` : text);
    }
  }

  const fieldErrors = Object.values(errors).filter(Boolean).length;
  return <>
    <PageWindow label={`Правка партии ${base.grn}`} size="l" close={close}>
      <form className="panel lot-window lot-edit" aria-label="Правка партии" noValidate onSubmit={(event) => void submit(event)}>
        <header className="lot-window-head">
          <div className="lot-window-title">
            <h2>Правка партии <span className="lot-window-grn">{base.grn}{base.package ? ` / ${base.package}` : ""}</span></h2>
            <p className="lot-window-sub">{lotLine(base)}</p>
          </div>
          <button type="button" className="lot-window-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button>
        </header>
        {(refusal || fieldErrors > 0) && <p className="error-banner" role="alert">
          {refusal ? `Не сохранено: ${refusal}` : `Не сохранено: исправьте ${countLabel(fieldErrors, ["поле", "поля", "полей"])}.`}
        </p>}
        {behind && <div ref={note} tabIndex={-1} className="warning-inline lot-edit-behind" role={open.length ? "alert" : "status"} aria-label="Что изменилось">
          <p>{behind.length ? "Не сохранено: партию изменили, пока шла правка —" : "Не сохранено: партию изменили, пока шла правка (движение по складу); поля правки те же."}</p>
          {behind.length > 0 && <ul>{behind.map((line) => <li key={line}>{line}</li>)}</ul>}
          <p>{open.length
            ? `Ваши правки остались в форме. В ${countLabel(open.length, ["поле", "полях", "полях"])} ваше значение стоит поверх значения коллеги — выберите под полем или сохраните поверх.`
            : "Ваши правки остались в форме — проверьте и сохраните."}</p>
        </div>}
        {EDIT_GROUPS.map((group) => <section key={group.title} className="lot-edit-group" aria-label={group.title}>
          <h3>{group.title}</h3>
          {group.fields.map(({ field, label, span, required }) => {
            const id = `lot-edit-${field}`;
            const error = errors[field];
            const theirs = open.some(([key]) => key === field) ? conflicts[field] : undefined;
            const common = {
              id, "aria-invalid": error ? true : undefined,
              "aria-describedby": [error ? `${id}-error` : "", theirs !== undefined ? `${id}-conflict` : ""].filter(Boolean).join(" ") || undefined,
              value: values[field], required,
            };
            return <div key={field} className={`lot-edit-field${span ? ` span-${span}` : ""}${error ? " invalid" : ""}${theirs !== undefined ? " conflict" : ""}`}>
              <label htmlFor={id}>{label}{required ? " *" : ""}</label>
              {field === "item_type" ? <SuggestInput {...common} options={typeChoices} onChange={(value) => set(field, value)} />
                : field === "purpose" ? <SuggestInput {...common} options={["Склад", ...PURPOSE_LABELS, ...projects]} onChange={(value) => set(field, value)} />
                : <input {...common} type={field === "expiry_date" ? "date" : "text"} inputMode={field === "unit_mass_g" ? "decimal" : undefined}
                  autoComplete="off" title={field === "storage_location" ? "Исправить запись: любой текст (12C7, 12C7B, A-01…), пусто — без места. Переложили партию — «Переместить…»" : undefined}
                  placeholder={field === "storage_location" ? "без места" : undefined}
                  onChange={(event) => set(field, event.target.value)} />}
              {field === "expiry_date" && <label className="lot-edit-check"><input type="checkbox" checked={expiryRequired}
                onChange={(event) => { setRefusal(""); setExpiryRequired(event.target.checked); }} />обязателен</label>}
              {error && <small id={`${id}-error`} className="lot-edit-error" role="alert">{error}</small>}
              {theirs !== undefined && <small id={`${id}-conflict`} className="lot-edit-conflict">
                у коллеги: «{theirs || "—"}» · у вас: «{values[field] || "—"}»
                <button type="button" className="link-button" onClick={() => set(field, theirs)}>взять значение коллеги</button>
              </small>}
            </div>;
          })}
        </section>)}
        <footer className="lot-window-foot">
          <span className="lot-window-foot-note">{count ? "" : "Изменений нет"}</span>
          <button type="button" className="secondary" disabled={saving} onClick={close}>Отмена</button>
          <button className="primary" disabled={disabled || saving || !count}>{saving ? "Сохраняем…"
            : open.length ? `Сохранить поверх чужих правок (${open.length})`
            : count ? `Сохранить ${countLabel(count, ["правку", "правки", "правок"])}` : "Сохранить"}</button>
        </footer>
      </form>
    </PageWindow>
    {askWindow}
  </>;
}

type LotAction = "" | "writeoff" | "return" | "edit" | "item" | "link" | "label" | "finished";

/** The lot window: one lot, its facts, documents and history; the actions at the bottom. */
export function LotWindow({ lot, busy, disabled, mutate, onMove, history, readOnly, canLink, canFinish, typeChoices, close }: {
  lot: WarehouseLot;
  busy: boolean;
  disabled: boolean;
  mutate: Mutate;
  /** «Переместить…»: the page's move window, preset with this lot (the lot window steps aside meanwhile). */
  onMove: (lot: WarehouseLot) => void;
  history: boolean;
  readOnly: boolean;
  /** «Справочник» на правку: «В базу данных…». */
  canLink: boolean;
  /** «Отгрузка — склад» на правку: «В готовую продукцию…» (перевод создаёт акт приёмки ГП). */
  canFinish: boolean;
  typeChoices?: string[];
  close: () => void;
}) {
  const purposeText = usePurposeLabel();
  const [action, setAction] = useState<LotAction>("");
  const [undo, setUndo] = useState(false);
  const [undone, setUndone] = useState("");
  const itemsCtx = useContext(LotItems);
  const brief = itemsCtx.items[lot.id];
  const writtenOff = Number(lot.written_off) > 0;
  const reserved = Number(lot.reserved) > 0;
  const back = () => setAction("");
  const refresh = () => { void mutate(lot.id, async () => undefined); };
  // Back from an action, the focus goes to the button that opened it, so a keyboard operator goes on from there.
  const foot = useRef<HTMLElement>(null);
  const returnTo = useRef<LotAction>("");
  const run = (next: LotAction) => { returnTo.current = next; setAction(next); };
  useEffect(() => {
    if (action || !returnTo.current) return;
    const target = foot.current?.querySelector<HTMLButtonElement>(`[data-action="${returnTo.current}"]:not(:disabled)`);
    returnTo.current = "";
    target?.focus();
  }, [action]);

  // An action takes the lot window's place and hands it back when closed.
  if (!readOnly && action === "writeoff") return <WriteoffDialog lot={lot} disabled={disabled} mutate={mutate} onClose={back} />;
  if (!readOnly && action === "return" && writtenOff) return <ReturnDialog lot={lot} disabled={disabled} mutate={mutate} onClose={back} />;
  if (!readOnly && action === "edit") return <LotEditWindow lot={lot} disabled={disabled} mutate={mutate} typeChoices={typeChoices} onClose={back} onSaved={back} />;
  if (!readOnly && action === "item") return <LotItemDialog lot={lot} brief={brief} onClose={back} onChanged={itemsCtx.reload} />;
  if (canLink && action === "link") return <StockLinkDialog lot={lot} onClose={back} />;
  if (!readOnly && action === "label") return <LotDialog title="Этикетка" lot={lot} onClose={back}><LotLabel key={lot.version} lotId={lot.id} grn={lot.grn} /></LotDialog>;
  if (!readOnly && canFinish && action === "finished") return <MisreceiptToFinishedWindow lotId={lot.id} close={back} onChanged={refresh} />;

  // «В базу данных…» is the reference editor's: it stays for a person who only reads the stock.
  const more = [
    ...(!readOnly && writtenOff ? [{ label: "Вернуть на склад…", disabled, run: () => setAction("return") }] : []),
    ...(!readOnly ? [{ label: "Позиция номенклатуры…", disabled, run: () => setAction("item") }] : []),
    ...(canLink ? [{ label: "В базу данных…", run: () => setAction("link") }] : []),
    ...(!readOnly && canFinish ? [{ label: "В готовую продукцию…", disabled, run: () => setAction("finished") }] : []),
    ...(!readOnly ? [{ label: "Отменить последнее…", disabled, run: () => { setUndone(""); setUndo(true); } }] : []),
  ];
  // The three articles of a lot (owner 28.10): the maker's and the seller's stand here too — their table columns may be off.
  const makerArticle = lot.maker_article?.trim() && lot.maker_article.trim().toLocaleLowerCase("ru") !== lot.article.trim().toLocaleLowerCase("ru") ? lot.maker_article.trim() : "";
  const sub = [lot.article, makerArticle ? `арт. производителя ${makerArticle}` : "", lot.supplier_article?.trim() ? `арт. поставщика ${lot.supplier_article.trim()}` : "",
    lot.item_type, lot.series ? `партия поставщика ${lot.series}` : "", lot.manufacturer ? `производитель ${lot.manufacturer}` : ""]
    .filter(Boolean).join(" · ");
  const empty = !(Number(lot.balance) > 0);
  const unit = lot.unit ? ` ${lot.unit}` : "";
  const passport = passportLine(lot);
  return <PageWindow label={`Партия ${lot.grn}`} size="table" close={close} dismissable>
    <article className={busy ? "panel lot-window busy" : "panel lot-window"} aria-label={`Партия ${lot.grn}`}>
      <header className="lot-window-head">
        <div className="lot-window-title">
          <h2><span className="lot-window-grn">{lot.grn}{lot.package ? ` / ${lot.package}` : ""}</span> · {lot.name || lot.article || "—"}</h2>
          {sub && <p className="lot-window-sub">{sub}</p>}
        </div>
        {/* Its own state (an open «Решение ОТК» window, «сохранено») starts over with every new state of the lot. */}
        <div className="lot-window-quality"><LotQuality key={`${lot.version}:${lot.quality_version ?? ""}`} lot={lot} onChanged={refresh} /></div>
        <button type="button" className="lot-window-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button>
      </header>
      <dl className="lot-window-facts">
        <div><dt>Свободно</dt><dd className="big">{lot.available}{unit}</dd></div>
        <div><dt>Остаток</dt><dd>{lot.balance}{unit}</dd></div>
        <div><dt>Резерв</dt><dd className={reserved ? undefined : "dim"} title={reserved ? lot.reserve_note || undefined : undefined}>{reserved ? `${lot.reserved}${unit}` : "—"}</dd></div>
        <div><dt>Место</dt><dd className="big">{lot.storage_location || "без места"}</dd></div>
        <div><dt>Склад</dt><dd>{lot.warehouse}</dd></div>
        <div><dt>Принято</dt><dd className={lot.received_on ? undefined : "dim"} title={lot.received_on ? undefined : lot.received_legacy ? "принято до переноса в ERP" : undefined}>{lot.received_on ? shortDate(lot.received_on) : "—"}</dd></div>
        <div><dt>Назначение</dt><dd>{purposeText(lot.purpose) || "—"}</dd></div>
      </dl>
      {empty && <p className="warning-inline" role="status">Партия списана целиком — остатка нет.</p>}
      {undone && <p className="success-banner" role="status">{undone}</p>}
      {(writtenOff || (reserved && lot.reserve_note) || brief) && <p className="lot-window-notes">
        {writtenOff && <span>Списано {lot.written_off}{unit}</span>}
        {reserved && lot.reserve_note && <span title={lot.reserve_note}>{lot.reserve_note.replace(/^резерв: /, "Резерв: ")}</span>}
        {brief && <span className="lot-item-chip" title={`Связь: ${VIA_LABELS[brief.via]}`}>Позиция номенклатуры: {brief.name}</span>}
      </p>}
      {passport && <p className="lot-window-notes" aria-label="Паспорт партии">{passport}</p>}
      <LotDocuments lot={lot} />
      {undo && !readOnly && <div className="lot-window-undo">
        {/* Done, the line folds away and says what was taken back: a second click must not undo the movement before it. */}
        <UndoLast eager lot={lot} disabled={disabled} mutate={mutate} onUndone={(_, label) => { setUndo(false); setUndone(label ? `Отменено: ${label}` : "Отменено"); }} />
        <button type="button" className="link-button" onClick={() => setUndo(false)}>Скрыть</button>
      </div>}
      {history && <LotHistory lot={lot} />}
      {(!readOnly || more.length > 0) && <footer className="lot-window-foot" ref={foot}>
        <MoreMenu items={more} />
        <span className="lot-window-foot-note" role="status">{busy ? "Сохраняем…" : ""}</span>
        {!readOnly && <>
          <button type="button" className="secondary" data-action="label" title="Предпросмотр и печать этикетки ГРН" onClick={() => run("label")}>Этикетка…</button>
          <button type="button" className="secondary" data-action="edit" disabled={disabled} onClick={() => run("edit")}>Правка…</button>
          <button type="button" className="secondary" disabled={disabled} onClick={() => onMove(lot)}>Переместить…</button>
          <button type="button" className="primary" data-action="writeoff" disabled={disabled || empty} title={empty ? "Остатка нет" : "Снять количество с партии"} onClick={() => run("writeoff")}>Списать…</button>
        </>}
      </footer>}
    </article>
  </PageWindow>;
}
