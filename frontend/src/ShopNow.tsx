import { useCallback, useEffect, useRef, useState } from "react";
import { failureText, type Principal } from "./api";
import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { downtimeApi } from "./downtimeApi";
import { EMPTY, formatDayMonth, formatNumber, formatWallMoment, formatWallTime, kbLabel } from "./format";
import { openPlace, visibleNav } from "./navigation";
import { shopNowApi, type ShopMachine, type ShopNow as ShopNowData, type ShopNowPerson, type ShopWaiting } from "./shopNowApi";
import "./shopNow.css";

/* «Цех сейчас» (RD6, UX-проход 09.12.2026, макет production 04): мастер открывает раздел и сразу видит, кто чем занят,
   кто в простое и почему, кто свободен, что ждёт начала и чем заблокировано (просроченное первым), станки участка.
   Действие строки — в самой строке; новых команд нет: «Закончить простой» — та же команда, что у карточки задания,
   остальное ведёт туда, где это делают (карточка задания, план, «Компетенции», проект, комплектация, станок). */

/** Как часто открытый экран перечитывается сам — только пока вкладка видна. */
export const SHOP_REFRESH_MS = 60_000;

export interface ShopNowProps {
  principal: Principal;
  /** Карточка задания на этой же странице (на нужной операции — там «Назначить»). */
  openTask: (taskId: string, operationId?: string) => void;
  /** Вкладка «План по людям» (Гант и схема ПФ: назначение и автораспределение). */
  openPlan: () => void;
  /** Окно «Компетенции» (только у мастера с правкой). */
  openSkills?: () => void;
}

const STATE_TONE: Record<string, string> = {
  работает: "ok", пауза: "warn", простой: "danger", отсутствует: "neutral", свободен: "info",
  просрочено: "danger", стоит: "warn",
  наладка: "info", авария: "danger", "нет связи": "warn",
};

function StateWord({ word }: { word: string }) {
  return <span className={`shop-state tone-${STATE_TONE[word] ?? "neutral"}`}>{word}</span>;
}

/** Слово строки «Ждёт и стоит»: одно состояние — одно слово. */
export function waitingWord(item: ShopWaiting): string {
  if (item.kind === "late" || item.kind === "task_late") return "просрочено";
  if (item.kind === "downtime") return "простой";
  return "стоит";
}

/** Что сейчас занимает человека — одним значением: операция, причина простоя или отсутствие. */
export function personNow(person: ShopNowPerson): string {
  if (person.work) return person.work.stage;
  if (person.downtime) return person.downtime.reason_name;
  if (person.absence) return `${person.absence.kind.toLowerCase()} до ${formatDayMonth(person.absence.to)}`;
  return EMPTY;
}

function personKb(person: ShopNowPerson): { label: string; taskId: string | null; operationId?: string } | null {
  if (person.work) return { label: kbLabel(person.work.project, person.work.item), taskId: person.work.task_id, operationId: person.work.operation_id };
  if (person.downtime?.project) return { label: kbLabel(person.downtime.project, person.downtime.item), taskId: person.downtime.task_id };
  return null;
}

function personSince(person: ShopNowPerson): string {
  if (person.work) return formatWallTime(person.work.paused_since ?? person.work.since);
  if (person.downtime) return formatWallTime(person.downtime.since);
  return "";
}

/** Планшет мастера (1024): «Следующая» прячется в «Колонки», чтобы действие строки было видно без прокрутки вбок. */
const narrowScreen = () => typeof window !== "undefined" && window.innerWidth < 1200;

