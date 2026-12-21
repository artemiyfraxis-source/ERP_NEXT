import { failureText, projectTasksApi, type EmployeeCardTask } from "./api";

/** Задачи личной карточки (SH-CARD): вид задачи из её текста и закрытие нескольких отмеченных разом. Своих маршрутов
 *  на сервере нет — закрывает тот же POST /api/project-tasks/{id}/close, что и раньше кнопка в строке. */

/** Вид задачи — текст до двоеточия («Оформить отгрузку: 663К.2 КБ1» → «Оформить отгрузку»): проект и КБ стоят своими колонками. */
export function taskKind(task: Pick<EmployeeCardTask, "title">): string {
  const title = task.title.trim();
  const colon = title.indexOf(":");
  return (colon > 0 ? title.slice(0, colon) : title).trim();
}

export type CloseResult = { closed: string[]; failed: { id: string; error: string }[] };

/** Закрывает задачи по одной, не больше `parallel` запросов сразу; отказ по одной задаче не останавливает остальные. */
export async function closeTasks(ids: string[], parallel = 4): Promise<CloseResult> {
  const result: CloseResult = { closed: [], failed: [] };
  let next = 0;
  async function worker() {
    while (next < ids.length) {
      const id = ids[next++];
      try {
        await projectTasksApi.close(id);
        result.closed.push(id);
      } catch (reason) {
        result.failed.push({ id, error: failureText(reason, "Задача не закрыта") });
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(parallel, ids.length) }, worker));
  return result;
}
