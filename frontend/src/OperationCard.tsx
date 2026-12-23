// Карточка операции в «Базе данных»: читается как лист ЭТК — шапка (код, название, нормы), параметры операции по
// группам (строка БД.ОП), оснастка, ход операции, типовые дефекты. Один «Править»: шаблон листа (TcCardEditForm — шаги,
// оснастка, дефекты) и параметры строки БД.ОП, каждая часть по своему праву (erptctpl / erpref).
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { referencesApi, type OperationCardDetail, type OperationRecordEdit, type TechOperationRecord } from "./api";
import { formatDay } from "./format";
import { parseDecimal } from "./decimalInput";
import { baseLabel, groupModels, OP_LINK_COLUMNS, operationField } from "./equipmentModel";
import type { CardOpEdits } from "./operationCardApi";
import { changedFields, groupOpFields, withCycleTimes, hasValue, linearPiece, normBasis, OP_TYPES, opFieldKey, operationSeconds, opTypeHint, timeByLength, timeUnit, type OpField, type OpGroup } from "./opFields";
import { DefectsView, ToolingBySection, editDraft } from "./ProjectEtk";
import { SAFETY_HEAD, TcCardEditForm } from "./TcCardEditForm";
import { OperationUsageBlock, useOperationUsage, usageSaveNote } from "./OperationUsage";
import { PageWindow } from "./PageWindow";
import "./techcards.css";
import { formatServerDateTime } from "./serverTime";

type Fields = Record<string, string>;
/** Машина / инструмент / аппликатор: подпись поля → модели БД.ОБ, из которых выбирают (как в ячейке таблицы операций). */
type EquipmentOptions = Record<string, string[]>;

/** Модели БД.ОБ по полю операции («Машина», «Инструмент», «Апликаторы / модули») — тот же выбор, что в таблице операций. */
export function equipmentOptions(equipment: TechOperationRecord[]): EquipmentOptions {
  const models = groupModels(equipment).filter((model) => model.base && model.role !== "supporting");
  return Object.fromEntries(OP_LINK_COLUMNS.map((column) => [column,
    [...new Set(models.filter((model) => operationField(model.type) === column).map((model) => model.base))].sort((a, b) => a.localeCompare(b, "ru"))]));
}

/** «Время операции» и «Время машины» у погонной операции с прокатом не действуют: ЭТК считает время по длине. */
const BY_LENGTH_HIDDEN = new Set(["Время операции", "Время машины"]);

/** Отличается ли правка параметров от строки БД.ОП (что набрано, а не что пересчитано). */
export function paramsChanged(fields: Fields, draft: Fields): boolean {
  return Object.keys({ ...fields, ...draft }).some((key) => key in draft && (draft[key] ?? "") !== (fields[key] ?? ""));
}

/** Отказ сервера по параметрам («Время подготовки: укажите …; Ручные работы: укажите …») — по полям карточки: подпись →
 *  текст. Части без известной подписи не попадают (их показывает общая строка ошибки). */
export function paramErrors(message: string, labels: string[]): Record<string, string> {
  const known = new Set(labels);
  const found: Record<string, string> = {};
  for (const part of message.split(/;\s+/)) {
    const match = /^([^:]+):\s*(.+)$/s.exec(part.trim());
    if (match && known.has(match[1].trim())) found[match[1].trim()] = match[2].trim();
  }
  return found;
}

/** Время в шапке: «3,50 с на метр»; пусто — «—». */
function seconds(value: string | undefined, type: string, own = false) {
  const text = (value ?? "").trim();
  return text ? `${text} ${own ? "с" : timeUnit(type)}` : "—";
}

/** Машина / инструмент / аппликатор показываются по-человечески: «Название (модель)», хранимое значение не меняется. */
const shownValue = (field: OpField, value: string) => (OP_LINK_COLUMNS.includes(field.label) ? baseLabel(value) : value);

