import { useCallback, useEffect, useMemo, useState } from "react";
import { failureText } from "./api";
import { heightText, unbroken } from "./crimpContact";
import { cuttingQueueApi, type CuttingQueueRow } from "./cuttingQueueApi";
import { EMPTY, formatNumber } from "./format";
import { machineQueueApi, type MachineQueueRow } from "./machineQueueApi";
import { badText, boundsText, isBad, judge, needShown, needText, orderRows, sourceEtalon, sourceNeeds, sourceTogether, sourceWires, type Deviation, type Need, type Verdict } from "./machineSetupModel";
import { etkFailure, machinesApi, type MachineRow, type UnitSetup } from "./machinesApi";
import { lineNeeds, nextLine, NOT_CHECKED_MARK, queueLines, takeable, type LineEtk, type QueueLine } from "./machineWorkModel";
import { PageWindow } from "./PageWindow";
import { crimpNames } from "./pressEtalons";
import { formatServerMoment } from "./serverTime";
import "./machineSetup.css";

/** «Наладка» станка без связи с ERP одним окном (RD7, 10.12.2026; макет technology/03; навык erp-machine-hmi):
 *  сверху — для какой работы (задание наладки, строка очереди станка — следующая первой — или «Без задания») и кто что
 *  записал последним; таблица параметров модели наладки: «Нужно по ЭТК · Допуск · Стоит сейчас · Настроено · Итог» —
 *  нужное выбранной работе сверху, без нормы и значения — свёрнуто; допуск рядом с полем, итог одним словом, пока
 *  набирают; пустое там, где норма есть, — «не записано». Внизу главная «Записать наладку» / «Настроено по заданию»;
 *  при отличиях она недоступна с причиной под ней, а рядом — отдельная (не главная) «Подтвердить, как есть…» со своей
 *  причиной и каждым отличием. Пока ЭТК работы читается, записать нельзя; не прочитана — запись с пометкой «не сверено
 *  с ЭТК». Правила записи на сервере прежние (`setup-model/{№}/configuration`); сверяет с ЭТК сам сервер только пресс
 *  по заданию наладки — здесь итог окна подсказка, а не проверка сервера. */

type Source = { taskId: string; operationId: string; position: number | null };
type Choice = { value: string; label: string; disabled?: boolean; task?: UnitSetup["open_tasks"][number]; source?: Source; line?: QueueLine; reason?: string };
type Row = { key: string; label: string; unit: string; identity: boolean; source: string };
const MANUAL = "manual";
/** Параметры, которые берутся из ЭТК, контакта или провода: их вписывают с линейки, со «стоит сейчас» не переносят. */
const MEASURED = new Set(["ЭТК", "контакт", "провод"]);

const shown = (text: string | null | undefined) => (text ? text.replace(/(\d)\.(\d)/g, "$1,$2") : "");
function lineText(line: QueueLine): string {
  if (line.kind === "step") return [`${line.row.project} ${line.row.item}`, line.row.step].filter(Boolean).join(" · ");
  const row: CuttingQueueRow = line.row;
  return [`${row.project} ${row.item}`, row.wire_name || row.wire, row.length_mm ? `${formatNumber(row.length_mm, { digits: 2 })} мм` : ""].filter(Boolean).join(" · ");
}
const lineSource = (line: QueueLine): Source => line.kind === "step"
  ? { taskId: line.row.task_id, operationId: line.row.operation_id, position: Number(line.row.etk_position) || null }
  : { taskId: line.row.task_id, operationId: line.row.operation_id, position: null };
