/** «Автораспределить» на доске: предпросмотр (без записи) → пунктир на Ганте и схеме → «Применить» / «Отмена».
 *  Поверх /api/production/autoplan/preview и /apply (как AutoplanPanel): сервер предлагает, клиент только показывает. */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, failureText, productionApi, type AutoplanPreview, type AutoplanRequest, type ProductionMachineBinding } from "./api";
import type { BoardWindowBefore } from "./boardMoveApi";
import type { AutoplanDraft, AutoplanScope, GhostSlot, PfKey, UndoStep } from "./resourceBoardTypes";
import { parseServerTime } from "./serverTime";

/** Время сервера (наивное — часы цеха, +03:00) → момент; полосы Ганта считают в тех же моментах. */
const moment = (value: string) => parseServerTime(value)?.getTime() ?? Number.NaN;

export interface BoardAutoplan {
  draft: AutoplanDraft | null;
  busy: boolean;
  error: string;
  /** Предпросмотр для проекта или одной КБ площадки `site`. */
  preview: (scope: AutoplanScope) => Promise<void>;
  /** Записать предложение; onApplied получит шаг отмены (или null, если отменить нельзя) и текст для тоста.
   *  `bindings` — выбранные станки по operation_id; нужны для операций из `draft.machines`. */
  apply: (bindings?: Record<string, ProductionMachineBinding[]>) => Promise<void>;
  cancel: () => void;
}

export const STALE_BOARD_TEXT = "Доска изменилась — пересчитайте";

/** Конец дня ДЛ по часам цеха («2026-12-10» → 10.12 23:59 МСК): «успевает», если всё готово до конца этого дня. */
function deadlineEnd(value: string | null): number | null {
  const match = value ? /^(\d{4}-\d{2}-\d{2})/.exec(value) : null;
  return match ? moment(`${match[1]}T23:59:59`) : null;
}

/** Предложения сервера → пунктирные окна. Новые КБ (задания ещё нет): ключ `techcard_id:position`. */
export function ghostsOf(preview: AutoplanPreview): GhostSlot[] {
  const cards = new Map(preview.new_tasks.map((item) => [item.task_id, item.techcard_id]));
  return preview.proposals.map((item): GhostSlot => {
    const techcardId = item.new ? cards.get(item.task_id) ?? null : null;
    const key: PfKey = item.new && techcardId ? `${techcardId}:${item.position}` : item.operation_id;
    return {
      key, taskId: item.new ? null : item.task_id, techcardId, position: item.position, isNew: Boolean(item.new),
      operatorId: item.operator_id, operatorName: item.operator_name,
      start: moment(item.start), finish: moment(item.finish), quantity: null,
    };
  });
}

/** Что не поставилось: ключ ПФ (если известен) и причина сервера. */
export function unplacedOf(preview: AutoplanPreview): AutoplanDraft["unplaced"] {
  return preview.unplaced.map((item) => ({
    key: item.operation_id ?? (item.techcard_id && item.position != null ? `${item.techcard_id}:${item.position}` : null),
    reason: item.reason,
  }));
}

export function draftOf(scope: AutoplanScope, preview: AutoplanPreview, deadline: string | null): AutoplanDraft {
  const ghosts = ghostsOf(preview);
  const finish = ghosts.length ? Math.max(...ghosts.map((item) => item.finish)) : null;
  const end = deadlineEnd(deadline);
  return {
    scope, ghosts, finish, meetsDeadline: finish !== null && end !== null ? finish <= end : null,
    unplaced: unplacedOf(preview), warnings: preview.warnings, fingerprint: preview.fingerprint,
    machines: preview.proposals.filter((item) => item.resources != null && item.resources.enabled !== false).map((item) => ({
      operationId: item.operation_id, version: item.task_version, resources: item.resources!,
      label: `${item.task_number} · ${item.stage} · ${item.operator_name}`,
    })),
  };
}

interface Pending { request: AutoplanRequest; preview: AutoplanPreview }

/** Шаг отмены по применённому плану. Сервер вернул `before` (окна до применения) — берём его: он вернёт и сдвинутое.
 *  Иначе (старый сервер) — снять каждую назначенную долю (если снять все — созданное задание отменится само). */
async function undoOf(pending: Pending, applied: Awaited<ReturnType<typeof productionApi.autoplanApply>>): Promise<UndoStep | null> {
  if (applied.before?.length) return { label: `Автораспределение · ${pending.preview.proposals.length} ПФ`, before: applied.before };
  const versions = new Map(applied.tasks.map((item) => [item.id, item.version]));
  const cards = new Map(pending.preview.new_tasks.map((item) => [item.task_id, item.techcard_id]));
  const before: BoardWindowBefore[] = [];
  const created = new Map<string, { id: string; version: number; operations: Array<{ id: string; position: number }> }>();
  for (const item of applied.created ?? []) {
    const found = (await productionApi.list(item.id)).tasks.find((task) => task.id === item.id);
    if (found) created.set(found.techcard_id ?? item.id, { id: found.id, version: found.version, operations: found.operations });
  }
  for (const item of pending.preview.proposals) {
    let taskId = item.task_id;
    let operationId = item.operation_id;
    let version = versions.get(item.task_id);
    if (item.new) {
      const task = created.get(cards.get(item.task_id) ?? "");
      const operation = task?.operations.find((value) => value.position === item.position);
      if (!task || !operation) return null;
      taskId = task.id; operationId = operation.id; version = task.version;
    }
    if (version === undefined) return null;
    before.push({ task_id: taskId, task_version: version, operation_id: operationId, operator_id: null, remove_operator_id: item.operator_id, start: null, finish: null, quantity: null });
  }
  return before.length ? { label: `Автораспределение · ${before.length} ПФ`, before } : null;
}