function ParamRow({ field, draft, onChange, equipment, error }: { field: OpField; draft?: Fields; onChange?: (key: string, value: string) => void; equipment?: EquipmentOptions; error?: string }) {
  const editing = Boolean(draft && onChange);
  // Вычисляемое («Время операции» из циклограммы) — из пересчитанного поля, набранное — из правки.
  const value = draft && !field.readOnly ? (draft[field.key] ?? "") : field.value;
  const typeHint = field.opType ? opTypeHint(value) : "";
  const hint = (typeHint || field.hint) ? <p className="op-hint">{typeHint || field.hint}</p> : null;
  if (!editing) {
    return <div className={`op-row${field.opType ? " op-type" : ""}`}><dt title={field.tip}>{field.label}</dt><dd>{hasValue(value) ? <>{field.opType ? <b>{value}</b> : shownValue(field, value)}{field.unit ? <small> {field.unit}</small> : null}</> : <span className="cell-empty">—</span>}</dd>{hint}</div>;
  }
  const label = `${field.label}`;
  if (field.readOnly) return <div className="op-row"><dt>{field.label}</dt><dd><b>{value || "—"}</b>{field.unit && value ? <small>{field.unit}</small> : null}</dd></div>;
  // Слово листа, которого нет в списке, остаётся выбранным — сохранение его не теряет.
  const types = [...OP_TYPES.map((item) => item.value), ...(value && !OP_TYPES.some((item) => item.value === value) ? [value] : [])];
  // Оборудование — выбором из БД.ОБ, как в таблице: свободный текст молча рвал связь операции со станком.
  const models = equipment?.[field.label];
  if (models?.length) {
    const current = value.trim();
    return <div className="op-row">
      <dt title={field.tip}><label htmlFor={`op-${field.key}`}>{field.label}</label></dt>
      <dd><select id={`op-${field.key}`} aria-label={label} value={current} onChange={(event) => onChange!(field.key, event.target.value)}>
        <option value="">не задано</option>
        {[...models].sort((a, b) => baseLabel(a).localeCompare(baseLabel(b), "ru")).map((model) => <option key={model} value={model}>{baseLabel(model)}</option>)}
        {current && !models.includes(current) && <option value={current}>{`${baseLabel(current)} (нет в БД.ОБ)`}</option>}
      </select></dd>
      {hint}
    </div>;
  }
  const errorId = `op-${field.key}-error`;
  return <div className={`op-row${field.opType ? " op-type" : ""}${error ? " is-invalid" : ""}`}>
    <dt title={field.tip}><label htmlFor={`op-${field.key}`}>{field.label}</label></dt>
    <dd>{field.opType
      ? <select id={`op-${field.key}`} aria-label={label} value={value} onChange={(event) => onChange!(field.key, event.target.value)}>
        <option value="">не задано</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}
      </select>
      : <><input id={`op-${field.key}`} aria-label={label} value={value} aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined}
        onChange={(event) => onChange!(field.key, event.target.value)} />{field.unit && <small>{field.unit}</small>}</>}</dd>
    {error && <p className="op-field-error" id={errorId} role="alert">{error}</p>}
    {hint}
  </div>;
}

function ParamGroup({ group, draft, onChange, equipment, errors, children }: { group: OpGroup; draft?: Fields; onChange?: (key: string, value: string) => void; equipment?: EquipmentOptions; errors?: Record<string, string>; children?: ReactNode }) {
  const main = ["ident", "equip", "norms"].includes(group.id);
  // Код операции — в шапке карточки (и в шапке правки) под названием: в параметрах второй раз не повторяется (он не правится).
  const fields = group.fields.filter((field) => field.label !== "Код");
  const rows = draft ? fields : fields.filter((field) => main || field.keep || hasValue(field.value));
  if (!rows.length) return null;
  return <div className="op-group" role={group.title ? "group" : undefined} aria-label={group.title || undefined}>{group.title && <h5>{group.title}</h5>}<dl>{rows.map((field) => <ParamRow key={field.key} field={field} draft={draft} onChange={onChange} equipment={equipment} error={errors?.[field.label]} />)}</dl>
    {children}
  </div>;
}

