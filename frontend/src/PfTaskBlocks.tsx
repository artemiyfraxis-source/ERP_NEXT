import { useEffect, useRef, useState } from "react";
import { ReworkWindow, reworkRowOfCard, rowActions, type ReworkRow, type ReworkWindowKind } from "./QcRework";
import { ApiError, productionApi, type ProductionBox, type ProductionOperation, type ProjectTechcard } from "./api";
import { parseDefects } from "./etkOperation";
import { etkOpRuns } from "./etkRoute";
import { qualityApi, type QcReworkItem } from "./qualityApi";
import "./pfTask.css";
import "./quality.css";

/** Задание по ПФ (13.10): у операции задания есть операции ЭТК. Пусто — прежняя операция с одной операцией ЭТК. */
export function isPfOperation(operation: Pick<ProductionOperation, "etk_ops">): boolean {
  return (operation.etk_ops?.length ?? 0) > 0;
}

/** «ПФ 3 · Опрессовка»; обычная операция — её название как раньше. */
export function operationName(operation: Pick<ProductionOperation, "etk_ops" | "position" | "stage">): string {
  const stage = operation.stage || `Этап ${operation.position}`;
  return isPfOperation(operation) ? `ПФ ${operation.position} · ${stage}` : stage;
}

/** «оп. 05·06·07» — номера операций ЭТК этого ПФ по порядку; обычная операция — пусто. */
export function pfOpsText(operation: Pick<ProductionOperation, "etk_ops">): string {
  const ops = operation.etk_ops ?? [];
  // Подряд — диапазоном: «оп. 15–21», а не семь номеров через точку (владелец 20.10: «сложно для восприятия»).
  return ops.length ? `оп. ${etkOpRuns(ops.map((item) => item.position), (value) => String(value).padStart(2, "0"))}` : "";
}

type Requirement = { position: number; controls: string[]; defects: string[] };

type CardOperation = { position?: number; card?: null | { defects?: string; steps?: Array<{ kind?: string; text?: string; tolerance?: string }> } };

/** Требования операций ПФ из ЭТК: шаги контроля с допусками и типовые дефекты, по номеру операции. */
export function requirementsOf(card: ProjectTechcard, positions: number[]): Requirement[] {
  const list = Array.isArray(card.document?.operations) ? card.document.operations as CardOperation[] : [];
  return positions.map((position) => {
    const found = list.find((item) => item.position === position) ?? list[position - 1];
    const steps = found?.card?.steps ?? [];
    const controls = steps
      .filter((step) => step.kind && step.kind !== "Операция" && step.text)
      .map((step) => `${step.text}${step.tolerance && step.tolerance.trim() !== "-" ? ` (допуск: ${step.tolerance})` : ""}`);
    const defects = parseDefects(found?.card?.defects ?? "").groups.flatMap((group) => group.items.map((item) => item.name));
    return { position, controls, defects };
  }).filter((item) => item.controls.length || item.defects.length);
}

/** «На доработке» вверху «Моих заданий» (координатор 22.12): всё, что монтажник должен после доработки, — строка на
 *  позицию, действие в ячейке. Изделие сдают по одному («Сдать после доработки», новая попытка ОТК); брак коробки —
 *  номерами в окне, как на доске ОТК. Одно чтение на экран; нечего сдавать — блока нет. `refresh` — очередь перечитана. */
