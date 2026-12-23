import { useEffect, useMemo, useRef, useState } from "react";
import { failureText, type Principal } from "./api";
import { DataTable } from "./DataTable";
import { formatMoment } from "./format";
import { shopNow, toMoment } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import { EquipmentSetupForm, type SetupOperationChoice } from "./EquipmentSetupForm";
import { EquipmentRecipeEditor } from "./EquipmentRecipeEditor";
import { EquipmentSetupTrials, checkedParameters } from "./EquipmentSetupTrials";
import { equipmentSetupApi, type SetupAction, type SetupExecutor, type SetupMachine, type SetupReadiness, type SetupOperationItem, type SetupRecipe, type SetupStatus, type SetupTask, type SetupViewer } from "./equipmentSetupApi";
import { Ob019SetupPanel } from "./Ob019SetupPanel";
import "./equipmentSetup.css";

export const isOb019 = (inventory?: string) => (inventory ?? "").replace(/\s+/g, "").toUpperCase() === "ОБ.019";

const statuses: Record<SetupStatus, string> = { New: "Назначена", InProgress: "В работе", Blocked: "Заблокирована", Ready: "Готова", Cancelled: "Отменена" };
const tones = { New: "neutral", InProgress: "info", Blocked: "warning", Ready: "success", Cancelled: "neutral" } as const;
/** Выданные операции со станком → варианты формы «Назначить наладку» (подпись и ключ даёт сервер). */
export function setupOperationChoices(items: SetupOperationItem[]): SetupOperationChoice[] {
  return items.map(item => ({
    key: `${item.production_operation_id}:${item.etk_position}`, label: item.label,
    operation: { card_id: item.card_id, card_revision: item.card_revision, production_task_id: item.production_task_id, production_operation_id: item.production_operation_id, etk_position: item.etk_position },
  }));
}

/** «просрочено 3 ч» / «просрочено 2 д» — по верному моменту конца окна; пусто, если срок не вышел или наладка закрыта. */
export function overdueText(task: SetupTask, now = shopNow().getTime()): string {
  if (!["New", "InProgress", "Blocked"].includes(task.status)) return "";
  const end = toMoment(task.planned_finish)?.getTime();
  if (end === undefined || end >= now) return "";
  const hours = Math.floor((now - end) / 3_600_000);
  return hours < 24 ? `просрочено ${Math.max(hours, 1)} ч` : `просрочено ${Math.floor(hours / 24)} д`;
}