const seconds2 = (value: number) => value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** «Погонная» операция: время на штуку по узлам станка при длине L — то же, что ЭТК посчитает для резки провода. */
function LinearCalc({ fields }: { fields: Fields }) {
  const [length, setLength] = useState("100");
  // Запятая — десятичная («1500,5»): поле текстовое, `type=number` теряло её и считало 15005 мм.
  const lengthMm = parseDecimal(length);
  const invalid = lengthMm === null || lengthMm < 0;
  const piece = linearPiece(fields, invalid ? 0 : lengthMm);
  if (!piece) return null;
  return <div className="op-calc" aria-live="polite">
    <span>На 1 шт при <label htmlFor="op-calc-l">L</label> = <input id="op-calc-l" type="text" inputMode="decimal" autoComplete="off" aria-invalid={invalid} value={length} onChange={(event) => setLength(event.target.value)} /> мм:{" "}
      {invalid ? <b className="danger-text" role="alert">длина — число не меньше 0, например 1500,5</b>
        : <><b>{seconds2(piece.total)} с</b> {piece.hands > piece.feed + piece.tool
          ? `(ручные работы ${seconds2(piece.hands)} с дольше машины ${seconds2(piece.feed + piece.tool)} с)`
          : `(подача ${seconds2(piece.feed)} с + инструмент ${seconds2(piece.tool)} с)`}</>}</span>
  </div>;
}

/** «Параметры операции»: строка БД.ОП по группам; `draft` — режим правки. Исходные данные расчёта — свёрнуты. */
function OpParams({ fields, draft, onChange, hideName, equipment, errors }: { fields: Fields; draft?: Fields; onChange?: (key: string, value: string) => void; hideName?: boolean; equipment?: EquipmentOptions; errors?: Record<string, string> }) {
  const groups = useMemo(() => {
    const current = draft ? withCycleTimes(draft) : fields;
    const byLength = timeByLength(current);
    // В правке с шаблоном название правится в заголовке формы — второе поле «Название» только сбивало бы. У погонной
    // операции старые «Время операции» / «Время машины» не показываются: время считается по длине.
    const hidden = (field: OpField) => (hideName && field.label === "Название") || (byLength && BY_LENGTH_HIDDEN.has(field.label));
    return groupOpFields(current).map((group) => ({ ...group, fields: group.fields.filter((field) => !hidden(field)) }));
  }, [fields, draft, hideName]);
  const main = groups.filter((group) => group.id !== "raw");
  const raw = groups.find((group) => group.id === "raw");
  const rawCount = raw?.fields.filter((field) => hasValue(field.value)).length ?? 0;
  const linearType = groups.flatMap((group) => group.fields).find((field) => field.opType)?.value ?? "";
  return <section className="tr-block op-params" aria-label="Параметры операции">
    <h4>Параметры операции</h4>
    <div className="op-groups">{main.map((group) => <ParamGroup key={group.id} group={group} draft={draft} onChange={onChange} equipment={draft ? equipment : undefined} errors={errors}>
      {group.id === "nodes" && normBasis(linearType) === "meter" && <LinearCalc fields={draft ?? fields} />}
    </ParamGroup>)}</div>
    {raw && (draft || rawCount > 0) && <details className="op-raw">
      <summary>{raw.title}<span>{rawCount}</span></summary>
      <div className="op-groups"><ParamGroup group={{ ...raw, title: "" }} draft={draft} onChange={onChange} errors={errors} /></div>
    </details>}
  </section>;
}