export function MyRework({ refresh, readOnly = false }: { refresh: unknown; readOnly?: boolean }) {
  const [items, setItems] = useState<QcReworkItem[]>([]);
  const [boxes, setBoxes] = useState<ReworkRow[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [handed, setHanded] = useState("");
  const [opened, setOpened] = useState<{ kind: ReworkWindowKind; entry: ReworkRow } | null>(null);
  const seq = useRef(0);   // ответ более старого запроса не перетирает свежий (очередь перечитывается раз в минуту)
  const load = async () => {
    const mine = ++seq.current;
    try {
      const result = await qualityApi.rework();
      if (mine !== seq.current) return;
      setItems(result.items);
      setBoxes((result.box_rework ?? []).map(reworkRowOfCard).filter((entry) => entry.open));
      setLoadError("");
    } catch (reason) {
      if (mine !== seq.current) return;
      // 422 — сервер до выпуска: без номера задания он ещё не отвечает; 403 — «Задания» не открыты. Показывать нечего.
      if (reason instanceof ApiError && (reason.status === 422 || reason.status === 403)) { setItems([]); setBoxes([]); return; }
      setLoadError(reason instanceof Error ? reason.message : "Доработка от ОТК не загрузилась");
    }
  };
  useEffect(() => { void load(); }, [refresh]);
  useEffect(() => () => { seq.current += 1; }, []);
  if (!items.length && !boxes.length && !handed && !loadError) return null;
  async function done(item: QcReworkItem) {
    setBusy(item.serial_id);
    setError("");
    setHanded("");
    try { await qualityApi.reworkDone(item.serial_id); setHanded(`Изделие ${item.number} сдано после доработки — ждёт ОТК`); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Не сдано"); }
    finally { setBusy(""); }
  }
  const owed = items.length + boxes.reduce((sum, entry) => sum + entry.counts.rework, 0);
  const waiting = boxes.reduce((sum, entry) => sum + entry.counts.rechecking, 0);
  const withItems = items.length > 0;
  const withRejects = boxes.length > 0;
  // На телефоне строка — карточка: подпись колонки берётся из `data-label`.
  const cell = (name: string, value: string, className = "") =>
    <td data-label={name} className={`${className}${value ? "" : " rw-none"}`}>{value || <span className="muted">—</span>}</td>;
  return <section className="mo-rework" aria-label="Доработка от ОТК">
    {(withItems || withRejects) && <h2>{owed ? "На доработке" : "После доработки — ждёт ОТК"} · <b>{owed || waiting} шт</b></h2>}
    {loadError && <div className="error-banner" role="alert">{loadError}</div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {handed && <div className="success-banner" role="status">{handed}</div>}
    {(withItems || withRejects) && <table aria-label="Доработка от ОТК">
      <thead><tr><th>Проект</th><th>КБ</th>{withRejects && <th>Брак</th>}{withItems && <th>Изделие</th>}<th className="rw-why">Что доработать</th>
        <th className="num">На доработке, шт</th>{withRejects && <th className="num">Ждёт ОТК, шт</th>}</tr></thead>
      <tbody>
        {boxes.map((entry) => {
          const can = rowActions(entry, { canHandIn: !readOnly, canDecide: false });
          const number = entry.row.defect_number || "—";
          const open = (kind: ReworkWindowKind) => { setHanded(""); setError(""); setOpened({ kind, entry }); };
          return <tr key={entry.row.id} aria-label={`Брак ${number}`}>
            {cell("Проект", entry.project)}{cell("КБ", entry.kb)}{cell("Брак", number, "rw-no")}{withItems && cell("Изделие", "", "rw-no")}
            {cell("Что доработать", entry.row.defect_description, "rw-why")}
            <td data-label="На доработке, шт" className={`num${entry.counts.rework ? "" : " rw-zero"}`}><span className="rw-cell">
              {can.handIn && <button type="button" className="primary small" aria-haspopup="dialog" onClick={() => open("handin")}>Сдать после доработки…</button>}
              <b>{entry.counts.rework}</b></span></td>
            <td data-label="Ждёт ОТК, шт" className={`num${entry.counts.rechecking ? "" : " rw-zero"}`}><span className="rw-cell">
              {can.cancel && <button type="button" className="secondary small" aria-haspopup="dialog" onClick={() => open("cancel")}>Отменить сдачу…</button>}
              <b>{entry.counts.rechecking}</b></span></td>
          </tr>;
        })}
        {items.map((item) => <tr key={item.serial_id} aria-label={`Изделие ${item.number}`}>
          {cell("Проект", item.project ?? "")}{cell("КБ", item.item_index?.split(".").pop() ?? "")}{withRejects && cell("Брак", "", "rw-no")}{cell("Изделие", item.number, "rw-no")}
          {cell("Что доработать", item.reason || "причину спросите у ОТК", "rw-why")}
          <td data-label="На доработке, шт" className="num"><span className="rw-cell">
            {!readOnly && <button type="button" className="primary small" disabled={Boolean(busy)} aria-label={`Сдать после доработки ${item.number}`}
              onClick={() => void done(item)}>{busy === item.serial_id ? "Сдаю…" : "Сдать после доработки"}</button>}<b>1</b></span></td>
          {withRejects && <td data-label="Ждёт ОТК, шт" className="num rw-zero"><span className="rw-cell"><b>0</b></span></td>}
        </tr>)}
      </tbody>
    </table>}
    {opened && <ReworkWindow kind={opened.kind} entry={boxes.find((entry) => entry.row.id === opened.entry.row.id) ?? opened.entry} close={() => setOpened(null)}
      finish={(message) => { setOpened(null); setHanded(message); void load(); }} refreshed={load} />}
  </section>;
}

/** Блоки карточки монтажника по ПФ: что получить от предыдущей задачи и требования к операциям ПФ (свёрнуты). */
export function PfCardBlocks({ taskId, operation, onBehalfOf = "", showInputs }: {
  taskId: string; operation: ProductionOperation; onBehalfOf?: string; showInputs: boolean;
}) {
  const [boxes, setBoxes] = useState<ProductionBox[] | null>(null);
  const [error, setError] = useState("");
  const [requirements, setRequirements] = useState<Requirement[] | null>(null);
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (!showInputs) return;
    let live = true;
    productionApi.inputs(taskId, operation.id, onBehalfOf)
      .then((result) => { if (live) setBoxes(result.boxes); })
      .catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "Входы не загрузились"); });
    return () => { live = false; };
  }, [taskId, operation.id, onBehalfOf, showInputs]);
  useEffect(() => {
    if (!asked) return;
    let live = true;
    productionApi.operationEtk(taskId, operation.id)
      .then((result) => { if (live) setRequirements(requirementsOf(result.card, (operation.etk_ops ?? []).map((item) => item.position))); })
      .catch(() => { if (live) setRequirements([]); });
    return () => { live = false; };
  }, [asked, taskId, operation.id, operation.etk_ops]);
  return <div className="pf-block">
    {showInputs && <div className="pf-boxes"><b>Получить от предыдущей задачи:</b>{" "}
      {error ? <span className="pf-hint">{error}</span>
        : boxes === null ? <span className="pf-hint">Загрузка…</span>
        : boxes.length === 0 ? <span className="pf-hint">коробок пока нет</span>
        : boxes.map((box, index) => <span key={box.id}>{index > 0 ? "; " : ""}{box.code || box.number || "коробка"} — <b>{box.available}</b> шт</span>)}
    </div>}
    <details onToggle={(event) => { if ((event.currentTarget as HTMLDetailsElement).open) setAsked(true); }}>
      <summary>Требования</summary>
      {requirements === null ? <span className="pf-hint">Загрузка…</span>
        : requirements.length === 0 ? <span className="pf-hint">В ЭТК нет шагов контроля и типовых дефектов.</span>
        : <ul>{requirements.map((item) => <li key={item.position}><b>Оп. {String(item.position).padStart(2, "0")}</b>
          {item.controls.map((text) => <div key={text}>Контроль: {text}</div>)}
          {item.defects.length > 0 && <small>Дефекты: {item.defects.join("; ")}</small>}
        </li>)}</ul>}
    </details>
  </div>;
}
