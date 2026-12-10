import { useCallback, useEffect, useMemo, useState } from "react";
import { failureText, productionApi } from "./api";
import { cuttingQueueApi, type CuttingQueueRow } from "./cuttingQueueApi";
import { EMPTY, formatNumber } from "./format";
import { machineQueueApi, type MachineQueueRow } from "./machineQueueApi";
import { isBad, judge, needsFromEtk, needText, boundsText, type Deviation, type Need, type Verdict } from "./machineSetupModel";
import { machinesApi, type MachineRow, type UnitSetup } from "./machinesApi";
import { PageWindow } from "./PageWindow";
import { formatServerMoment } from "./serverTime";
import "./machineSetup.css";

/** «Наладка» станка без связи с ERP одним окном (RD7, 10.12.2026; макет technology/03; навык erp-machine-hmi):
 *  сверху — для какой работы (задание наладки, строка очереди станка или «Без задания») и кто что записал последним;
 *  таблица параметров модели наладки: «Нужно по ЭТК · Допуск · Стоит сейчас · Настроено · Итог» — допуск рядом с полем,
 *  итог одним словом, пока набирают; внизу одна кнопка. Правила записи прежние (`setup-model/{№}/configuration`):
 *  по заданию — «Настроено по заданию» (задание наладки → «Готова»); без задания — с причиной; вне допуска — только
 *  «Подтвердить, как есть» со своей причиной и каждым отличием (журнал наладки), как у пресса ОБ.099. */

type Source = { taskId: string; operationId: string; position: number | null };
type Choice = { value: string; label: string; disabled?: boolean; task?: UnitSetup["open_tasks"][number]; source?: Source; reason?: string };
const MANUAL = "manual";
const IDENTITY = [{ key: "wire", label: "Провод" }, { key: "contact", label: "Клемма" }] as const;
const MAX_LINES = 6;

const shown = (text: string | null | undefined) => (text ? text.replace(/(\d)\.(\d)/g, "$1,$2") : "");
const lineText = (row: MachineQueueRow | CuttingQueueRow, cut: boolean) => [`${row.project} ${row.item}`,
  cut ? (row as CuttingQueueRow).wire_name || (row as CuttingQueueRow).wire : (row as MachineQueueRow).step,
  cut && (row as CuttingQueueRow).length_mm ? `${formatNumber((row as CuttingQueueRow).length_mm, { digits: 2 })} мм` : ""].filter(Boolean).join(" · ");

