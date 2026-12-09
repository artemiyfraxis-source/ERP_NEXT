import { useEffect, useRef, useState } from "react";
import { failureText, productionApi } from "./api";
import { PageWindow } from "./PageWindow";
import { formatNumber } from "./format";
import { batchItems, type CuttingAssignOptions, type CuttingGroup, type CuttingKind, type CuttingLine, type CuttingStrip } from "./cuttingGroups";

const mm = (value: number | null | undefined) => value == null ? "—" : formatNumber(value);
const strip = (value: CuttingStrip | null) => value ? <span title={value.mode || undefined}>{mm(value.length_mm)}</span> : "—";
// The art and the name are often the same text («ПВАМ 0,35 белый · ПВАМ 0,35 белый», review of #1296): once.
const lineName = (line: CuttingLine) => line.kind === "labels" ? line.text : [...new Set([line.art, line.name].filter(Boolean))].join(" · ");

/** The combined group's one list (owner 07.12): КБ on every row, rows in server order, a separator before each setup
 *  block, «Готово» / «Вернуть» per row for whoever holds the session; everyone else reads. */
export function CuttingBatchTable({ kind, lines, canAct, pending, waitHint, onLine }: {
  kind: CuttingKind; lines: readonly CuttingLine[];
  /** The row actions are shown (not read-only, group not done). */
  canAct: boolean;
  /** …and enabled (session in work, not busy). */
  pending: boolean; waitHint?: string;
  onLine: (line: CuttingLine, quantity: number) => void;
}) {
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [typed, setTyped] = useState<Record<string, string>>({});
  const items = batchItems(lines, { onlyOpen, query });
  const cut = kind === "cut";
  const columns = cut ? 10 : 8;
  const qtyKey = (line: CuttingLine) => `${line.member_id}:${line.key}:${line.done}`;
  const qtyOf = (line: CuttingLine) => typed[qtyKey(line)] ?? String(line.left);
  const qtyOk = (line: CuttingLine) => { const n = Number(qtyOf(line)); return Number.isInteger(n) && n > 0 && n <= line.left; };
  const enabled = canAct && !pending && !waitHint;
  return <div className="cutting-batch">
    <div className="cutting-batch-bar">
      <input type="search" name="batch-search" autoComplete="off" aria-label="КБ или провод" placeholder={kind === "labels" ? "КБ или текст…" : "КБ или провод…"}
        value={query} onChange={(event) => setQuery(event.target.value)} />
      <button type="button" className={`cutting-chip${onlyOpen ? " on" : ""}`} aria-pressed={onlyOpen} onClick={() => setOnlyOpen(!onlyOpen)}>
        Только невыполненные{onlyOpen ? " ×" : ""}</button>
      {cut && <span className="cutting-batch-order">Порядок: провод → зачистка → длина по убыванию</span>}
    </div>
    <table className="cutting-batch-table" aria-label={kind === "labels" ? "Этикетки по КБ" : kind === "tubes" ? "Трубки по КБ" : "Провода по КБ"}>
      <thead><tr>
        <th>КБ</th>
        <th>{kind === "labels" ? "Текст" : kind === "tubes" ? "Трубка" : "Провод"}</th>
        {kind === "labels" ? <th>Трубка</th> : <th>Изделие</th>}
        <th className="num">Длина, мм</th>
        {cut && <><th className="num">Зачистка А, мм</th><th className="num">Зачистка Б, мм</th></>}
        <th className="num">План, шт</th><th className="num">Сделано</th><th className="num">Осталось</th>
        <th aria-label="Действия" />
      </tr></thead>
      <tbody>
        {items.map((item) => {
          if (item.type === "setup") return <tr key={item.key} className="cutting-setup"><td colSpan={columns}>
            <span>{item.text}</span><span className="cutting-setup-count">{formatNumber(item.pieces)} шт · {formatNumber(item.positions)} поз.</span></td></tr>;
          const line = item.line;
          const done = line.left <= 0;
          const name = lineName(line);
          const back = line.returnable ?? line.done;
          const handedIn = line.done > 0 && back <= 0;
          return <tr key={item.key} className={done ? "cutting-line-done" : undefined}>
            <td><b>{line.item}</b></td>
            <td className="cutting-line-name">{name || "—"}{line.warnings.map((warning) => <span key={warning} className="cutting-warn" title={warning}>{warning}</span>)}</td>
            <td className="cutting-line-item">{kind === "labels" ? [line.art, line.name].filter(Boolean).join(" · ") || "—" : line.item_name}</td>
            <td className="num">{mm(line.length_mm)}</td>
            {cut && <><td className="num">{strip(line.strip_a)}</td><td className="num">{strip(line.strip_b)}</td></>}
            <td className="num"><b>{formatNumber(line.plan)}</b></td>
            <td className="num">{formatNumber(line.done)}</td>
            <td className="num">{done ? "—" : formatNumber(line.left)}</td>
            <td><div className="cutting-line-act">{!canAct ? (done ? <span className="cutting-row-done">Готово</span> : null)
              : done ? <><span className="cutting-row-done">Готово</span>
                {handedIn ? <span className="cutting-line-handed">сдано в КБ</span>
                  : <button type="button" className="secondary small" disabled={!enabled || back <= 0} title={waitHint}
                    aria-label={`Вернуть ${line.item} ${name}`} onClick={() => onLine(line, -back)}>Вернуть</button>}</>
                : <>
                  <input type="number" name={`done-${line.member_id}-${line.key}`} autoComplete="off" min="1" max={line.left} step="1" inputMode="numeric"
                    aria-label={`Сделано ${line.item} ${name}`} disabled={!enabled} value={qtyOf(line)}
                    onChange={(event) => setTyped((current) => ({ ...current, [qtyKey(line)]: event.target.value }))} />
                  <button type="button" className="primary small" disabled={!enabled || !qtyOk(line)} title={waitHint}
                    aria-label={`Готово ${line.item} ${name}`} onClick={() => onLine(line, Number(qtyOf(line)))}>Готово</button></>}</div></td>
          </tr>;
        })}
        {!items.length && <tr><td colSpan={columns} className="empty">{lines.length ? "Нет строк по условию" : "В группе нет строк"}</td></tr>}
      </tbody>
    </table>
  </div>;
}

