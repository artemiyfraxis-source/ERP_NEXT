import { useMemo, useState } from "react";
import type { EmployeeCardTask } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { closeTasks, taskKind } from "./employeeCardApi";
import { formatDay } from "./format";
import { PageWindow } from "./PageWindow";

/** Окно «Все задачи» личной карточки (SH-10): все открытые задачи разделов человека таблицей, новые сверху; отметить
 *  несколько и «Закрыть отмеченные» — вместо кнопки «Закрыть» в каждой из 114 строк. Без права закрытия (просмотр
 *  глазами сотрудника, чужая карточка без полного доступа) — только таблица. */

type Props = {
  tasks: EmployeeCardTask[];
  canClose: boolean;
  openProject?: (project: string) => void;
  /** Закрыто хоть что-то — карточка перечитывает задачи. */
  onClosed: () => Promise<unknown> | void;
  close: () => void;
};

export function EmployeeTasksWindow({ tasks, canClose, openProject, onClosed, close }: Props) {
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const columns = useMemo<DataColumn<EmployeeCardTask>[]>(() => [
    { key: "created_at", title: "Дата", width: 104, value: (task) => task.created_at, render: (task) => <span className="num">{formatDay(task.created_at)}</span> },
    {
      key: "project", title: "Проект", width: 110, filter: true, value: (task) => task.project,
      render: (task) => openProject
        ? <button type="button" className="link-button" aria-label={`Карточка проекта ${task.project}`}
          onClick={(event) => { event.stopPropagation(); openProject(task.project); }}>{task.project}</button>
        : <strong>{task.project}</strong>,
    },
    { key: "item_index", title: "КБ", width: 80, value: (task) => task.item_index ?? "" },
    { key: "kind", title: "Задача", grow: true, filter: true, value: (task) => taskKind(task) },
    { key: "module_label", title: "Раздел", width: 140, filter: true, value: (task) => task.module_label },
  ], [openProject]);

  async function closeMarked(rows: EmployeeCardTask[]) {
    setNotice("");
    setError("");
    const result = await closeTasks(rows.map((task) => task.id));
    if (result.closed.length) {
      setNotice(`Закрыто задач: ${result.closed.length}`);
      await onClosed();
    }
    if (result.failed.length) {
      setError(`Не закрыто: ${result.failed.length}. ${result.failed[0].error}`);
    }
  }

  return <PageWindow label="Все задачи" size="table" close={close} dismissable>
    <section className="panel ecx-window">
      <header className="ecx-head-row">
        <h2>Все задачи <span className="page-count">{tasks.length}</span></h2>
        <button type="button" className="secondary small" aria-label="Закрыть окно" onClick={close}>×</button>
      </header>
      {notice && <div className="success-banner" role="status">{notice}</div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <DataTable label="Список задач" storageKey="employee-tasks:v1" rows={tasks} columns={columns} rowKey={(task) => task.id}
        rowLabel={(task) => task.title} pageSize={200} exportName="Задачи"
        searchPlaceholder="Проект, КБ или задача" searchText={(task) => [task.project, task.item_index ?? "", task.title, task.module_label]}
        emptyText="Открытых задач нет"
        bulkActions={canClose ? [{
          label: "Закрыть отмеченные",
          text: (rows) => `Закрыть отмеченные (${rows.length})`,
          run: closeMarked,
        }] : []} />
    </section>
  </PageWindow>;
}
