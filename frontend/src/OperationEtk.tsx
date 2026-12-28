import { useEffect, useRef, useState, type ReactNode } from "react";
import { productionApi, type EtkRevisionNotice, type EtkSetupUnit, type Principal, type ProductionOperation, type ProductionTask, type ProjectTechcard, type TaskMachineActions } from "./api";
import type { MarkSerialRange } from "./markSerial";
import { canSee } from "./navigation";
import { etkRevisionNotice } from "./ProductionWorkForms";
import { EtkSheet } from "./ProjectEtk";
import { useNarrow } from "./useNarrow";

// Отдельным куском: лист ЭТК и всё, что он тянет, нужны только в открытом окне.
//
// ЭТК операции для монтажника: выданная карта проекта и изделия, только чтение, открыта на этой операции — в окне поверх
// списка (владелец 16.10: раскрытая в списке ЭТК сдвигала карточки; правило «правка и карточки — окнами»).
export function OperationEtk({ principal, task, operation, title, subtitle, close, allowMachineLoad, children, bench = false, footer, aside, menuExtra }: { allowMachineLoad: boolean; principal: Principal; task: Pick<ProductionTask, "id">; operation: Pick<ProductionOperation, "id">; title: string; close: () => void;
  /** Строка под заголовком окна: задание, этап, КБ, ревизия. */
  subtitle?: string;
  /** Подробности работы из «Моих заданий» (план, срок, «вместе с», версия шаблона): у стола — свёрнутой строкой. */
  children?: ReactNode;
  /** ЭТК у стола (редизайн 10.12, макет «ЭТК у монтажника»): открывается на «Ходе операции», слева оглавление 1–6,
   *  схема ПФ и станки задания — свёрнутыми строками ниже операции. */
  bench?: boolean;
  /** Закреплённая строка действий окна: «Начать» / «Сдать…» той же работы — не закрывая ЭТК вручную. */
  footer?: ReactNode;
  /** Над операцией, не свёрнуто: открытый простой работы с «Закончить простой». */
  aside?: ReactNode;
  /** Планшет и телефон: то, что окно добавляет в «⋯» шапки (на телефоне — «Простой…» вместо кнопки в нижней строке). */
  menuExtra?: ReactNode }) {
  // Макеты 04/05: до 1100 px — одна шапка окна и «⋯» с режимом и печатью; до 700 px режим — внутри «⋯».
  const compact = useNarrow(1101) && bench;
  const phone = useNarrow(701);
  const [menuHost, setMenuHost] = useState<HTMLElement | null>(null);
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
  // Журнал ревизий читает «Техкарты проектов»: у монтажника этого права нет, и запрос 403 в консоли не нужен — только тем, кто его имеет.
  const viewer: Principal = { ...principal, permissions: { myops: "view", ...(canSee(principal, "techcards") ? { techcards: "view" as const } : {}) } };
  const body = useRef<HTMLDivElement>(null);
  const [sections, setSections] = useState<Array<{ label: string; element: HTMLElement }>>([]);
  const [current, setCurrent] = useState("");
  // Оглавление — по блокам, которые операция действительно показывает (эскиза или результата бывает нет); окно сразу
  // на «Ходе операции» (нет хода — на первом блоке).
  useEffect(() => {
    if (!bench || !view) return;
    // Оглавление есть только у карточки «Полный по СТО»; «У станка» — один лист с рисунком сверху, без оглавления.
    // Режим меняют переключателем внутри листа (`data-etk-mode`), поэтому оглавление пересобирается по нему.
    const scan = (scroll: boolean) => {
      const root = body.current?.querySelector(".etk-op");
      if (!root) { setSections([]); return; }
      const found = Array.from(root.querySelectorAll<HTMLElement>(":scope > section.etk-sec[aria-label], :scope > details.etk-defects[aria-label]"))
        .map((element) => {
          const label = element.getAttribute("aria-label") ?? "";
          const count = element.matches("details") ? (element.querySelector("summary .etk-sec-hint")?.textContent?.match(/^\d+$/)?.[0] ?? element.querySelector("summary")?.textContent?.match(/·\s*(\d+)/)?.[1]) : undefined;
          return { label: label === "Типовые дефекты" ? `Дефекты${count ? ` · ${count}` : ""}` : label, element };
        });
      setSections(found);
      const start = found.find((item) => item.label === "Ход операции") ?? found[0];
      // Только подвести: свёрнутый сотрудником блок не раскрывать (его выбор помнится, etkFold.tsx).
      if (scroll && start) show(start, false);
    };
    const frame = requestAnimationFrame(() => scan(true));
    const watched = body.current;
    const observer = typeof MutationObserver === "function" && watched ? new MutationObserver(() => requestAnimationFrame(() => scan(true))) : null;
    observer?.observe(watched as HTMLElement, { attributes: true, attributeFilter: ["data-etk-mode"], subtree: true });
    return () => { cancelAnimationFrame(frame); observer?.disconnect(); };
  }, [bench, view]); // eslint-disable-line react-hooks/exhaustive-deps
  function show(item: { label: string; element: HTMLElement }, open = true) {
    const fold = item.element.matches("details") ? item.element as HTMLDetailsElement : item.element.querySelector("details");
    if (open && fold && !fold.open) fold.open = true;
    item.element.scrollIntoView?.({ block: "start" });
    setCurrent(item.label);
  }
  const sheet = view && <EtkSheet card={view.card} principal={viewer} onChange={() => undefined} focus={view.focus} progressTask={Array.isArray((task as Partial<ProductionTask>).operations) ? task as ProductionTask : undefined} task bench={bench} headMenu={compact ? { host: menuHost, phone, extra: phone ? menuExtra : undefined } : undefined} taskId={task.id} machineActions={machineActions} machineError={machineError} allowMachineLoad={allowMachineLoad} serial={view.serial} units={units} sketchSource={{
    list: () => productionApi.operationEtkSketches(task.id, operation.id),
    url: (key, at) => productionApi.operationEtkSketchUrl(task.id, operation.id, key, at),
  }} />;
  return <div className={`panel mo-etk${bench ? " mo-etk-bench" : ""}`}>
    <div className="manual-stock-head"><div><h2>{title}</h2>{subtitle && <small>{subtitle}</small>}</div>
      {compact && <span className="etk-head-host" ref={setMenuHost} />}
      <button type="button" className="win-x" aria-label="Закрыть" onClick={close}>×</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!error && !view && <div className="empty">Загрузка…</div>}
    {view && etkRevisionNotice(view.revision) && <div className="warning-inline" role="status">{etkRevisionNotice(view.revision)}</div>}
    {bench ? <div className={sections.length ? "etk-bench" : "etk-bench etk-bench-flat"}>
      {sections.length > 0 && <nav className="etk-bench-nav" aria-label="Содержание операции">
        {sections.map((item, index) => <button key={item.label} type="button" className={item.label === current ? "on" : undefined} aria-current={item.label === current ? "true" : undefined}
          onClick={() => show(item)}><span className="etk-sec-n">{index + 1}</span>{item.label}</button>)}
      </nav>}
      <div className="etk-bench-body" ref={body}>
        {aside}
        {sheet}
        {/* Макет 04/05: рисунок и числа первыми, «О работе» — под листом. */}
        {children && <details className="etk-bench-more mo-job-more"><summary>О работе: план, срок, кто ещё, версия ЭТК</summary>{children}</details>}
      </div>
    </div> : <>{children}{sheet}</>}
    {footer && <div className="win-foot etk-bench-foot">{footer}</div>}
  </div>;
}
