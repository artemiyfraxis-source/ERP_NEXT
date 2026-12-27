import { useEffect, useRef, useState } from "react";
import { identityApi, type FulfillmentReceiver, type FulfillmentRequest, type PersonOption } from "./api";

type Employee = PersonOption;

/* Поле «Получил» во всех окнах выдачи со склада (владелец 08.12.2026): кто физически забрал комплект. Список — действующие сотрудники
   (`/api/auth/people` — любому вошедшему, кладовщику без права на справочник тоже); пункт «Другой (вписать)…» и незагрузившийся список дают поле для
   фамилии — тогда уходит только имя, без staff_id. Получатель по умолчанию: `executor` (исполнитель производственного задания),
   без него — кто последним получал по этой КБ, потом по этому заказу (`handouts`); по чужому заказу не подставляется. Цеховые
   в списке первыми. Пока получатель не выбран или не вписан, «Выдать» недоступна. */

/** Значение пункта «Другой (вписать)…» в списке; id сотрудников — UUID, так что не совпадёт. */
export const OTHER_RECEIVER = "__other__";
/** Отдел цеха — по смыслу слова: список отделов правит администратор. */
const SHOP = /монтаж|производств|цех|сборк/i;

/** Пустой или незагрузившийся список: получателя вписывают руками; `problem` — короткая строка над полем. */
export function useReceivers(): { users: Employee[]; problem: string } {
  const [users, setUsers] = useState<Employee[]>([]);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let alive = true;
    identityApi.people()
      .then((result) => {
        if (!alive) return;
        const staff = result.staff ?? [];
        setUsers(staff);
        setProblem(staff.length ? "" : "Список сотрудников пуст — впишите фамилию");
      })
      .catch(() => { if (alive) setProblem("Список сотрудников не загрузился — впишите фамилию"); });
    return () => { alive = false; };
  }, []);
  return { users, problem };
}

/** Получатель по умолчанию: исполнитель задания, найденный в справочнике по id, а если id нет — по имени. */
export function defaultReceiver(users: Employee[], requests: Array<Pick<FulfillmentRequest, "executor">>): string {
  const ids = new Set(requests.map((request) => {
    const executor = request.executor;
    if (!executor) return "";
    const found = users.find((user) => (executor.staff_id && user.id === executor.staff_id) || user.name === executor.name);
    return found?.id ?? "";
  }));
  return ids.size === 1 ? [...ids][0] : "";
}

type Asked = Pick<FulfillmentRequest, "executor"> & Partial<Pick<FulfillmentRequest, "id" | "project" | "handouts">>;

/** Кто последним получал по этим заявкам (самая поздняя выдача). */
function lastHandout(requests: Asked[]) {
  return requests.flatMap((request) => request.handouts ?? [])
    .sort((a, b) => Date.parse(a.issued_at) - Date.parse(b.issued_at) || a.seq - b.seq).at(-1);
}

/** Последний получатель этой КБ, а если по ней ещё не выдавали — этого заказа (`order` — КБ окна; берутся только с тем же
 *  проектом). Заявки разных заказов разом — никого. Последнего нет в списке (уволен, вписан от руки) — тоже никого, а не
 *  предпоследний. */
export function historyReceiver(users: Employee[], requests: Asked[], order: Asked[] = requests): string {
  const projects = new Set(requests.map((request) => request.project || request.id));
  if (projects.size > 1) return "";
  const project = requests[0]?.project;
  const last = lastHandout(requests) ?? (project ? lastHandout(order.filter((request) => request.project === project)) : undefined);
  if (!last) return "";
  const { staff_id, name } = last.receiver;
  return users.find((user) => (staff_id ? user.id === staff_id : user.name === name))?.id ?? "";
}

export function receivedBy(users: Employee[], id: string): FulfillmentReceiver | null {
  const user = users.find((item) => item.id === id);
  return user ? { staff_id: user.id, name: user.name } : null;
}

export type ReceiverChoice = ReturnType<typeof useReceiverChoice>;

/** Выбор получателя; пользователь, раз выбравший, больше не перезаписывается значением по умолчанию. */
export function useReceiverChoice(requests: Asked[], order?: Asked[]) {
  const { users, problem } = useReceivers();
  const [chosen, setChosen] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  // Подставленный по прошлым выдачам держится, пока окно на той же КБ: перечитанный список не меняет фамилию под рукой.
  const kept = useRef({ key: "", value: "" });
  const fallback = () => {
    const executor = defaultReceiver(users, requests);
    // Исполнители названы, но разные — решает человек, а не прошлая выдача.
    if (executor || requests.some((request) => defaultReceiver(users, [request]))) return executor;
    const key = requests.map((request) => request.id).join();
    if (kept.current.key !== key || !kept.current.value) kept.current = { key, value: historyReceiver(users, requests, order) };
    return kept.current.value;
  };
  const value = problem ? OTHER_RECEIVER : chosen ?? fallback();
  // Откуда взялась подставленная фамилия — рядом с ней: её проверяют, а не принимают на веру.
  const from = problem || chosen !== null || !value ? "" : defaultReceiver(users, requests) === value ? "исполнитель задания" : "последний получатель этого заказа";
  const name = typed.replace(/\s+/g, " ").trim();
  const receiver = value === OTHER_RECEIVER ? (name ? { name } : null) : receivedBy(users, value);
  return { users, problem, value, setValue: setChosen, typed, setTyped, receiver, from };
}

export function ReceiverSelect({ choice, disabled }: { choice: ReceiverChoice; disabled?: boolean }) {
  const { users, problem, value, setValue, typed, setTyped, from } = choice;
  const other = value === OTHER_RECEIVER;
  const shop = users.filter((user) => SHOP.test(user.department));
  const rest = users.filter((user) => !SHOP.test(user.department));
  const option = (user: Employee) => <option key={user.id} value={user.id}>{user.name}{user.department ? ` — ${user.department}` : ""}</option>;
  return <div className="fb-receiver-row">
    {problem
      ? <p className="warning-inline" role="status">{problem}</p>
      : <label className="fb-receiver">Получил
        <select value={value} required disabled={disabled} onChange={(event) => setValue(event.target.value)}>
          <option value="">— выберите —</option>
          {shop.length && rest.length ? <><optgroup label="Цех">{shop.map(option)}</optgroup><optgroup label="Остальные сотрудники">{rest.map(option)}</optgroup></> : users.map(option)}
          <option value={OTHER_RECEIVER}>Другой (вписать)…</option>
        </select></label>}
    {from && <span className="muted fb-receiver-from">{from}</span>}
    {other && <label className="fb-receiver">{problem ? "Получил" : "Фамилия получателя"}
      <input type="text" value={typed} required disabled={disabled} maxLength={255} autoComplete="off" placeholder="Фамилия И. О."
        autoFocus={!problem} onChange={(event) => setTyped(event.target.value)} /></label>}
  </div>;
}