export function useBoardAutoplan(options: {
  site: string;
  deadlineOf: (project: string) => string | null;
  /** Тиражи новых заданий проекта, как их ввёл мастер (id техкарты КБ → штук); без них сервер берёт весь тираж КБ. */
  runsOf?: (project: string) => Record<string, number>;
  onApplied: (undo: UndoStep | null, message: string) => void;
}): BoardAutoplan {
  const [draft, setDraft] = useState<AutoplanDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<Pending | null>(null);
  const generation = useRef(0);
  const applying = useRef(false);
  const live = useRef(options);
  live.current = options;
  useEffect(() => () => { generation.current += 1; }, []);

  const preview = useCallback(async (scope: AutoplanScope) => {
    if (applying.current) return;
    const mine = ++generation.current;
    setBusy(true); setError(""); setDraft(null); pending.current = null;
    try {
      const { site, deadlineOf, runsOf } = live.current;
      const siteField = site ? { site } : {};
      // Введённый тираж идёт в контекст, предпросмотр и «Применить» (тот же request) — задание создаётся на эти штуки.
      const runs = runsOf?.(scope.project) ?? {};
      const runsField = Object.keys(runs).length ? { runs } : {};
      const context = await productionApi.autoplanContext({ mode: "project", project: scope.project, ...siteField, ...runsField });
      // Одна КБ: все остальные задания и КБ без задания проекта исключены — как «Автоплан КБ» в окне проекта.
      const exclude = scope.kb
        ? [
          ...context.tasks.filter((task) => task.id !== scope.kb?.taskId).map((task) => task.id),
          ...context.new.filter((item) => item.techcard_id !== scope.kb?.techcardId).map((item) => item.techcard_id),
        ]
        : [];
      const request: AutoplanRequest = {
        mode: "project", project: scope.project, people: context.fitters.map((item) => item.id),
        ...(exclude.length ? { exclude } : {}), ...siteField, ...runsField,
      };
      const result = await productionApi.autoplanPreview(request);
      if (mine !== generation.current) return;
      pending.current = { request, preview: result };
      setDraft(draftOf(scope, result, deadlineOf(scope.project)));
    } catch (reason) {
      if (mine === generation.current) setError(failureText(reason, "План не рассчитан"));
    } finally {
      if (mine === generation.current) setBusy(false);
    }
  }, []);

  const apply = useCallback(async (bindings: Record<string, ProductionMachineBinding[]> = {}) => {
    const current = pending.current;
    if (!current || applying.current) return;
    const unchosen = current.preview.proposals.some((item) => item.resources != null && item.resources.enabled !== false && !bindings[item.operation_id]);
    if (unchosen) { setError("Выберите станки для операций, где они нужны"); return; }
    // Устаревший расчёт, ещё идущий, не должен потом занять место применённого плана.
    generation.current += 1;
    applying.current = true;
    setBusy(true); setError("");
    try {
      const items = current.preview.proposals.map((item) => ({
        task_id: item.task_id, operation_id: item.operation_id, operator_id: item.operator_id,
        ...(bindings[item.operation_id] ? { machine_bindings: bindings[item.operation_id] } : {}),
      }));
      const applied = await productionApi.autoplanApply({ ...current.request, items, fingerprint: current.preview.fingerprint });
      let undo: UndoStep | null = null;
      try { undo = await undoOf(current, applied); } catch { undo = null; }
      pending.current = null;
      setDraft(null);
      const created = applied.created?.length ?? 0;
      // Предупреждения применения («… — назначено без станка», заводские номера) — в том же тосте.
      const warned = applied.warnings?.length ? ` · ${applied.warnings.join("; ")}` : "";
      live.current.onApplied(undo, `Назначено ${applied.applied} ПФ${created ? `, создано заданий: ${created}` : ""}${warned}`);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) { pending.current = null; setDraft(null); setError(STALE_BOARD_TEXT); }
      else setError(failureText(reason, "План не применён"));
    } finally {
      applying.current = false;
      setBusy(false);
    }
  }, []);

  const cancel = useCallback(() => {
    generation.current += 1;
    pending.current = null;
    setDraft(null); setError(""); setBusy(false);
  }, []);

  return { draft, busy, error, preview, apply, cancel };
}
