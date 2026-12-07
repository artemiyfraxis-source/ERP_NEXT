/** «Автораспределить» на доске: предпросмотр (без записи) → пунктир на Ганте и схеме → «Применить» / «Отмена».
 *  Поверх /api/production/autoplan/preview и /apply (как AutoplanPanel). ЗАГЛУШКА — реализует T4. */
import type { AutoplanDraft, AutoplanScope, UndoStep } from "./resourceBoardTypes";

export interface BoardAutoplan {
  draft: AutoplanDraft | null;
  busy: boolean;
  error: string;
  /** Предпросмотр для проекта или одной КБ площадки `site`. */
  preview: (scope: AutoplanScope) => Promise<void>;
  /** Записать предложение; onApplied получит шаг отмены (или null, если отменить нельзя) и текст для тоста. */
  apply: () => Promise<void>;
  cancel: () => void;
}

export function useBoardAutoplan(_options: {
  site: string;
  deadlineOf: (project: string) => string | null;
  onApplied: (undo: UndoStep | null, message: string) => void;
}): BoardAutoplan {
  return { draft: null, busy: false, error: "", preview: async () => {}, apply: async () => {}, cancel: () => {} };
}
