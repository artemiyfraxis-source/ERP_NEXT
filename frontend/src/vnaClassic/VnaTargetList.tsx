import { useEffect, useMemo, useState } from "react";
import { failureText } from "../api";
import { DataTable, type DataColumn } from "../DataTable";
import { formatDay } from "../format";
import { searchRows } from "../searchText";
import { vnaBenchApi, type VnaBenchInstrumentTarget, type VnaBenchTarget } from "./vnaBenchApi";
import "../VnaTargetList.css";

const columns: DataColumn<VnaBenchInstrumentTarget>[] = [
  { key: "number", title: "Номер СИ", value: (row) => row.number, width: 112,
    render: (row) => <span className="vna-target-number">{row.number}</span> },
  // Owner 02.12.2026: identical adapters (СИ.006/007, СИ.014/015…) differ only by the maker's serial.
  { key: "serial", title: "Зав. №", value: (row) => row.serial_number ?? "", width: 120,
    render: (row) => <span className="vna-target-serial">{row.serial_number || "—"}</span> },
  { key: "name", title: "Наименование", value: (row) => row.name, grow: true, wrap: true },
  { key: "interfaces", title: "Разъёмы", value: (row) => row.interfaces_text || "—", wrap: true, minWidth: 200 },
  { key: "measured", title: "Последний замер", value: (row) => row.last_measured_at ?? "", width: 148, align: "right",
    render: (row) => <span className="vna-target-date">{row.last_measured_at ? formatDay(row.last_measured_at) : "не мерили"}</span> },
];

export function VnaTargetList({ sessionId, query, visible, onPick }: {
  sessionId: string | null; query: string; visible: boolean; onPick: (target: VnaBenchTarget) => void;
}) {
  const [rows, setRows] = useState<VnaBenchInstrumentTarget[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  // Refresh on return: the selected instrument may have been measured while the list was hidden.
  useEffect(() => {
    if (!visible) return;
    let live = true;
    setRows(null); setError("");
    vnaBenchApi.targets().then((result) => { if (live) setRows(Array.isArray(result?.targets) ? result.targets : []); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить СИ для замера")); });
    return () => { live = false; };
  }, [sessionId, attempt, visible]);

  // Adapters first, by connector series (owner 02.12.2026), then measuring kits and the rest; inside a group — never
  // measured first, then the oldest measurement, then the natural inventory number (as before).
  const filtered = useMemo(() => searchRows(rows ?? [],
    (row) => [row.number, row.name, row.interfaces_text, row.serial_number], query).sort((a, b) =>
      Number(a.role !== undefined && a.role !== "adapter") - Number(b.role !== undefined && b.role !== "adapter")
      || (a.role === "adapter" && b.role === "adapter" ? (a.series ?? "").localeCompare(b.series ?? "", "ru") : 0)
      || Number(Boolean(a.last_measured_at)) - Number(Boolean(b.last_measured_at))
      || (a.last_measured_at && b.last_measured_at ? Date.parse(a.last_measured_at) - Date.parse(b.last_measured_at) : 0)
      || a.number.localeCompare(b.number, "ru", { numeric: true })), [rows, query]);

  if (!visible) return null;
  return <section className="vna-target-list" aria-label="СИ для замера">
    <h3>СИ для замера</h3>
    {error ? <>
      <div className="error-banner" role="alert">{error}</div>
      <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button>
    </> : rows === null ? <p className="empty" role="status">Загрузка…</p>
      : rows.length === 0 ? <p className="empty" role="status">Нет СИ с ВЧ-разъёмами — заведите СИ в реестре</p>
      : <DataTable rows={filtered} columns={columns} rowKey={(row) => row.instrument_id} hideSearch pageSize={50}
        label="Список СИ" emptyText="Нет СИ по запросу — измените поиск" onRowClick={(row) => onPick({
          kind: "instrument", instrument_id: row.instrument_id, number: row.number, name: row.name, serial_number: row.serial_number,
        })} rowTitle={(row) => `Выбрать ${row.number} · ${row.name}`} />}
  </section>;
}
