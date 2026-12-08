import { useEffect, useState } from "react";
import { identityApi, type FulfillmentReceiver, type FulfillmentRequest, type LoginStaff } from "./api";

type Employee = LoginStaff;

/* Поле «Получил» во всех окнах выдачи со склада (владелец 08.12.2026): кто физически забрал комплект. Список — действующие сотрудники
   (список входа: доступен и кладовщику без права на справочник); по умолчанию — исполнитель производственного задания, если заявка его несёт. Пока никто не выбран, «Выдать»
   недоступна. */

export function useReceivers(): Employee[] {
  const [users, setUsers] = useState<Employee[]>([]);
  useEffect(() => {
    let alive = true;
    identityApi.loginStaff().then((result) => { if (alive) setUsers(result.staff ?? []); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  return users;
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

/** Выбор получателя; пользователь, раз выбравший, больше не перезаписывается значением по умолчанию. */
export function useReceiverChoice(requests: Array<Pick<FulfillmentRequest, "executor">>) {
  const users = useReceivers();
  const [chosen, setChosen] = useState<string | null>(null);
  const value = chosen ?? defaultReceiver(users, requests);
  return { users, value, setValue: setChosen, receiver: receivedBy(users, value) };
}

export function ReceiverSelect({ users, value, onChange, disabled }: { users: Employee[]; value: string; onChange: (id: string) => void; disabled?: boolean }) {
  return <label className="fb-receiver">Получил
    <select value={value} required disabled={disabled} onChange={(event) => onChange(event.target.value)}>
      <option value="">— выберите —</option>
      {users.map((user) => <option key={user.id} value={user.id}>{user.name}{user.department ? ` — ${user.department}` : ""}</option>)}
    </select></label>;
}