function Steps({ template }: { template: OperationCardDetail }) {
  const steps = template.document.steps;
  const tolerance = (value?: string) => (value && value !== "-" ? value : "");
  const withTolerance = steps.some((step) => tolerance(step.tolerance));
  return <section className="tr-block" aria-label="Ход операции"><h4>Ход операции <span>{steps.length}</span></h4>
    {steps.length ? <table className="tr-steps"><thead><tr><th>№</th><th>Содержание</th>{withTolerance && <th>Допуск</th>}</tr></thead><tbody>
      {steps.map((step, index) => <tr key={`${step.number}:${index}`} className={step.kind === "Контроль" ? "ctl" : ""}>
        <td>{step.number}</td>
        <td>{step.kind === "Контроль" && <span className="op-ctl-chip">Контроль</span>}<div className="pre-line">{step.text}</div></td>
        {withTolerance && <td>{tolerance(step.tolerance) || "—"}</td>}
      </tr>)}
    </tbody></table> : <div className="empty">Шагов нет.</div>}
  </section>;
}

export function OperationCard({ code, name, template, op, canEditTemplate, canEditOp, onBack, onSaveTemplate, onOpSaved, onSaved, equipment, initialEdit = false, archive, onDirtyChange }: {
  code: string;
  name: string;
  /** Лист БД.ТК с версией (`operationCardApi`); у операции только из БД.ОП его нет. */
  template?: OperationCardDetail & { version?: string };
  op?: TechOperationRecord;
  canEditTemplate: boolean;
  canEditOp: boolean;
  onBack: () => void;
  /** Шаблон вместе с правкой параметров строки БД.ОП — одной записью на сервере (`op` — строка и её поля). */
  onSaveTemplate: (draft: OperationRecordEdit, op: CardOpEdits) => Promise<void>;
  onOpSaved: (record: TechOperationRecord) => void;
  /** Правка записана (шаблон, параметры или то и другое): страница говорит «Карточка … сохранена». */
  onSaved?: (code: string) => void;
  /** Строки БД.ОБ: «Машина», «Инструмент», «Апликаторы / модули» выбираются из них. */
  equipment?: TechOperationRecord[];
  /** Только что созданная операция открывается сразу в «Править». */
  initialEdit?: boolean;
  /** «В архив» / «Вернуть из архива»: состояние операции и кнопка, которая открывает окно действия. */
  archive?: { archived: boolean; reason: string; by?: string; at?: string; canEdit: boolean; onOpen: () => void };
  /** Есть ли набранная несохранённая правка (шаблон или параметры): окно карточки спрашивает при закрытии только тогда. */
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [editing, setEditing] = useState(initialEdit);
  const [draft, setDraft] = useState<Fields>(() => (initialEdit ? { ...(op?.fields ?? {}) } : {}));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Отказ сервера по полям параметров («Время подготовки: …») — под полями, пока поле не поправят.
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [asking, setAsking] = useState(false);
  const [formDirty, setFormDirty] = useState(false);
  const templateEditable = Boolean(template) && canEditTemplate;
  const opEditable = Boolean(op) && canEditOp;
  const fields = op?.fields ?? {};
  const type = fields["Тип операции"] ?? "";
  const norms = template?.norms;
  const byLength = timeByLength(fields);
  const choices = useMemo(() => (equipment?.length ? equipmentOptions(equipment) : undefined), [equipment]);
  const dirtyParams = opEditable && paramsChanged(fields, draft);
  // «Где используется» и что сделает сохранение шаблона — до сохранения (RD9, аудит 09.12 § 3.10).
  const usage = useOperationUsage(template?.id);
  const dirty = editing && (formDirty || dirtyParams);
  const reportDirty = useRef(onDirtyChange);
  reportDirty.current = onDirtyChange;
  useEffect(() => { reportDirty.current?.(dirty); }, [dirty]);
  useEffect(() => () => reportDirty.current?.(false), []);

  function startEdit() { setDraft({ ...fields }); setError(""); setFieldErrors({}); setEditing(true); }
  const labelOf = (key: string) => groupOpFields(fields).flatMap((group) => group.fields).find((field) => field.key === key)?.label ?? "";
  const change = (key: string, value: string) => {
    setDraft((current) => ({ ...current, [key]: value }));
    const label = labelOf(key);
    if (label) setFieldErrors((current) => { if (!(label in current)) return current; const next = { ...current }; delete next[label]; return next; });
  };
  function leaveEdit() { setEditing(false); setAsking(false); setFormDirty(false); setFieldErrors({}); }
  /** «Отмена» с изменёнными параметрами переспрашивает окном ERP, как правка шагов: молча правка не пропадает. */
  function cancel() {
    if (dirtyParams) { setAsking(true); return; }
    leaveEdit();
  }
  /** Отказ сервера: части о полях параметров — под полями. */
  function showFieldErrors(reason: unknown): boolean {
    const message = reason instanceof Error ? reason.message : "";
    const found = paramErrors(message, groupOpFields(fields).flatMap((group) => group.fields.map((field) => field.label)));
    setFieldErrors(found);
    return Object.keys(found).length > 0;
  }

  /** Сохраняет только изменённые поля строки БД.ОП (`values` — правка с новым названием, если его меняли). */
  async function saveOp(values: Fields = draft): Promise<boolean> {
    if (!op || !opEditable) return false;
    const edits = changedFields(op.fields, withCycleTimes(values));
    if (edits.length) onOpSaved(await referencesApi.editRecord(op.id, edits));
    return edits.length > 0;
  }

  /** Шаблон и строка БД.ОП. Шаблон менялся — одна запись на сервере: версия карточки, параметры строки БД.ОП и новое
   *  название (его в строку переносит сервер), шаблон; отказ — ничего не записано, форма остаётся с набранным. Шаблон
   *  не менялся — пишутся только параметры. */
  async function saveBoth(templateDraft: OperationRecordEdit, initial: OperationRecordEdit) {
    const templateChanged = JSON.stringify(templateDraft) !== JSON.stringify(initial);
    setFieldErrors({});
    try {
      if (!templateChanged) {
        const wrote = await saveOp();
        leaveEdit();
        if (wrote) onSaved?.(code);
        return;
      }
      const edits = op && opEditable ? changedFields(op.fields, withCycleTimes(draft)) : [];
      await onSaveTemplate(templateDraft, op ? { op_record_id: op.id, op_edits: edits } : { op_edits: [] });
    } catch (reason) {
      // Всё сказано под полями — внизу формы одна короткая строка.
      if (showFieldErrors(reason)) throw new Error("исправьте отмеченные поля параметров");
      throw reason;
    }
    leaveEdit();
    onSaved?.(code);
  }

  async function saveParamsOnly() {
    setBusy(true); setError(""); setFieldErrors({});
    try {
      const wrote = await saveOp();
      leaveEdit();
      if (wrote) onSaved?.(code);
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Параметры операции не сохранены"); showFieldErrors(reason); }
    finally { setBusy(false); }
  }

  const params = (edit: boolean, hideName = false): ReactNode => op ? <OpParams fields={fields} draft={edit && opEditable ? draft : undefined} onChange={change} hideName={hideName} equipment={choices} errors={edit ? fieldErrors : undefined} /> : null;
  const archivedNote = archive?.archived && <div className="warning-inline" role="status"><strong>Операция в архиве</strong>{archive.reason ? ` — ${archive.reason}` : ""}{archive.by ? ` (${archive.by}${archive.at ? `, ${formatDay(archive.at)}` : ""})` : ""}. Её нет в выборе операций; выданные ЭТК и нормы времени работают как раньше.</div>;
  const ask = asking && <PageWindow label="Несохранённые параметры операции" size="confirm" close={() => setAsking(false)}>
    <div className="panel tc-ask">
      <h2>Выйти без сохранения?</h2>
      <p>Изменённые параметры операции пропадут.</p>
      <div className="tc-ask-foot">
        <button type="button" className="secondary danger-text tc-ask-drop" onClick={leaveEdit}>Выйти без сохранения</button>
        <button type="button" className="primary" autoFocus onClick={() => setAsking(false)}>Вернуться к правке</button>
      </div>
    </div>
  </PageWindow>;

  if (editing && template && templateEditable) {
    const initial = editDraft(template.name, template.document);
    return <>
      {archivedNote}
      <TcCardEditForm
        code={template.code}
        initial={initial}
        saveNote={usageSaveNote(usage)}
        saveLabel="Сохранить шаблон"
        context={{ chips: params(true, true) }}
        onCancel={cancel}
        onDirtyChange={setFormDirty}
        onSave={(templateDraft) => saveBoth(templateDraft, initial)}
      />
      {ask}
    </>;
  }

  // Время в шапке — из строки БД.ОП, как в таблице (в правке — пересчитанное по набранному); без строки — нормы шаблона.
  const live = editing && opEditable ? draft : fields;
  const opTime = op ? operationSeconds(live) : "";
  const prepTime = op ? String(live[opFieldKey(live, "Время подготовки") ?? ""] || live.tPrep || "").trim() : "";
  const timeText = (op ? timeByLength(live) : byLength) ? "по длине"
    : op ? (opTime ? seconds(opTime, type) : <span className="danger-text">нет норм</span>)
    : template ? (template.norms_known === false ? "справочник не загружен" : norms ? seconds(norms.operation_seconds, type) : <span className="danger-text">нет в БД.ОП</span>)
    : "—";
  const head = (actions?: ReactNode) => <div className={`tr-head op-head${actions ? " with-act" : ""}`}>
    <div className="op-head-title"><h2>{template?.name || name || code || "—"}</h2>{code && <small className="tr-code">{code}</small>}</div>
    <div><small>Время операции</small><b>{timeText}</b></div>
    <div><small>Подготовка</small><b>{seconds(prepTime || norms?.setup_seconds, type, true)}</b></div>
    {actions && <div className="tr-head-act">{actions}</div>}
  </div>;

  if (editing) {
    // Шаблона нет или права на него нет — правятся только параметры строки БД.ОП.
    return <article className="panel template-detail tr-paper" aria-label="Правка параметров операции">
      {head()}
      {archivedNote}
      {params(true)}
      <div className="tc-bar op-bar">
        {error && <span className="error-banner tc-error" role="alert">{Object.keys(fieldErrors).length ? "Не сохранено: исправьте отмеченные поля" : error}</span>}
        <button className="secondary" type="button" onClick={cancel}>Отмена</button>
        <button className="primary" type="button" disabled={busy} onClick={() => void saveParamsOnly()}>{busy ? "Сохраняю…" : "Сохранить"}</button>
      </div>
      {ask}
    </article>;
  }

  return <article className="panel template-detail tr-paper">
    {head(<><button className="secondary" onClick={onBack}>← Все операции</button>{(templateEditable || opEditable) && <button className="primary" onClick={startEdit}>Править</button>}{archive?.canEdit && <button className="secondary" onClick={archive.onOpen}>{archive.archived ? "Вернуть из архива" : "В архив"}</button>}</>)}
    {archivedNote}
    {!template && <div className="warning-inline">Шаблона листа (БД.ТК) у этой операции нет: шагов, оснастки и контроля нет.</div>}
    {template?.document.safety && <div className="warning-inline"><strong>Требование безопасности</strong><br />{template.document.safety.replace(SAFETY_HEAD, "")}</div>}
    {template && <OperationUsageBlock state={usage} />}
    {params(false)}
    {template && <>
      <section className="tr-block" aria-label="Оснастка и расходники"><h4>Оснастка и расходники</h4><ToolingBySection tooling={template.document.tooling} /></section>
      <Steps template={template} />
      {template.document.defects && <DefectsView text={template.document.defects} code={template.code} alwaysOpen />}
      {template.changed_at && <div className="tr-foot">{`Изменено ${formatServerDateTime(template.changed_at)}${template.changed_by ? ` · ${template.changed_by}` : ""}`}</div>}
    </>}
  </article>;
}
