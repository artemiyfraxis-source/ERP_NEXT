import { useMemo, useState } from "react";
import type { EmployeeCardTask } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { closeTasks, taskKind } from "./employeeCardApi";
import { formatDay, plural } from "./format";
import { PageWindow } from "./PageWindow";

/** Окно «Все задачи» личной карточки (SH-10): все открытые задачи разделов человека таблицей, новые сверху; отметить
 *  несколько и «Закрыть отмеченные» — вместо кнопки «Закрыть» в каждой из 114 строк. Больше одной — сначала вопрос
 *  (закрытая руками задача считается сделанной). Не закрытые остаются отмеченными, с причиной. Без права закрытия
 *  (просмотр глазами сотрудника, чужая карточка без полного доступа) — только таблица. */

type Props = {
  tasks: EmployeeCardTask[];
  canClose: boolean;
  openProject?: (project: string) => void;
  /** Закрыто хоть что-то — карточка перечитывает задачи. */
  onClosed: () => Promise<unknown> | void;
  close: () => void;
};

/** Отказ «Закрыть отмеченные»: DataTable оставляет отметки, когда действие бросает. */
class KeepMarked extends Error {}

const SHOWN_FAILURES = 5;

export function EmployeeTasksWindow({ tasks, canClose, openProject, onClosed, close }: Props) {
  const [notice, setNotice] = useState("");
  const [failures, setFailures] = useState<{ title: string; error: string }[]>([]);
  const [asking, setAsking] = useState<{ rows: EmployeeCardTask[]; answer: (yes: boolean) => void } | null>(null);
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

  function ask(rows: EmployeeCardTask[]) {
    return new Promise<boolean>((resolve) => setAsking({ rows, answer: (yes) => { setAsking(null); resolve(yes); } }));
  }

  async function closeMarked(rows: EmployeeCardTask[]) {
    setNotice("");
    setFailures([]);
    // Одну отмеченную закрывают сразу, как раньше кнопкой в строке; несколько — после вопроса.
    if (rows.length > 1 && !await ask(rows)) throw new KeepMarked();
    const result = await closeTasks(rows.map((task) => task.id));
    const titles = new Map(rows.map((task) => [task.id, task.title]));
    if (result.closed.length) await onClosed();
    setNotice(result.failed.length
      ? `Закрыто ${result.closed.length}, не закрыто ${result.failed.length}`
      : `Закрыто задач: ${result.closed.length}`);
    if (result.failed.length) {
      setFailures(result.failed.map((item) => ({ title: titles.get(item.id) ?? item.id, error: item.error })));
      throw new KeepMarked(); // не закрытые остаются отмеченными — повторить одним нажатием
    }
  }

  const kinds = asking ? countKinds(asking.rows) : [];
  return <PageWindow label="Все задачи" size="table" close={close} dismissable>
    <section className="panel ecx-window">
      <header className="ecx-head-row">
        <h2>Все задачи <span className="page-count">{tasks.length}</span></h2>
        <button type="button" className="secondary small" aria-label="Закрыть окно" onClick={close}>×</button>
      </header>
      {notice && !failures.length && <div className="success-banner" role="status">{notice}</div>}
      {failures.length > 0 && <div className="error-banner" role="alert">
        <strong>{notice}</strong>
        <ul className="ecx-failures">
          {failures.slice(0, SHOWN_FAILURES).map((item) => <li key={item.title}>{item.title}: {item.error}</li>)}
          {failures.length > SHOWN_FAILURES && <li>и ещё {failures.length - SHOWN_FAILURES}</li>}
        </ul>
      </div>}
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
    {asking && <PageWindow label="Закрыть задачи" size="confirm" close={() => asking.answer(false)}>
      <div className="panel ecx-confirm">
        <h2>Закрыть {asking.rows.length} {plural(asking.rows.length, ["задачу", "задачи", "задач"])}? Работа по ним считается сделанной.</h2>
        <ul>
          {kinds.map(([kind, count]) => <li key={kind}>{kind} — {count}</li>)}
        </ul>
        <div className="form-actions">
          <button type="button" className="primary" onClick={() => asking.answer(true)}>
            Закрыть {asking.rows.length} {plural(asking.rows.length, ["задачу", "задачи", "задач"])}
          </button>
          <button type="button" className="secondary" onClick={() => asking.answer(false)}>Отмена</button>
        </div>
      </div>
    </PageWindow>}
  </PageWindow>;
}

/** Сколько отмеченных задач каждого вида — по убыванию, затем по имени. */
function countKinds(rows: EmployeeCardTask[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const task of rows) counts.set(taskKind(task), (counts.get(taskKind(task)) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "ru"));
}
