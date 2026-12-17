// Карточка операции в «Базе данных»: читается как лист ЭТК — шапка (код, название, нормы), параметры операции по
// группам (строка БД.ОП), оснастка, ход операции, типовые дефекты. Один «Править»: шаблон листа (TcCardEditForm — шаги,
// оснастка, дефекты) и параметры строки БД.ОП, каждая часть по своему праву (erptctpl / erpref).
import { useMemo, useState, type ReactNode } from "react";
import { referencesApi, type OperationCardDetail, type OperationRecordEdit, type TechOperationRecord } from "./api";
import { formatDay } from "./format";
import { parseDecimal } from "./decimalInput";
import { groupModels, OP_LINK_COLUMNS, operationField } from "./equipmentModel";
import type { CardOpEdits } from "./operationCardApi";
import { changedFields, groupOpFields, withCycleTimes, hasValue, linearPiece, normBasis, OP_TYPES, opTypeHint, timeByLength, timeUnit, type OpField, type OpGroup } from "./opFields";
import { DefectsView, ToolingBySection, editDraft } from "./ProjectEtk";
import { SAFETY_HEAD, TcCardEditForm } from "./TcCardEditForm";
import { OperationUsageBlock, useOperationUsage, usageSaveNote } from "./OperationUsage";

type Fields = Record<string, string>;
/** Машина / инструмент / аппликатор: подпись поля → модели БД.ОБ, из которых выбирают (как в ячейке таблицы операций). */
type EquipmentOptions = Record<string, string[]>;

/** Модели БД.ОБ по полю операции («Машина», «Инструмент», «Апликаторы / модули») — тот же выбор, что в таблице операций. */
export function equipmentOptions(equipment: TechOperationRecord[]): EquipmentOptions {
  const models = groupModels(equipment).filter((model) => model.base && model.role !== "supporting");
  return Object.fromEntries(OP_LINK_COLUMNS.map((column) => [column,
    [...new Set(models.filter((model) => operationField(model.type) === column).map((model) => model.base))].sort((a, b) => a.localeCompare(b, "ru"))]));
}

/** «Время операции» и «Время машины» у погонной операции с прокатом не действуют: ЭТК считает время по длине провода. */
const BY_LENGTH_HIDDEN = new Set(["Время операции", "Время машины"]);

/** Отличается ли правка параметров от строки БД.ОП (что набрано, а не что пересчитано). */
export function paramsChanged(fields: Fields, draft: Fields): boolean {
  return Object.keys({ ...fields, ...draft }).some((key) => key in draft && (draft[key] ?? "") !== (fields[key] ?? ""));
}

/** Время в шапке: «3,50 с на метр»; пусто — «—». */
function seconds(value: string | undefined, type: string, own = false) {
  const text = (value ?? "").trim();
  return text ? `${text} ${own ? "с" : timeUnit(type)}` : "—";
}

function ParamRow({ field, draft, onChange, equipment }: { field: OpField; draft?: Fields; onChange?: (key: string, value: string) => void; equipment?: EquipmentOptions }) {
  const editing = Boolean(draft && onChange);
  const value = draft ? (draft[field.key] ?? "") : field.value;
  const typeHint = field.opType ? opTypeHint(value) : "";
  const hint = (typeHint || field.hint) ? <p className="op-hint">{typeHint || field.hint}</p> : null;
  if (!editing) {
    return <div className={`op-row${field.opType ? " op-type" : ""}`}><dt>{field.label}</dt><dd>{hasValue(value) ? <>{field.opType ? <b>{value}</b> : value}{field.unit ? <small> {field.unit}</small> : null}</> : <span className="cell-empty">—</span>}</dd>{hint}</div>;
  }
  const label = `${field.label}`;
  if (field.readOnly) return <div className="op-row"><dt>{field.label}</dt><dd><b>{value}</b></dd></div>;
  // Слово листа, которого нет в списке, остаётся выбранным — сохранение его не теряет.
  const types = [...OP_TYPES.map((item) => item.value), ...(value && !OP_TYPES.some((item) => item.value === value) ? [value] : [])];
  // Оборудование — выбором из БД.ОБ, как в таблице: свободный текст молча рвал связь операции со станком.
  const models = equipment?.[field.label];
  if (models?.length) {
    const current = value.trim();
    return <div className="op-row">
      <dt><label htmlFor={`op-${field.key}`}>{field.label}</label></dt>
      <dd><select id={`op-${field.key}`} aria-label={label} value={current} onChange={(event) => onChange!(field.key, event.target.value)}>
        <option value="">не задано</option>
        {models.map((model) => <option key={model} value={model}>{model}</option>)}
        {current && !models.includes(current) && <option value={current}>{`${current} (нет в БД.ОБ)`}</option>}
      </select></dd>
      {hint}
    </div>;
  }
  return <div className={`op-row${field.opType ? " op-type" : ""}`}>
    <dt><label htmlFor={`op-${field.key}`}>{field.label}</label></dt>
    <dd>{field.opType
      ? <select id={`op-${field.key}`} aria-label={label} value={value} onChange={(event) => onChange!(field.key, event.target.value)}>
        <option value="">не задано</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}
      </select>
      : <><input id={`op-${field.key}`} aria-label={label} value={value} onChange={(event) => onChange!(field.key, event.target.value)} />{field.unit && <small>{field.unit}</small>}</>}</dd>
    {hint}
  </div>;
}

