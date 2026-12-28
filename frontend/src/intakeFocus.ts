import type { ActionId } from "./intakeBoard";

// Отдельно от окна карточки: вкладке «Где сейчас» нужно только это, само окно — нет.

/** Что в окне открыть сразу: подпись поля, у которого стоит карандаш, или «file» — выбор файла УПД. */
export type FocusField = string;
export const FOCUS_OF: Partial<Record<ActionId, FocusField>> = { "enter-upd": "УПД", "enter-upd-number": "№ УПД", "enter-upd-file": "file", "enter-track": "Трек" };