/** Список заданий наладки; `embedded` — вкладка «Запросы на наладку» раздела «Оборудование» (без своего заголовка). */
export function EquipmentSetupPage({ principal, embedded = false }: { principal?: Principal; embedded?: boolean }) {
  const [tasks, setTasks] = useState<SetupTask[]>([]), [machines, setMachines] = useState<SetupMachine[]>([]), [operations, setOperations] = useState<SetupOperationItem[]>([]);
  // Станок задания хранится по ID экземпляра БД.ОБ (миграция 0172); показываем его инвентарный номер.
  const machineLabel = (id: string) => machines.find(item => item.id === id)?.inventory_number || "Станок не найден";
  const [viewer, setViewer] = useState<SetupViewer | null>(null), [loaded, setLoaded] = useState(false), [error, setError] = useState(""), [contextError, setContextError] = useState("");
  const [more, setMore] = useState(false), [busy, setBusy] = useState(false), [create, setCreate] = useState(false), [selected, setSelected] = useState<SetupTask | null>(null);
  const [operationsCursor, setOperationsCursor] = useState<string | null>(null), [operationsBusy, setOperationsBusy] = useState(false);
  const [refresh, setRefresh] = useState(0), [panel, setPanel] = useState(false);
  // ОБ.019 — станок с мостом в ERP: своя панель наладки (предложение, значения станка, журнал правок).
  const ob019 = machines.find(item => isOb019(item.inventory_number));
  useEffect(() => {
    let alive = true; setLoaded(false); setError(""); setContextError(""); setViewer(null); setSelected(null); setCreate(false);
    Promise.all([equipmentSetupApi.viewer(), equipmentSetupApi.tasks(), equipmentSetupApi.machines()]).then(([who, rows, catalog]) => {
      if (alive) { setViewer(who); setTasks(rows.items); setMore(rows.items.length === rows.limit); setMachines(catalog.items); }
    }).catch(reason => { if (alive) setError(failureText(reason, "Не удалось загрузить наладку")); }).finally(() => { if (alive) setLoaded(true); });
    return () => { alive = false; };
  }, [refresh, principal?.user.id, principal?.viewing, principal?.admin_mode]);
  // Что можно назначить — спрашивает мастер при открытии формы; наладчик список операций не читает вовсе.
  useEffect(() => {
    if (!create || !viewer?.can_assign) return;
    let alive = true; setOperations([]); setOperationsCursor(null); setContextError(""); setOperationsBusy(true);
    equipmentSetupApi.operations().then(result => { if (alive) { setOperations(result.items); setOperationsCursor(result.next_cursor); } })
      .catch(reason => { if (alive) setContextError(failureText(reason, "Не удалось загрузить операции со станком")); }).finally(() => { if (alive) setOperationsBusy(false); });
    return () => { alive = false; };
  }, [create, viewer?.can_assign]);
  const choices = useMemo(() => setupOperationChoices(operations), [operations]);
  // A write's answer may come without its label (`operation_info: null`, the label read failed after the commit): keep the
  // label the row already had, or ask for a reload of the list.
  const changed = (written: SetupTask) => {
    const known = tasks.find(item => item.id === written.id)?.operation_info;
    const task = written.operation_info ? written : { ...written, operation_info: known ?? null };
    setTasks(rows => rows.some(item => item.id === task.id) ? rows.map(item => item.id === task.id ? task : item) : [task, ...rows]);
    setSelected(task); setCreate(false);
    if (written.refresh && !known) setRefresh(value => value + 1);
  };
  async function moreOperations() {
    if (operationsBusy || !operationsCursor) return;
    setOperationsBusy(true); setContextError("");
    try {
      const next = await equipmentSetupApi.operations(operationsCursor);
      setOperations(rows => [...rows, ...next.items]); setOperationsCursor(next.next_cursor);
    } catch (reason) { setContextError(failureText(reason, "Не удалось загрузить следующие операции")); }
    finally { setOperationsBusy(false); }
  }
  return <div className="equipment-setup">
    <div className="page-head"><div>{!embedded && <h1>Наладка оборудования</h1>}<span className="muted">{viewer?.site || "Все доступные площадки"}</span></div><div className="setup-actions">
      <button className="secondary" disabled={!loaded || busy} onClick={() => setRefresh(value => value + 1)}>Обновить</button>
      {ob019 && viewer && <button className="secondary" onClick={() => setPanel(true)}>Наладка {ob019.inventory_number}</button>}
      {viewer?.can_assign && viewer.writable && <button className="primary" onClick={() => setCreate(true)}>Назначить наладку</button>}
    </div></div>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {!loaded ? <p className="empty">Загрузка заданий наладки…</p> : !error && <section className="panel">
      {!tasks.length ? <p className="empty">Нет заданий наладки. Мастер назначает наладку на выданную операцию со станком.</p> : <DataTable rows={tasks} rowKey={task => task.id} storageKey="equipment-setup-2" personalKey="equipment-setup-2" label="Поиск по станку, проекту или операции" onRowClick={setSelected} rowTitle={() => "Открыть наладку"} columns={[
        { key: "machine", title: "Станок", value: task => machineLabel(task.machine_id), render: task => <strong>{machineLabel(task.machine_id)}</strong> },
        { key: "project", title: "Проект", value: task => task.operation_info?.project || "—", render: task => <strong>{task.operation_info?.project || "—"}</strong> },
        { key: "item", title: "Изделие", value: task => task.operation_info?.item || "—" },
        { key: "operation", title: "Операция", value: task => task.operation_info?.operation || "Операция недоступна", grow: true, wrap: true },
        { key: "status", title: "Статус", value: task => statuses[task.status], render: task => <StatusChip tone={tones[task.status]}>{statuses[task.status]}</StatusChip>, filter: true },
        { key: "overdue", title: "Срок", value: task => overdueText(task) || "—", render: task => overdueText(task) ? <span className="trial-bad">{overdueText(task)}</span> : <span className="dash">—</span> },
        { key: "start", title: "Начало", value: task => formatMoment(task.planned_start) },
        { key: "finish", title: "Конец", value: task => formatMoment(task.planned_finish) },
        { key: "etk", title: "Опер. ЭТК", value: task => task.operation.etk_position, numeric: true },
        { key: "revision", title: "Рев.", value: task => task.operation.card_revision, numeric: true },
        { key: "recipe", title: "Версия рецепта", value: task => task.recipe.version, numeric: true },
      ]} />}
      {more && <button className="secondary" disabled={busy} onClick={async () => { setBusy(true); try { const next = await equipmentSetupApi.tasks(tasks.length); setTasks([...tasks, ...next.items]); setMore(next.items.length === next.limit); } catch (reason) { setError(failureText(reason, "Не удалось загрузить задания")); } finally { setBusy(false); } }}>Показать ещё задания</button>}
    </section>}
    {create && <EquipmentSetupForm choices={choices} close={() => setCreate(false)} saved={changed}
      moreChoices={operationsCursor ? () => void moreOperations() : undefined} loadingChoices={operationsBusy} choicesError={contextError} />}
    {panel && ob019 && viewer && <Ob019SetupPanel machineId={ob019.id} viewer={viewer} close={() => setPanel(false)} />}
    {selected && viewer && <SetupDetail key={selected.id} task={selected} viewer={viewer} machine={machines.find(item => item.id === selected.machine_id)} changed={changed} close={() => setSelected(null)} />}
  </div>;
}

