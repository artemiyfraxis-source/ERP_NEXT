import { useEffect, useRef, useState } from "react";
import { productionApi, type Principal, type ProductionBox, type ProjectTechcard, type EtkSetupUnit, type TaskMachineActions, type ProductionMaterialSource, type EtkRevisionNotice, type ProductionOperation, type ProductionOutput, type ProductionTask, type ProductionWorkSession } from "./api";
import { EtkSheet } from "./ProjectEtk";
import type { MarkSerialRange } from "./markSerial";
import { formatMoment } from "./format";
import { AutoTextarea } from "./AutoTextarea";
import { StatusChip } from "./StatusChip";
import { BoxLabelPanel, BoxName, boxTitle } from "./BoxLabel";
import { feedsText, isFirst, previousStage, taskItemLabel } from "./productionGraph";
import { stepKey } from "./productionShared";

// ЭТК операции для монтажника: выданная карта проекта и изделия, только чтение, открыта на этой операции — в окне поверх
// списка (владелец 16.10: раскрытая в списке ЭТК сдвигала карточки; правило «правка и карточки — окнами»).
/** Сообщение монтажнику: карта получила новую ревизию, а задание идёт по своей; нет закреплённой ревизии — почему показана текущая. */
export function etkRevisionNotice(revision: EtkRevisionNotice | undefined): string {
  if (!revision) return "";
  if (revision.newer && revision.pinned != null) return `Есть новая ревизия ТК ${revision.current} — задание идёт по ревизии ${revision.pinned}`;
  return revision.fallback ?? "";
}

export function OperationEtk({ principal, task, operation, title, close, allowMachineLoad }: { allowMachineLoad: boolean; principal: Principal; task: Pick<ProductionTask, "id">; operation: Pick<ProductionOperation, "id">; title: string; close: () => void }) {
  const [view, setView] = useState<{ card: ProjectTechcard; focus: { position: number; code: string }; revision?: EtkRevisionNotice; serial?: MarkSerialRange } | undefined>(undefined);
  const [units, setUnits] = useState<EtkSetupUnit[]>([]);
  const [machineActions, setMachineActions] = useState<TaskMachineActions | null>(null);
  const [machineError, setMachineError] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    productionApi.operationEtk(task.id, operation.id)
      .then((result) => { if (live) setView(result); })
      .catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "ЭТК не открылась"); });
    productionApi.operationMachineActions(task.id, operation.id)
      .then((result) => { if (live) setMachineActions(result); })
      .catch((reason) => { if (live) setMachineError(reason instanceof Error ? reason.message : "Состояние оборудования не загружено"); });
    // Set-up units are optional: a failed fetch leaves the pool text «любой свободный …».
    productionApi.operationEtkUnits(task.id, operation.id)
      .then((result) => { if (live) setUnits(result.units ?? []); })
      .catch(() => { if (live) setUnits([]); });
    return () => { live = false; };
  }, [task.id, operation.id]);
  // Только чтение: правка и пересборка ЭТК — у технолога.
  const viewer: Principal = { ...principal, permissions: { myops: "view" } };
  return <div className="panel mo-etk">
    <div className="manual-stock-head"><h2>{title}</h2><button className="link-button" onClick={close}>Закрыть</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!error && !view && <div className="empty">Загрузка…</div>}
    {view && etkRevisionNotice(view.revision) && <div className="warning-inline" role="status">{etkRevisionNotice(view.revision)}</div>}
    {view && <EtkSheet card={view.card} principal={viewer} onChange={() => undefined} focus={view.focus} task taskId={task.id} machineActions={machineActions} machineError={machineError} allowMachineLoad={allowMachineLoad} serial={view.serial} units={units} sketchSource={{
      list: () => productionApi.operationEtkSketches(task.id, operation.id),
      url: (key, at) => productionApi.operationEtkSketchUrl(task.id, operation.id, key, at),
    }} />}
  </div>;
}

