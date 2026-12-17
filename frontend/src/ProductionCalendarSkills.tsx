import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { ApiError, failureText, productionApi, type ProductionAbsence, type ProductionOperator, type ProductionShift, type ProductionSkill } from "./api";
import { parseDecimal } from "./decimalInput";
import { formatDay, formatNumber, plural } from "./format";
import { PageWindow } from "./PageWindow";
import { calendarExpected, saveCalendarChecked, saveSkillsTogether, type CalendarExpected, type SkillRow } from "./productionSkillsApi";
import "./productionSkills.css";

const DEFAULT_SHIFT: ProductionShift = {
  weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30",
  breaks: [["13:00", "13:30"]], effective_hours: "7",
};

/** Знаков после запятой в набранном числе (по строке, без дробной арифметики: 8,3 × 100 в float — не 830). Нули в
 *  конце не считаются: «2,250» — два знака. */
export function fractionDigits(text: string): number {
  const match = /[.,](\d*)$/.exec(text.trim());
  return match ? match[1].replace(/0+$/, "").length : 0;
}

const minutesOf = (value: string): number | null => {
  const match = /^(\d{1,2}):(\d{2})/.exec(value);
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
};

/** Смена без перерывов, часов: перерывы объединяются и обрезаются сменой (как на сервере); времени нет — null. */
export function shiftNetHours(shift: Pick<ProductionShift, "start" | "finish" | "breaks">): number | null {
  const begin = minutesOf(shift.start);
  const end = minutesOf(shift.finish);
  if (begin === null || end === null || end <= begin) return null;
  const spans = shift.breaks.map(([from, to]) => [Math.max(begin, minutesOf(from) ?? end), Math.min(end, minutesOf(to) ?? begin)] as const)
    .filter(([from, to]) => to > from).sort((left, right) => left[0] - right[0]);
  let covered = 0;
  let reach = begin;
  for (const [from, to] of spans) {
    covered += Math.max(0, to - Math.max(from, reach));
    reach = Math.max(reach, to);
  }
  return (end - begin - covered) / 60;
}

/** «7,5» / «7.5» → 7.5; иначе текст ошибки под полем (сервер: больше 0, не больше 24, не больше смены без перерывов,
 *  два знака). `netHours` — смена без перерывов (`shiftNetHours`); null — смена не задана, проверяет сервер. */
export function hoursError(text: string, netHours: number | null = null): string {
  const value = parseDecimal(text);
  if (value === null) return "Введите число часов, например 7,5";
  if (value <= 0 || value > 24) return "Больше 0 и не больше 24 ч";
  if (fractionDigits(text) > 2) return "Не больше двух знаков после запятой";
  if (netHours !== null && value > netHours + 1e-9) return `Чистое время не может быть больше смены без перерывов (${formatNumber(netHours, { digits: 2 })} ч)`;
  return "";
}

/** Коэффициент скорости: «1,2» / «1.2» → 1.2; иначе текст ошибки (сервер: больше 0, не больше 100, шесть знаков). */
export function coefficientError(text: string): string {
  const value = parseDecimal(text);
  if (value === null) return "не число";
  if (value <= 0 || value > 100) return "больше 0, до 100";
  if (fractionDigits(text) > 6) return "много знаков";
  return "";
}

/** Отсутствия одного человека, которые пересекаются по датам (проход 08.12, M3: предупредить до сохранения). */
export function overlappingAbsences(absences: ProductionAbsence[]): Array<[ProductionAbsence, ProductionAbsence]> {
  const pairs: Array<[ProductionAbsence, ProductionAbsence]> = [];
  absences.forEach((left, index) => absences.slice(index + 1).forEach((right) => {
    if (left.operator_id === right.operator_id && left.from_date <= right.to_date && right.from_date <= left.to_date) {
      pairs.push(left.from_date <= right.from_date ? [left, right] : [right, left]);
    }
  }));
  return pairs;
}

