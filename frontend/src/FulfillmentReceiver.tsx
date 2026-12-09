import { useEffect, useState } from "react";
import { identityApi, type FulfillmentReceiver, type FulfillmentRequest, type PersonOption } from "./api";

type Employee = PersonOption;

/* Поле «Получил» во всех окнах выдачи со склада (владелец 08.12.2026): кто физически забрал комплект. Список — действующие сотрудники
   (`/api/auth/people` — любому вошедшему, кладовщику без права на справочник тоже); пункт «Другой (вписать)…» и незагрузившийся список дают поле для
   фамилии — тогда уходит только имя, без staff_id. Получатель по умолчанию ставится, только если заявка несёт `executor`
   (исполнитель производственного задания); без него поле пустое. Пока получатель не выбран или не вписан, «Выдать» недоступна. */

/** Значение пункта «Другой (вписать)…» в списке; id сотрудников — UUID, так что не совпадёт. */
export const OTHER_RECEIVER = "__other__";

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

export function receivedBy(users: Employee[], id: string): FulfillmentReceiver | null {
  const user = users.find((item) => item.id === id);
  return user ? { staff_id: user.id, name: user.name } : null;
}

export type ReceiverChoice = ReturnType<typeof useReceiverChoice>;

/** Выбор получателя; пользователь, раз выбравший, больше не перезаписывается значением по умолчанию. */
export function useReceiverChoice(requests: Array<Pick<FulfillmentRequest, "executor">>) {
  const { users, problem } = useReceivers();
  const [chosen, setChosen] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const value = problem ? OTHER_RECEIVER : chosen ?? defaultReceiver(users, requests);
  const name = typed.replace(/\s+/g, " ").trim();
  const receiver = value === OTHER_RECEIVER ? (name ? { name } : null) : receivedBy(users, value);
  return { users, problem, value, setValue: setChosen, typed, setTyped, receiver };
}

export function ReceiverSelect({ choice, disabled }: { choice: ReceiverChoice; disabled?: boolean }) {
  const { users, problem, value, setValue, typed, setTyped } = choice;
  const other = value === OTHER_RECEIVER;
  return <div className="fb-receiver-row">
    {problem
      ? <p className="warning-inline" role="status">{problem}</p>
      : <label className="fb-receiver">Получил
        <select value={value} required disabled={disabled} onChange={(event) => setValue(event.target.value)}>
          <option value="">— выберите —</option>
          {users.map((user) => <option key={user.id} value={user.id}>{user.name}{user.department ? ` — ${user.department}` : ""}</option>)}
          <option value={OTHER_RECEIVER}>Другой (вписать)…</option>
        </select></label>}
    {other && <label className="fb-receiver">{problem ? "Получил" : "Фамилия получателя"}
      <input type="text" value={typed} required disabled={disabled} maxLength={255} autoComplete="off" placeholder="Фамилия И. О."
        autoFocus={!problem} onChange={(event) => setTyped(event.target.value)} /></label>}
  </div>;
}
