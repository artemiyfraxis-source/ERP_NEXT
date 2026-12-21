/* RQ-10 (walk 21.12.2026): the window of one request, opened from a row of «Заявки» / «Мои заявки».
   While the request is «Новый» (nobody in purchasing has it) its initiator — or whoever has «Заявки» on edit — fixes it
   («Сохранить», against the version the window was opened on) or withdraws it («Отозвать заявку» → «Отменено»).
   НАЗНАЧЕНИЕ and № ПРОЕКТА gave the request its number and stay; a wrong project is withdrawn and filed anew.
   Once handed over, the window only shows the request and its purchase. */
import { useMemo, useState, type FormEvent } from "react";
import { failureText, type RequestSchema } from "./api";
import { EMPTY, formatDay, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import { projectLabel } from "./internalProjects";
import { projectFromDesignation } from "./projectNumber";
import { pointLabel } from "./requestFormV2Logic";
import { plainNumber, requestsListApi, type RequestEditPayload, type RequestListRow } from "./requestsApi";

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
  if (!form.procurement_deadline || !form.planned_date) return "Укажите срок закупки и план. дату";
  if (form.planned_date < form.procurement_deadline) return "План. дата не может быть раньше срока закупки";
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
}

export function RequestWindow({ row, schema, canChange, close, onChanged }: RequestWindowProps) {
  const initial = useMemo(() => formOf(row), [row]);
  const [form, setForm] = useState<Form>(initial);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<"" | "withdraw" | "leave">("");
  const isNew = row.status === "Новый";
  const editable = isNew && canChange && typeof row.version === "number";
  const dirty = editable && JSON.stringify(form) !== JSON.stringify(initial);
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
      setError(failureText(reason, "Не удалось сохранить заявку"));
    } finally {
      setBusy(false);
    }
  }

  async function withdraw() {
    setAsking("");
    setBusy(true);
    setError("");
    try {
      const withdrawn = await requestsListApi.withdraw(row.id, row.version as number);
      onChanged({ ...row, ...withdrawn, stage: withdrawn.stage ?? "Отменено" }, `Заявка ${row.legacy_id} отозвана: статус «Отменено»`);
      close();
    } catch (reason) {
      setError(failureText(reason, "Не удалось отозвать заявку"));
    } finally {
      setBusy(false);
    }
  }

  const project = projectLabel(row.project_reference || projectFromDesignation(row.designation));
  const handed = !isNew && row.status !== "Отменено";
  // Four to a row, no empty cell: a handed-over request shows its purchase, and the purchase sum takes «Отдел»'s place.
  const facts: Array<[string, string]> = [
    ...(handed ? [
      ["Закупщик", row.buyer || EMPTY], ["Поставщик", row.supplier || EMPTY], ["№ заказа", row.order_number || EMPTY],
      ["Ожид. дата", formatDay(row.expected_arrival) || EMPTY],
    ] as Array<[string, string]> : []),
    ["Назначение", row.designation || EMPTY],
    ["Проект", project || EMPTY],
    ["Назначение (база)", row.purpose || EMPTY],
    ["Инициатор", row.initiator || EMPTY],
    handed ? ["Сумма закупки", money(row.procurement_sum)] : ["Отдел", row.department || EMPTY],
    ["Дата запроса", formatDay(row.created_at) || EMPTY],
    ["Приоритет", row.priority || EMPTY],
    ["Сумма заявки", money(row.line_sum)],
  ];
  const points = schema?.delivery_points ?? [];
  const units = schema?.units ?? [];
  const categories = schema?.categories ?? [];
  const withCurrent = (options: string[], value: string) => (value && !options.includes(value) ? [value, ...options] : options);
  const locked = !editable || busy;
  const star = editable ? " *" : "";
  const note = isNew && !canChange ? "Исправить или отозвать заявку может её инициатор."
    : row.status === "Отменено" ? "Заявка отозвана — в закупку она не уйдёт."
      : handed ? `Заявка в закупке — исправить или отозвать её нельзя. Напишите закупщику${row.buyer ? `: ${row.buyer}` : ""}.` : "";

  return (
    <PageWindow label={`Заявка ${row.legacy_id}`} close={leave} size="m" initialFocus={editable ? "input[name=quantity]" : undefined}>
      <form className="panel request-window" noValidate onSubmit={(event) => void save(event)}>
        <header className="page-head">
          <h2>Заявка {row.legacy_id} <StatusChip status={row.stage || row.status} /></h2>
          <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button>
        </header>
        {note && <div className="warning-inline" role="status">{note}</div>}
        {error && <div className="error-banner" role="alert">{error}</div>}
        <dl className="instrument-facts" aria-label="Сведения о заявке">
          {facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>
        <div className="facts-grid" role="group" aria-label="Поля заявки">
          <label className="wide">Наименование{star}<input disabled={locked} name="name" value={form.name} maxLength={1024} onChange={(e) => set("name", e.target.value)} /></label>
          <label>Тип<input disabled={locked} name="item_type" list="request-window-types" value={form.item_type} onChange={(e) => set("item_type", e.target.value)} /></label>
          <label>Кол-во{star}<input disabled={locked} name="quantity" inputMode="decimal" value={form.quantity} onChange={(e) => set("quantity", e.target.value)} /></label>
          <label>Ед. изм.{star}<select disabled={locked} name="unit" value={form.unit} onChange={(e) => set("unit", e.target.value)}>
            {withCurrent(units, form.unit).map((unit) => <option key={unit} value={unit}>{unit}</option>)}</select></label>
          <label>Артикул КД<input disabled={locked} name="design_article" value={form.design_article} onChange={(e) => set("design_article", e.target.value)} /></label>
          <label className="wide">Склад (куда доставить){star}<select disabled={locked} name="delivery_point" value={form.delivery_point} onChange={(e) => set("delivery_point", e.target.value)}>
            {withCurrent(points, form.delivery_point).map((point) => <option key={point} value={point}>{pointLabel(point)}</option>)}</select></label>
          <label>Категория<select disabled={locked} name="category" value={form.category} onChange={(e) => set("category", e.target.value)}>
            {withCurrent(categories, form.category).map((category) => <option key={category} value={category}>{category}</option>)}</select></label>
          <label>Срок закупки{star}<input disabled={locked} name="procurement_deadline" type="date" value={form.procurement_deadline} onChange={(e) => set("procurement_deadline", e.target.value)} /></label>
          <label>План. дата{star}<input disabled={locked} name="planned_date" type="date" min={form.procurement_deadline || undefined} value={form.planned_date} onChange={(e) => set("planned_date", e.target.value)} /></label>
          <label>Док. качества{star}<select name="quality_document" value={form.quality_document} disabled={locked || form.category === "ОП"} onChange={(e) => set("quality_document", e.target.value)}>
            <option value="Нет">Нет</option><option value="Да">Да</option></select></label>
          <label>Цена<input disabled={locked} name="price" inputMode="decimal" value={form.price} onChange={(e) => set("price", e.target.value)} /></label>
          <label>Цена с НДС<input disabled={locked} name="price_with_vat" inputMode="decimal" value={form.price_with_vat} onChange={(e) => set("price_with_vat", e.target.value)} /></label>
          <label>Ссылка{editable || !form.link
            ? <input disabled={locked} name="link" value={form.link} onChange={(e) => set("link", e.target.value)} />
            : <a href={form.link} target="_blank" rel="noreferrer">{form.link}</a>}</label>
          <label className="wide">Комментарий<textarea disabled={locked} name="comment" rows={2} value={form.comment} onChange={(e) => set("comment", e.target.value)} /></label>
          <datalist id="request-window-types">{(schema?.item_types ?? []).map((type) => <option key={type} value={type} />)}</datalist>
        </div>
        {editable && (
          <div className="form-actions">
            <button type="button" className="secondary danger-text" disabled={busy} onClick={() => setAsking("withdraw")}>Отозвать заявку</button>
            <button type="submit" className="primary" disabled={busy || !dirty}>{busy ? "Сохраняю…" : "Сохранить"}</button>
          </div>
        )}
      </form>
      {asking === "withdraw" && (
        <PageWindow label="Отозвать заявку" size="confirm" close={() => setAsking("")}>
          <div className="panel">
            <h2>Отозвать заявку {row.legacy_id}?</h2>
            <p>«{row.name}», {quantityText(row.quantity)} {row.unit}. Заявка получит статус «Отменено» и в закупку не уйдёт.</p>
            <div className="form-actions">
              <button type="button" className="secondary" onClick={() => setAsking("")}>Вернуться к заявке</button>
              <button type="button" className="primary" onClick={() => void withdraw()}>Отозвать</button>
            </div>
          </div>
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