function ParamGroup({ group, draft, onChange, equipment, children }: { group: OpGroup; draft?: Fields; onChange?: (key: string, value: string) => void; equipment?: EquipmentOptions; children?: ReactNode }) {
  const main = ["ident", "equip", "norms"].includes(group.id);
  const rows = draft ? group.fields : group.fields.filter((field) => main || field.keep || hasValue(field.value));
  if (!rows.length) return null;
  const manual = rows.some((field) => field.label.startsWith("Ручные"));
  return <div className="op-group" role={group.title ? "group" : undefined} aria-label={group.title || undefined}>{group.title && <h5>{group.title}</h5>}<dl>{rows.map((field) => <ParamRow key={field.key} field={field} draft={draft} onChange={onChange} equipment={equipment} />)}</dl>
    {children}
    {group.note && manual && <p className="op-hint">{group.note}</p>}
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
  if (!piece) return <p className="op-calc">Скорость проката не задана — время ЭТК для резки берётся из «Время операции».</p>;
  return <div className="op-calc" aria-live="polite">
    <span>На 1 шт при <label htmlFor="op-calc-l">L</label> = <input id="op-calc-l" type="text" inputMode="decimal" autoComplete="off" aria-invalid={invalid} value={length} onChange={(event) => setLength(event.target.value)} /> мм:{" "}
      {invalid ? <b className="danger-text" role="alert">длина — число не меньше 0, например 1500,5</b>
        : <><b>{seconds2(piece.total)} с</b> {piece.hands > piece.feed + piece.tool
          ? `(ручные работы ${seconds2(piece.hands)} с дольше машины ${seconds2(piece.feed + piece.tool)} с)`
          : `(подача ${seconds2(piece.feed)} с + инструмент ${seconds2(piece.tool)} с)`}</>}</span>
    <small>ЭТК считает время по длине провода, «Время операции» не применяется.</small>
  </div>;
}

