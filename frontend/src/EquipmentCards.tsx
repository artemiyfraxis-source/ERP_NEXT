import { useEffect, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import { api, failureText, referencesApi, type CrimpCodes, type CrimpTargets, type EquipmentLinksReport, type EquipmentModelInfo, type EquipmentRole, type EquipmentScreenGroup, type TechOperationRecord } from "./api";
import { EQUIPMENT_TABS, type EquipmentTab } from "./referenceTabs";
import { filledIn, useColumnRemoval } from "./CustomColumn";
import { PageWindow } from "./PageWindow";
import { CrimpLinks } from "./CrimpLinks";
import { DataTable, type DataColumn } from "./DataTable";
import { dropJunkColumns } from "./junkColumns";
import {
  APPLICATOR_TYPE, CODE_KEY, CRIMP_TOOL_TYPE, CRIMP_TYPES, INV_KEY, MATRIX_TYPE, applicatorKindOf, codeOf, crimpTypeOfCode, NAME_KEYS, TARGETS_KEY, TOOL_KEY, crimpRecord, groupModels,
  ROLE_LABELS, crimpLines, instrumentFieldValue, inventoryRange, invOf, nameOf, operationsOfModel, pick, placeOf, servedBy, servedUnits, typeOf,
  type EquipmentModel,
} from "./equipmentModel";
import "./equipmentPanel.css";
import "./referenceCards.css";
import { headerLabel, valueLabel } from "./referenceLabels";
import { EquipmentUnlinked, ServesEditor } from "./EquipmentLinks";
import { useLeaveAsk } from "./EditSection";
import { countLabel, formatRecordedDay } from "./format";
import { LazyPart, lazyPart } from "./lazySection";

// Окно профилей маркировки (и печати с ним) — по щелчку.
const MarkingProfilesWindow = lazyPart(() => import("./MarkingProfilesWindow"), (module) => module.MarkingProfilesWindow);

/** БД.ОБ: the list is one row per model (owner 12.10.2026: «дубли одного и того же свернуть»), a row opens the machine
    card in a window over the list (the pick lives in `?equipment=`) — instances with «Ещё такой же», the БД.ОП operations
    tied to the model, what a crimp tool or a matrix crimps, the economics. The raw 21-column row stays under «Прочее».
    Values can be edited in the card; the complete record form and per-unit deletion are also available; a model value (name, article,
    economy, «Прочее») is written to every unit of the model, a unit's own value (inv. №, №, place, code) — to that
    unit. Operations are tied in the operation's card (БД.ОП «Машина» / «Инструмент» / «Апликаторы / модули»): here they
    are only listed. */

// DB_SCHEMA keys the importer stores next to the sheet's own columns — shown once, by the sheet header.
const SCHEMA_KEYS = new Set(["baseValue", "obType"]);
// «Кто налаживает» станок (владелец 20.11.2026): значение API → подпись.
type SetupBy = "operator" | "technician";
const SETUP_BY_LABELS: Record<SetupBy, string> = { operator: "Сам оператор", technician: "Наладчик" };
const SHOWN_KEYS = new Set(["Тип", "Наменование", "Наименование", "Полное наименование ", "Полное наименование", "Артикул", "Производитель",
  "Расположение", "Инв. номер", "№", "Для базы", "Описание", CODE_KEY, TOOL_KEY, TARGETS_KEY]);
const ECONOMY = /^(стоимость|коэффициент|[cс]рок окупаемости|кол-во сек|желаемый срок|потребление)/i;
const isEconomy = (key: string) => ECONOMY.test(key.trim());
const opNumber = (op: TechOperationRecord) => pick(op.fields, "Номер", "opNumber");
const opName = (op: TechOperationRecord) => pick(op.fields, "Название", "opName");
// Passport of the model: the sheet column each line edits (the first one the record has).
const PASSPORT: Array<[string, string[]]> = [["Наименование", NAME_KEYS], ["Артикул", ["Артикул"]], ["Производитель", ["Производитель"]],
  ["Тип", ["Тип"]], ["Описание", ["Описание"]]];

type SaveValue = (key: string, value: string) => Promise<void>;

function CrimpCell({ parts }: { parts: ReturnType<typeof crimpLines> }) {
  const [expanded, setExpanded] = useState(false);
  return <div className="eq-crimp-list" translate="no">
    {(expanded ? parts : parts.slice(0, 6)).map((part, index) => <span key={index}>
      {index > 0 && ", "}<span title={part.doubtful ? "связь под вопросом в БД.ТЕР" : undefined}>{part.text}</span>
    </span>)}
    {parts.length > 6 && <> <button type="button" className="link-button eq-crimp-toggle" aria-expanded={expanded}
      onClick={(event) => { event.stopPropagation(); setExpanded((value) => !value); }}>
      {expanded ? "свернуть" : `ещё ${parts.length - 6}`}
    </button></>}
  </div>;
}

/** A value edited in place: a click turns it into a field; Enter or leaving the field writes it, Esc puts it back. */
export function InlineValue({ label, value, display, editable, multiline, onSave }: {
  label: string; value: string; display?: ReactNode; editable: boolean; multiline?: boolean; onSave: (value: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  if (!editable) return <>{display ?? (value || "—")}</>;
  if (draft === null) {
    return <button type="button" className="eq-val" aria-label={`${label}: ${value || "не задано"} — править`} onClick={() => setDraft(value)}>
      {display ?? (value || <span className="cell-empty">—</span>)}
    </button>;
  }
  const commit = () => { const next = draft.trim(); setDraft(null); if (next !== value.trim()) void onSave(next); };
  const keys = (event: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setDraft(null); }
    if (event.key === "Enter" && !(multiline && event.shiftKey)) { event.preventDefault(); commit(); }
  };
  return multiline
    ? <textarea className="eq-input" aria-label={label} autoFocus rows={3} value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={commit} onKeyDown={keys} />
    : <input className="eq-input" aria-label={label} autoFocus value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={commit} onKeyDown={keys} />;
}

function filled(fields: Record<string, string>, keep: (key: string) => boolean): Array<[string, string]> {
  return Object.entries(fields).filter(([key, value]) => keep(key) && !SCHEMA_KEYS.has(key) && String(value ?? "").trim()
    && String(value).trim().toUpperCase() !== "FALSE");
}
// Values the sheet computes: read-only, marked as derived.
const DERIVED = /окупаемост|стоимость 1 сек/i;
function EconomyList({ items, save }: { items: Array<[string, string]>; save?: SaveValue }) {
  return <dl className="eq-econ">{items.map(([key, value]) => {
    const derived = DERIVED.test(key);
    return <div key={key} className={derived ? "derived" : undefined}>
      <dt>{headerLabel(key)}</dt>
      <dd className="tnum"><InlineValue label={headerLabel(key)} value={value} display={valueLabel(key, value)} editable={Boolean(save) && !derived}
        onSave={(next) => save!(key, next)} />{derived && <span className="eq-calc" title="Считается по таблице, здесь не правится">расчёт</span>}</dd>
    </div>;
  })}</dl>;
}
function FieldList({ items, save }: { items: Array<[string, string]>; save?: SaveValue }) {
  return <dl className="op-fields">{items.map(([key, value]) => <div key={key}><dt>{headerLabel(key)}</dt><dd className="pre-line">{
    /^https?:\/\//.test(value.trim()) && !save ? <a href={value.trim()} target="_blank" rel="noreferrer">{value.trim()}</a>
      : <InlineValue label={headerLabel(key)} value={value} display={valueLabel(key, value)} editable={Boolean(save)} multiline={value.length > 60} onSave={(next) => save!(key, next)} />
  }</dd></div>)}</dl>;
}

export function EquipmentCards({ records, operations, canEdit, onEdit, onCreate, onChanged, onNotice, onError, focusId, primary, columnTools, editor, onSelect, onCancelEdit, tab = "ob", ownColumns = [], familyRecords = records, fieldColumns = [] }: {
  fieldColumns?: string[];
  tab?: EquipmentTab;
  ownColumns?: string[];
  familyRecords?: TechOperationRecord[];
  records: TechOperationRecord[];
  operations: TechOperationRecord[];
  canEdit: boolean;
  onEdit: (record: TechOperationRecord) => void;
  onCreate: (preset?: Record<string, string>) => void;
  onChanged: () => void;
  onNotice: (message: string) => void;
  onError: (message: string) => void;
  /** A record to open (from the «Аппликатор» link in БД.ТЕР). */
  focusId?: string;
  /** «+ Запись» — последней справа в строке инструментов списка (стандарт списка, RD8). */
  primary?: ReactNode;
  /** «+ Столбец» — в окне «Колонки». */
  columnTools?: ReactNode;
  /** The edit / create form: shown in a window over the list (owner 14.10: edit forms open as windows). */
  editor?: ReactNode;
  /** A row was picked or the card closed: the page drops an open editor. */
  onSelect?: () => void;
  /** Esc in the edit window: the page drops the editor (same as its «Отмена»). */
  onCancelEdit?: () => void;
}) {
  const [openId, setOpenId] = useState(() => focusId || new URLSearchParams(window.location.search).get("equipment") || "");
  const [busy, setBusy] = useState(false);
  const [markingUnits, setMarkingUnits] = useState<string[]>([]);
  const [codes, setCodes] = useState<CrimpCodes | null>(null);
  const [targets, setTargets] = useState<CrimpTargets | null>(null);
  const [targetsError, setTargetsError] = useState("");
  const withTargets = ["ob_applicators", "ob_dies", "ob_tools"].includes(tab);
  useEffect(() => {
    if (!withTargets) return;
    let live = true;
    setTargets(null); setTargetsError("");
    referencesApi.crimpTargets().then((result) => { if (live) setTargets(result); }).catch((reason) => {
      if (live) setTargetsError(failureText(reason, "Не удалось загрузить связи обжима"));
    });
    return () => { live = false; };
  }, [records, withTargets]);
  const targetsByModel = useMemo(() => new Map(groupModels(records).map((model) => [model.key, crimpLines(model, targets?.by_code ?? {})])), [records, targets]);
  // Roles / counts of the models and the «Без привязки» report come from the server (links by id, migration 0171).
  const [infos, setInfos] = useState<EquipmentModelInfo[]>([]);
  const [screenGroups, setScreenGroups] = useState<EquipmentScreenGroup[]>([]);
  const [report, setReport] = useState<EquipmentLinksReport | null>(null);
  const [reportError, setReportError] = useState("");
  const [view, setView] = useState<"all" | "unlinked">("all");
  const [problemKind, setProblemKind] = useState("");
  const [deleteId, setDeleteId] = useState("");
  const removal = useColumnRemoval(tab, canEdit, (name) => filledIn(records, name), () => onChanged());
  // The picked machine stays in the address, so a reload reopens its card (same as «Проекты» → `?project=`).
  const select = (id: string) => {
    setOpenId(id);
    onSelect?.();
    try {
      const url = new URL(window.location.href);
      if (id) url.searchParams.set("equipment", id); else url.searchParams.delete("equipment");
      window.history.replaceState(window.history.state, "", url);
    } catch { /* address is not writable */ }
  };
  useEffect(() => { if (focusId) select(focusId); }, [focusId]); // eslint-disable-line react-hooks/exhaustive-deps
  // Leaving the card — Esc, ×, a click outside, another card, the record's editor — asks while «Обслуживает» holds an unsaved pick.
  const [leave, askLeave] = useLeaveAsk();
  const leaveCard = (proceed: () => void) => leave(proceed, "equipment-card");
  useEffect(() => {
    let live = true;
    referencesApi.crimpCodes().then((result) => { if (live) setCodes(result); }).catch(() => { if (live) setCodes(null); });
    return () => { live = false; };
  }, [records]);
  useEffect(() => {
    let live = true;
    referencesApi.equipmentModels().then((result) => { if (live) { setInfos(result?.models ?? []); setScreenGroups(result?.screen_groups ?? []); } }).catch(() => { if (live) setInfos([]); });
    referencesApi.equipmentLinksReport().then((result) => { if (live) { setReport(result?.operations ? result : null); setReportError(""); } }).catch((reason) => { if (live) { setReport(null); setReportError(failureText(reason, "Не удалось загрузить связи оборудования")); } });
    return () => { live = false; };
  }, [records]);
  const infoById = useMemo(() => new Map(infos.map((info) => [info.id, info])), [infos]);
  // «Группа на экране» (владелец 21.11.2026): группа модели на экране «Оборудование»; пусто — решают операции.
  const groupLabels = useMemo(() => new Map(screenGroups.map((group) => [group.code, group.label])), [screenGroups]);
  const screenGroupOf = (model: EquipmentModel) => {
    const info = model.id ? infoById.get(model.id) : undefined;
    return info && info.screen_group !== undefined ? info.screen_group : model.screenGroup;
  };
  const screenGroupLabel = (model: EquipmentModel) => { const code = screenGroupOf(model); return code ? groupLabels.get(code) ?? code : ""; };
  // «Показывать в «Оборудовании»» (владелец 19.11.2026, миграция 0206): станок вкладки «Оборудование» выходит на экран
  // «Производство → Оборудование». Галочка — у каждого экземпляра; правка — с правом на справочник, пишется в журнал.
  const [shownIds, setShownIds] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (tab !== "ob") return;
    let live = true;
    referencesApi.equipmentShown().then((result) => { if (live) setShownIds(new Set(result?.ids ?? [])); })
      .catch(() => { if (live) setShownIds(null); });
    return () => { live = false; };
  }, [records, tab]);
  const setShown = (item: TechOperationRecord, shown: boolean) => guarded(async () => {
    await api(`/api/references/equipment/${encodeURIComponent(item.id)}/shown`, { method: "PUT", body: JSON.stringify({ shown }) });
    setShownIds((ids) => { const next = new Set(ids ?? []); if (shown) next.add(item.id); else next.delete(item.id); return next; });
  }, `${invOf(item) || "Экземпляр"}: ${shown ? "показывается" : "не показывается"} в «Оборудовании»`);
  // «Кто налаживает» (владелец 20.11.2026, миграция 0213): «Сам оператор» у всех станков, пока не выбран «Наладчик».
  // Задания для наладчика — только там, где станок говорит «Наладчик»; запуск задания наладку не ждёт.
  const [technicianIds, setTechnicianIds] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (tab !== "ob") return;
    let live = true;
    referencesApi.equipmentSetupBy().then((result) => { if (live) setTechnicianIds(new Set(result?.technician_ids ?? [])); })
      .catch(() => { if (live) setTechnicianIds(null); });
    return () => { live = false; };
  }, [records, tab]);
  const setSetupBy = (item: TechOperationRecord, setupBy: SetupBy) => guarded(async () => {
    await api(`/api/references/equipment/${encodeURIComponent(item.id)}/setup-by`, { method: "PUT", body: JSON.stringify({ setup_by: setupBy }) });
    setTechnicianIds((ids) => { const next = new Set(ids ?? []); if (setupBy === "technician") next.add(item.id); else next.delete(item.id); return next; });
  }, `${invOf(item) || "Экземпляр"}: налаживает ${SETUP_BY_LABELS[setupBy].toLowerCase()}`);
  const setupByOf = (model: EquipmentModel) => {
    if (!technicianIds) return "";
    const labels = [...new Set(model.items.map((item) => SETUP_BY_LABELS[technicianIds.has(item.id) ? "technician" : "operator"]))];
    return labels.length === 1 ? labels[0] : "по-разному";
  };
  const shownOf = (model: EquipmentModel) => {
    const count = model.items.filter((item) => shownIds?.has(item.id)).length;
    return !shownIds ? "" : count === 0 ? "нет" : count === model.items.length ? "да" : `${count} из ${model.items.length}`;
  };

  const models = useMemo(() => groupModels(records).sort((a, b) => Number(!a.name) - Number(!b.name)), [records]);
  // Matrices that name one of the model's inventory numbers in «Для инструмента».
  const matricesOf = (model: EquipmentModel) => familyRecords.filter((record) => typeOf(record) === MATRIX_TYPE
    && model.items.some((item) => invOf(item) && pick(record.fields, TOOL_KEY) === invOf(item)));
  const opsOf = (model: EquipmentModel) => operationsOfModel(model, operations);
  const open = openId ? groupModels(familyRecords).find((model) => model.items.some((item) => item.id === openId)) : undefined;
  const openKey = open?.key;
  async function guarded(action: () => Promise<unknown>, done: string) {
    if (busy) return;
    setBusy(true);
    try { await action(); onNotice(done); onChanged(); } catch (reason) { onError(failureText(reason, "Не записано")); } finally { setBusy(false); }
  }
  // «Обслуживает» keeps its ticks and says a refusal itself, so it goes back to the list; the page's banner keeps it too,
  // for a card closed before the answer.
  async function saveServes(unit: TechOperationRecord, unitIds: string[]) {
    setBusy(true);
    try {
      await referencesApi.setEquipmentServes(unit.id, unitIds);
      onNotice(`${invOf(unit) || "Экземпляр"}: «Обслуживает» записано`);
      onChanged();
    } catch (reason) {
      onError(failureText(reason, "Не записано"));
      throw reason;
    } finally { setBusy(false); }
  }

  let panel: ReactNode = null;
  if (editor) {
    panel = <PageWindow label="Правка оборудования" size="m" close={() => onCancelEdit?.()}>
      <article className="panel eq-card eq-editor">{editor}</article>
    </PageWindow>;
  } else if (open) {
    const model = open;
    const linked = opsOf(open);
    const last = open.items[open.items.length - 1];
    const crimp = CRIMP_TYPES.includes(open.type) ? crimpRecord(open) : undefined;
    const economy = filled(last.fields, isEconomy);
    const rest = filled(last.fields, (key) => !SHOWN_KEYS.has(key) && !isEconomy(key)
      && instrumentFieldValue(key, last.instrument_passport, Boolean(last.instrument_id)) === undefined);
    const place = open.places.map((item) => valueLabel("Расположение", item)).join(", ");
    const subtitle = [open.article, open.maker, open.type, place].filter(Boolean).join(" · ");
    // A model value goes to every unit that differs (each with its own old value); a unit's own value — to that unit.
    const saveModel: SaveValue = (key, value) => guarded(async () => {
      for (const item of model.items) {
        const old = item.fields[key] ?? "";
        if (old.trim() !== value) {
          const keys = NAME_KEYS.includes(key) ? NAME_KEYS.filter((name) => name in item.fields) : [key];
          await referencesApi.editRecord(item.id, keys.map((field) => ({ field, old: item.fields[field] ?? "", value })));
        }
      }
    }, model.items.length > 1 ? `Записано на все экземпляры: ${model.items.length}` : "Записано");
    const saveUnit = (item: TechOperationRecord): SaveValue => (key, value) =>
      guarded(() => referencesApi.editRecord(item.id, [{ field: key, old: item.fields[key] ?? "", value }]), `${invOf(item) || "Экземпляр"}: записано`);
    const passport = PASSPORT.map(([label, keys]) => [label, keys.find((key) => key in last.fields)] as const)
      .filter((entry): entry is readonly [string, string] => Boolean(entry[1]));
    const unitCell = (item: TechOperationRecord, key: string, label: string, shown?: string) => key in item.fields || (key === CODE_KEY && typeOf(item) === APPLICATOR_TYPE)
      ? <InlineValue label={`${label} ${invOf(item)}`} value={pick(item.fields, key)} display={shown} editable={canEdit} onSave={(next) => saveUnit(item)(key, next)} />
      : (shown || "—");

    // Коды терминалов есть только у обжимного инструмента, матриц и аппликаторов (owner 12.10, 29.10.2026).
    const withCodes = CRIMP_TYPES.includes(open.type);
    panel = <PageWindow label="Карточка оборудования" size="l" dismissable close={() => leaveCard(() => select(""))}>
      <article className="panel eq-card eq-model">
        <header className="eq-head">
          <div className="eq-title"><b>{open.name || "—"}</b>{subtitle && <span className="muted">{subtitle}</span>}</div>
          <div className="eq-head-act">
            {canEdit && open.type !== APPLICATOR_TYPE && invOf(last) && <button type="button" className="secondary small" disabled={busy}
              onClick={() => void guarded(async () => { const copy = await referencesApi.duplicateRecord(last.id); select(copy.id); }, "Добавлен ещё один экземпляр")}>Ещё такой же</button>}
            <button type="button" className="eq-close" aria-label="Закрыть карточку" title="Закрыть (Esc)" onClick={() => leaveCard(() => select(""))}>×</button>
          </div>
        </header>
        {model.items.some((item) => item.tab === "ob_measuring") && <div className="tr-block"><h4>Реестр средств измерений</h4>{model.items.map((item) => <p key={item.id}><b className="tnum">{invOf(item)}</b> · {item.instrument_passport
          ? `${item.instrument_passport.status} · заводской № ${item.instrument_passport.serial_number || "—"} · поверка ${item.instrument_passport.verification_number || "—"} · ${formatRecordedDay(item.instrument_passport.verified_at)} — ${formatRecordedDay(item.instrument_passport.verification_due)}`
          : item.instrument_id ? "Связь требует проверки в реестре" : "Связь с реестром не установлена"}</p>)}</div>}
        <div className="tr-block"><h4>Вид</h4>
          <div className="eq-role">
            {canEdit && model.id
              ? <select aria-label="Вид оборудования" value={model.role} disabled={busy}
                onChange={(event) => void guarded(() => referencesApi.setEquipmentRole(model.id, event.target.value as EquipmentRole), "Вид записан")}>
                <option value="operational">{ROLE_LABELS.operational}</option>
                <option value="supporting">{ROLE_LABELS.supporting}</option>
              </select>
              : <b>{ROLE_LABELS[model.role]}</b>}
            {model.id && infoById.get(model.id)?.role_confirmed === false && <span className="tone-warn eq-unconfirmed">не подтверждён</span>}
            {canEdit && model.id && infoById.get(model.id)?.role_confirmed === false && <button type="button" className="secondary small" disabled={busy}
              onClick={() => void guarded(() => referencesApi.setEquipmentRole(model.id, model.role), "Вид подтверждён")}>Подтвердить</button>}
          </div>
          {tab === "ob" && model.id && <div className="eq-role" style={{ marginTop: 8 }}>
            <span style={{ color: "var(--muted-foreground)" }}>Группа на экране</span>
            {canEdit
              ? <select aria-label="Группа на экране" value={screenGroupOf(model) ?? ""} disabled={busy}
                onChange={(event) => void guarded(async () => {
                  const saved = await referencesApi.setEquipmentScreenGroup(model.id, event.target.value || null);
                  const group = saved && saved.screen_group !== undefined ? saved.screen_group : event.target.value || null;
                  setInfos((list) => list.some((info) => info.id === model.id)
                    ? list.map((info) => info.id === model.id ? { ...info, screen_group: group } : info) : list);
                }, "Группа на экране записана")}>
                <option value="">авто</option>
                {screenGroups.map((group) => <option key={group.code} value={group.code}>{group.label}</option>)}
              </select>
              : <b>{screenGroupLabel(model) || "авто"}</b>}
          </div>}
          {tab === "ob" && model.id && (!screenGroupOf(model) || model.items.length > 1) && <p className="eq-hint">
            {[!screenGroupOf(model) && "Авто — группа по названию и операциям.",
              model.items.length > 1 && `Группа действует на все ${model.items.length} ед. модели.`].filter(Boolean).join(" ")}</p>}
          {model.role === "supporting" && <p className="eq-hint">Обеспечивающее оборудование не бывает машиной операции — оно обслуживает машины.</p>}
        </div>
        {model.role === "supporting" && <ServesEditor key={model.key} model={model} records={familyRecords} canEdit={canEdit} busy={busy} save={saveServes} />}
        {model.role === "operational" && model.items.some((item) => servedBy(item, familyRecords).length > 0) && <div className="tr-block"><h4>Обслуживают</h4>
          <div className="tr-chips">{[...new Map(model.items.flatMap((item) => servedBy(item, familyRecords)).map((unit) => [unit.id, unit])).values()].map((unit) =>
            <button key={unit.id} type="button" className="eq-op eq-chip-btn" onClick={() => select(unit.id)}><span className="tnum">{invOf(unit)}</span> {nameOf(unit)}</button>)}</div></div>}
        {canEdit && passport.length > 0 && <div className="tr-block"><h4>Модель{open.items.length > 1 && <span>правка — на все экземпляры</span>}</h4>
          <dl className="op-fields">{passport.map(([label, key]) => <div key={key}><dt>{label}</dt><dd className="pre-line">
            <InlineValue label={label} value={pick(last.fields, key)} display={key === "Тип" ? valueLabel(key, pick(last.fields, key)) : undefined} editable
              multiline={key === "Описание"} onSave={(next) => saveModel(key, next)} /></dd></div>)}</dl></div>}
        {!canEdit && pick(last.fields, "Описание") && <p className="eq-line pre-line">{pick(last.fields, "Описание")}</p>}

        <div className="tr-block"><h4>Экземпляры <span>{open.items.length}</span></h4>
          {open.items.some((item) => ["ОБ.101", "ОБ.102"].includes(invOf(item))) && <button type="button" className="secondary small" aria-haspopup="dialog"
            onClick={() => setMarkingUnits(open.items.map((item) => item.id))}>Профили маркировки</button>}
          <table className="eq-table"><thead><tr><th>Инв. №</th><th className="num">№</th><th>Расположение</th>{withCodes && <th>Код терминалов</th>}{tab === "ob" && shownIds && <th>В «Оборудовании»</th>}{tab === "ob" && technicianIds && <th>Кто налаживает</th>}{canEdit && <th aria-label="Действия" />}</tr></thead>
            <tbody>{open.items.map((item) => <tr key={item.id}>
              <td className="tnum"><b>{typeOf(item) === APPLICATOR_TYPE ? invOf(item) || "—" : unitCell(item, INV_KEY, "Инв. №", invOf(item))}</b></td><td className="tnum num">{unitCell(item, "№", "№")}</td>
              <td>{unitCell(item, "Расположение", "Расположение", valueLabel("Расположение", placeOf(item)))}</td>
              {withCodes && <td className="tnum">{unitCell(item, CODE_KEY, "Код терминалов")}</td>}
              {tab === "ob" && shownIds && <td><label className="check-inline"><input type="checkbox" checked={shownIds.has(item.id)} disabled={!canEdit || busy}
                aria-label={`Показывать ${invOf(item) || "экземпляр"} в «Оборудовании»`} onChange={(event) => void setShown(item, event.target.checked)} />
                {shownIds.has(item.id) ? "показывать" : "нет"}</label></td>}
              {tab === "ob" && technicianIds && <td>{canEdit
                ? <select aria-label={`Кто налаживает ${invOf(item) || "экземпляр"}`} value={technicianIds.has(item.id) ? "technician" : "operator"} disabled={busy}
                  onChange={(event) => void setSetupBy(item, event.target.value as SetupBy)}>
                  <option value="operator">{SETUP_BY_LABELS.operator}</option>
                  <option value="technician">{SETUP_BY_LABELS.technician}</option>
                </select>
                : SETUP_BY_LABELS[technicianIds.has(item.id) ? "technician" : "operator"]}</td>}
              {canEdit && <td><button type="button" className="secondary small danger-link" aria-label={`Удалить ${invOf(item) || "экземпляр"}`} disabled={busy} onClick={() => setDeleteId(item.id)}>Удалить</button></td>}
            </tr>)}</tbody></table>
        </div>

        {model.role !== "supporting" && <div className="tr-block"><h4>Операции <span>{linked.length}</span></h4>
          {linked.length ? <ul className="eq-ops">{linked.map((op) => <li key={op.id}>
            <span className="eq-op-line"><b>{opName(op) || opNumber(op)}</b>{op.archived && <> <span className="muted">· в архиве</span></>}
              {opName(op) && opNumber(op) && <small className="eq-op-code tnum">{opNumber(op)}</small>}</span></li>)}</ul>
            : <div className="empty">{operations.length ? "Операций с этой моделью нет." : "БД.ОП не загружена."}</div>}
          <p className="eq-hint">Привязка — в таблице операций (ячейка «Машина») и в карточке операции; связь держится за моделью, а не за названием.</p>
        </div>}

        {open.type !== MATRIX_TYPE && matricesOf(open).length > 0 && <div className="tr-block"><h4>Матрицы к этому инструменту <span>{matricesOf(open).length}</span></h4>
          <div className="tr-chips">{matricesOf(open).map((matrix) => <button key={matrix.id} type="button" className="eq-op eq-chip-btn" onClick={() => leaveCard(() => select(matrix.id))}>
            <span className="tnum">{invOf(matrix)}</span> {nameOf(matrix)}</button>)}</div></div>}

        {crimp && <CrimpLinks model={open} tool={crimp} siblings={familyRecords} canEdit={canEdit} onChanged={onChanged} onEditTool={(record) => leaveCard(() => onEdit(record))} />}

        {economy.length > 0 && <div className="tr-block"><h4>Экономика</h4><EconomyList items={economy} save={canEdit ? saveModel : undefined} /></div>}
        {rest.length > 0 && <details className="tr-block eq-rest"><summary>Прочее <span className="muted">({rest.length})</span></summary><FieldList items={rest} save={canEdit ? saveModel : undefined} /></details>}
        {canEdit && <div className="form-actions"><button type="button" className="secondary small" onClick={() => leaveCard(() => onEdit(model.items.find((item) => item.id === openId) ?? last))}>Править запись</button></div>}
      </article>
    </PageWindow>;
  }

  const columns: DataColumn<EquipmentModel>[] = [
    { key: "inv", title: "Инв. номер", value: (model) => model.items.map(invOf).filter(Boolean).join(" "),
      render: (model) => <span className="tnum" title={model.items.map(invOf).join(", ")}>{inventoryRange(model.items.map(invOf)) || "—"}</span> },
    { key: "name", title: "Наименование", value: (model) => model.name, wrap: true, minWidth: 230, maxWidth: 360 },
    { key: "count", title: "Единиц", numeric: true, width: 84, value: (model) => model.items.length, render: (model) => model.items.length > 1 ? `${model.items.length} шт.` : "1 шт." },
    { key: "type", title: "Подтип", value: (model) => pick(model.items[0].fields, "Подтип") || (model.type === CRIMP_TOOL_TYPE ? CRIMP_TOOL_TYPE : ""), filter: true },
    { key: "code", title: "Код", value: (model) => codeOf(model), render: (model) => <span className="tnum">{codeOf(model) || "—"}</span> },
    { key: "role", title: "Вид", value: (model) => ROLE_LABELS[model.role], filter: true },
    { key: "screenGroup", title: "Группа на экране", value: (model) => screenGroupLabel(model) || "авто", filter: true,
      render: (model) => screenGroupLabel(model) || <span style={{ color: "var(--muted-foreground)" }}>авто</span>,
      hint: "Группа модели на экране «Производство → Оборудование»; «авто» — группа по названию и операциям" },
    { key: "kind", title: "Вид аппликатора", value: (model) => applicatorKindOf(codeOf(model)), filter: true },
    { key: "article", title: "Артикул", value: (model) => model.article },
    { key: "maker", title: "Производитель", value: (model) => model.maker },
    { key: "place", title: "Расположение", value: (model) => model.places.map((item) => valueLabel("Расположение", item)).join(", "), filter: true },
    { key: "shown", title: "В «Оборудовании»", value: shownOf, filter: true, hint: "Галочка «Показывать в «Оборудовании»» — станок на экране «Производство → Оборудование»" },
    { key: "setupBy", title: "Кто налаживает", value: setupByOf, filter: true, hint: "«Сам оператор» или «Наладчик» — кто налаживает станок перед заданием" },
    { key: "ops", title: "Операций", numeric: true, value: (model) => opsOf(model).length, hint: "Сколько операций БД.ОП привязано к этой модели" },
    { key: TARGETS_KEY, title: "Обжимает (артикулы контактов)", wrap: true, minWidth: 230,
      value: (model) => (targetsByModel.get(model.key) ?? []).map((part) => part.text).join(", "),
      render: (model) => {
        const lines = targetsByModel.get(model.key) ?? [];
        return lines.length ? <CrimpCell key={model.key} parts={lines} />
          : targetsError ? "Не загружено" : !targets ? "Загрузка…" : "—";
      } },
  ];
  // «Требуют разбора»: модели хотя бы с одной проблемой (каждая — один раз); ячейки без модели считаются отдельными чипами.
  const problemKinds = report ? [
    { key: "operations", label: "Ячейки операций без модели", count: report.operations.length },
    { key: "tools", label: "Инструмент без единицы", count: report.tools.length },
    { key: "templates", label: "Карты без модели", count: report.templates.length },
    { key: "roles_unconfirmed", label: "Вид не подтверждён", count: report.roles_unconfirmed.length },
    { key: "models_without_units", label: "Модели без единиц", count: report.models_without_units.length },
    { key: "models_units_disagree", label: "Единицы расходятся", count: report.models_units_disagree.length },
  ] : [];
  const unlinkedCount = report ? new Set([...report.roles_unconfirmed, ...report.models_without_units, ...report.models_units_disagree].map((info) => info.id)).size : 0;
  const unlinkedCells = report ? report.operations.length + report.tools.length + report.templates.length : 0;
  // Never «0» while something waits: the unresolved cells (no model behind them) are named next to the models.
  const unlinkedText = unlinkedCells ? `${countLabel(unlinkedCount, ["модель", "модели", "моделей"])} · ${countLabel(unlinkedCells, ["ячейка", "ячейки", "ячеек"])}` : countLabel(unlinkedCount, ["модель", "модели", "моделей"]);
  const shownReport = report && problemKind ? { ...report, operations: problemKind === "operations" ? report.operations : [],
    tools: problemKind === "tools" ? report.tools : [], templates: problemKind === "templates" ? report.templates : [],
    roles_unconfirmed: problemKind === "roles_unconfirmed" ? report.roles_unconfirmed : [],
    models_without_units: problemKind === "models_without_units" ? report.models_without_units : [],
    models_units_disagree: problemKind === "models_units_disagree" ? report.models_units_disagree : [] } : report;
  const allowed = new Set(["inv", "name", "count", "maker", "place", ...(tab === "ob_applicators" ? [] : ["article"]),
    ...(withTargets ? [TARGETS_KEY] : []),
    ...(tab === "ob_applicators" ? ["kind"] : []), ...(tab === "ob" ? ["ops", "screenGroup", ...(shownIds ? ["shown"] : []), ...(technicianIds ? ["setupBy"] : [])] : []),
    ...(tab === "ob_tools" ? ["type", "code"] : []), ...(tab === "ob_dies" ? ["code"] : [])]);
  const visibleColumns = columns.filter((column) => allowed.has(column.key));
  for (const field of [...new Set([...fieldColumns, ...ownColumns])].filter((name) => !["Инв. номер", "Наименование", "Наменование", "Артикул", "Производитель", "Расположение", "Подтип", "Код в базе терминалов", TARGETS_KEY].includes(name))) visibleColumns.push({
    key: field, title: field, hidden: ["Примечание", "Мощность, кВт", "Стоимость, руб."].includes(field), export: true,
    value: (model) => [...new Set(model.items.map((item) => instrumentFieldValue(field, item.instrument_passport, Boolean(item.instrument_id)) ?? item.fields[field] ?? ""))].join(" · "),
    remove: ownColumns.includes(field) ? removal.removeOf(field) : undefined,
    edit: canEdit && field !== TARGETS_KEY ? { enabled: (model) => model.items.every((item) => instrumentFieldValue(field, item.instrument_passport, Boolean(item.instrument_id)) === undefined), value: (model) => model.items[0].fields[field] || "",
      save: async (model, value) => { for (const item of model.items) await referencesApi.editRecord(item.id,
        [{ field, old: item.fields[field] || "", value }]); onChanged(); } } : undefined,
  });
  // Пустые и одинаковые во всей вкладке столбцы («Код», «Обжимает», «Подтип», «Расположение» = ЦАР у всех) в списке не нужны.
  const shownColumns = dropJunkColumns(visibleColumns, models, {
    storageKey: `db:${tab}:models`,
    keep: ["inv", "name", "count", "article", "maker", "ops", "setupBy", ...(withTargets && !targets && !targetsError ? [TARGETS_KEY] : [])],
  });
  const missing = codes?.missing ?? [];
  return <div className="eq-split">
    <div className="eq-list">
      {withTargets && targetsError && <div className="error-banner" role="alert">{targetsError}</div>}
      {tab === "ob_applicators" && missing.length > 0 && <details className="eq-missing">
        <summary>Коды обжима без записи <span className="muted">({missing.length})</span></summary>
        <div className="eq-missing-list">{missing.map((item) => <span key={item.code} className="tr-code eq-op" title={`Указан у ${item.count} контактов в БД.ТЕР`}>
          <span className="tnum">{item.code}</span>{canEdit && <button type="button" className="eq-x" aria-label={`Создать запись для кода ${item.code}`}
            onClick={() => onCreate({ Тип: crimpTypeOfCode(item.code), [CODE_KEY]: item.code })}>＋</button>}</span>)}</div>
      </details>}
      {/* «Без привязки» — отбор-чип в строке инструментов списка; открыт — тот же чип над разбором, чтобы вернуться. */}
      {view === "unlinked" && <div className="calendar-chips" role="group" aria-label="Быстрый отбор">
        <button type="button" className="calendar-chip" aria-pressed={false} onClick={() => { setView("all"); setProblemKind(""); }}>Все · {countLabel(models.length, ["модель", "модели", "моделей"])}</button>
        <button type="button" className={problemKind ? "calendar-chip" : "calendar-chip active"} aria-pressed={!problemKind} title={`Моделей с проблемой: ${unlinkedCount}; ещё ячеек и карт без модели: ${unlinkedCells}`} onClick={() => setProblemKind("")}>Требуют разбора · {unlinkedText}</button>
        {problemKinds.filter((kind) => kind.count > 0 || problemKind === kind.key).map((kind) => <button key={kind.key} type="button" className={problemKind === kind.key ? "calendar-chip active eq-kind-chip" : "calendar-chip eq-kind-chip"}
          aria-pressed={problemKind === kind.key} onClick={() => setProblemKind(problemKind === kind.key ? "" : kind.key)}>{kind.label} · {kind.count}</button>)}
      </div>}
      {view === "unlinked" && reportError && <div className="error-banner" role="alert">{reportError}</div>}
      {view === "unlinked" ? <EquipmentUnlinked report={shownReport} filtered={Boolean(problemKind)} canEdit={canEdit} busy={busy} records={familyRecords}
        confirm={(info) => guarded(() => referencesApi.setEquipmentRole(info.id, info.role), `${info.display || info.name}: вид подтверждён`)}
        openModel={(info) => { const unit = info.unit_ids[0]; if (unit) { setView("all"); select(unit); } }} /> : <DataTable
        rows={models}
        columns={shownColumns}
        rowKey={(model) => model.key}
        storageKey={`db:${tab}:models`}
        label={EQUIPMENT_TABS[tab]}
        exportName={EQUIPMENT_TABS[tab]}
        searchPlaceholder="Поиск: инв. номер, название, артикул, производитель…"
        onRowClick={(model) => select(model.items[0].id)}
        rowClassName={(model) => open && model.key === open.key ? "eq-selected" : ""}
        rowTitle={(model) => `Открыть: ${model.name || invOf(model.items[0])}`}
        frame
        primary={primary}
        columnTools={columnTools}
        footNote={`${countLabel(models.length, ["модель", "модели", "моделей"])} · ${records.length} шт.`}
        chips={tab === "ob" ? <button type="button" className="calendar-chip" aria-pressed={false} title={`Моделей с проблемой: ${unlinkedCount}; ещё ячеек и карт без модели: ${unlinkedCells}`} onClick={() => setView("unlinked")}>Требуют разбора · {unlinkedText}</button> : undefined}
        emptyText={records.length ? "Ничего не найдено." : canEdit ? "Записей нет — добавьте новую запись." : "Записей нет."}
      />}
    </div>
    {panel}
    {askLeave}
    {markingUnits.length > 0 && <LazyPart frame={(content) => <PageWindow label="Профили маркировки" size="table" close={() => setMarkingUnits([])}><div className="panel">
      <div className="manual-stock-head"><div><h2>Профили маркировки</h2></div><button type="button" className="win-x" aria-label="Закрыть" onClick={() => setMarkingUnits([])}>×</button></div>
      {content}</div></PageWindow>}>
      <MarkingProfilesWindow equipmentIds={markingUnits} canEdit={canEdit} close={() => setMarkingUnits([])} />
    </LazyPart>}
    {removal.dialog}
    {deleteId && <PageWindow label="Удалить экземпляр" size="confirm" close={() => setDeleteId("")}>
      <div className="panel"><p>Удалить {invOf(familyRecords.find((item) => item.id === deleteId) ?? records.find((item) => item.id === deleteId)!)}? Связанный с заданиями или оснасткой экземпляр удалить нельзя.</p>
        <div className="form-actions"><button type="button" className="primary" disabled={busy} onClick={() => void guarded(async () => {
          await referencesApi.deleteEquipment(deleteId); setDeleteId(""); select("");
        }, "Экземпляр удалён")}>Удалить</button><button type="button" className="secondary" onClick={() => setDeleteId("")}>Отмена</button></div></div>
    </PageWindow>}
  </div>;
}