export function MachineSetupWindow({ row, canWrite, close, saved }: { row: MachineRow; canWrite: boolean; close: () => void; saved?: () => void }) {
  const inventory = row.inventory, equipmentId = row.equipment_id ?? "";
  const [setup, setSetup] = useState<UnitSetup | null>(null);
  const [steps, setSteps] = useState<MachineQueueRow[]>([]);
  const [cuts, setCuts] = useState<CuttingQueueRow[]>([]);
  const [loadError, setLoadError] = useState("");
  const [choice, setChoice] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [asIsOpen, setAsIsOpen] = useState(false);
  const [asIsReason, setAsIsReason] = useState("");
  const [leaving, setLeaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const [etk, setEtk] = useState<{ key: string; needs: Record<string, Need>; error: string; done: boolean } | null>(null);

  const load = useCallback(async () => {
    const [unit, queue, cut] = await Promise.allSettled([machinesApi.setup(inventory),
      equipmentId ? machineQueueApi.queue(equipmentId) : Promise.resolve(null), equipmentId ? cuttingQueueApi.queueOfUnit(equipmentId) : Promise.resolve(null)]);
    if (unit.status === "fulfilled") { setSetup(unit.value); setLoadError(""); } else setLoadError(failureText(unit.reason, "Не удалось загрузить наладку станка"));
    if (queue.status === "fulfilled") setSteps(queue.value?.rows ?? []);
    if (cut.status === "fulfilled") setCuts(cut.value?.rows ?? []);
  }, [inventory, equipmentId]);
  useEffect(() => { void load(); }, [load]);

  const choices = useMemo<Choice[]>(() => {
    const tasks: Choice[] = (setup?.open_tasks ?? []).map((task) => ({ value: `task:${task.id}`, task, disabled: !task.can_confirm,
      label: `Задание наладки · ${task.operation}${task.planned_start ? ` · ${formatServerMoment(task.planned_start)}` : ""}${task.can_confirm ? "" : " · у другого наладчика"}`,
      source: task.source ? { taskId: task.source.task_id, operationId: task.source.operation_id, position: task.source.etk_position } : undefined }));
    const lines: Choice[] = [
      ...steps.filter((item) => !item.job).map((item) => ({ value: `step:${item.key}`, label: `Под работу · ${lineText(item, false)}`,
        source: { taskId: item.task_id, operationId: item.operation_id, position: Number(item.etk_position) || null },
        reason: `под работу ${item.task_number} · операция ЭТК ${item.etk_position}` })),
      ...cuts.filter((item) => !item.blocked).map((item) => ({ value: `cut:${item.key}`, label: `Под работу · ${lineText(item, true)}`,
        source: { taskId: item.task_id, operationId: item.operation_id, position: null }, reason: `под работу ${item.task_number || item.project} · резка ${lineText(item, true)}` })),
    ].slice(0, MAX_LINES);
    return [...tasks, ...lines, { value: MANUAL, label: "Без задания — нужна причина" }];
  }, [setup, steps, cuts]);
  const fallback = choices.find((item) => item.task?.mine && !item.disabled) ?? choices.find((item) => item.task && !item.disabled)
    ?? choices.find((item) => !item.task && item.value !== MANUAL) ?? choices[choices.length - 1];
  const chosen = choices.find((item) => item.value === choice) ?? fallback;
  const source = chosen?.source ?? null;
  const sourceKey = source ? `${source.taskId}:${source.operationId}:${source.position ?? ""}` : "";

  useEffect(() => {
    if (!source) { setEtk(null); return; }
    let alive = true;
    setEtk({ key: sourceKey, needs: {}, error: "", done: false });
    productionApi.operationEtk(source.taskId, source.operationId)
      .then((answer) => {
        if (!alive) return;
        const position = source.position ?? answer.focus?.position ?? null;
        setEtk({ key: sourceKey, needs: position ? needsFromEtk(answer.card.document, position) : {}, error: "", done: true });
      })
      .catch((reason) => { if (alive) setEtk({ key: sourceKey, needs: {}, error: failureText(reason, "ЭТК работы недоступна — допуск не показан"), done: true }); });
    return () => { alive = false; };
    // The key names the source; the object is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceKey]);
  const needs = etk?.key === sourceKey ? etk.needs : {};

  const params = setup?.parameters ?? [];
  const configuration = setup?.configuration ?? null;
  // Когда записано — по журналу наладки (время верно и на SQLite стенда), иначе по самой записи.
  const setAt = [...(setup?.history ?? [])].map((item) => item.at).sort().pop() ?? configuration?.set_at ?? null;
  const latest = useMemo(() => [...(setup?.references ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null, [setup]);
  const showContact = Boolean(needs.contact) || params.some((item) => item.key === "applicator") || Boolean(configuration?.contact);
  const rows = [
    ...IDENTITY.filter((item) => item.key === "wire" || showContact).map((item) => ({ key: item.key, label: item.label, unit: "", identity: true })),
    ...params.map((item) => ({ key: item.key, label: item.label, unit: item.unit, identity: false })),
  ];
  const nowOf = (key: string, identity: boolean) => identity ? (key === "wire" ? configuration?.wire : configuration?.contact) ?? "" : configuration?.values?.[key] ?? "";
  // Измеряемое по допуску не подставляется — его вписывают с линейки; остальное — то, что стоит сейчас.
  const typedOf = (key: string, identity: boolean) => values[key] ?? (needs[key]?.kind === "number" ? "" : shown(nowOf(key, identity)));
  const verdicts: Record<string, Verdict> = Object.fromEntries(rows.map((item) => [item.key, judge(needs[item.key] ?? null, typedOf(item.key, item.identity))]));
  const wrongNumber = (key: string, unit: string) => Boolean(unit) && Boolean(typedOf(key, false).trim()) && !/^-?\d+([.,]\d+)?$/.test(typedOf(key, false).trim().replace(/\s/g, ""));
  const bad = rows.filter((item) => isBad(verdicts[item.key]));
  const draft = Object.fromEntries(params.map((item) => [item.key, typedOf(item.key, false).trim()]).filter(([, text]) => text));
  const wire = typedOf("wire", true).trim(), contact = showContact ? typedOf("contact", true).trim() : "";
  const task = chosen?.task ?? null;
  const reasonText = task ? "" : chosen?.value === MANUAL ? reason.trim() : chosen?.reason ?? "";
  const dirty = Object.keys(values).length > 0 || Boolean(reason.trim()) || Boolean(asIsReason.trim());
  const why = !setup ? "" : !canWrite ? "Нет права записывать наладку"
    : task && !task.can_confirm ? "Задание наладки назначено другому наладчику"
      : rows.some((item) => wrongNumber(item.key, item.unit)) ? "Исправьте поля с ошибкой"
        : !Object.keys(draft).length && !wire && !contact ? "Впишите, что настроено"
          : !task && !reasonText ? "Укажите причину наладки без задания" : "";
  const primary = bad.length ? "Подтвердить, как есть…" : task ? "Настроено по заданию" : "Записать наладку";

  const deviations = (): Deviation[] => bad.map((item) => ({ parameter: item.label, required: needText(needs[item.key]!),
    on_machine: shown(nowOf(item.key, item.identity)) || EMPTY, recorded: typedOf(item.key, item.identity).trim() }));

  async function save(asIs: boolean) {
    if (!setup || busy || why || (asIs && !asIsReason.trim())) return;
    setBusy(true); setResult(null);
    try {
      const answer = await machinesApi.configure(inventory, {
        expected_version: setup.configuration?.version ?? 0, task_id: task ? task.id : null, ...(task ? { task_version: task.version } : {}),
        values: draft, wire, contact, reason: reasonText,
        ...(asIs ? { as_is: true, as_is_reason: asIsReason.trim(), deviations: deviations() } : {}) });
      setResult({ tone: "ok", text: `Записано${answer.task_status === "Ready" ? " · задание наладки готово" : ""}` });
      setValues({}); setReason(""); setAsIsReason(""); setAsIsOpen(false); setChoice(null);
      await load();
      saved?.();
    } catch (reason) { setResult({ tone: "danger", text: `Не записано: ${failureText(reason, "не удалось записать наладку")}` }); }
    finally { setBusy(false); }
  }
  const press = () => { if (bad.length) setAsIsOpen(true); else void save(false); };
  const leave = () => { if (dirty && !leaving) setLeaving(true); else close(); };

  return <PageWindow label={`Наладка ${inventory}`} close={leave} width={1280}>
    <section className="panel ms-window">
      <header className="ms-head">
        <h2>Наладка · {inventory}</h2>
        <span className="ms-sub">{[row.name, setup?.model].filter(Boolean).join(" · ")}</span>
        <span className="ms-spacer" />
        <button type="button" className="secondary ms-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button>
      </header>
      {loadError && <p className="error-banner" role="alert">{loadError}</p>}
      {!setup && !loadError ? <p className="empty">Загрузка наладки…</p> : setup && <>
        <div className={`ms-status${bad.length ? " is-bad" : ""}`} role="status" aria-label="Состояние наладки">
          <strong>{bad.length ? `${bad.length} вне допуска` : setup.requires_setup.code ? `Наладка: ${setup.requires_setup.label}` : "Модель наладки не задана"}</strong>
          <span>{configuration ? `сейчас на станке — записал ${configuration.set_by || EMPTY}${setAt ? `, ${formatServerMoment(setAt)}` : ""}` : "на станке ещё ничего не записано"}</span>
          {bad.length > 0 && <span className="ms-hint">{bad.map((item) => item.label).join(", ")} — поправьте и сделайте пробную или подтвердите, как есть</span>}
        </div>
        <label className="ms-for"><span>Для чего</span>
          <select value={chosen?.value ?? MANUAL} disabled={!canWrite || busy} onChange={(event) => { setChoice(event.target.value); setAsIsOpen(false); }}>
            {choices.map((item) => <option key={item.value} value={item.value} disabled={item.disabled}>{item.label}</option>)}
          </select></label>
        {chosen?.value === MANUAL && <label className="ms-reason"><span>Причина</span>
          <input name="setup_reason" aria-label="Причина" autoComplete="off" value={reason} maxLength={500} disabled={busy} placeholder="например, смена ножа"
            aria-invalid={!reason.trim() || undefined} onChange={(event) => setReason(event.target.value)} />
          {!reason.trim() && <small className="ms-error">без причины наладка без задания не записывается</small>}</label>}
        {etk?.key === sourceKey && etk.error && <p className="warning-inline">{etk.error}</p>}
        {source && etk?.key === sourceKey && !etk.done && <p className="ms-sub">Читаю ЭТК работы…</p>}
        {rows.length > 0 ? <div className="table-wrap"><table className="grid ms-table">
          <thead><tr><th scope="col">Параметр</th><th scope="col">Нужно по ЭТК</th><th scope="col">Допуск</th><th scope="col">Стоит сейчас</th>
            <th scope="col">Настроено</th><th scope="col">Итог</th></tr></thead>
          <tbody>{rows.map((item) => {
            const need = needs[item.key] ?? null;
            const verdict = verdicts[item.key];
            const wrong = wrongNumber(item.key, item.unit);
            const fromReference = !need && latest?.values?.[item.key];
            return <tr key={item.key} className={isBad(verdict) ? "is-bad" : ""}>
              <th scope="row">{item.label}{item.unit && <span className="ms-unit">, {item.unit}</span>}</th>
              <td className="ms-num">{need ? (need.kind === "number" ? need.norm.nominal !== null ? `${formatNumber(need.norm.nominal, { digits: 3 })} ${need.norm.unit}` : need.norm.text : need.text)
                : fromReference ? <span title="из последнего эталона станка">{shown(fromReference)} · эталон</span> : EMPTY}</td>
              <td className="ms-num">{need?.kind === "number" ? boundsText(need.norm) || "не задан" : need ? "то же" : EMPTY}</td>
              <td className="ms-num">{shown(nowOf(item.key, item.identity)) || EMPTY}</td>
              <td><input name={`setup_${item.key}`} autoComplete="off" spellCheck={false} aria-label={`${item.label}, настроено`} inputMode={item.unit ? "decimal" : "text"}
                value={typedOf(item.key, item.identity)} disabled={!canWrite || busy} aria-invalid={wrong || isBad(verdict) || undefined}
                placeholder={need?.kind === "number" ? "с линейки" : ""}
                onChange={(event) => { setValues({ ...values, [item.key]: event.target.value }); setAsIsOpen(false); }} />
                {wrong && <small className="ms-error">нужно число{item.unit ? `, ${item.unit}` : ""}</small>}</td>
              <td className={`ms-verdict${isBad(verdict) ? " tone-danger" : verdict ? " tone-ok" : ""}`}>{verdict || EMPTY}</td>
            </tr>;
          })}</tbody>
        </table></div>
          : <p className="ms-sub">Параметры наладки для этого станка не заданы в БД.ОБ — запишите провод или клемму.</p>}
        {setup.history.length > 0 && <details className="ms-history">
          <summary>Журнал наладки <span className="ms-sub">· {setup.history.length}</span></summary>
          <ul>{setup.history.map((item, index) => <li key={index}>
            <span className="ms-num">{formatServerMoment(item.at)}</span> {item.by} · {item.operation ? `по заданию: ${item.operation}` : `без задания: ${item.reason}`}
            {item.as_is ? ` · как есть: ${item.as_is_reason}` : ""}
            {" · "}{Object.entries(item.values).map(([key, text]) => `${params.find((param) => param.key === key)?.label ?? key} ${shown(text)}`).join(", ")}
          </li>)}</ul>
        </details>}
      </>}
      {/* «Как есть» и «уйти без записи» — в закреплённой строке, рядом с кнопкой: на планшете не уходят под таблицу. */}
      <footer className="ms-foot">
        {asIsOpen && bad.length > 0 && <div className="ms-asis" role="group" aria-label="Подтвердить, как есть">
          <p><b>Вне допуска:</b> {deviations().map((item) => `${item.parameter} ${item.recorded} (нужно ${item.required})`).join("; ")}.
            Запись уйдёт в журнал наладки как принятая «как есть» с вашей причиной.</p>
          <label><span>Почему принимаете</span><input name="as_is_reason" autoComplete="off" value={asIsReason} maxLength={500} disabled={busy}
            aria-invalid={!asIsReason.trim() || undefined} onChange={(event) => setAsIsReason(event.target.value)} /></label>
          {!asIsReason.trim() && <small className="ms-error">без причины не записывается</small>}
        </div>}
        {leaving && <div className="ms-asis" role="alertdialog" aria-label="Набранное не записано">
          <p><b>Набранное не записано.</b> Уйти без записи?</p>
        </div>}
        {result && <span className={`ms-result tone-${result.tone}`} role="status">{result.text}</span>}
        {!result && why && setup && <span className="ms-sub">{why}</span>}
        <span className="ms-spacer" />
        {leaving ? <>
          <button type="button" className="secondary" onClick={() => setLeaving(false)}>Остаться</button>
          <button type="button" className="primary" onClick={close}>Уйти без записи</button>
        </> : <>
          <button type="button" className="secondary" onClick={() => (asIsOpen ? setAsIsOpen(false) : leave())}>Отмена</button>
          {canWrite && (asIsOpen
            ? <button type="button" className="primary ms-main" disabled={busy || Boolean(why) || !asIsReason.trim()} onClick={() => void save(true)}>Подтвердить, как есть</button>
            : <button type="button" className="primary ms-main" disabled={busy || Boolean(why) || !setup} onClick={press}>{primary}</button>)}
        </>}
      </footer>
    </section>
  </PageWindow>;
}
