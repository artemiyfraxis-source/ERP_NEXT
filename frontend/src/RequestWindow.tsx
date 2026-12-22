/* RQ-10 (walk 21.12.2026): the window of one request, opened from a row of «Заявки» / «Мои заявки».
   While the request is «Новый» (nobody in purchasing has it) its initiator — or whoever has «Заявки» on edit — fixes it
   («Сохранить», against the version the window was opened on) or withdraws it («Отозвать заявку» → «Отменено»).
   НАЗНАЧЕНИЕ and № ПРОЕКТА gave the request its number and stay; a wrong project is withdrawn and filed anew.
   Once handed over, the window only shows the request and its purchase. */
import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, failureText, type RequestSchema } from "./api";
import { EMPTY, formatDay, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import { projectLabel } from "./internalProjects";
import { projectFromDesignation } from "./projectNumber";
import { pointLabel } from "./requestFormV2Logic";
import {
  plainNumber, requestPriority, requestStates, requestsListApi, type RequestEditPayload, type RequestListRow,
} from "./requestsApi";

/** «1.500000» → «1,5»; «0.000001» stays visible (six decimals, as the request stores). */
export function quantityText(value: string | null | undefined): string {
  return formatNumber(value ?? "", { digits: 6 });
}

/** Roubles: «57» → «57,00». */
function money(value: string | null | undefined): string {
  return value ? `${formatNumber(value, { digits: 2, minDigits: 2 })} ₽` : EMPTY;
}

interface Form {
  name: string;
  item_type: string;
  design_article: string;
  quantity: string;
  unit: string;
  delivery_point: string;
  procurement_deadline: string;
  planned_date: string;
  category: string;
  quality_document: string;
  price: string;
  price_with_vat: string;
  link: string;
  comment: string;
}

const comma = (value: string | null | undefined) => String(value ?? "").replace(".", ",");

function formOf(row: RequestListRow): Form {
  return {
    name: row.name ?? "",
    item_type: row.item_type ?? "",
    design_article: row.design_article ?? "",
    quantity: comma(row.quantity),
    unit: row.unit ?? "",
    delivery_point: row.delivery_point ?? "",
    procurement_deadline: (row.procurement_deadline ?? "").slice(0, 10),
    planned_date: (row.planned_date ?? "").slice(0, 10),
    category: row.category ?? "",
    quality_document: row.quality_document ?? "",
    price: comma(row.price),
    price_with_vat: comma(row.price_with_vat),
    link: row.link ?? "",
    comment: row.comment ?? "",
  };
}

const blank = (value: string) => (value.trim() ? value.trim() : null);

function payloadOf(form: Form, version: number): RequestEditPayload {
  return {
    version,
    name: form.name.trim(),
    item_type: blank(form.item_type),
    design_article: blank(form.design_article),
    quantity: plainNumber(form.quantity),
    unit: form.unit,
    delivery_point: form.delivery_point,
    procurement_deadline: form.procurement_deadline,
    planned_date: form.planned_date,
    category: blank(form.category),
    quality_document: blank(form.quality_document),
    price: blank(plainNumber(form.price)),
    price_with_vat: blank(plainNumber(form.price_with_vat)),
    link: blank(form.link),
    comment: blank(form.comment),
  };
}

/** What the window refuses before asking the server (the server checks everything again). */
function formProblem(form: Form): string {
  if (!form.name.trim()) return "Укажите наименование";
  const quantity = Number(plainNumber(form.quantity));
  if (!form.quantity.trim() || !Number.isFinite(quantity) || quantity <= 0) return "Кол-во — число больше нуля, например 15 или 1,5";
  for (const [label, value] of [["Цена", form.price], ["Цена с НДС", form.price_with_vat]] as const) {
    const number = Number(plainNumber(value));
    if (value.trim() && (!Number.isFinite(number) || number < 0)) return `${label} — неотрицательное число`;
  }
  if (!form.procurement_deadline || !form.planned_date) return "Укажите срок закупки и плановую дату";
  if (form.planned_date < form.procurement_deadline) return "Плановая дата не может быть раньше срока закупки";
  return "";
}

export interface RequestWindowProps {
  row: RequestListRow;
  schema: RequestSchema | null;
  /** The person may fix or withdraw this request (own one, or «Заявки» on edit); the server checks it again. */
  canChange: boolean;
  close: () => void;
  /** The stored request after «Сохранить» / «Отозвать»; `message` — what to say on the page. */
  onChanged: (row: RequestListRow, message: string) => void;
  /** «В закупку» for a request not handed over yet — the row's command with the row's rights; absent — no button. */
  onHandoff?: (row: RequestListRow) => Promise<void>;
}

/** Fields the stored request would fail on (an old request from before the 0268 checks, or what was just typed). */
function fieldProblems(form: Form): Partial<Record<keyof Form, string>> {
  const problems: Partial<Record<keyof Form, string>> = {};
  if (form.procurement_deadline && form.planned_date && form.planned_date < form.procurement_deadline) {
    problems.planned_date = `Раньше срока закупки — поставьте ${formatDay(form.procurement_deadline)} или позже`;
  }
  for (const key of ["price", "price_with_vat"] as const) {
    const number = Number(plainNumber(form[key]));
    if (form[key].trim() && Number.isFinite(number) && number < 0) problems[key] = "Цена не может быть отрицательной";
  }
  return problems;
}

const FIELD_NAMES: Record<keyof Form, string> = {
  name: "наименование", item_type: "тип", design_article: "артикул КД", quantity: "кол-во", unit: "ед. изм.",
  delivery_point: "склад", procurement_deadline: "срок закупки", planned_date: "плановая дата", category: "категория",
  quality_document: "док. качества", price: "цена", price_with_vat: "цена с НДС", link: "ссылка", comment: "комментарий",
};

export function RequestWindow({ row: opened, schema, canChange, close, onChanged, onHandoff }: RequestWindowProps) {
  // The request as last read from the server: the row it was opened from, or the reload after a 409.
  const [row, setRow] = useState<RequestListRow>(opened);
  const initial = useMemo(() => formOf(row), [row]);
  const [form, setForm] = useState<Form>(initial);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  // After «Обновить и оставить мой ввод»: the fields the person typed that the server changed too → the server's value.
  const [conflicts, setConflicts] = useState<Partial<Record<keyof Form, string>>>({});
  // After the reload the request is no longer «Новый» (handed over or withdrawn meanwhile): what the person typed stays
  // in view, read only and marked «не сохранено», instead of vanishing.
  const [unsaved, setUnsaved] = useState<Array<[keyof Form, string]>>([]);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<"" | "withdraw" | "leave">("");
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState("");
  const isNew = row.status === "Новый";
  const editable = isNew && canChange && typeof row.version === "number";
  const dirty = editable && JSON.stringify(form) !== JSON.stringify(initial);
  const problems = editable ? fieldProblems(form) : {};
  const set = (key: keyof Form, value: string) => setForm((current) => {
    const next = { ...current, [key]: value };
    // rcCalcApplyCatRule: ОП always carries a quality document.
    return key === "category" && value === "ОП" ? { ...next, quality_document: "Да" } : next;
  });
  const leave = () => (dirty ? setAsking("leave") : close());

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editable || busy) return;
    const problem = formProblem(form);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const saved = await requestsListApi.update(row.id, payloadOf(form, row.version as number));
      onChanged({ ...row, ...saved }, `Заявка ${row.legacy_id} исправлена`);
      close();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      else setError(failureText(reason, "Не удалось сохранить заявку"));
    } finally {
      setBusy(false);
    }
  }

  /** 409: read the request again (its new version) and put back what the person typed over it. */
  async function reloadKeepingInput() {
    setBusy(true);
    setError("");
    try {
      const fresh = { ...row, ...(await requestsListApi.get(row.id)) };
      const freshForm = formOf(fresh);
      const typed = (Object.keys(form) as Array<keyof Form>).filter((key) => form[key] !== initial[key]);
      const clashes: Partial<Record<keyof Form, string>> = {};
      for (const key of typed) if (freshForm[key] !== initial[key] && freshForm[key] !== form[key]) clashes[key] = freshForm[key];
      setRow(fresh);
      if (fresh.status !== "Новый") {
        setUnsaved(typed.map((key) => [key, form[key]]));
        setForm(freshForm);
        setConflicts({});
      } else {
        setForm({ ...freshForm, ...Object.fromEntries(typed.map((key) => [key, form[key]])) });
        setConflicts(clashes);
      }
      setStale(false);
    } catch (reason) {
      setError(failureText(reason, "Не удалось обновить заявку"));
    } finally {
      setBusy(false);
    }
  }

  async function handOver() {
    if (!onHandoff || busy) return;
    setBusy(true);
    setError("");
    try {
      await onHandoff(row);
      close();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      else setError(failureText(reason, "Не удалось передать заявку"));
    } finally {
      setBusy(false);
    }
  }

  async function withdraw() {
    const why = reason.trim();
    if (!why) {
      setReasonError("Укажите причину отзыва");
      return;
    }
    setAsking("");
    setBusy(true);
    setError("");
    try {
      const withdrawn = await requestsListApi.withdraw(row.id, row.version as number, why);
      onChanged({ ...row, ...withdrawn, stage: withdrawn.stage ?? "Отменено", withdraw_reason: why },
        `Заявка ${row.legacy_id} отозвана: статус «Отменено»`);
      close();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      else setError(failureText(reason, "Не удалось отозвать заявку"));
    } finally {
      setBusy(false);
    }
  }

  const project = projectLabel(row.project_reference || projectFromDesignation(row.designation));
  const withdrawnRow = row.status === "Отменено";
  const handed = !isNew && !withdrawnRow;
  // Four to a row, no empty cell: a handed-over request shows its purchase, and the purchase sum takes «Отдел»'s place.
  const facts: Array<[string, string]> = [
    ...(handed ? [
      ["Закупщик", row.buyer || EMPTY], ["Поставщик", row.supplier || EMPTY], ["№ заказа", row.order_number || EMPTY],
      ["Ожид. поставка", formatDay(row.expected_arrival) || EMPTY],
    ] as Array<[string, string]> : []),
    ["Номер назначения", row.designation || EMPTY],
    ["Проект", project || EMPTY],
    ["Назначение", row.purpose || EMPTY],
    ["Инициатор", row.initiator || EMPTY],
    handed ? ["Сумма закупки", money(row.procurement_sum)] : ["Отдел", row.department || EMPTY],
    ["Дата запроса", formatDay(row.created_at) || EMPTY],
    ["Приоритет", requestPriority(row).label],
    ["Сумма заявки", money(row.line_sum)],
  ];
  const points = schema?.delivery_points ?? [];
  const units = schema?.units ?? [];
  const categories = schema?.categories ?? [];
  const withCurrent = (options: string[], value: string) => (value && !options.includes(value) ? [value, ...options] : options);
  const locked = !editable || busy;
  const star = editable ? " *" : "";
  const note = unsaved.length ? (withdrawnRow ? "Заявка уже отозвана — ваш ввод не сохранён." : "Заявка уже в закупке — ваш ввод не сохранён. Напишите закупщику"
      + (row.buyer ? `: ${row.buyer}.` : "."))
    : isNew && !canChange ? "Исправить или отозвать заявку могут её инициатор и сотрудник с правом правки «Заявок»."
    : withdrawnRow ? `Заявка отозвана${row.withdraw_reason ? `: ${row.withdraw_reason}` : ""}. Отозванную заявку вернуть нельзя — подайте новую.`
      : handed ? `Заявка в закупке — исправить или отозвать её нельзя. Напишите закупщику${row.buyer ? `: ${row.buyer}` : ""}.` : "";
  const problemKeys = Object.keys(problems) as Array<keyof Form>;
  const readOnlyFields = ([
    ["Наименование", row.name, true],
    ["Тип", row.item_type],
    ["Кол-во", row.quantity ? `${quantityText(row.quantity)} ${row.unit}` : ""],
    ["Артикул КД", row.design_article],
    ["Склад (куда доставить)", row.delivery_point ? pointLabel(row.delivery_point) : ""],
    ["Категория", row.category],
    ["Срок закупки", formatDay(row.procurement_deadline)],
    ["Плановая дата", formatDay(row.planned_date)],
    ["Док. качества", row.quality_document],
    ["Цена", row.price ? money(row.price) : ""],
    ["Цена с НДС", row.price_with_vat ? money(row.price_with_vat) : ""],
    ["Ссылка", row.link ? <a href={row.link} target="_blank" rel="noreferrer">{row.link}</a> : "", true],
    ["Комментарий", row.comment, true],
  ] as Array<[string, ReactNode, boolean?]>).filter(([, value]) => value !== "" && value !== null && value !== undefined);
  const conflictKeys = Object.keys(conflicts) as Array<keyof Form>;
  /** The mark and the line under a field: what to fix before saving, or what the server holds now. */
  const mark = (key: keyof Form) => ({
    "aria-invalid": problems[key] ? true : undefined,
    "aria-describedby": problems[key] || conflicts[key] !== undefined ? `request-window-${key}` : undefined,
  });
  const hint = (key: keyof Form) => problems[key]
    ? <small id={`request-window-${key}`} className="rg-errors">{problems[key]}</small>
    : conflicts[key] !== undefined
      ? <small id={`request-window-${key}`} className="rg-errors">Изменено и в заявке: {conflicts[key] || EMPTY} — оставлен ваш ввод</small>
      : null;

  return (
    <PageWindow label={`Заявка ${row.legacy_id}`} close={leave} size="m" initialFocus={editable ? "input[name=quantity]" : undefined}>
      <form className="panel request-window" noValidate onSubmit={(event) => void save(event)}>
        <header className="page-head">
          <h2>Заявка {row.legacy_id} {requestStates(row).map((state, index) => (
            <StatusChip key={`${state.word}-${index}`} status={state.word} tone={state.tone}>{state.label}</StatusChip>
          ))}</h2>
          <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button>
        </header>
        {note && <div className="warning-inline" role="status">{note}</div>}
        {stale && (
          <div className="error-banner" role="alert">
            Заявку изменили, пока вы правили.{" "}
            <button type="button" className="secondary small" disabled={busy} onClick={() => void reloadKeepingInput()}>Обновить и оставить мой ввод</button>
          </div>
        )}
        {problemKeys.length > 0 && (
          <div className="warning-inline" role="status">
            Заявка не сохранится, пока не исправлено: {problemKeys.map((key) => FIELD_NAMES[key]).join(", ")}.
          </div>
        )}
        {unsaved.length > 0 && (
          <dl className="instrument-facts" aria-label="Ваш ввод — не сохранён">
            {unsaved.map(([key, value]) => (
              <div key={key}><dt>{FIELD_NAMES[key][0].toUpperCase() + FIELD_NAMES[key].slice(1)} — не сохранено</dt><dd>{value || EMPTY}</dd></div>
            ))}
          </dl>
        )}
        {conflictKeys.length > 0 && (
          <div className="warning-inline" role="status">
            Заявка обновлена; ваш ввод оставлен. Проверьте поля, изменённые и в заявке: {conflictKeys.map((key) => FIELD_NAMES[key]).join(", ")}.
          </div>
        )}
        {error && <div className="error-banner" role="alert">{error}</div>}
        <dl className="instrument-facts" aria-label="Сведения о заявке">
          {facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>
        {editable ? (
          <div className="facts-grid" role="group" aria-label="Поля заявки">
          <label className="wide">Наименование{star}<input disabled={locked} name="name" {...mark("name")} value={form.name} maxLength={1024} onChange={(e) => set("name", e.target.value)} />{hint("name")}</label>
          <label>Тип<input disabled={locked} name="item_type" {...mark("item_type")} list="request-window-types" value={form.item_type} onChange={(e) => set("item_type", e.target.value)} />{hint("item_type")}</label>
          <label>Кол-во{star}<input disabled={locked} name="quantity" {...mark("quantity")} inputMode="decimal" value={form.quantity} onChange={(e) => set("quantity", e.target.value)} />{hint("quantity")}</label>
          <label>Ед. изм.{star}<select disabled={locked} name="unit" {...mark("unit")} value={form.unit} onChange={(e) => set("unit", e.target.value)}>
            {withCurrent(units, form.unit).map((unit) => <option key={unit} value={unit}>{unit}</option>)}</select>{hint("unit")}</label>
          <label>Артикул КД<input disabled={locked} name="design_article" {...mark("design_article")} value={form.design_article} onChange={(e) => set("design_article", e.target.value)} />{hint("design_article")}</label>
          <label className="wide">Склад (куда доставить){star}<select disabled={locked} name="delivery_point" {...mark("delivery_point")} value={form.delivery_point} onChange={(e) => set("delivery_point", e.target.value)}>
            {withCurrent(points, form.delivery_point).map((point) => <option key={point} value={point}>{pointLabel(point)}</option>)}</select>{hint("delivery_point")}</label>
          <label>Категория<select disabled={locked} name="category" {...mark("category")} value={form.category} onChange={(e) => set("category", e.target.value)}>
            {withCurrent(categories, form.category).map((category) => <option key={category} value={category}>{category}</option>)}</select>{hint("category")}</label>
          <label>Срок закупки{star}<input disabled={locked} name="procurement_deadline" {...mark("procurement_deadline")} type="date" value={form.procurement_deadline} onChange={(e) => set("procurement_deadline", e.target.value)} />{hint("procurement_deadline")}</label>
          <label>Плановая дата{star}<input disabled={locked} name="planned_date" {...mark("planned_date")} type="date" min={form.procurement_deadline || undefined} value={form.planned_date} onChange={(e) => set("planned_date", e.target.value)} />{hint("planned_date")}</label>
          <label>Док. качества{star}<select name="quality_document" {...mark("quality_document")} value={form.quality_document} disabled={locked || form.category === "ОП"} onChange={(e) => set("quality_document", e.target.value)}>
            <option value="Нет">Нет</option><option value="Да">Да</option></select>{hint("quality_document")}</label>
          <label>Цена<input disabled={locked} name="price" {...mark("price")} inputMode="decimal" value={form.price} onChange={(e) => set("price", e.target.value)} />{hint("price")}</label>
          <label>Цена с НДС<input disabled={locked} name="price_with_vat" {...mark("price_with_vat")} inputMode="decimal" value={form.price_with_vat} onChange={(e) => set("price_with_vat", e.target.value)} />{hint("price_with_vat")}</label>
          <label>Ссылка{editable || !form.link
            ? <input disabled={locked} name="link" {...mark("link")} value={form.link} onChange={(e) => set("link", e.target.value)} />
            : <a href={form.link} target="_blank" rel="noreferrer">{form.link}</a>}{hint("link")}</label>
          <label className="wide">Комментарий<textarea disabled={locked} name="comment" {...mark("comment")} rows={2} value={form.comment} onChange={(e) => set("comment", e.target.value)} />{hint("comment")}</label>
          <datalist id="request-window-types">{(schema?.item_types ?? []).map((type) => <option key={type} value={type} />)}</datalist>
        </div>
        ) : (
          // Read only (handed over, withdrawn, someone else's): the values as text, empty ones left out.
          <dl className="instrument-facts" aria-label="Поля заявки">
            {readOnlyFields.map(([label, value, wide]) => <div key={label} className={wide ? "wide" : undefined}><dt>{label}</dt><dd>{value}</dd></div>)}
          </dl>
        )}
        {editable && (
          <div className="form-actions">
            {/* the irreversible one far left, away from «Сохранить» */}
            <button type="button" className="secondary danger" style={{ marginRight: "auto" }} disabled={busy}
              onClick={() => { setReasonError(""); setAsking("withdraw"); }}>Отозвать заявку</button>
            {onHandoff && <button type="button" className="secondary" disabled={busy || dirty}
              title={dirty ? "Сначала сохраните исправления" : undefined} onClick={() => void handOver()}>В закупку</button>}
            <button type="submit" className="primary" disabled={busy || !dirty || stale || problemKeys.length > 0}>{busy ? "Сохраняю…" : "Сохранить"}</button>
          </div>
        )}
      </form>
      {asking === "withdraw" && (
        <PageWindow label="Отозвать заявку" size="confirm" close={() => setAsking("")} initialFocus="textarea[name=reason]">
          <form className="panel" noValidate onSubmit={(event) => { event.preventDefault(); void withdraw(); }}>
            <h2>Отозвать заявку {row.legacy_id}?</h2>
            <p>«{row.name}», {quantityText(row.quantity)} {row.unit}. Заявка получит статус «Отменено» и в закупку не уйдёт. Отозванную заявку вернуть нельзя — подайте новую.</p>
            <label>Причина отзыва *
              <textarea name="reason" rows={2} maxLength={500} value={reason} aria-invalid={reasonError ? true : undefined}
                aria-describedby={reasonError ? "request-window-reason" : undefined}
                onChange={(event) => { setReason(event.target.value); setReasonError(""); }} />
              {reasonError && <small id="request-window-reason" className="rg-errors">{reasonError}</small>}
            </label>
            <div className="form-actions">
              <button type="button" className="secondary" onClick={() => setAsking("")}>Вернуться к заявке</button>
              <button type="submit" className="primary danger">Отозвать</button>
            </div>
          </form>
        </PageWindow>
      )}
      {asking === "leave" && (
        <PageWindow label="Несохранённая заявка" size="confirm" close={() => setAsking("")}>
          <div className="panel">
            <h2>Закрыть без сохранения?</h2>
            <p>Исправления в заявке {row.legacy_id} будут потеряны.</p>
            <div className="form-actions">
              <button type="button" className="primary" onClick={() => setAsking("")}>Вернуться к заявке</button>
              <button type="button" className="secondary danger-text" onClick={() => { setAsking(""); close(); }}>Закрыть без сохранения</button>
            </div>
          </div>
        </PageWindow>
      )}
    </PageWindow>
  );
}