function SetupDetail({ task, viewer, machine, changed, close }: { task: SetupTask; viewer: SetupViewer; machine?: SetupMachine; changed: (task: SetupTask) => void; close: () => void }) {
  const [recipe, setRecipe] = useState<SetupRecipe | null>(null), [people, setPeople] = useState<SetupExecutor[]>([]), [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [reason, setReason] = useState(""), [available, setAvailable] = useState("");
  const [notice, setNotice] = useState("");
  const [mode, setMode] = useState<"block" | "cancel" | null>(null), [editor, setEditor] = useState(false);
  const attempt = useRef({ fingerprint: "", key: "" });
  const own = viewer.writable && task.technician_id === viewer.actor_id;
  const canManage = viewer.writable && viewer.can_assign;
  // Готовность подтверждает назначенный наладчик или мастер площадки станка (владелец 19.11.2026).
  const confirms = own || (viewer.writable && Boolean(viewer.site_master) && Boolean(machine) && machine?.site === viewer.site);
  useEffect(() => {
    let alive = true; setLoaded(false);
    Promise.all([equipmentSetupApi.recipe(task.recipe.recipe_id, task.recipe.version), equipmentSetupApi.executors(task.machine_id)])
      .then(([version, executors]) => { if (alive) { setRecipe(version); setPeople(executors.items); } }).catch(value => { if (alive) setError(failureText(value, "Не удалось загрузить рецепт и исполнителя")); }).finally(() => { if (alive) setLoaded(true); });
    return () => { alive = false; };
  }, [task.recipe.recipe_id, task.recipe.version, task.machine_id]);
  const [readiness, setReadiness] = useState<SetupReadiness | null>(null);
  useEffect(() => {
    if (task.status !== "Ready") { setReadiness(null); return; }
    let alive = true;
    equipmentSetupApi.readiness(task.id).then(value => { if (alive) setReadiness(value); }).catch(() => { if (alive) setReadiness(null); });
    return () => { alive = false; };
  }, [task.id, task.status]);
  async function reload() { try { changed(await equipmentSetupApi.task(task.id)); } catch (value) { setError(failureText(value, "Не удалось обновить задание")); } }
  async function transition(action: SetupAction, override = "") {
    if (busy) return;
    if (action === "block" && (!reason.trim() || available === "")) { setError("Укажите причину и доступность станка"); return; }
    if (action === "cancel" && !reason.trim()) { setError("Укажите причину отмены"); return; }
    const fingerprint = JSON.stringify([task.id, task.version, action, reason, available, override]);
    if (attempt.current.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() };
    setBusy(true); setError("");
    try { changed(override
      ? await equipmentSetupApi.transition(task, action, attempt.current.key, override, null, true)
      : await equipmentSetupApi.transition(task, action, attempt.current.key, action === "block" || action === "cancel" ? reason : "", action === "block" ? available === "yes" : null)); setMode(null); setReason(""); }
    catch (value) { setError(failureText(value, "Не удалось изменить статус")); } finally { setBusy(false); }
  }
  const info = task.operation_info, technician = people.find(person => person.id === task.technician_id)?.name || (loaded ? "Недоступен в текущем списке" : "Загрузка…");
  const fact = (title: string, value: string | number) => <div><dt>{title}</dt><dd>{value}</dd></div>;
  const settings = recipe ? [...recipe.geometry, ...recipe.panel_settings].filter(field => !checkedParameters({ geometry: [field], panel_settings: [] }).length) : [];
  return <PageWindow label="Задание наладки" close={() => { if (!busy) close(); }} size="table"><div className="panel equipment-setup">
    <div className="page-head"><div className="setup-title"><h2>{machine?.inventory_number || "Станок не найден"} · {machine?.name || "Наладка оборудования"}</h2><StatusChip tone={tones[task.status]}>{statuses[task.status]}</StatusChip></div><button className="secondary" disabled={busy} onClick={close}>Закрыть</button></div>
    <dl className="setup-facts">
      {fact("Проект", info?.project || "—")}{fact("Изделие", info?.item || "—")}{fact("Операция", info?.operation || "Операция недоступна")}{fact("Операция ЭТК", task.operation.etk_position)}{fact("Ревизия ЭТК", task.operation.card_revision)}
      {fact("Начало", formatMoment(task.planned_start))}{fact("Конец", formatMoment(task.planned_finish))}{fact("Рецепт", recipe?.title || (loaded ? "—" : "Загрузка…"))}{fact("Версия рецепта", task.recipe.version)}{fact("Наладчик", technician)}
    </dl>
    {task.status === "Blocked" && <p className="warning-inline">{task.blocked_reason} · {task.blocked_machine_available ? "Станок освобождён" : "Станок остаётся занят"}. Наладчик освобождён.</p>}
    {error && <div className="error-banner" role="alert">{error} <button className="secondary small" disabled={busy} onClick={() => void reload()}>Обновить задание</button></div>}
    {notice && <p className="success-banner" role="status">{notice}</p>}
    {own && task.status === "New" && <p className="setup-next"><b>Дальше:</b> нажмите «Начать наладку», выставьте станок по рецепту и запишите пробы.</p>}
    <div className="setup-actions">
      {own && task.status === "New" && <button className="primary" disabled={busy} onClick={() => void transition("start")}>Начать наладку</button>}
      {own && task.status === "Blocked" && <button className="primary" disabled={busy} onClick={() => void transition("resume")}>Продолжить наладку</button>}
      {own && task.status === "InProgress" && <button className="secondary" disabled={busy} onClick={() => setMode("block")}>Заблокировать</button>}
      {canManage && !["Ready", "Cancelled"].includes(task.status) && <button className="secondary" disabled={busy} onClick={() => setMode("cancel")}>Отменить наладку</button>}
    </div>
    {mode && <form className="setup-grid" onSubmit={event => { event.preventDefault(); void transition(mode); }}>
      <label>Причина {mode === "block" ? "блокировки" : "отмены"}<input name="reason" autoComplete="off" required maxLength={2000} value={reason} disabled={busy} onChange={event => setReason(event.target.value)} /></label>
      {mode === "block" && <label>Станок доступен другим работам?<select name="available" required value={available} disabled={busy} onChange={event => setAvailable(event.target.value)}><option value="">Укажите явно</option><option value="yes">Да, освободить станок</option><option value="no">Нет, оставить занятым</option></select></label>}
      <div className="setup-actions"><button className="primary" disabled={busy}>{mode === "block" ? "Подтвердить блокировку" : "Подтвердить отмену"}</button><button type="button" className="secondary" onClick={() => setMode(null)}>Не менять</button></div>
    </form>}
    {task.status === "Ready" && <p className={readiness?.override ? "warning-inline" : "success-banner"} role="status">{readyNote(readiness) || "Наладка готова."}</p>}
    <EquipmentSetupTrials task={task} recipe={recipe} canRecord={own} canConfirm={confirms} confirmBusy={busy} onConfirm={override => void transition("ready", override ?? "")} readyNote={task.status === "Ready" ? readyNote(readiness) : ""} changed={() => void reload()} />
    {!loaded ? <p className="empty">Загрузка рецепта…</p> : recipe && <section><div className="page-head"><h3>{recipe.title} · версия {recipe.version}</h3>{canManage && machine && <button className="secondary small" onClick={() => setEditor(true)}>Записать новую версию</button>}</div>
      {settings.length > 0 && <dl className="setup-settings">{settings.map(field => <div key={field.label}><dt>{field.label}</dt><dd>{field.value} {field.unit}</dd></div>)}</dl>}
      <p className="setup-source">Источник: {recipe.source}</p>
    </section>}
    {editor && machine && recipe && <EquipmentRecipeEditor machine={machine} initial={recipe} close={() => setEditor(false)} saved={() => { setEditor(false); setNotice("Новая версия сохранена. Это задание остаётся на закреплённой версии рецепта."); }} />}
  </div></PageWindow>;
}

/** Как подтверждена готовность, словами: по пробам / по настройке станка («Настроено по заданию»), с выходом за допуск или без. */
export function readyNote(record: SetupReadiness | null): string {
  if (!record) return "";
  const who = `${record.who}, ${formatMoment(record.at)}`;
  const lower = (names: string[]) => names.map(name => name.toLowerCase()).join(", ");
  if (record.override) {
    const head = record.by === "configuration" ? "Готовность по настройке станка подтверждена с выходом за допуск" : "Готовность подтверждена с выходом за допуск";
    return `${head}: ${record.out_of_tolerance.join(", ")} — ${record.reason} (${who})`;
  }
  if (record.by === "configuration") {
    return record.without_trials.length
      ? `Готовность по настройке станка, без проб: ${lower(record.without_trials)} (${who})`
      : `Готовность по настройке станка, пробы: все в допуске (${who})`;
  }
  return `Готовность подтверждена: все проверяемые параметры в допуске (${who})`;
}