/** «Параметры операции»: строка БД.ОП по группам; `draft` — режим правки. Исходные данные расчёта — свёрнуты. */
function OpParams({ fields, draft, onChange, hideName, equipment }: { fields: Fields; draft?: Fields; onChange?: (key: string, value: string) => void; hideName?: boolean; equipment?: EquipmentOptions }) {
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
    <div className="op-groups">{main.map((group) => <ParamGroup key={group.id} group={group} draft={draft} onChange={onChange} equipment={draft ? equipment : undefined}>
      {group.id === "nodes" && normBasis(linearType) === "meter" && <LinearCalc fields={draft ?? fields} />}
    </ParamGroup>)}</div>
    {raw && (draft || rawCount > 0) && <details className="op-raw">
      <summary>{raw.title}<span>{rawCount}</span></summary>
      <div className="op-groups"><ParamGroup group={{ ...raw, title: "" }} draft={draft} onChange={onChange} /></div>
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

export function OperationCard({ code, name, template, op, canEditTemplate, canEditOp, onBack, onSaveTemplate, onOpSaved, onSaved, equipment, initialEdit = false, archive }: {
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
}) {
  const [editing, setEditing] = useState(initialEdit);
  const [draft, setDraft] = useState<Fields>(() => (initialEdit ? { ...(op?.fields ?? {}) } : {}));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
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

  function startEdit() { setDraft({ ...fields }); setError(""); setEditing(true); }
  const change = (key: string, value: string) => setDraft((current) => ({ ...current, [key]: value }));
  /** «Отмена» с изменёнными параметрами переспрашивает, как правка шагов: молча правка не пропадает. */
  function cancel() {
    if (dirtyParams && !window.confirm("Выйти без сохранения? Изменённые параметры операции пропадут.")) return;
    setEditing(false);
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
    if (!templateChanged) {
      const wrote = await saveOp();
      setEditing(false);
      if (wrote) onSaved?.(code);
      return;
    }
    const edits = op && opEditable ? changedFields(op.fields, withCycleTimes(draft)) : [];
    await onSaveTemplate(templateDraft, op ? { op_record_id: op.id, op_edits: edits } : { op_edits: [] });
    setEditing(false);
    onSaved?.(code);
  }

  async function saveParamsOnly() {
    setBusy(true); setError("");
    try {
      const wrote = await saveOp();
      setEditing(false);
      if (wrote) onSaved?.(code);
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Параметры операции не сохранены"); }
    finally { setBusy(false); }
  }

  const params = (edit: boolean, hideName = false): ReactNode => op ? <OpParams fields={fields} draft={edit && opEditable ? draft : undefined} onChange={change} hideName={hideName} equipment={choices} /> : null;

  if (editing && template && templateEditable) {
    const initial = editDraft(template.name, template.document);
    return <TcCardEditForm
      code={template.code}
      initial={initial}
      saveNote={usageSaveNote(usage)}
      saveLabel="Сохранить шаблон"
      context={{ chips: params(true, true) }}
      onCancel={cancel}
      onSave={(templateDraft) => saveBoth(templateDraft, initial)}
    />;
  }

  const head = (actions?: ReactNode) => <div className={`tr-head${actions ? " with-act" : ""}`}>
    <div><small>Операция</small><b className="tr-code">{code}</b></div>
    <div className="tr-head-name"><small>Наименование</small><b>{template?.name || name || "—"}</b></div>
    <div><small>Время операции</small><b>{byLength ? "по длине провода" : template
      ? (template.norms_known === false ? "справочник не загружен" : norms ? seconds(norms.operation_seconds || fields.tOp, type) : <span className="danger-text">нет в БД.ОП</span>)
      : seconds(fields.tOp, type)}</b></div>
    <div><small>Подготовка</small><b>{seconds(norms?.setup_seconds || fields.tPrep, type, true)}</b></div>
    {actions && <div className="tr-head-act">{actions}</div>}
  </div>;

  if (editing) {
    // Шаблона нет или права на него нет — правятся только параметры строки БД.ОП.
    return <article className="panel template-detail tr-paper" aria-label="Правка параметров операции">
      {head()}
      {params(true)}
      <div className="tc-bar op-bar">
        {error && <span className="error-banner tc-error" role="alert">{error}</span>}
        <button className="secondary" type="button" onClick={cancel}>Отмена</button>
        <button className="primary" type="button" disabled={busy} onClick={() => void saveParamsOnly()}>{busy ? "Сохраняю…" : "Сохранить"}</button>
      </div>
    </article>;
  }

  return <article className="panel template-detail tr-paper">
    {head(<><button className="secondary" onClick={onBack}>← Все операции</button>{(templateEditable || opEditable) && <button className="primary" onClick={startEdit}>Править</button>}{archive?.canEdit && <button className="secondary" onClick={archive.onOpen}>{archive.archived ? "Вернуть из архива" : "В архив"}</button>}</>)}
    {archive?.archived && <div className="warning-inline" role="status"><strong>Операция в архиве</strong>{archive.reason ? ` — ${archive.reason}` : ""}{archive.by ? ` (${archive.by}${archive.at ? `, ${formatDay(archive.at)}` : ""})` : ""}. Её нет в выборе операций; выданные ЭТК и нормы времени работают как раньше.</div>}
    {!template && <div className="warning-inline">Шаблона листа (БД.ТК) у этой операции нет: шагов, оснастки и контроля нет.</div>}
    {template?.document.safety && <div className="warning-inline"><strong>Требование безопасности</strong><br />{template.document.safety.replace(SAFETY_HEAD, "")}</div>}
    {template && <OperationUsageBlock state={usage} />}
    {params(false)}
    {template && <>
      <section className="tr-block" aria-label="Оснастка и расходники"><h4>Оснастка и расходники</h4><ToolingBySection tooling={template.document.tooling} /></section>
      <Steps template={template} />
      {template.document.defects && <DefectsView text={template.document.defects} code={template.code} alwaysOpen />}
      {template.changed_at && <div className="tr-foot">{`Изменено ${new Date(template.changed_at).toLocaleString("ru-RU")}${template.changed_by ? ` · ${template.changed_by}` : ""}`}</div>}
    </>}
  </article>;
}