const lineReason = (line: QueueLine) => line.kind === "step"
  ? `под работу ${line.row.task_number} · операция ЭТК ${line.row.etk_position}`
  : `под работу ${line.row.task_number || line.row.project} · резка ${lineText(line)}`;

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
  const [etkTry, setEtkTry] = useState(0);
  const [etk, setEtk] = useState<{ key: string; etk: LineEtk | null; error: string; done: boolean } | null>(null);

  const load = useCallback(async () => {
    const [unit, queue, cut] = await Promise.allSettled([machinesApi.setup(inventory),
      equipmentId ? machineQueueApi.queue(equipmentId) : Promise.resolve(null), equipmentId ? cuttingQueueApi.queueOfUnit(equipmentId) : Promise.resolve(null)]);
    if (unit.status === "fulfilled") { setSetup(unit.value); setLoadError(""); } else setLoadError(failureText(unit.reason, "Не удалось загрузить наладку станка"));
    if (queue.status === "fulfilled") setSteps(queue.value?.rows ?? []);
    if (cut.status === "fulfilled") setCuts(cut.value?.rows ?? []);
  }, [inventory, equipmentId]);
  useEffect(() => { void load(); }, [load]);

  const lines = useMemo(() => queueLines(steps, cuts), [steps, cuts]);
  const choices = useMemo<Choice[]>(() => {
    const lineOf = (source: { task_id: string; operation_id: string; etk_position: number }) => lines.find((line) => line.row.task_id === source.task_id
      && line.row.operation_id === source.operation_id && (line.kind === "cut" || Number(line.row.etk_position) === source.etk_position));
    const tasks: Choice[] = (setup?.open_tasks ?? []).map((task) => ({ value: `task:${task.id}`, task, disabled: !task.can_confirm,
      label: `Задание наладки · ${task.operation}${task.planned_start ? ` · ${formatServerMoment(task.planned_start)}` : ""}${task.can_confirm ? "" : " · у другого наладчика"}`,
      source: task.source ? { taskId: task.source.task_id, operationId: task.source.operation_id, position: task.source.etk_position } : undefined,
      line: task.source ? lineOf(task.source) : undefined }));
    // Все строки, которые можно взять; следующая (как в карточке станка) — первой и помеченной.
    const next = nextLine(lines);
    const open = [...(next ? [next] : []), ...lines.filter((line) => takeable(line) && line.key !== next?.key)];
    const queue: Choice[] = open.map((line) => ({ value: line.key, line, source: lineSource(line), reason: lineReason(line),
      label: `${line.key === next?.key ? "Следующая · " : ""}Под работу · ${lineText(line)}` }));
    return [...tasks, ...queue, { value: MANUAL, label: "Без задания — нужна причина" }];
  }, [setup, lines]);
  const fallback = choices.find((item) => item.task?.mine && !item.disabled) ?? choices.find((item) => item.task && !item.disabled)
    ?? choices.find((item) => !item.task && item.value !== MANUAL) ?? choices[choices.length - 1];
  const chosen = choices.find((item) => item.value === choice) ?? fallback;
  const source = chosen?.source ?? null;
  const sourceKey = source ? `${source.taskId}:${source.operationId}:${source.position ?? ""}` : "";

  useEffect(() => {
    if (!source) { setEtk(null); return; }
    let alive = true;
    setEtk({ key: sourceKey, etk: null, error: "", done: false });
    machinesApi.etk(inventory, source.taskId, source.operationId)
      .then((answer) => {
        if (!alive) return;
        setEtk({ key: sourceKey, etk: { document: answer.card.document as Record<string, unknown>, position: source.position ?? answer.focus?.position ?? null }, error: "", done: true });
      })
      .catch((reason) => { if (alive) setEtk({ key: sourceKey, etk: null, error: etkFailure(reason), done: true }); });
    return () => { alive = false; };
    // The key names the source; the object is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceKey, etkTry]);
  const etkNow = etk?.key === sourceKey ? etk : null;
  // Пока ЭТК выбранной работы читается, нормы нет — записать нельзя (иначе запишется как обычная, не сверенная).
  const etkLoading = Boolean(source) && !etkNow?.done;
  const etkError = source && etkNow?.done ? etkNow.error : "";

  const params = useMemo(() => setup?.parameters ?? [], [setup]);
  const keys = useMemo(() => new Set(params.map((item) => item.key)), [params]);
  const needs: Record<string, Need> = useMemo(() => (etkLoading ? {} : sourceNeeds(chosen?.line ?? null, keys, etkNow?.etk ?? null)),
    [etkLoading, chosen, keys, etkNow]);
  // Разделка строки, которую модель наладки не запишет одним набором слоёв (нет программы по слоям в ЭТК, концы разные).
  const looseStrip = !etkLoading && chosen?.line ? (() => { const own = lineNeeds(chosen.line, keys, etkNow?.etk ?? null); return own.loose.includes("strip") ? own.shown.strip ?? "" : ""; })() : "";
  const configuration = setup?.configuration ?? null;
  // Когда записано — по журналу наладки (время верно и на SQLite стенда), иначе по самой записи.
  const setAt = [...(setup?.history ?? [])].map((item) => item.at).sort().pop() ?? configuration?.set_at ?? null;
  // Несколько проводов в контакте: чужой эталон станка — не их высота. Нет записанного для них — вместо числа причина, почему нормы нет, и строка, что делать.
  const together = useMemo(() => sourceTogether(chosen?.line ?? null, etkNow?.etk ?? null), [chosen, etkNow]);
  const { etalon, partly, missing: noEtalon } = useMemo(() => sourceEtalon(setup?.references ?? [], together, needs.contact?.kind === "name" ? needs.contact.text : "",
    needs.applicator?.kind === "name" ? needs.applicator.text : "", sourceWires(chosen?.line ?? null, etkNow?.etk ?? null)), [setup, together, needs, chosen, etkNow]);
  const showContact = Boolean(needs.contact) || params.some((item) => item.key === "applicator") || Boolean(configuration?.contact);
  const rows: Row[] = [
    { key: "wire", label: "Провод", unit: "", identity: true, source: "" },
    ...(showContact ? [{ key: "contact", label: "Клемма", unit: "", identity: true, source: "" }] : []),
    ...params.map((item) => ({ key: item.key, label: item.label, unit: item.unit, identity: false, source: item.source })),
  ];
  const nowOf = (item: Row) => item.identity ? (item.key === "wire" ? configuration?.wire : configuration?.contact) ?? "" : configuration?.values?.[item.key] ?? "";
  /** Что стоит в поле до правки: где есть норма — число пустое (его вписывают с линейки), провод и клемма — те, что нужны
   *  работе (стоящий сейчас — только если он и нужен), аппликатор — стоящий, если подходит; ЭТК не прочитана — ничего из
   *  ЭТК не переносится. Остальное (ножи, программа) — то, что стоит сейчас. */
  const initialOf = (item: Row): string => {
    const need = needs[item.key];
    const now = shown(nowOf(item));
    // Несколько проводов в контакте: провод и высота прежней наладки — не их; своих имён или нормы у работы нет — пусто, впишет наладчик.
    if (need?.kind === "number" || (!need && together && ["wire", "crimp_height_mm"].includes(item.key))) return "";
    if (need?.kind === "name") return judge(need, now, item.key) === "совпадает" ? now : need.applicator ? "" : need.text;
    if (!item.identity && (etkError || etkLoading) && MEASURED.has(item.source)) return "";
    return now;
  };
  const typedOf = (item: Row) => values[item.key] ?? initialOf(item);
  /** «Стоит сейчас» для глаз: числа с разделителем тысяч и запятой («4 855»), имена как есть. */
  const nowShown = (item: Row) => { const now = nowOf(item); return item.unit && /^-?\d+(\.\d+)?$/.test(now) ? formatNumber(now, { digits: 3 }) : shown(now); };
  const verdicts: Record<string, Verdict> = Object.fromEntries(rows.map((item) => [item.key, judge(needs[item.key] ?? null, typedOf(item), item.key)]));
  const wrongNumber = (item: Row) => Boolean(item.unit) && Boolean(typedOf(item).trim()) && !/^-?\d+([.,]\d+)?$/.test(typedOf(item).trim().replace(/\s/g, ""));
  const bad = rows.filter((item) => isBad(verdicts[item.key]));
  const { shown: mainRows, more } = orderRows(rows, (item) => Boolean(needs[item.key]), (item) => Boolean(nowOf(item)) || item.key === "wire");
  const draft = Object.fromEntries(rows.filter((item) => !item.identity).map((item) => [item.key, typedOf(item).trim()]).filter(([, text]) => text));
  const wireRow = rows.find((item) => item.key === "wire")!, contactRow = rows.find((item) => item.key === "contact");
  const wire = typedOf(wireRow).trim(), contact = contactRow ? typedOf(contactRow).trim() : "";
  const task = chosen?.task ?? null;
  // ЭТК не прочитана — запись честно помечена в причине (её видит журнал и карточка станка не скажет «подходит»).
  const unchecked = etkError ? `${NOT_CHECKED_MARK}: ${etkError}` : "";
  const reasonText = [task ? "" : chosen?.value === MANUAL ? reason.trim() : chosen?.reason ?? "", unchecked].filter(Boolean).join(" · ");
  const dirty = Object.keys(values).length > 0 || Boolean(reason.trim()) || Boolean(asIsReason.trim());
  const why = !setup ? "" : !canWrite ? "Нет права записывать наладку"
    : task && !task.can_confirm ? "Задание наладки назначено другому наладчику"
      : etkLoading ? "читаю ЭТК…"
        : rows.some(wrongNumber) ? "Исправьте поля с ошибкой"
          : !Object.keys(draft).length && !wire && !contact ? "Впишите, что настроено"
            : !task && chosen?.value === MANUAL && !reason.trim() ? "Укажите причину наладки без задания" : "";
  const primary = task ? "Настроено по заданию" : "Записать наладку";
  const badWords = badText(bad.map((item) => ({ label: item.label, verdict: verdicts[item.key] })));
  const primaryWhy = why || badWords;
  // Отличие от ЭТК (вне допуска / не совпадает) — жёлтая строка состояния; только пустые обязательные — спокойное «впишите».
  const deviating = bad.some((item) => verdicts[item.key] !== "не записано");

  const deviations = (): Deviation[] => bad.map((item) => ({ parameter: item.label, required: needText(needs[item.key]!),
    on_machine: shown(nowOf(item)) || EMPTY, recorded: typedOf(item).trim() }));

  async function save(asIs: boolean) {
    if (!setup || busy || why || (asIs && !asIsReason.trim()) || (!asIs && bad.length)) return;
    setBusy(true); setResult(null);
    try {
      const answer = await machinesApi.configure(inventory, {
        expected_version: setup.configuration?.version ?? 0, task_id: task ? task.id : null, ...(task ? { task_version: task.version } : {}),
        values: draft, wire, contact, reason: reasonText,
        ...(asIs ? { as_is: true, as_is_reason: asIsReason.trim(), deviations: deviations() } : {}) });
      setResult({ tone: "ok", text: `Записано${answer.task_status === "Ready" ? " · задание наладки готово" : ""}${unchecked ? " · не сверено с ЭТК" : ""}` });
      setValues({}); setReason(""); setAsIsReason(""); setAsIsOpen(false); setChoice(null);
      await load();
      saved?.();
    } catch (reason) { setResult({ tone: "danger", text: `Не записано: ${failureText(reason, "не удалось записать наладку")}` }); }
    finally { setBusy(false); }
  }
  const leave = () => { if (dirty && !leaving) setLeaving(true); else close(); };

  const tableRow = (item: Row) => {
    const need = needs[item.key] ?? null;
    const verdict = verdicts[item.key];
    const wrong = wrongNumber(item);
    const fromReference = !need && etalon?.values?.[item.key];
    const lines = need || !together ? [] : item.key === "wire" ? crimpNames(together.crimps).map((text) => ({ text, none: false })) : item.key === "crimp_height_mm" ? [...together.heights, ...(partly?.values.crimp_height_mm ? [{ text: `эталон ${partly.wire} — ${heightText(shown(partly.values.crimp_height_mm))}`, none: false }] : [])] : [];
    return <tr key={item.key} className={isBad(verdict) && verdict !== "не записано" ? "is-bad" : ""}>
      <th scope="row">{item.label}{item.unit && <span className="ms-unit">, {item.unit}</span>}</th>
      <td className="ms-num">{need ? <>{needShown(need)}{need.kind === "number" && need.note && <small className="ms-norm-note is-warn">{unbroken(need.note)}</small>}</>
        : <>{fromReference ? <span title={together ? "из эталона этих проводов" : "из последнего эталона станка"}>{shown(fromReference)} · эталон</span> : lines.length ? null : EMPTY}
          {lines.map(({ text, none }) => <small className={`ms-norm-note${none ? " is-warn" : ""}`} key={text}>{unbroken(text)}</small>)}</>}</td>
      <td className="ms-num">{need?.kind === "number" ? boundsText(need.norm) || "не задан" : need ? "то же" : EMPTY}</td>
      <td className="ms-num">{nowShown(item) || EMPTY}</td>
      <td><input name={`setup_${item.key}`} autoComplete="off" spellCheck={false} aria-label={`${item.label}, настроено`} inputMode={item.unit ? "decimal" : "text"}
        value={typedOf(item)} disabled={!canWrite || busy} aria-invalid={wrong || isBad(verdict) || undefined}
        placeholder={need?.kind === "number" || (together && item.key === "crimp_height_mm") ? "с линейки" : ""}
        onChange={(event) => { setValues({ ...values, [item.key]: event.target.value }); setAsIsOpen(false); setResult(null); }} />
        {wrong && <small className="ms-error">нужно число{item.unit ? `, ${item.unit}` : ""}</small>}</td>
      <td className={`ms-verdict${verdict === "не записано" ? " tone-warn" : isBad(verdict) ? " tone-danger" : verdict ? " tone-ok" : ""}`}>{verdict || EMPTY}</td>
    </tr>;
  };
  const head = <thead><tr><th scope="col">Параметр</th><th scope="col">Нужно по ЭТК</th><th scope="col">Допуск</th><th scope="col">Стоит сейчас</th>
    <th scope="col">Настроено</th><th scope="col">Итог</th></tr></thead>;

  return <PageWindow label={`Наладка ${inventory}`} close={leave} size="table">
    <section className="panel ms-window">
      <header className="ms-head">
        <h2>Наладка · {inventory}</h2>
        <span className="ms-sub">{[row.name, setup?.model].filter(Boolean).join(" · ")}</span>
        <span className="ms-spacer" />
        <button type="button" className="secondary ms-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button>
      </header>
      {loadError && <p className="error-banner" role="alert">{loadError}</p>}
      {!setup && !loadError ? <p className="empty">Загрузка наладки…</p> : setup && <>
        <div className={`ms-status${deviating ? " is-bad" : ""}`} role="status" aria-label="Состояние наладки">
          <strong>{bad.length ? badWords.split(":")[0] : setup.requires_setup.code ? `Наладка: ${setup.requires_setup.label}` : "Модель наладки не задана"}</strong>
          <span>{configuration ? `сейчас на станке — записал ${configuration.set_by || EMPTY}${setAt ? `, ${formatServerMoment(setAt)}` : ""}` : "на станке ещё ничего не записано"}</span>
        </div>
        <label className="ms-for"><span>Для чего</span>
          <select value={chosen?.value ?? MANUAL} disabled={!canWrite || busy} onChange={(event) => { setChoice(event.target.value); setValues({}); setAsIsOpen(false); setResult(null); }}>
            {choices.map((item) => <option key={item.value} value={item.value} disabled={item.disabled}>{item.label}</option>)}
          </select></label>
        {chosen?.value === MANUAL && <label className="ms-reason"><span>Причина</span>
          <input name="setup_reason" aria-label="Причина" autoComplete="off" value={reason} maxLength={500} disabled={busy} placeholder="например, смена ножа"
            aria-invalid={!reason.trim() || undefined} onChange={(event) => setReason(event.target.value)} />
          {!reason.trim() && <small className="ms-error">без причины наладка без задания не записывается</small>}</label>}
        {etkLoading && <p className="ms-sub" role="status">Читаю ЭТК работы…</p>}
        {etkError && <p className="warning-inline" role="alert">{etkError} — допуск не показан, наладка запишется с пометкой «не сверено с ЭТК».
          {etkError.endsWith("повторить") && <> <button type="button" className="secondary small" onClick={() => setEtkTry((value) => value + 1)}>Повторить</button></>}</p>}
        {noEtalon && <p className="warning-inline" role="status">{noEtalon}</p>}
        {looseStrip && <p className="ms-note">Разделка работы: <b className="ms-num">{looseStrip}</b> — по слоям в ЭТК не задана, сверьте пробу с чертежом.</p>}
        {params.length === 0 && <p className="ms-sub">Параметры наладки для этого станка не заданы в БД.ОБ — запишите провод или клемму.</p>}
        {rows.length > 0 && <div className="table-wrap"><table className="grid ms-table">{head}<tbody>{mainRows.map(tableRow)}</tbody></table></div>}
        {more.length > 0 && <details className="ms-more">
          <summary>Ещё параметры <span className="ms-sub">· {more.length}</span></summary>
          <div className="table-wrap"><table className="grid ms-table">{head}<tbody>{more.map(tableRow)}</tbody></table></div>
        </details>}
        {setup.history.length > 0 && <details className="ms-history">
          <summary>Журнал наладки <span className="ms-sub">· {setup.history.length}</span></summary>
          <ul>{setup.history.map((item, index) => <li key={index}>
            <span className="ms-num">{formatServerMoment(item.at)}</span> {item.by} · {item.operation ? `по заданию: ${item.operation}` : `без задания: ${item.reason}`}
            {item.as_is ? ` · как есть: ${item.as_is_reason}` : ""}{item.not_checked ? ` · не сверено с ЭТК: ${item.not_checked}` : ""}
            {" · "}{Object.entries(item.values).map(([key, text]) => `${params.find((param) => param.key === key)?.label ?? key} ${shown(text)}`).join(", ")}
          </li>)}</ul>
        </details>}
      </>}
      {/* «Как есть» и «уйти без записи» — в закреплённой строке, рядом с кнопками: на планшете не уходят под таблицу. */}
      <footer className="ms-foot">
        {asIsOpen && bad.length > 0 && <div className="ms-asis" role="group" aria-label="Подтвердить, как есть">
          <p><b>Не по ЭТК:</b> {deviations().map((item) => `${item.parameter} ${item.recorded || "не записано"} (нужно ${item.required})`).join("; ")}.
            Запись уйдёт в журнал наладки как принятая «как есть» с вашей причиной.</p>
          <label><span>Почему принимаете</span><input name="as_is_reason" autoComplete="off" value={asIsReason} maxLength={500} disabled={busy}
            aria-invalid={!asIsReason.trim() || undefined} onChange={(event) => setAsIsReason(event.target.value)} /></label>
          {!asIsReason.trim() && <small className="ms-error">без причины не записывается</small>}
        </div>}
        {leaving && <div className="ms-asis" role="alertdialog" aria-label="Набранное не записано">
          <p><b>Набранное не записано.</b> Уйти без записи?</p>
        </div>}
        {result && <span className={`ms-result tone-${result.tone}`} role="status">{result.text}</span>}
        <span className="ms-spacer" />
        {leaving ? <>
          <button type="button" className="secondary" onClick={() => setLeaving(false)}>Остаться</button>
          <button type="button" className="primary" onClick={close}>Уйти без записи</button>
        </> : <>
          <button type="button" className="secondary" onClick={() => (asIsOpen ? setAsIsOpen(false) : leave())}>Отмена</button>
          {canWrite && bad.length > 0 && (asIsOpen
            ? <button type="button" className="secondary ms-asis-act" disabled={busy || Boolean(why) || !asIsReason.trim()} onClick={() => void save(true)}>Подтвердить, как есть</button>
            : <button type="button" className="secondary ms-asis-act" disabled={busy || Boolean(why)} onClick={() => setAsIsOpen(true)}>Подтвердить, как есть…</button>)}
          {canWrite && <span className="ms-main-wrap">
            <button type="button" className="primary ms-main" disabled={busy || Boolean(primaryWhy) || !setup} aria-describedby={primaryWhy ? "ms-main-why" : undefined}
              onClick={() => void save(false)}>{primary}</button>
            {primaryWhy && setup && <small id="ms-main-why" className="ms-why">{primaryWhy}</small>}
          </span>}
        </>}
      </footer>
    </section>
  </PageWindow>;
}