const calendarSnapshot = (holidays: string[], absences: ProductionAbsence[], shift: ProductionShift) => JSON.stringify([holidays, absences, shift]);

export function CalendarForm({ operators, close }: { operators: ProductionOperator[]; close: () => void }) {
  const [holidays, setHolidays] = useState<string[]>([]);
  const [absences, setAbsences] = useState<ProductionAbsence[]>([]);
  const [holiday, setHoliday] = useState("");
  const [picked, setOperatorId] = useState("");
  // Список людей может прийти позже окна: пока ничего не выбрано — первый из списка.
  const operatorId = picked || operators[0]?.id || "";
  const [kind, setKind] = useState("Отпуск");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  // Календарь не пришёл: формы и записи нет (пустая форма стёрла бы всё сохранённое одним нажатием).
  const [loadFailed, setLoadFailed] = useState(false);
  const [shift, setShift] = useState<ProductionShift>(DEFAULT_SHIFT);
  // «Чистое время» набирается текстом: «7,5» — семь с половиной часов в любом браузере (type=number терял запятую).
  const [hoursText, setHoursText] = useState(formatNumber(DEFAULT_SHIFT.effective_hours, { digits: 2 }));
  const hoursProblem = hoursError(hoursText, shiftNetHours(shift));

  // Walk 09.12: an absence added and the window closed without «Сохранить календарь» was lost silently — closing with
  // changes asks in an ERP window.
  const [loaded, setLoaded] = useState("");
  const [expected, setExpected] = useState<CalendarExpected | null>(null);
  const [asking, setAsking] = useState(false);
  const dirty = loaded !== "" && !loadFailed && (calendarSnapshot(holidays, absences, shift) !== loaded || Boolean(hoursProblem));
  const requestClose = () => { if (busy) return; if (dirty) setAsking(true); else close(); };

  function load() {
    setBusy(true); setError(""); setStale(false); setLoadFailed(false);
    productionApi.calendar()
      .then((result) => {
        const shiftNow = result.shift ?? DEFAULT_SHIFT;
        setHolidays(result.holidays); setAbsences(result.absences); setShift(shiftNow);
        setHoursText(formatNumber(shiftNow.effective_hours, { digits: 2 }));
        setLoaded(calendarSnapshot(result.holidays, result.absences, shiftNow));
        setExpected(calendarExpected(result.holidays, result.absences, result.shift));
      })
      .catch((reason) => { setLoadFailed(true); setError(failureText(reason, "Календарь не загружен")); })
      .finally(() => setBusy(false));
  }
  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  function changeHours(text: string) {
    setHoursText(text);
    const value = parseDecimal(text);
    if (!hoursError(text, shiftNetHours(shift)) && value !== Number(shift.effective_hours)) setShift((current) => ({ ...current, effective_hours: String(value) }));
  }

  async function save() {
    if (hoursProblem || loadFailed || !expected) return;
    setBusy(true); setError(""); setStale(false);
    try {
      // Сервер сверяет календарь с тем, что окно видело при открытии: правки другого компьютера не затираются (409).
      await saveCalendarChecked(holidays, absences, shift, expected);
      close();
    } catch (reason) {
      setStale(reason instanceof ApiError && reason.status === 409);
      setError(failureText(reason, "Календарь не сохранён"));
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
  const absenceName = (absence: ProductionAbsence) => absence.operator_name ?? operatorName(absence.operator_id);
  const period = (absence: ProductionAbsence) => absence.from_date === absence.to_date
    ? formatDay(absence.from_date) : `${formatDay(absence.from_date)}–${formatDay(absence.to_date)}`;
  const overlaps = overlappingAbsences(absences);
  const datesReversed = Boolean(fromDate && toDate && toDate < fromDate);
  const toggleDay = (day: number) => setShift({ ...shift, weekdays: shift.weekdays.includes(day) ? shift.weekdays.filter((value) => value !== day) : [...shift.weekdays, day].sort() });

  return <PageWindow label="Календарь цеха" size="table" close={requestClose}><div className="psk-window production-calendar">
    <header className="psk-head"><div><h2>Календарь цеха</h2></div><button type="button" className="psk-x" aria-label="Закрыть" onClick={requestClose}>×</button></header>
    {loaded === "" || loadFailed ? <div className="pcal-body">{loadFailed ? <button type="button" className="secondary" disabled={busy} onClick={load}>Загрузить ещё раз</button> : <small className="cal-empty" role="status">Загрузка календаря…</small>}</div> : <div className="pcal-body">
      <section className="calendar-block" aria-label="Смена">
        <h3>Смена</h3>
        <div className="form-grid">
          <label>Начало<input aria-label="Начало смены" type="time" value={shift.start} onChange={(event) => setShift({ ...shift, start: event.target.value })} /></label>
          <label>Конец<input aria-label="Конец смены" type="time" value={shift.finish} onChange={(event) => setShift({ ...shift, finish: event.target.value })} /></label>
          <label>Перерыв с<input aria-label="Перерыв с" type="time" value={shift.breaks[0]?.[0] ?? ""} onChange={(event) => setShift({ ...shift, breaks: event.target.value || shift.breaks[0]?.[1] ? [[event.target.value, shift.breaks[0]?.[1] ?? ""]] : [] })} /></label>
          <label>Перерыв до<input aria-label="Перерыв до" type="time" value={shift.breaks[0]?.[1] ?? ""} onChange={(event) => setShift({ ...shift, breaks: shift.breaks[0]?.[0] || event.target.value ? [[shift.breaks[0]?.[0] ?? "", event.target.value]] : [] })} /></label>
          <label title="Без обеда и мелких перерывов: они размазываются по всей смене">Чистое время, ч
            <input inputMode="decimal" autoComplete="off" value={hoursText} aria-invalid={hoursProblem ? true : undefined} aria-describedby={hoursProblem ? "pcal-hours-error" : undefined} onChange={(event) => changeHours(event.target.value)} />
            {hoursProblem && <small id="pcal-hours-error" className="field-error">{hoursProblem}</small>}
          </label>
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
          <label>По<input type="date" value={toDate} aria-invalid={datesReversed ? true : undefined} aria-describedby={datesReversed ? "pcal-to-error" : undefined} onChange={(event) => setToDate(event.target.value)} />
            {datesReversed && <small id="pcal-to-error" className="field-error">Дата «по» раньше даты «с»</small>}
          </label>
        </div>
        <div className="form-actions"><button className="secondary small cal-add" disabled={!operatorId || !fromDate || datesReversed} onClick={addAbsence}>Добавить отсутствие</button></div>
        {overlaps.length > 0 && <div className="pcal-overlap" role="status">Отсутствия пересекаются — проверьте даты перед сохранением:
          <ul>{overlaps.map(([left, right], index) => <li key={index}>{absenceName(left)}: {left.kind.toLowerCase()} {period(left)} и {right.kind.toLowerCase()} {period(right)}</li>)}</ul>
        </div>}
        {sortedAbsences.length > 0
          ? <div className="table-wrap calendar-absences"><table className="grid"><thead><tr><th>Оператор</th><th>Вид</th><th>С</th><th>По</th><th></th></tr></thead><tbody>
            {sortedAbsences.map(({ absence, index }) => <tr key={absence.id ?? `${absence.operator_id}:${absence.from_date}:${index}`}>
              <td>{absenceName(absence)}</td><td>{absence.kind}</td><td>{formatDay(absence.from_date)}</td><td>{formatDay(absence.to_date)}</td>
              <td className="row-end">{absence.leave_request_id
                ? <small className="cal-leave" title="Зарегистрированное заявление: снимается отзывом заявления в «Моей карточке»">по заявлению</small>
                : <button type="button" className="link-button danger-link" aria-label={`Удалить отсутствие: ${operatorName(absence.operator_id)}, ${formatDay(absence.from_date)}`} onClick={() => setAbsences((current) => current.filter((_, position) => position !== index))}>Удалить</button>}</td>
            </tr>)}
          </tbody></table></div>
          : !busy && <small className="cal-empty">Отсутствий нет — отпуска и больничные добавляются выше.</small>}
      </section>
    </div>}
    <footer className="psk-foot">
      {error ? <span className="psk-status error" role="alert">{error}</span> : hoursProblem ? <span className="psk-status error">Не сохранено: исправьте «Чистое время»</span> : null}
      {stale && <button type="button" className="secondary" disabled={busy} onClick={load}>Загрузить заново, отменив свои правки</button>}
      <button type="button" className="secondary" onClick={requestClose}>Отмена</button>
      <button type="button" className="primary" disabled={busy || stale || loadFailed || !expected || Boolean(hoursProblem)} onClick={() => void save()}>Сохранить календарь</button>
    </footer>
    {asking && <PageWindow label="Несохранённые изменения календаря" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2><p>Изменения календаря цеха (смена, нерабочие дни, отсутствия) будут потеряны.</p>
      <div className="form-actions"><button type="button" className="secondary danger-text" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
        <button type="button" className="secondary" onClick={() => setAsking(false)}>Вернуться к календарю</button>
        <button type="button" className="primary" disabled={busy || loadFailed || !expected || Boolean(hoursProblem)} onClick={() => { setAsking(false); void save(); }}>Сохранить календарь</button></div>
    </div></PageWindow>}
  </div></PageWindow>;
}

// ── Компетенции ──────────────────────────────────────────────────────────────────────────────────────────────────────
// Таблица операции × монтажники (операций ~30, людей ~14: люди — колонки, чтобы влезть в 1366 без прокрутки вбок).
// Клетка «Допуск и звёзды»: «—» не задано (допуск по коду не проверяется, пока на операцию никто не заведён), «нет» — не
// допущен, 0–5 — допущен, звёзды мастерства. Клетка «Коэффициент»: скорость, 1 — норма, «1,2» — на 20 % быстрее.
// Правки у нескольких людей сохраняются одной кнопкой вместе (проход 08.12: сохранялся только выбранный оператор).

type Cell = { allowed: boolean; stars: number; coefficient: string };
const cellKey = (operatorId: string, code: string) => `${operatorId}|${code}`;
const sameCell = (left?: Cell, right?: Cell) => (!left && !right) || (Boolean(left && right)
  && left!.allowed === right!.allowed && left!.stars === right!.stars && Number(left!.coefficient) === Number(right!.coefficient));

/** «CUT_WIRE_auto | Резка» → «Резка»: код операции не заменяет русское название (он — в подсказке). */
export function operationLabel(name: string, code: string): string {
  const bar = name.indexOf(" | ");
  const bare = (bar >= 0 ? name.slice(bar + 3) : name).trim();
  return bare || code;
}

/** «Волков Дмитрий» → «Волков Д.» — заголовок колонки; полное имя — в подсказке. */
export function shortName(name: string): string {
  const [surname, ...rest] = name.trim().split(/\s+/);
  return rest.length ? `${surname} ${rest.map((part) => `${part[0]}.`).join(" ")}` : surname;
}

const without = (record: Record<string, string>, key: string) => Object.fromEntries(Object.entries(record).filter(([name]) => name !== key));

/** «4★ · коэфф. 1,2» / «не допущен · коэфф. 1» / «не задано». */
export function cellSummary(cell?: { allowed: boolean; stars: number; coefficient: string }): string {
  if (!cell) return "не задано";
  const coefficient = `коэфф. ${formatNumber(cell.coefficient, { digits: 6 })}`;
  return cell.allowed ? `${cell.stars}★ · ${coefficient}` : `не допущен · ${coefficient}`;
}

const changesWord = (count: number) => `${count} ${plural(count, ["изменение", "изменения", "изменений"])}`;

export function SkillsForm({ operators, close }: {
  operators: ProductionOperator[];
  close: () => void;
}) {
  const [server, setServer] = useState<Map<string, Cell>>(new Map());
  const [cells, setCells] = useState<Map<string, Cell>>(new Map());
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [codes, setCodes] = useState<Array<{ code: string; name: string }>>([]);
  const [mode, setMode] = useState<"level" | "coefficient">("level");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState<{ tone: "error" | "ok"; text: string; stale?: boolean } | null>(null);
  const [asking, setAsking] = useState(false);
  // Компетенции не пришли: таблицы и записи нет — пустое окно не должно выглядеть как «операций нет» и не пишет поверх.
  const [loadFailed, setLoadFailed] = useState(false);

  function load() {
    setBusy(true); setStatus(null); setLoadFailed(false);
    productionApi.skills()
      .then((result) => {
        const loaded = new Map(result.skills.map((item: ProductionSkill) => [cellKey(item.operator_id, item.operation_code), {
          allowed: item.allowed, stars: item.stars, coefficient: item.coefficient,
        }]));
        setServer(loaded); setCells(new Map(loaded)); setDrafts({}); setCodes(result.operation_codes ?? []);
      })
      .catch((reason) => { setLoadFailed(true); setStatus({ tone: "error", text: failureText(reason, "Компетенции не загружены") }); })
      .finally(() => setBusy(false));
  }
  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Люди по площадкам (ЦАР, ЖУК): заголовок площадки — одна строка над колонками её людей.
  const people = useMemo(() => {
    const sites = [...new Set(operators.map((operator) => operator.site))];
    return [...operators].sort((left, right) => sites.indexOf(left.site) - sites.indexOf(right.site));
  }, [operators]);
  const siteGroups = useMemo(() => people.reduce<Array<{ site: string; count: number }>>((groups, operator) => {
    const last = groups[groups.length - 1];
    if (last && last.site === operator.site) last.count += 1; else groups.push({ site: operator.site, count: 1 });
    return groups;
  }, []), [people]);
  const showSites = siteGroups.length > 1;

  const changed = useMemo(() => {
    const keys = new Set([...server.keys(), ...cells.keys()]);
    return [...keys].filter((key) => !sameCell(server.get(key), cells.get(key)));
  }, [server, cells]);
  const invalid = Object.entries(drafts).filter(([key, text]) => cells.has(key) && coefficientError(text));
  const touchedPeople = [...new Set(changed.map((key) => key.split("|")[0]))];
  const dirty = changed.length > 0 || invalid.length > 0;
  const nameOf = (id: string) => operators.find((operator) => operator.id === id)?.name ?? "";

  function setCell(operatorId: string, code: string, next: Cell | null) {
    setStatus((current) => (current?.stale ? current : null));
    setCells((current) => {
      const copy = new Map(current);
      if (next === null) copy.delete(cellKey(operatorId, code)); else copy.set(cellKey(operatorId, code), next);
      return copy;
    });
  }

  function pickLevel(operatorId: string, code: string, value: string) {
    const key = cellKey(operatorId, code);
    const base = cells.get(key) ?? { allowed: false, stars: 0, coefficient: "1" };
    if (value === "") {
      setCell(operatorId, code, null);
      setDrafts((current) => without(current, key));
    } else if (value === "no") setCell(operatorId, code, { ...base, allowed: false });
    else setCell(operatorId, code, { ...base, allowed: true, stars: Number(value) });
  }

  function typeCoefficient(operatorId: string, code: string, text: string) {
    const key = cellKey(operatorId, code);
    setDrafts((current) => ({ ...current, [key]: text }));
    const base = cells.get(key);
    if (base && !coefficientError(text)) setCell(operatorId, code, { ...base, coefficient: String(parseDecimal(text)) });
    else setStatus((current) => (current?.stale ? current : null));
  }

  async function save(closeAfter = false) {
    if (invalid.length || !changed.length || loadFailed) return;
    setBusy(true); setStatus(null);
    const rows = (source: Map<string, Cell>, operatorId: string): SkillRow[] => codes.flatMap(({ code }) => {
      const cell = source.get(cellKey(operatorId, code));
      return cell ? [{ operation_code: code, allowed: cell.allowed, stars: cell.stars, coefficient: cell.coefficient }] : [];
    });
    // Коды, которых нет в списке операций, но есть у человека на сервере, тоже уходят в «было» и «стало» как есть.
    const extra = (source: Map<string, Cell>, operatorId: string): SkillRow[] => [...source.entries()]
      .filter(([key]) => key.startsWith(`${operatorId}|`) && !codes.some(({ code }) => key === cellKey(operatorId, code)))
      .map(([key, cell]) => ({ operation_code: key.slice(operatorId.length + 1), allowed: cell.allowed, stars: cell.stars, coefficient: cell.coefficient }));
    const done = { cells: changed.length, people: touchedPeople.length };
    try {
      await saveSkillsTogether(touchedPeople.map((operatorId) => ({
        operator_id: operatorId,
        expected: [...rows(server, operatorId), ...extra(server, operatorId)],
        skills: [...rows(cells, operatorId), ...extra(cells, operatorId)],
      })));
      const result = await productionApi.skills();
      const loaded = new Map(result.skills.map((item) => [cellKey(item.operator_id, item.operation_code), {
        allowed: item.allowed, stars: item.stars, coefficient: item.coefficient,
      }]));
      setServer(loaded); setCells(new Map(loaded)); setDrafts({}); setCodes(result.operation_codes ?? []);
      setStatus({ tone: "ok", text: `Сохранено: ${changesWord(done.cells)} у ${done.people} ${plural(done.people, ["монтажника", "монтажников", "монтажников"])}.` });
      // Сохранение из вопроса при закрытии — окно закрывают, как просили (проход 17.12, PROD-24).
      if (closeAfter) close();
    } catch (reason) {
      const stale = reason instanceof ApiError && reason.status === 409;
      setStatus({ tone: "error", text: failureText(reason, "Компетенции не сохранены"), stale });
    } finally { setBusy(false); }
  }

  const requestClose = () => { if (busy) return; if (dirty) setAsking(true); else close(); };
  const needle = query.trim().toLowerCase();
  // Общее название у нескольких кодов («Резка», «Монтаж»): строки различает код после названия.
  const labelCount = new Map<string, number>();
  codes.forEach(({ code, name }) => { const label = operationLabel(name, code); labelCount.set(label, (labelCount.get(label) ?? 0) + 1); });
  const rows = codes
    .map(({ code, name }) => { const label = operationLabel(name, code); return { code, label: (labelCount.get(label) ?? 0) > 1 && label !== code ? `${label} · ${code}` : label }; })
    .filter((row) => !needle || row.label.toLowerCase().includes(needle) || row.code.toLowerCase().includes(needle));
  const width = operators.length <= 2 ? 560 : operators.length <= 7 ? 960 : 1280;
  const saveLabel = changed.length ? `Сохранить ${changesWord(changed.length)}` : "Сохранить";

  // Клавиатура как в таблице: стрелки — по клеткам (в поле коэффициента влево/вправо — по тексту, у краёв — в соседнюю
  // клетку), Enter — открыть выбор (в коэффициенте — вниз), цифра — выбрать звёзды, Delete — «—» (не задано).
  function navigate(event: KeyboardEvent<HTMLTableElement>) {
    const target = event.target as HTMLElement;
    const at = target.dataset.cell;
    if (!at) return;
    const [row, col] = at.split(":").map(Number);
    const field = target instanceof HTMLInputElement ? target : null;
    let dr = 0, dc = 0;
    if (event.key === "ArrowUp") dr = -1;
    else if (event.key === "ArrowDown") dr = 1;
    else if (event.key === "ArrowLeft") { if (field && (field.selectionStart ?? 0) > 0) return; dc = -1; }
    else if (event.key === "ArrowRight") { if (field && (field.selectionEnd ?? 0) < field.value.length) return; dc = 1; }
    else if (event.key === "Enter" && field) dr = 1;
    else if (event.key === "Enter") {
      event.preventDefault();
      try { (target as HTMLSelectElement & { showPicker?: () => void }).showPicker?.(); } catch { /* без поддержки — выбор цифрой */ }
      return;
    } else if ((event.key === "Delete" || event.key === "Backspace") && !field) {
      event.preventDefault();
      pickLevel(people[col].id, rows[row].code, "");
      return;
    } else return;
    event.preventDefault();
    for (let r = row + dr, c = col + dc; r >= 0 && c >= 0 && r < rows.length && c < people.length; r += dr, c += dc) {
      const next = event.currentTarget.querySelector<HTMLElement>(`[data-cell="${r}:${c}"]`);
      if (next) { next.focus(); if (next instanceof HTMLInputElement) next.select(); return; }
    }
  }

  const cellView = (operator: ProductionOperator, code: string, label: string, row: number, col: number) => {
    const key = cellKey(operator.id, code);
    const cell = cells.get(key);
    const draft = drafts[key];
    const problem = cell && draft !== undefined ? coefficientError(draft) : "";
    const className = [problem ? "invalid" : "", !sameCell(server.get(key), cell) ? "dirty" : ""].filter(Boolean).join(" ") || undefined;
    // Подсказка клетки — оба значения сразу: сравнить людей можно, не переключая режим.
    const title = `${operator.name}: ${cellSummary(cell)}`;
    if (mode === "level") {
      const value = cell ? (cell.allowed ? String(cell.stars) : "no") : "";
      return <td key={operator.id} className={className} title={title}>
        <select aria-label={`Допуск и звёзды: ${label} — ${operator.name}`} className={value === "no" ? "psk-no" : value === "" ? "psk-none" : undefined}
          data-cell={`${row}:${col}`} disabled={busy} value={value} onChange={(event) => pickLevel(operator.id, code, event.target.value)}>
          <option value="">—</option><option value="no">нет</option>
          {[0, 1, 2, 3, 4, 5].map((stars) => <option key={stars} value={String(stars)}>{stars}</option>)}
        </select>
      </td>;
    }
    if (!cell) return <td key={operator.id} title={`${title} — сначала задайте допуск`}><span className="psk-none">—</span></td>;
    return <td key={operator.id} className={className} title={title}>
      <input aria-label={`Коэффициент: ${label} — ${operator.name}`} inputMode="decimal" autoComplete="off" disabled={busy} data-cell={`${row}:${col}`}
        aria-invalid={problem ? true : undefined}
        value={draft ?? formatNumber(cell.coefficient, { digits: 6 })}
        onChange={(event) => typeCoefficient(operator.id, code, event.target.value)}
        onBlur={() => { if (draft !== undefined && !problem) setDrafts((current) => without(current, key)); }} />
      {problem && <small className="psk-cell-error">{problem}</small>}
    </td>;
  };

  return <PageWindow label="Компетенции" size="table" close={requestClose}><div className="psk-window">
    <header className="psk-head">
      <div><h2>Компетенции</h2><small>Пока на операцию не заведён ни один монтажник, допуск к ней не проверяется. Без допуска назначить можно — план предупредит.</small></div>
      <button type="button" className="psk-x" aria-label="Закрыть" onClick={requestClose}>×</button>
    </header>
    <div className="psk-tools">
      <div className="seg-tabs" role="group" aria-label="Что показать в клетках">
        <button type="button" className={mode === "level" ? "on" : undefined} aria-pressed={mode === "level"} onClick={() => setMode("level")}>Допуск и звёзды</button>
        <button type="button" className={mode === "coefficient" ? "on" : undefined} aria-pressed={mode === "coefficient"} onClick={() => setMode("coefficient")}>Коэффициент</button>
      </div>
      <input type="search" aria-label="Найти операцию" placeholder="Название или код операции" value={query} onChange={(event) => setQuery(event.target.value)} />
      <div className="psk-legend">{mode === "level"
        ? <><span><b>0–5</b> допущен, звёзды мастерства</span><span><b>нет</b> не допущен</span><span><b>—</b> не задано</span><span><b>стрелки</b> по клеткам, <b>цифра</b> — звёзды, <b>Delete</b> — «—»</span></>
        : <><span><b>1</b> норма</span><span><b>1,2</b> на 20 % быстрее</span><span><b>0,8</b> медленнее</span><span><b>стрелки</b> по клеткам, <b>Enter</b> — вниз</span></>}</div>
    </div>
    <div className="psk-body">
      {loadFailed ? <div className="psk-empty" role="alert">Список компетенций не загрузился — таблица не показана, сохранять нечего.
        <button type="button" className="secondary" disabled={busy} onClick={load}>Загрузить ещё раз</button></div>
        : busy && !codes.length ? <div className="psk-empty">Загрузка…</div>
        : !codes.length ? <div className="psk-empty">Нет выданных техкарт — операций для таблицы пока нет.</div>
          : !operators.length ? <div className="psk-empty">Нет монтажников — заведите сотрудников цеха в «Сотрудниках».</div>
            : <div className="psk-wrap"><table className={showSites ? "psk-table has-sites" : "psk-table"} onKeyDown={navigate}>
              <thead>
                {showSites && <tr className="psk-sites"><th className="psk-op" rowSpan={2} scope="col">Операция</th>
                  {siteGroups.map((group) => <th key={group.site} colSpan={group.count} scope="colgroup">{group.site || "Без площадки"}</th>)}</tr>}
                <tr className="psk-people">{!showSites && <th className="psk-op" scope="col">Операция</th>}
                  {people.map((operator) => <th key={operator.id} scope="col" title={`${operator.name}${operator.site ? ` · ${operator.site}` : ""}`}>{shortName(operator.name)}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map(({ code, label }, row) => <tr key={code}>
                  <th className="psk-op" scope="row" title={code}>{label}</th>
                  {people.map((operator, col) => cellView(operator, code, label, row, col))}
                </tr>)}
                {!rows.length && <tr><td className="psk-none" colSpan={people.length + 1}>Ничего не найдено — измените поиск.</td></tr>}
              </tbody>
            </table></div>}
    </div>
    <footer className="psk-foot">
      {invalid.length > 0
        ? <span className="psk-status error" role="alert">Не сохранено: исправьте {invalid.length} {plural(invalid.length, ["поле", "поля", "полей"])} коэффициента</span>
        : status ? <span className={`psk-status ${status.tone}`} role={status.tone === "error" ? "alert" : "status"}>{status.text}</span>
          : changed.length ? <span className="psk-status">Изменено: {touchedPeople.map((id) => shortName(nameOf(id))).join(", ")}</span> : null}
      {status?.stale && <button type="button" className="secondary" disabled={busy} onClick={load}>{changed.length
        ? `Загрузить заново, отменив ${changed.length} ${plural(changed.length, ["правку", "правки", "правок"])}` : "Загрузить заново"}</button>}
      <button type="button" className="secondary" onClick={requestClose}>Отмена</button>
      <button type="button" className="primary" disabled={busy || loadFailed || !changed.length || invalid.length > 0 || Boolean(status?.stale)} onClick={() => void save()}>{saveLabel}</button>
    </footer>
    {asking && <PageWindow label="Несохранённые изменения компетенций" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2>
      <p>{changed.length ? `Не сохранено ${changesWord(changed.length)}: ${touchedPeople.map((id) => nameOf(id)).join(", ")}.` : "Есть поля с ошибкой."} Они будут потеряны.</p>
      <div className="form-actions"><button type="button" className="secondary danger-text" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
        <button type="button" className="secondary" onClick={() => setAsking(false)}>Вернуться</button>
        <button type="button" className="primary" disabled={busy || loadFailed || !changed.length || invalid.length > 0} onClick={() => { setAsking(false); void save(true); }}>{saveLabel}</button></div>
    </div></PageWindow>}
  </div></PageWindow>;
}
