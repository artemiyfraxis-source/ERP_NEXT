import { useEffect, useState } from "react";
import { productionApi, type ProductionAbsence, type ProductionOperator, type ProductionShift, type ProductionSkill } from "./api";
import { formatDay } from "./format";
import { PageWindow } from "./PageWindow";

export function CalendarForm({ operators, close }: { operators: ProductionOperator[]; close: () => void }) {
  const [holidays, setHolidays] = useState<string[]>([]);
  const [absences, setAbsences] = useState<ProductionAbsence[]>([]);
  const [holiday, setHoliday] = useState("");
  const [operatorId, setOperatorId] = useState(operators[0]?.id ?? "");
  const [kind, setKind] = useState("Отпуск");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [shift, setShift] = useState<ProductionShift>({
    weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30",
    breaks: [["13:00", "13:30"]], effective_hours: "7",
  });

  // Walk 09.12: an absence added and the window closed without «Сохранить календарь» was lost silently — closing with
  // changes asks in an ERP window.
  const [loaded, setLoaded] = useState("");
  const [asking, setAsking] = useState(false);
  const snapshot = JSON.stringify([holidays, absences, shift]);
  const dirty = loaded !== "" && snapshot !== loaded;
  const requestClose = () => { if (busy) return; if (dirty) setAsking(true); else close(); };
  useEffect(() => {
    productionApi.calendar()
      .then((result) => {
        const shiftNow = result.shift ?? shift;
        setHolidays(result.holidays); setAbsences(result.absences); setShift(shiftNow);
        setLoaded(JSON.stringify([result.holidays, result.absences, shiftNow]));
      })
      .catch((reason) => { setLoaded(JSON.stringify([[], [], shift])); setError(reason instanceof Error ? reason.message : "Календарь не загружен"); })
      .finally(() => setBusy(false));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function save() {
    setBusy(true);
    setError("");
    try {
      await productionApi.saveCalendar(holidays, absences, shift);
      close();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Календарь не сохранён");
    } finally {
      setBusy(false);
    }
  }

  function addAbsence() {
    if (!operatorId || !fromDate) return;
    setAbsences((current) => [...current, {
      operator_id: operatorId, from_date: fromDate, to_date: toDate || fromDate, kind,
    }]);
    setFromDate("");
    setToDate("");
  }

  const sortedHolidays = [...holidays].sort();
  const sortedAbsences = absences.map((absence, index) => ({ absence, index }))
    .sort((left, right) => left.absence.from_date.localeCompare(right.absence.from_date));
  const operatorName = (id: string) => operators.find((operator) => operator.id === id)?.name ?? "Сотрудник не в списке";
  const toggleDay = (day: number) => setShift({ ...shift, weekdays: shift.weekdays.includes(day) ? shift.weekdays.filter((value) => value !== day) : [...shift.weekdays, day].sort() });

  return <PageWindow label="Календарь цеха" close={requestClose}><div className="panel production-calendar">
    <div className="manual-stock-head"><h2>Календарь цеха</h2><button className="link-button" onClick={requestClose}>Закрыть</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <section className="calendar-block" aria-label="Смена">
      <h3>Смена</h3>
      <div className="form-grid">
        <label>Начало<input aria-label="Начало смены" type="time" value={shift.start} onChange={(event) => setShift({ ...shift, start: event.target.value })} /></label>
        <label>Конец<input aria-label="Конец смены" type="time" value={shift.finish} onChange={(event) => setShift({ ...shift, finish: event.target.value })} /></label>
        <label>Перерыв с<input aria-label="Перерыв с" type="time" value={shift.breaks[0]?.[0] ?? ""} onChange={(event) => setShift({ ...shift, breaks: event.target.value || shift.breaks[0]?.[1] ? [[event.target.value, shift.breaks[0]?.[1] ?? ""]] : [] })} /></label>
        <label>Перерыв до<input aria-label="Перерыв до" type="time" value={shift.breaks[0]?.[1] ?? ""} onChange={(event) => setShift({ ...shift, breaks: shift.breaks[0]?.[0] || event.target.value ? [[shift.breaks[0]?.[0] ?? "", event.target.value]] : [] })} /></label>
        <label title="Без обеда и мелких перерывов: они размазываются по всей смене">Чистое время, ч<input aria-label="Эффективные часы" type="number" min="0.25" max="24" step="0.25" value={shift.effective_hours} onChange={(event) => setShift({ ...shift, effective_hours: event.target.value })} /></label>
        <div className="field-group weekdays" role="group" aria-label="Рабочие дни"><span>Рабочие дни</span>
          <div className="seg-tabs weekday-toggles">{["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((label, day) => <button type="button" key={label} className={shift.weekdays.includes(day) ? "on" : undefined} aria-pressed={shift.weekdays.includes(day)} onClick={() => toggleDay(day)}>{label}</button>)}</div>
        </div>
      </div>
    </section>
    <section className="calendar-block" aria-label="Нерабочие дни и отсутствия">
      <h3>Нерабочие дни и отсутствия</h3>
      <div className="calendar-add"><label>Нерабочий день<input aria-label="Нерабочий день" type="date" value={holiday} onChange={(event) => setHoliday(event.target.value)} /></label><button className="secondary small cal-add" disabled={!holiday} onClick={() => { setHolidays((current) => current.includes(holiday) ? current : [...current, holiday].sort()); setHoliday(""); }}>Добавить праздник</button></div>
      <div className="holiday-chips" aria-label="Нерабочие дни">
        {sortedHolidays.map((day) => <span key={day} className="holiday-chip">{formatDay(day)}<button type="button" aria-label={`Удалить нерабочий день ${formatDay(day)}`} onClick={() => setHolidays((current) => current.filter((value) => value !== day))}>×</button></span>)}
        {!sortedHolidays.length && !busy && <small className="cal-empty">Нерабочих дней нет — выберите день и добавьте.</small>}
      </div>
      <div className="form-grid">
        <label>Оператор<select value={operatorId} onChange={(event) => setOperatorId(event.target.value)}>{operators.map((operator) => <option key={operator.id} value={operator.id}>{operator.name}</option>)}</select></label>
        <label>Вид<select value={kind} onChange={(event) => setKind(event.target.value)}>{["Отпуск", "Больничный", "Отгул", "Командировка", "Учёба"].map((value) => <option key={value}>{value}</option>)}</select></label>
        <label>С<input type="date" value={fromDate} onChange={(event) => setFromDate(event.target.value)} /></label>
        <label>По<input type="date" value={toDate} onChange={(event) => setToDate(event.target.value)} /></label>
      </div>
      <div className="form-actions"><button className="secondary small cal-add" disabled={!operatorId || !fromDate || Boolean(toDate && toDate < fromDate)} onClick={addAbsence}>Добавить отсутствие</button></div>
      {sortedAbsences.length > 0
        ? <div className="table-wrap calendar-absences"><table className="grid"><thead><tr><th>Оператор</th><th>Вид</th><th>С</th><th>По</th><th></th></tr></thead><tbody>
          {sortedAbsences.map(({ absence, index }) => <tr key={absence.id ?? `${absence.operator_id}:${absence.from_date}:${index}`}>
            <td>{absence.operator_name ?? operatorName(absence.operator_id)}</td><td>{absence.kind}</td><td>{formatDay(absence.from_date)}</td><td>{formatDay(absence.to_date)}</td>
            <td className="row-end">{absence.leave_request_id
              ? <small className="cal-leave" title="Зарегистрированное заявление: снимается отзывом заявления в «Моей карточке»">по заявлению</small>
              : <button type="button" className="link-button danger-link" aria-label={`Удалить отсутствие: ${operatorName(absence.operator_id)}, ${formatDay(absence.from_date)}`} onClick={() => setAbsences((current) => current.filter((_, position) => position !== index))}>Удалить</button>}</td>
          </tr>)}
        </tbody></table></div>
        : !busy && <small className="cal-empty">Отсутствий нет — отпуска и больничные добавляются выше.</small>}
    </section>
    <div className="form-actions"><button className="primary" disabled={busy} onClick={() => void save()}>Сохранить календарь</button></div>
    {asking && <PageWindow label="Несохранённые изменения календаря" width={580} close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2><p>Изменения календаря цеха (смена, нерабочие дни, отсутствия) будут потеряны.</p>
      <div className="form-actions"><button type="button" className="secondary" onClick={() => setAsking(false)}>Вернуться к календарю</button>
        <button type="button" className="secondary danger-text" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
        <button type="button" className="primary" disabled={busy} onClick={() => { setAsking(false); void save(); }}>Сохранить календарь</button></div>
    </div></PageWindow>}
  </div></PageWindow>;
}

// Компетенции (prodSkillsModal_): коды операций выданных техкарт; «—» — строки нет, допуск по коду не проверяется.
export function SkillsForm({ operators, close }: {
  operators: ProductionOperator[];
  close: () => void;
}) {
  const [operatorId, setOperatorId] = useState(operators[0]?.id ?? "");
  const [skills, setSkills] = useState<ProductionSkill[]>([]);
  const [codes, setCodes] = useState<Array<{ code: string; name: string }>>([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");

  useEffect(() => {
    productionApi.skills()
      .then((result) => { setSkills(result.skills); setCodes(result.operation_codes ?? []); })
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Компетенции не загружены"))
      .finally(() => setBusy(false));
  }, []);

  function row(code: string) {
    return skills.find((item) => item.operator_id === operatorId && item.operation_code === code);
  }

  function update(code: string, patch: Partial<ProductionSkill> | null) {
    setSaved("");
    setSkills((current) => {
      const other = current.filter((item) => !(item.operator_id === operatorId && item.operation_code === code));
      if (patch === null) return other;
      const base = row(code) ?? { operator_id: operatorId, operation_code: code, allowed: false, stars: 0, coefficient: "1" };
      return [...other, { ...base, ...patch, operator_id: operatorId, operation_code: code }];
    });
  }

  async function save() {
    setBusy(true); setError(""); setSaved("");
    try {
      await productionApi.saveSkills(operatorId, codes.flatMap(({ code }) => {
        const item = row(code);
        return item ? [{ operation_code: code, allowed: item.allowed, stars: item.stars, coefficient: String(item.coefficient).replace(",", ".") }] : [];
      }));
      setSaved("Сохранено.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Компетенции не сохранены");
    } finally { setBusy(false); }
  }

  return <div className="panel skills-editor">
    <div className="manual-stock-head"><div><h2>Компетенции</h2><small>Допуск, звёзды (мастерство 0–5) и коэффициент скорости по операциям выданных техкарт. «—» — не задано. Пока на операцию не заведён ни один оператор, допуск к ней не проверяется. Коэффициент 1 — норма, 1,2 — на 20% быстрее. Без допуска назначить можно — план предупредит.</small></div><button className="link-button" onClick={close}>Закрыть</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <label>Оператор<select aria-label="Оператор компетенций" value={operatorId} onChange={(event) => { setOperatorId(event.target.value); setSaved(""); }}>{operators.map((operator) => <option key={operator.id} value={operator.id}>{operator.name}{operator.site ? ` · ${operator.site}` : ""}</option>)}</select></label>
    <div className="skills-grid">
      {codes.map(({ code, name }) => { const item = row(code); return <div key={code} className="skill-row">
        <div><strong>{name || code}</strong>{name ? <small>{code}</small> : null}</div>
        <label>Допуск<select aria-label={`Допуск ${code}`} value={item ? (item.allowed ? "yes" : "no") : ""} onChange={(event) => update(code, event.target.value ? { allowed: event.target.value === "yes" } : null)}><option value="">—</option><option value="yes">допущен</option><option value="no">не допущен</option></select></label>
        <label>Звёзды<select aria-label={`Звёзды ${code}`} disabled={!item} value={item?.stars ?? 0} onChange={(event) => update(code, { stars: Number(event.target.value) })}>{[0, 1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
        <label>Коэф.<input aria-label={`Коэффициент ${code}`} disabled={!item} type="number" min="0.1" max="100" step="0.1" value={item?.coefficient ?? "1"} onChange={(event) => update(code, { coefficient: event.target.value })} /></label>
      </div>; })}
    </div>
    {!codes.length && !busy && <div className="empty">Нет выданных техкарт — операций для матрицы пока нет.</div>}
    <div className="form-actions">{saved && <span>{saved}</span>}<button className="primary" disabled={busy || !operatorId || !codes.length} onClick={() => void save()}>Сохранить</button></div>
  </div>;
}
