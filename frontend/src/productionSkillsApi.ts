import { api, type ProductionAbsence, type ProductionShift, type ProductionSkill } from "./api";

/** Строка матрицы без монтажника — как её принимает сервер. */
export type SkillRow = Omit<ProductionSkill, "operator_id">;

/** Один монтажник в общем сохранении: что окно видело при открытии (`expected`) и его новая полная матрица. */
export interface OperatorSkillsChange {
  operator_id: string;
  expected: SkillRow[];
  skills: SkillRow[];
}

/** «Компетенции» одним сохранением (`skills_api.py`): все правки вместе; 409 — кого-то из них уже правил другой
 *  компьютер, сервер ничего не записал. */
export const saveSkillsTogether = (operators: OperatorSkillsChange[]) => api<void>("/api/production/skills", {
  method: "PUT", body: JSON.stringify({ operators }),
});

/** Что окно «Календарь цеха» видело при открытии: сервер сверяет это в той же транзакции, что и запись. */
export interface CalendarExpected {
  holidays: string[];
  absences: Array<Pick<ProductionAbsence, "operator_id" | "from_date" | "to_date" | "kind">>;
  shift: ProductionShift | null;
}

const manual = (absences: ProductionAbsence[]) => absences.filter((item) => !item.leave_request_id)
  .map(({ operator_id, from_date, to_date, kind }) => ({ operator_id, from_date, to_date, kind }));

/** Снимок календаря, как его отдал сервер (отсутствия по заявлениям не сверяются: их пишет не это окно). */
export const calendarExpected = (holidays: string[], absences: ProductionAbsence[], shift: ProductionShift | null | undefined): CalendarExpected => ({
  holidays, absences: manual(absences), shift: shift ?? null,
});

/** Запись календаря со сверкой: 409 — его уже изменили с другого компьютера, ничего не записано. */
export const saveCalendarChecked = (holidays: string[], absences: ProductionAbsence[], shift: ProductionShift, expected: CalendarExpected) =>
  api<void>("/api/production/calendar", {
    method: "PUT", body: JSON.stringify({ holidays, shift, absences: manual(absences), expected }),
  });
