/**
 * Контракт новой доски «Ресурсное планирование» (Гант по людям + проекты → КБ + схема ПФ).
 * Общий для ResourceBoard / ResourceGantt / ResourceProjects (оболочка) и ResourceScheme / pfGraph / useBoardAutoplan (схема).
 * Времена — миллисекунды эпохи (как loadWindow в masterBoard-хелперах).
 */
import type { BoardTask, ProductionAbsence, ProductionOperator, ProductionResources, ProductionShift, ProductionSkill, ProductionTask } from "./api";
import type { BoardWindowBefore } from "./boardMoveApi";

/** Ключ ПФ: id операции задания или `${techcard_id}:${position}` для КБ без задания (`future` доски). */
export type PfKey = string;

/** Окно работы одного человека по ПФ (доля операции). */
export interface PfSlot {
  operatorId: string;
  operatorName: string;
  start: number;
  finish: number;
  /** Доля по штукам (null — бригада/весь ПФ). */
  quantity: number | null;
}

export type PfState = "free" | "assigned" | "progress" | "done";

/** Блок схемы ПФ — одна операция задания (или будущего задания) КБ. */
export interface PfNode {
  key: PfKey;
  taskId: string | null;
  techcardId: string | null;
  position: number;
  /** Русское название ПФ / операции (никогда не код). */
  title: string;
  /** Короткий список операций ЭТК внутри ПФ, «Резка · Зачистка · Обжим». */
  ops: string;
  /** Норма на весь остаток, секунды. */
  seconds: number;
  /** Ключи ПФ-входов (стрелки схемы ведут из них в этот блок). */
  inputs: PfKey[];
  final: boolean;
  /** Уровень в сети (0 — без входов), для раскладки и автоплана. */
  level: number;
  state: PfState;
  slots: PfSlot[];
}

/** Предложение автораспределения по одному ПФ (пунктир на Ганте и схеме). */
export interface GhostSlot extends PfSlot {
  key: PfKey;
  taskId: string | null;
  techcardId: string | null;
  position: number;
  isNew: boolean;
}

/** Охват «Автораспределить»: проект целиком или одна КБ. */
export interface AutoplanScope {
  project: string;
  /** Одна КБ: id задания или id техкарты (КБ без задания). Нет — весь проект. */
  kb?: { taskId: string | null; techcardId: string | null };
}

/** Состояние предпросмотра автораспределения (useBoardAutoplan). */
export interface AutoplanDraft {
  scope: AutoplanScope;
  ghosts: GhostSlot[];
  /** Когда всё будет готово (мс) и успевает ли к ДЛ проекта. */
  finish: number | null;
  meetsDeadline: boolean | null;
  unplaced: Array<{ key: PfKey | null; reason: string }>;
  warnings: string[];
  fingerprint: string;
  /** Операции предложения, где нужен выбор станков по выданной ЭТК (ключ — operation_id); «Применить» просит выбрать. */
  machines: Array<{ operationId: string; label: string; resources: ProductionResources; version: number }>;
}

/** «Кому быстрее всего»: кандидат на ПФ. */
export interface PfCandidate {
  operatorId: string;
  operatorName: string;
  start: number;
  finish: number;
  /** Почему нельзя (нет допуска, отсутствует) — тогда кандидат показан серым, не предлагается первым. */
  blocked?: string;
}

/** Одна КБ в правой панели: задание или будущее задание доски. */
export interface KbRef {
  task: BoardTask;
  isFuture: boolean;
}

/** Шаг отмены: окна `before` из ответа move/assign (или собранные после «Применить» автоплана) → boardMoveApi.restore. */
export interface UndoStep {
  /** Что отменяется, для тоста: «Перенос 2-ПФ1 на Иванова». */
  label: string;
  before: BoardWindowBefore[];
  /** Версии заданий ДО действия (task_id → версия). После отмены этого шага в более старых шагах `task_version` равное
   *  этой версии заменяется новой версией задания: отмена тоже поднимает версию (boardMoveApi.rebaseSteps). */
  from?: Record<string, number>;
}

/** Всё, что нужно для расчёта окон на клиенте (те же функции, что у сервера: loadWindow / firstFreeStart / workFinish). */
export interface PlanContext {
  operators: ProductionOperator[];
  /** Все живые задания цеха (для занятости людей), не только выбранного проекта. */
  tasks: ProductionTask[];
  shift: ProductionShift;
  holidays: string[];
  absences: ProductionAbsence[];
  skills: ProductionSkill[];
  now: number;
}

/** MIME перетаскивания: ПФ со схемы (PfKey) или полоса Ганта (`${taskId}|${operationId}|${operatorId}`). */
export const DRAG_PF = "application/x-erp-pf";
export const DRAG_BAR = "application/x-erp-bar";
