import { useEffect, useMemo, useState } from "react";
import { failureText, shippingApi, type CustomerUsage, type ShippingCustomer } from "./api";
import { DataTable, type DataColumn } from "./DataTable";

/* «Заказчики» (владелец 01.12.2026): справочник, который ERP ведёт сам по карточкам и отправкам — адреса, получатели и ТК
   каждого заказчика с числом применений. Раздел «Справочники → Заказчики» (23.12.2026, был кнопкой в шапке «Приёмки с производства»); права
   прежние — «Отгрузка» или «Отгрузка — склад». Только чтение: подсказка в «Данных отправки» берёт отсюда самое частое. */

const TOP = 3;
const lines = (items: CustomerUsage[], text: (item: CustomerUsage) => string) => items.slice(0, TOP).map((item) => `${text(item)} ×${item.uses}`)
  .concat(items.length > TOP ? [`ещё ${items.length - TOP}`] : []);
const cell = (values: string[]) => <span className="customer-lines">{values.map((value, index) => <span key={index}>{value}</span>)}</span>;

const COLUMNS: DataColumn<ShippingCustomer>[] = [
  { key: "name", title: "Заказчик", value: (row) => row.name, width: 240 },
  { key: "inn", title: "ИНН", value: (row) => row.inn ?? "", width: 110 },
  { key: "addresses", title: "Адреса", value: (row) => row.addresses.map((item) => item.value).join("; "), wrap: true, grow: true,
    render: (row) => cell(lines(row.addresses, (item) => item.value)) },
  { key: "contacts", title: "Получатели", value: (row) => row.contacts.map((item) => `${item.value} ${item.extra}`).join("; "), wrap: true, width: 240,
    render: (row) => cell(lines(row.contacts, (item) => `${item.value}${item.extra ? `, ${item.extra}` : ""}`)) },
  { key: "carriers", title: "ТК", value: (row) => row.carriers.map((item) => item.value).join("; "), width: 160,
    render: (row) => cell(lines(row.carriers, (item) => item.value)) },
  { key: "last_project", title: "Последний проект", value: (row) => row.last_project, width: 140 },
];

export function CustomersPage() {
  const [rows, setRows] = useState<ShippingCustomer[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    shippingApi.customers().then((found) => { if (live) setRows(found); }).catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить заказчиков")); });
    return () => { live = false; };
  }, [attempt]);
  const columns = useMemo(() => COLUMNS, []);
  return <section className="page customers-page">
      <header className="page-head"><h1>Заказчики</h1></header>
      <p className="page-sub">Ведётся сам по карточкам проектов и отправкам. Число после «×» — сколько раз значение применялось.</p>
      {error && <div className="error-banner" role="alert">{error} <button type="button" className="link-button" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>}
      {/* Не загрузилось — таблицы нет: пустая сказала бы «заказчиков нет». */}
      {rows === null ? !error && <div className="empty">Загрузка…</div>
        : <DataTable label="Заказчики" storageKey="shipping-customers:v1" rows={rows} columns={columns} rowKey={(row) => row.id}
            exportName="Заказчики" searchPlaceholder="Заказчик, ИНН, адрес, получатель, ТК или проект…"
            searchText={(row) => [row.name, row.inn, row.projects.join(" "), ...row.addresses.map((i) => i.value), ...row.contacts.map((i) => `${i.value} ${i.extra}`), ...row.carriers.map((i) => i.value)]}
            emptyText="Справочник пуст: он заполнится сам, когда появятся карточки и отправки с заказчиком." />}
  </section>;
}