export function goodPrefill(remaining: string | undefined, inputLimit: string | null | undefined): string {
  if (!remaining) return "";
  if (inputLimit == null || inputLimit === "") return remaining;
  const left = Number(remaining), limit = Number(inputLimit);
  if (!Number.isFinite(left) || !Number.isFinite(limit)) return remaining;
  return limit < left ? String(limit) : remaining;
}

// Сдача начатой работы: годные (остаток доли, не больше, чем во взятых входных коробках) и брак с характером.
export function SubmitWorkForm({ session, operation, busy, mutate, onBehalfOf = "", onSubmitted, onCancel }: {
  session: ProductionWorkSession;
  onCancel?: () => void;
  operation: ProductionOperation | undefined;
  busy: boolean;
  onBehalfOf?: string;
  onSubmitted: (number: string, box?: ProductionBox) => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [good, setGood] = useState("");
  const [defect, setDefect] = useState("0");
  const [defectCharacter, setDefectCharacter] = useState("");
  const [defectDescription, setDefectDescription] = useState("");
  // «Годные» — остаток его доли, но не больше, чем есть во взятых входных коробках: не печатать то, что уже известно.
  const prefill = goodPrefill(operation?.remaining, session.input_limit);
  useEffect(() => {
    if (prefill) setGood((current) => current === "" ? prefill : current);
  }, [session.id, operation?.id, prefill]); // eslint-disable-line react-hooks/exhaustive-deps
  const work = { onBehalfOf };
  return <div className="execution-actions mo-submit">
    <label>Годные<input aria-label="Годные изделия" type="number" min="0" step="any" value={good} onChange={(event) => setGood(event.target.value)} /></label>
    <label>Брак<input aria-label="Брак" type="number" min="0" step="any" value={defect} onChange={(event) => setDefect(event.target.value)} /></label>
    {Number(defect) > 0 && <><label>Характер брака<input aria-label="Характер брака" value={defectCharacter} onChange={(event) => setDefectCharacter(event.target.value)} /></label><label className="defect-text">Описание брака<AutoTextarea aria-label="Описание брака" multiline value={defectDescription} onChange={setDefectDescription} /></label></>}
    <button className="primary" disabled={busy || !good || (Number(defect) > 0 && (!defectCharacter.trim() || !defectDescription.trim()))} onClick={() => void mutate(session.id, async () => {
      const result = await productionApi.submitWork(session.id, good, defect || "0", defectCharacter, defectDescription, { ...work, key: `${session.id}:submit` });
      onSubmitted(result.box.number ?? "", result.box);
      setGood(""); setDefect("0"); setDefectCharacter(""); setDefectDescription("");
      return result;
    })}>Сдать</button>
    {onCancel && <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Отмена</button>}
    <button className="link-button danger-link" disabled={busy} onClick={() => { if (window.confirm("Отменить начало? Время не запишется.")) void mutate(session.id, () => productionApi.workAction(session.id, "cancel", { ...work, key: `${session.id}:cancel` })); }}>Отменить начало</button>
  </div>;
}

// Начатая работа, которой нет в очереди (задание отменили или оно за пределом списка): управление здесь, чтобы её
// можно было сдать или отменить. Коробки на исправление — тоже здесь.
export function OperatorExecution({ execution, tasks, busy, mutate, readOnly = false, ownerName = "", onBehalfOf = "", onSubmitted, onCorrected }: {
  execution: { session: ProductionWorkSession | null; boxes: ProductionBox[] };
  tasks: ProductionTask[];
  busy: boolean;
  readOnly?: boolean;
  ownerName?: string;
  onBehalfOf?: string;
  onSubmitted: (number: string, box?: ProductionBox) => void;
  onCorrected: (number: string, box?: ProductionBox) => void;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [correcting, setCorrecting] = useState("");
  const session = execution.session;
  const queued = session ? tasks.some((item) => item.id === session.task_id && item.operations[0]?.id === session.operation_id) : false;
  const task = session ? tasks.find((item) => item.id === session.task_id) : null;
  const operation = task?.operations.find((item) => item.id === session?.operation_id);
  const work = { onBehalfOf };
  const returnedBoxes = execution.boxes.filter((box) => box.status === "Возвращена");
  return <>
    {session && !session.cutting_group_id && !queued && <div className="panel execution-current">
      <div className="manual-stock-head"><div><h2>Идёт работа{operation?.stage ? `: ${operation.stage}` : ""}</h2><small>{task?.number ?? "Задание"}{operation ? ` · этап ${operation.position}` : ""}{task ? ` · ${taskItemLabel(task)}` : ""} · с {formatMoment(session.started_at)}{session.pause_seconds ? ` · пауз ${Math.round(session.pause_seconds / 60)} мин` : ""}</small></div><StatusChip status={session.status} /></div>
      {!readOnly && <div className="execution-actions">
        {session.status === "В работе" && <button className="secondary" disabled={busy} onClick={() => void mutate(session.id, () => productionApi.workAction(session.id, "pause", { ...work, key: stepKey(session, "pause") }))}>Пауза</button>}
        {session.status === "Пауза" && <button className="secondary" disabled={busy} onClick={() => void mutate(session.id, () => productionApi.workAction(session.id, "resume", { ...work, key: stepKey(session, "resume") }))}>Продолжить</button>}
        <SubmitWorkForm session={session} operation={operation} busy={busy} mutate={mutate} onBehalfOf={onBehalfOf} onSubmitted={onSubmitted} />
      </div>}
    </div>}
    {returnedBoxes.length > 0 && <div className="panel execution-boxes">
      <h2>{ownerName ? `Коробки на исправление: ${ownerName}` : "Коробки на исправление"}</h2>
      <div className="box-grid">{returnedBoxes.map((box) => <div className="production-box" key={`${box.id}:${box.version}`}>
        <BoxName box={box} />
        <span>{box.item} · этап {box.operation_position}</span>
        <span>{box.quantity} шт · доступно {box.available}</span>
        <StatusChip status={box.status} />
        {box.return_reason && <small className="danger-text">{box.return_reason}</small>}
        {!readOnly && box.status === "Возвращена" && <button className="secondary small" disabled={busy} onClick={() => setCorrecting(correcting === box.id ? "" : box.id)}>Исправить</button>}
        {!readOnly && box.status === "Возвращена" && correcting === box.id && <BoxCorrection box={box} busy={busy} mutate={mutate} onBehalfOf={onBehalfOf} onDone={onCorrected} />}
      </div>)}</div>
    </div>}
  </>;
}

// prodBoxShow_: после «Сдать» — код коробки крупно (его пишут маркером), свежая коробка из списка или из ответа сдачи.
export function ShownBox({ shown, boxes, tasks, close }: {
  shown: { number: string; fixed: boolean; box?: ProductionBox };
  boxes: ProductionBox[];
  tasks: ProductionTask[];
  close: () => void;
}) {
  const box = boxes.find((item) => item.id === shown.box?.id) ?? shown.box;
  // В «Моих заданиях» одно задание приходит несколькими карточками (по операции на карточку) — ищем по всем.
  const stage = box ? tasks.flatMap((task) => task.id === box.task_id ? task.operations : []).find((item) => item.id === box.operation_id)?.stage ?? "" : "";
  return <BoxLabelPanel number={shown.number} box={box} stage={stage} fixed={shown.fixed} close={close} />;
}

// Correction replaces one output of a returned box (SUPPLYMAP `prodWorkFix_`); the box goes back to the master.
function BoxCorrection({ box, busy, mutate, onDone, onBehalfOf = "" }: {
  box: ProductionBox;
  busy: boolean;
  onBehalfOf?: string;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  onDone?: (number: string, box?: ProductionBox) => void;
}) {
  const [outputs, setOutputs] = useState<ProductionOutput[]>([]);
  const [outputId, setOutputId] = useState("");
  const [good, setGood] = useState("");
  const [defect, setDefect] = useState("0");
  const [defectCharacter, setDefectCharacter] = useState("");
  const [defectDescription, setDefectDescription] = useState("");
  const [error, setError] = useState("");
  function pick(output: ProductionOutput | undefined) {
    setOutputId(output?.id ?? "");
    setGood(output?.good_quantity ?? "");
    setDefect(output?.defect_quantity ?? "0");
  }
  useEffect(() => {
    productionApi.boxOutputs(box.id)
      .then((result) => { setOutputs(result.outputs); pick(result.outputs[0]); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Записи коробки не загружены"));
  }, [box.id]);
  const selected = outputs.find((output) => output.id === outputId);
  const newDefect = Boolean(selected) && Number(defect) > 0 && Number(defect) !== Number(selected?.defect_quantity);
  const invalid = !selected || good === "" || Number(good) + Number(defect || 0) <= 0
    || (newDefect && (!defectCharacter.trim() || !defectDescription.trim()));
  return <div className="start-work">
    {error && <small className="danger-text">{error}</small>}
    {outputs.length > 1 && <label>Запись выработки<select aria-label="Запись выработки" value={outputId} onChange={(event) => pick(outputs.find((output) => output.id === event.target.value))}>
      {outputs.map((output) => <option key={output.id} value={output.id}>{new Date(output.finished_at).toLocaleString("ru-RU")} · {output.good_quantity} годных · {output.defect_quantity} брак</option>)}
    </select></label>}
    <label>Годные<input aria-label={`Годные в коробке ${box.number}`} type="number" min="0" step="any" value={good} onChange={(event) => setGood(event.target.value)} /></label>
    <label>Брак<input aria-label={`Брак в коробке ${box.number}`} type="number" min="0" step="any" value={defect} onChange={(event) => setDefect(event.target.value)} /></label>
    {newDefect && <><label>Характер брака<input aria-label={`Характер брака в коробке ${box.number}`} value={defectCharacter} onChange={(event) => setDefectCharacter(event.target.value)} /></label><label className="defect-text">Описание брака<AutoTextarea aria-label={`Описание брака в коробке ${box.number}`} multiline value={defectDescription} onChange={setDefectDescription} /></label></>}
    <button className="primary small" disabled={busy || invalid} onClick={() => void mutate(box.id, async () => {
      const result = await productionApi.correctBox(box.id, box.version, {
        output_id: outputId, good_quantity: good, defect_quantity: defect || "0",
        defect_character: defectCharacter, defect_description: defectDescription,
      }, onBehalfOf);
      onDone?.(result.box.number ?? box.number ?? "", result.box);
      return result;
    })}>Записать исправление</button>
  </div>;
}

// prodWorkStart_: первая операция начинается сразу (складские партии — по желанию), дальше оператор вводит номера
// входных коробок с предыдущего этапа — сданных (подтверждения мастером нет с 13.10); штуки из них берутся при сдаче.
// Владелец 20.10 («как-то сложно»): заголовок говорит, что это шаг перед началом; без «×0,142857» и «сданные» — этап
// написан на самой коробке; с каждого этапа одна готовая коробка — она отмечена сразу, остаётся «Начать работу».
export function StartWorkForm({ task, operation, busy, mutate, onBehalfOf = "" }: {
  task: ProductionTask;
  operation: ProductionOperation;
  busy: boolean;
  onBehalfOf?: string;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [boxes, setBoxes] = useState<ProductionBox[]>([]);
  const [materials, setMaterials] = useState<ProductionMaterialSource[]>([]);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [numbers, setNumbers] = useState("");
  const [error, setError] = useState("");
  const first = isFirst(operation);
  const source = feedsText(task, operation);
  const [loaded, setLoaded] = useState(false);
  // Ключ повтора на эту форму: двойной клик «Начать работу» не начинает дважды.
  const key = useRef(crypto.randomUUID());
  useEffect(() => {
    productionApi.inputs(task.id, operation.id, onBehalfOf)
      .then((result) => { setBoxes(result.boxes); setMaterials(result.materials); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Коробки не загружены"))
      .finally(() => setLoaded(true));
  }, [task.id, operation.id, operation.position]);
  const chips = operation.readiness?.boxes.map((box) => ({ id: box.id, number: box.number ?? "", code: box.code ?? null, quantity: box.quantity, stage: box.stage, position: box.operation_position }))
    ?? boxes.map((box) => ({ id: box.id, number: box.number ?? "", code: box.code, quantity: box.available, stage: "", position: box.operation_position }));
  // Одна готовая коробка на каждый этап-вход — отмечена сразу (`chosen` = null, пока монтажник не щёлкнул сам).
  const [chosen, setChosen] = useState<string[] | null>(null);
  const single = new Set(chips.map((chip) => chip.position)).size === chips.length;
  const picked = chosen ?? (single ? chips.map((chip) => chip.number) : []);
  // Готовых коробок нет — с каких этапов их ждать: номер и название этапа, без штук на изделие.
  const awaited = (operation.inputs ?? []).map((input) => `${input.position ?? "?"}${input.stage ? ` «${input.stage}»` : ""}`);
  const typed = numbers.split(/[,;\n]+/).map((item) => item.trim()).filter(Boolean);
  const inputs = [...picked, ...typed.filter((item) => !picked.includes(item))];
  const materialInputs = materials.flatMap((material) => {
    const quantity = quantities[material.fulfillment_line_id]?.trim();
    return quantity && Number(quantity) > 0 ? [{ fulfillment_line_id: material.fulfillment_line_id, quantity }] : [];
  });
  const [manual, setManual] = useState(false);
  const wrongMaterial = materialInputs.some((item) => Number(item.quantity) > Number(materials.find((material) => material.fulfillment_line_id === item.fulfillment_line_id)?.available ?? 0));
  const needBox = !first && !inputs.length;
  const why = busy ? "Идёт сохранение" : needBox ? "Выберите коробку или введите её код" : wrongMaterial ? "Количество больше доступного в партии" : "";
  return <div className="start-work sw-col">
    {error && <small className="danger-text">{error}</small>}
    {first && materials.map((material) => <label key={material.fulfillment_line_id}>{material.grn}{material.package ? ` · ${material.package}` : ""} · {material.article || material.name} · доступно {material.available} {material.unit}<input aria-label={`Количество из партии ${material.grn} ${material.package}`} type="number" min="0" max={material.available} step="any" value={quantities[material.fulfillment_line_id] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [material.fulfillment_line_id]: event.target.value }))} /></label>)}
    {!first && <>
      <div className="sw-title">Перед началом отметьте коробки, из которых берёте детали</div>
      {loaded && !chips.length && <small className="sw-why">Готовых коробок {awaited.length > 1 ? `с этапов ${awaited.join(", ")}` : `с этапа ${awaited[0] ?? previousStage(operation)}`} пока нет — введите код с коробки</small>}
      {chips.length > 0 && <div className="box-chips" role="group" aria-label="Готовые коробки">{chips.map((chip) => <button key={chip.id} type="button" className={`box-chip${picked.includes(chip.number) ? " on" : ""}`} aria-pressed={picked.includes(chip.number)}
        onClick={() => setChosen(picked.includes(chip.number) ? picked.filter((item) => item !== chip.number) : [...picked, chip.number])}>
        <b>{boxTitle(chip)}</b><span>{chip.quantity} шт{source ? ` · ${chip.stage || `этап ${chip.position}`}` : ""}</span></button>)}</div>}
      {chips.length > 0 && !manual && !typed.length
        ? <button type="button" className="link-button sw-manual-toggle" onClick={() => setManual(true)}>Ввести код вручную</button>
        : <label className="sw-manual">Ввести код вручную<textarea aria-label="Номера коробок" rows={2} placeholder="код с коробки или номер 000001-8; несколько — через запятую" value={numbers} onChange={(event) => setNumbers(event.target.value)} /></label>}
    </>}
    <button className="primary sw-go" disabled={busy || needBox || wrongMaterial} onClick={() => void mutate(operation.id, () => productionApi.startWork(task.id, operation.id, inputs, materialInputs, { onBehalfOf, key: key.current }))}>Начать работу</button>
    {why && <small className="sw-why">{why}</small>}
  </div>;
}