export function ShopNow({ principal, openTask, openPlan, openSkills }: ShopNowProps) {
  const [data, setData] = useState<ShopNowData | null>(null);
  const [site, setSite] = useState("");
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const seq = useRef(0);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const open = new Set(visibleNav(principal).map((item) => item.id));
  const [narrow] = useState(narrowScreen);

  const load = useCallback(async (wanted: string) => {
    const mine = ++seq.current;
    try {
      const result = await shopNowApi.load(wanted);
      if (mine !== seq.current) return;
      setData(result);
      setLoadError("");
    } catch (reason) {
      if (mine === seq.current) setLoadError(failureText(reason, "Не удалось загрузить «Цех сейчас»"));
    }
  }, []);

  useEffect(() => { void load(site); }, [load, site]);
  // Открыт весь день на ПК мастера: перечитывается раз в минуту и при возврате на вкладку, но не в скрытой вкладке и не
  // посреди действия.
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState !== "visible" || busyRef.current) return;
      void load(site);
    };
    const timer = window.setInterval(refresh, SHOP_REFRESH_MS);
    const back = () => { if (document.visibilityState === "visible") refresh(); };
    document.addEventListener("visibilitychange", back);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", back); };
  }, [load, site]);

  async function endDowntime(id: string, who: string) {
    if (busy) return;
    setBusy(id); setError(""); setNotice("");
    try {
      await downtimeApi.stop(id);
      setNotice(who ? `Простой закончен: ${who}` : "Простой закончен");
      await load(site);
    } catch (reason) {
      setError(failureText(reason, "Простой не закончен"));
      await load(site);
    } finally {
      setBusy("");
    }
  }

  if (!data) {
    return <div className="shop-now">
      {loadError
        ? <div className="error-banner load-error" role="alert"><span>{loadError}</span><button type="button" className="secondary" onClick={() => void load(site)}>Повторить</button></div>
        : <div className="empty">Загрузка…</div>}
    </div>;
  }

  const can = data.can;
  const people = data.people;
  const taskButton = (taskId: string, operationId?: string | null, label = "Открыть задание") =>
    <button type="button" className="secondary small" onClick={() => openTask(taskId, operationId ?? undefined)}>{label}</button>;

  function personAction(person: ShopNowPerson) {
    const downtime = person.downtime;
    if (person.state === "простой" && downtime?.can_end) {
      return <button type="button" className="secondary small" disabled={Boolean(busy)}
        onClick={() => void endDowntime(downtime.id, person.name)}>{busy === downtime.id ? "Заканчиваю…" : "Закончить простой"}</button>;
    }
    if (person.work) return taskButton(person.work.task_id, person.work.operation_id);
    if (downtime?.task_id) return taskButton(downtime.task_id);
    if (person.state === "свободен" && person.next) return taskButton(person.next.task_id, person.next.operation_id, "Открыть следующее");
    if (person.state === "свободен" && can.assign) return <button type="button" className="secondary small" onClick={openPlan}>Назначить на плане</button>;
    return null;
  }

  const peopleColumns: DataColumn<ShopNowPerson>[] = [
    { key: "name", title: "Монтажник", value: (row) => row.name, minWidth: 120,
      render: (row) => open.has("myops")
        ? <button type="button" className="link-button shop-name" title="Очередь сотрудника в «Заданиях»"
          onClick={() => openPlace("myops", { operator: row.id })}>{row.name}</button>
        : <strong>{row.name}</strong> },
    { key: "state", title: "Состояние", value: (row) => row.state, render: (row) => <StateWord word={row.state} /> },
    { key: "now", title: "Сейчас", value: personNow, wrap: true, maxWidth: 220 },
    { key: "kb", title: "КБ", value: (row) => personKb(row)?.label ?? null,
      render: (row) => {
        const kb = personKb(row);
        if (!kb) return <span className="muted">{EMPTY}</span>;
        return kb.taskId
          ? <button type="button" className="link-button" title="Карточка задания" onClick={() => openTask(kb.taskId!, kb.operationId)}>{kb.label}</button>
          : kb.label;
      } },
    { key: "since", title: "С", value: personSince, hint: "С какого времени (по Москве): начал работу, пауза или простой" },
    { key: "done", title: "Сдано, шт", numeric: true,
      value: (row) => (row.work?.quantity ? `${formatNumber(row.work.done ?? 0)} из ${formatNumber(row.work.quantity)}` : null),
      hint: "Сдано по текущей работе из доли монтажника в этой операции" },
    { key: "day", title: "План дня", numeric: true, value: (row) => (row.planned ? `${row.done} из ${row.planned}` : null),
      hint: "Сколько долей на сегодня сделано из запланированных" },
    { key: "next", title: "Следующая", value: (row) => row.next?.stage ?? null, wrap: true, maxWidth: 180, hidden: narrow,
      render: (row) => row.next
        ? <span title={[kbLabel(row.next.project, row.next.item), row.next.planned_start ? `начало ${formatWallMoment(row.next.planned_start)}` : ""].filter(Boolean).join(" · ")}>{row.next.stage}</span>
        : <span className="muted">{EMPTY}</span> },
    { key: "action", title: "Действие", value: () => null, export: false, render: (row) => personAction(row) },
  ];
  const peoplePresets: DataPreset<ShopNowPerson>[] = [
    { label: "Работают", test: (row) => row.state === "работает" || row.state === "пауза" },
    { label: "Простой", test: (row) => row.state === "простой" },
    { label: "Свободны", test: (row) => row.state === "свободен" },
    { label: "Отсутствуют", test: (row) => row.state === "отсутствует" },
  ];

  function waitingAction(item: ShopWaiting) {
    if (item.downtime_id && item.can_end) {
      const id = item.downtime_id;
      return <button type="button" className="secondary small" disabled={Boolean(busy)}
        onClick={() => void endDowntime(id, item.operator_name)}>{busy === id ? "Заканчиваю…" : "Закончить простой"}</button>;
    }
    if (item.kind === "skill" && openSkills && can.assign) return <button type="button" className="secondary small" onClick={openSkills}>Компетенции…</button>;
    if (item.task_id && (item.fix === "task" || item.kind === "skill")) return taskButton(item.task_id, item.operation_id);
    if (item.fix === "techcards" && open.has("projects")) return <button type="button" className="secondary small" onClick={() => openPlace("projects", { project: item.project })}>Открыть проект</button>;
    if (item.fix === "issues" && open.has("kitting")) return <button type="button" className="secondary small" onClick={() => openPlace("kitting", { q: item.project })}>Открыть комплектацию</button>;
    if (item.fix === "prodplan" && open.has("prodplan")) return <button type="button" className="secondary small" onClick={() => openPlace("prodplan")}>Открыть план</button>;
    if (item.task_id) return taskButton(item.task_id, item.operation_id);
    return null;
  }

  const waitingColumns: DataColumn<ShopWaiting>[] = [
    { key: "state", title: "Состояние", value: waitingWord, render: (row) => <StateWord word={waitingWord(row)} /> },
    { key: "kb", title: "КБ", value: (row) => kbLabel(row.project, row.item),
      render: (row) => row.task_id
        ? <button type="button" className="link-button" title="Карточка задания" onClick={() => openTask(row.task_id!, row.operation_id ?? undefined)}>{kbLabel(row.project, row.item)}</button>
        : kbLabel(row.project, row.item) },
    { key: "stage", title: "Этап", value: (row) => (row.stage ? `${row.position ?? ""}. ${row.stage}`.replace(/^\. /, "") : null), wrap: true, maxWidth: narrow ? 150 : 220 },
    { key: "who", title: "Кто", value: (row) => row.operator_name || null, wrap: true, maxWidth: 140 },
    { key: "since", title: "С / до", value: (row) => (row.since ? (row.since.length > 10 ? formatWallMoment(row.since) : formatDayMonth(row.since)) : null),
      hint: "Просрочено — плановый конец или срок задания; простой и блокер — с какого времени" },
    { key: "reason", title: "Причина", value: (row) => row.reason, wrap: true, maxWidth: narrow ? 220 : 360 },
    { key: "action", title: "Действие", value: () => null, export: false, render: (row) => waitingAction(row) },
  ];
  const waitingPresets: DataPreset<ShopWaiting>[] = [
    { label: "Просрочено", test: (row) => waitingWord(row) === "просрочено" },
    { label: "Простой", test: (row) => row.kind === "downtime" },
    { label: "Стоит", test: (row) => waitingWord(row) === "стоит" },
  ];

  const machineColumns: DataColumn<ShopMachine>[] = [
    { key: "inventory", title: "Станок", value: (row) => row.inventory },
    { key: "name", title: "Название", value: (row) => row.name, wrap: true, maxWidth: 280 },
    { key: "state", title: "Состояние", value: (row) => row.state, render: (row) => <StateWord word={row.state} /> },
    { key: "reported", title: "Станок сообщает", value: (row) => (row.downtime ? `Простой: ${row.downtime.reason}` : row.reported), wrap: true },
    { key: "job", title: "Задание станка", value: (row) => row.job || null, wrap: true },
    { key: "done", title: "Сделано, шт", numeric: true, value: (row) => row.done,
      hint: "Маркиратор — этикеток за сегодня; станок — счётчик текущего задания" },
    { key: "of", title: "Из, шт", numeric: true, value: (row) => row.of },
    { key: "action", title: "Действие", value: () => null, export: false,
      render: (row) => row.equipment_id && open.has("machines")
        ? <button type="button" className="secondary small" onClick={() => openPlace("machines", { equipment: row.equipment_id! })}>Карточка станка</button>
        : null },
  ];

  return <div className="shop-now">
    <div className="shop-now-head">
      <strong>Участок {data.site}</strong>
      {data.can_switch && <div className="seg-tabs shop-sites" role="radiogroup" aria-label="Участок">
        {data.sites.map((name) => <button key={name} type="button" role="radio" aria-checked={data.site === name}
          className={data.site === name ? "on" : ""} onClick={() => setSite(name)}>{name}</button>)}
      </div>}
      <span className="muted">{data.working_day ? `смена ${data.shift.start}–${data.shift.finish}` : "сегодня не рабочий день"}</span>
      <span className="muted">на {formatWallTime(data.now)} по Москве</span>
      <button type="button" className="secondary small" onClick={() => void load(site)}>Обновить</button>
    </div>
    {loadError && <div className="error-banner load-error" role="alert"><span>{loadError}</span><button type="button" className="secondary" onClick={() => void load(site)}>Повторить</button></div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}

    <section className="shop-block">
      <h2>Люди <span className="muted">{people.length}</span></h2>
      <DataTable label="Люди участка" rows={people} columns={peopleColumns} rowKey={(row) => row.id}
        presets={peoplePresets} exportName={`Цех сейчас ${data.site} ${formatDayMonth(data.today)}`} renderAll phoneCards={false}
        rowClassName={(row) => `shop-row-${row.state}`}
        emptyText={`На участке ${data.site} нет монтажников — отметьте «Монтажник» в карточке сотрудника.`} />
    </section>

    <section className="shop-block">
      <h2>Ждёт и стоит <span className="muted">{data.waiting.length ? `${data.waiting.length} · просроченное первым` : ""}</span></h2>
      {data.waiting.length
        ? <DataTable label="Ждёт и стоит" rows={data.waiting} columns={waitingColumns} phoneCards={false} renderAll
          rowKey={(row) => `${row.kind}:${row.task_id ?? row.project}:${row.item}:${row.operation_id ?? ""}:${row.operator_name}:${row.downtime_id ?? ""}`}
          presets={waitingPresets} compactBelow={8} />
        : <div className="empty">Ничего не стоит: просроченных операций и причин, мешающих начать работу, нет.</div>}
    </section>

    {data.handed.length > 0 && <section className="shop-block">
      <h2>Отдано участку целиком <span className="muted">{data.handed.length}</span></h2>
      <DataTable label="Отдано участку" rows={data.handed} rowKey={(row) => row.task_id} phoneCards={false} renderAll compactBelow={8} columns={[
        { key: "kb", title: "КБ", value: (row) => kbLabel(row.project, row.item),
          render: (row) => <button type="button" className="link-button" onClick={() => openTask(row.task_id)}>{kbLabel(row.project, row.item)}</button> },
        { key: "name", title: "Наименование", value: (row) => row.name, grow: true, wrap: true },
        { key: "quantity", title: "Тираж, шт", numeric: true, value: (row) => row.quantity },
        { key: "delivered", title: "Сдано, шт", numeric: true, value: (row) => row.delivered },
        { key: "remaining", title: "Осталось, шт", numeric: true, value: (row) => row.remaining },
        { key: "deadline", title: "Срок", value: (row) => (row.deadline ? formatDayMonth(row.deadline) : null) },
      ]} />
    </section>}

    <section className="shop-block">
      <h2>Станки <span className="muted">{data.machines.length}{data.machines_offline ? ` · не подключены к ERP: ${formatNumber(data.machines_offline)}` : ""}</span></h2>
      {data.machines.length
        ? <DataTable label="Станки участка" rows={data.machines} columns={machineColumns} rowKey={(row) => row.inventory}
          phoneCards={false} renderAll compactBelow={8} />
        : <div className="empty">Станков участка, подключённых к ERP, нет — состояние станков видно только у подключённых.</div>}
    </section>
  </div>;
}