const pad = (n: number) => String(n).padStart(2, "0");
const iso = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
const short = (value: string) => { const [, month, day] = value.split("-"); return `${day}.${month}`; };

/** «Назначить…» (master): operator, date, one machine for the whole group. */
export function CuttingAssignWindow({ group, summary, close, onAssigned }: {
  group: CuttingGroup; summary: string; close: () => void; onAssigned: (group: CuttingGroup) => void;
}) {
  const [options, setOptions] = useState<CuttingAssignOptions | null>(null);
  const [operator, setOperator] = useState("");
  // The group's current operator when it is assigned to one, else nobody: the master picks (never the first by name).
  const current = [...new Set(group.rows.filter((row) => row.membership_state === "active").flatMap((row) => row.operator_ids))];
  const [machine, setMachine] = useState("");
  const today = useRef(new Date());
  const tomorrow = new Date(today.current.getTime() + 86_400_000);
  const [date, setDate] = useState(iso(tomorrow));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    productionApi.cuttingGroupAssignOptions(group.id).then((answer) => {
      if (!live) return;
      setOptions(answer);
      setOperator(current.length === 1 && answer.operators.some((item) => item.id === current[0]) ? current[0] : "");
      // The server already defaults the only unit of a single model; with alternatives it leaves the choice to the master.
      setMachine(answer.default_machine_id ?? "");
    }).catch((reason) => { if (live) setError(failureText(reason, "Список операторов и станков не загружен")); });
    return () => { live = false; };
  }, [group.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // A machine is chosen only when the group's КБ need one (the group names a machine model and БД.ОБ has its units);
  // otherwise the group is assigned without a machine.
  const needMachine = Boolean(group.machine) && Boolean(options?.machines.length);
  const valid = Boolean(operator && date && (!needMachine || machine));
  async function save() {
    if (!valid || busy) return;
    setBusy(true); setError("");
    try {
      const answer = await productionApi.assignCuttingGroup(group.id, { version: group.version, operator_ids: [operator],
        requested_start: `${date}T08:00:00+03:00`, ...(needMachine && machine ? { machine_id: machine } : {}) });
      onAssigned(answer.group); close();
    } catch (reason) { setError(failureText(reason, "Группа не назначена")); setBusy(false); }
  }
  const chip = (value: Date, label: string) => <button type="button" className={`cutting-chip${date === iso(value) ? " on" : ""}`}
    aria-pressed={date === iso(value)} disabled={busy} onClick={() => setDate(iso(value))}>{label}, {short(iso(value))}</button>;
  return <PageWindow label="Назначить группу" width={580} close={() => { if (!busy) close(); }}>
    <div className="panel cutting-assign">
      <h2>Назначить: {group.number}</h2>
      <p className="cutting-assign-sum">{summary}</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <label>Оператор<select name="operator" autoComplete="off" disabled={busy || !options} value={operator} onChange={(event) => setOperator(event.target.value)}>
        <option value="">{options?.operators.length ? "Выберите оператора" : "—"}</option>
        {options?.operators.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <div className="cutting-assign-date"><span>Дата</span>
        {chip(today.current, "Сегодня")}{chip(tomorrow, "Завтра")}
        <input type="date" name="date" autoComplete="off" aria-label="Дата" disabled={busy} value={date} onChange={(event) => setDate(event.target.value)} /></div>
      {needMachine ? <label>Станок<select name="machine" autoComplete="off" disabled={busy} value={machine} onChange={(event) => setMachine(event.target.value)}>
        <option value="">Выберите станок</option>
        {options?.machines.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select></label>
        : options && !options.machines_error && <p className="cutting-assign-sum">Станок: {group.machine ? "в БД.ОБ нет единиц этой модели на площадке — без станка" : "не нужен"}</p>}
      {options?.machines_error && <p className="warning-inline" role="status">Станок не определён: {options.machines_error}</p>}
      <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={!valid || busy} onClick={() => void save()}>Назначить{date ? ` на ${short(date)}` : ""}</button></div>
    </div>
  </PageWindow>;
}
