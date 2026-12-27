import { useEffect, useMemo, useState } from "react";
import { failureText, kitsetsApi, type KitsetJournalEvent, type ProjectTrackEntry } from "./api";
import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { EMPTY, formatDate, formatNumber, plural } from "./format";
import { ProjectWindow } from "./ProjectWindow";
import { parseServerTime, serverDay } from "./serverTime";
import "./projectHistory.css";

/* «История» карточки проекта: один список — когда, что, КБ, было → стало, кто; новое сверху (обход 26.12.2026). Строки
   отдаёт сервер (`GET …/track`, поле `history` записи): журнал проекта целиком и события разделов. Одинаковые строки
   одной минуты складываются в одну со списком КБ: смена этапа восемнадцати КБ — одна строка. */

/** Строка «Истории», как её отдаёт сервер (`project_track.HistoryRow`); пустые поля в ответ не попадают. */
export interface HistoryFacts {
  what: string;
  group: string;
  was?: string;
  now?: string;
  note?: string;
  who?: string;
  /** Номер заявки, задания, поставки: в сложенной строке их список. */
  number?: string;
  /** Хвост одной КБ («закрыто: ПЗ-12»): в сложенной строке — «КБ1: …» своей строкой. */
  detail?: string;
  lines?: string[];
}
type HistoryEntry = ProjectTrackEntry & { history?: HistoryFacts };
type NamedEntry = HistoryEntry & { history: HistoryFacts };

export interface HistoryLine extends HistoryFacts {
  n: number;
  /** Момент для порядка и показа; null — дата не записана. */
  at: string | null;
  shown: string;
  kbs: string[];
  numbers: string[];
  /** Перечень под строкой: замечания обновления из расчёта, хвосты отдельных КБ. */
  list: string[];
}

const DAY_ONLY = /^(\d{4}-\d{2}-\d{2})T00:00(:00(\.0+)?)?$/;

/** Момент записи по-русски. Сервер ставит полночь, когда известен только день, — тогда без «00:00». */
export function trackWhen(at: string | null): string {
  if (!at) return EMPTY;
  const dayOnly = DAY_ONLY.exec(at);
  return formatDate(dayOnly ? dayOnly[1] : at) || EMPTY;
}

/** Порядок трека (аудит 10.10, ПР-9): по дню; внутри дня сначала записи со временем, по времени, затем записи, у которых
 *  известен только день (приёмка, выпуск ГП, отгрузка пишут день), — полночь не ставит их раньше событий того же дня;
 *  без даты — в конце. Равные — в порядке сервера. */
export function trackOrder<T extends { at: string | null }>(entries: T[]): T[] {
  // Сравниваются моменты, а не строки: осенью 02:10 второго прохода (+01:00) позже 02:50 первого (+02:00).
  const place = (at: string | null) => {
    const moment = at && parseServerTime(at);
    if (!moment) return { day: "~", dayOnly: 0, time: 0 };
    return { day: serverDay(moment), dayOnly: DAY_ONLY.test(at!) ? 1 : 0, time: moment.getTime() };
  };
  return entries.map((entry, n) => ({ entry, n, ...place(entry.at) }))
    .sort((a, b) => (a.day < b.day ? -1 : a.day > b.day ? 1 : a.dayOnly - b.dayOnly || a.time - b.time || a.n - b.n))
    .map((item) => item.entry);
}

/** «КБ1, КБ2, КБ3, КБ7» → ["КБ1–КБ3", "КБ7"]: от трёх подряд — промежутком, по возрастанию номера, без повторов. */
export function ranges(names: string[]): string[] {
  const sorted = [...new Set(names)].sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
  const parts: string[][] = [];
  const split = (name: string) => /^(.*?)(\d+)$/.exec(name);
  for (const name of sorted) {
    const last = parts.at(-1);
    const [here, before] = [split(name), last ? split(last.at(-1)!) : null];
    if (last && here && before && here[1] === before[1] && Number(here[2]) === Number(before[2]) + 1) last.push(name);
    else parts.push([name]);
  }
  return parts.flatMap((part) => (part.length > 2 ? [`${part[0]}–${part.at(-1)}`] : part));
}

/** Раздел прежней записи → отбор «Истории». */
const OLD_GROUPS: Record<string, string> = {
  "Проекты": "scope", "Техкарты": "make", "Производство": "make", "Заявки": "supply", "Закупка": "supply", "Приёмка": "supply",
  "Комплектация": "supply", "Отгрузка": "ship", "Задачи": "tasks",
};
const JOURNALED = new Set(["Этап КБ", "Блокер", "Статус проекта"]);

/** Запись смены этапа: сервер пишет «В работе → Отгружено · пропущены: … · причина: …». Старая запись без «→» (этап
 *  поставили до истории) собирается из значения и причины. */
export function journalText(event: KitsetJournalEvent) {
  if (event.kind !== "Этап КБ" || event.text.includes("→")) return event.text;
  const reason = event.reason || event.text;
  return `${event.from_value ? `${event.from_value} → ` : ""}${event.value === "авто" ? "по фактам" : event.value}${reason ? ` · причина: ${reason}` : ""}`;
}

/** Запись журнала карточки словами — только когда сервер не дал `history` (прежняя версия или список не прочитан). */
function fromJournal(event: KitsetJournalEvent): NamedEntry {
  const text = journalText(event);
  const value = event.kind !== "Этап КБ" && event.field !== "run" ? formatDate(event.value) : "";
  return {
    at: event.occurred_at, module: "Проекты", kind: event.kind, ref: "", status: "", item_index: event.item_index,
    history: { what: event.field === "run" ? "Тираж" : event.kind, group: event.kind === "Комментарий" ? "notes" : "stages",
      now: [event.blocker, value, text].filter(Boolean).join(" · "), who: event.who },
  };
}

/** Записи «Истории» из ответа. Прежний ответ (без `history`): его записи как есть и к ним журнал карточки; `null` —
 *  список не прочитан, остаётся журнал. Запись нового ответа без `history` — ещё не событие, её здесь нет. */
export function historyEntries(entries: HistoryEntry[] | null, journal: KitsetJournalEvent[]): NamedEntry[] {
  if (entries?.some((entry) => entry.history)) return entries.filter((entry): entry is NamedEntry => Boolean(entry.history));
  const old = (entries ?? []).filter((entry) => !JOURNALED.has(entry.kind) || !journal.length).map((entry): NamedEntry => ({
    ...entry, history: { what: entry.kind, group: OLD_GROUPS[entry.module] ?? "", now: [entry.ref, entry.status].filter(Boolean).join(" · ") },
  }));
  return [...old, ...journal.map(fromJournal)];
}

/** Строки таблицы: новое сверху, без даты — внизу; одинаковые строки одной минуты — одна, со списком КБ и номеров.
 *  Повтор той же КБ с тем же номером начинает новую строку: «вперёд, назад, вперёд» за минуту остаётся тремя. */
export function historyLines(entries: NamedEntry[]): HistoryLine[] {
  const lines: Array<HistoryLine & { seen: Set<string>; tails: Array<{ kb: string; text: string }> }> = [];
  const open = new Map<string, (typeof lines)[number]>();
  for (const entry of trackOrder(entries)) {
    const { history } = entry;
    // «Когда» — часы цеха у всех строк, по ним же порядок. Время на листе ТК, выпущенной до перехода цеха на Берлин, другое — оно
    // стоит в самой записи: в «Когда» такая строка оказалась бы не на своём месте.
    const shown = trackWhen(entry.at);
    const stamp = entry.at_local && entry.at ? trackWhen(entry.at_local) : shown;
    const note = [history.note, stamp !== shown ? `время на листе ${stamp}` : ""].filter(Boolean).join(" · ");
    const key = JSON.stringify([shown, history.what, history.was, history.now, note, history.who]);
    const id = `${entry.item_index}|${history.number ?? ""}`;
    let line = history.lines?.length ? undefined : open.get(key);
    if (!line || line.seen.has(id)) {
      line = { ...history, note, n: 0, at: entry.at, shown, kbs: [], numbers: [], list: [...(history.lines ?? [])], seen: new Set(), tails: [] };
      lines.push(line);
      if (!history.lines?.length) open.set(key, line);
    }
    line.seen.add(id);
    line.kbs.push(...entry.item_index.split(",").map((kb) => kb.trim()).filter(Boolean));
    if (history.number) line.numbers.push(history.number);
    if (history.detail) line.tails.push({ kb: entry.item_index, text: history.detail });
  }
  const dated = lines.filter((line) => line.at !== null).reverse();
  return [...dated, ...lines.filter((line) => line.at === null)].map(({ seen: _seen, tails, ...line }, index, all) => ({
    ...line, n: all.length - index,
    note: [line.note, tails.length === 1 ? tails[0].text : ""].filter(Boolean).join(" · "),
    list: tails.length > 1 ? tails.map((tail) => [tail.kb, tail.text].filter(Boolean).join(": ")) : line.list,
  }));
}

/** Сколько номеров и пунктов перечня видно в строке; остальное — в подсказке и в окне. */
const NUMBERS_SHOWN = 4;
const LIST_SHOWN = 4;

const words = (line: HistoryLine) => [ranges(line.numbers).join(", "), line.was ? `${line.was} → ${line.now ?? ""}` : line.now, line.note].filter(Boolean).join(" · ");

function Change({ line, openList }: { line: HistoryLine; openList: (line: HistoryLine) => void }) {
  const numbers = ranges(line.numbers);
  const list = line.list.length > LIST_SHOWN + 1 ? line.list.slice(0, LIST_SHOWN) : line.list;
  const rest = line.list.length - list.length;
  return <div className="ph-change">
    {numbers.length > 0 && <span className="ph-numbers" title={numbers.length > NUMBERS_SHOWN ? numbers.join(", ") : undefined}>
      {numbers.slice(0, NUMBERS_SHOWN).join(", ")}{numbers.length > NUMBERS_SHOWN ? ` и ещё ${numbers.length - NUMBERS_SHOWN}` : ""}</span>}
    {numbers.length > 0 && (line.now || line.was) && " · "}
    {line.was && <><span className="ph-was">{line.was}</span>{" → "}</>}
    {line.now && <span className={line.was ? "ph-now" : undefined}>{line.now}</span>}
    {line.note && <>{(line.now || line.was || numbers.length > 0) && " · "}{line.note}</>}
    {list.length > 0 && <ul>{list.map((text, index) => <li key={index}>{text}</li>)}</ul>}
    {rest > 0 && <button type="button" className="link-button ph-rest" aria-haspopup="dialog" onClick={() => openList(line)}>
      Ещё {rest} {plural(rest, ["строка", "строки", "строк"])}</button>}
  </div>;
}

const GROUPS: Array<[string, string]> = [
  ["stages", "Этапы"], ["scope", "Сроки и состав"], ["supply", "Снабжение"], ["make", "ТК и цех"], ["ship", "Отгрузка"], ["tasks", "Задачи"], ["notes", "Комментарии"],
];

const NO_TASKS = "Без задач";

export function ProjectTrack({ project, journal, version = "" }: {
  project: string;
  /** Журнал карточки (последние 30 записей) — когда список не прочитан или сервер прежней версии. */
  journal?: KitsetJournalEvent[];
  /** Меняется с карточкой: список перечитывается, прежние строки до ответа остаются на экране. */
  version?: string;
}) {
  const [loaded, setLoaded] = useState<{ project: string; entries: HistoryEntry[] } | null>(null);
  const [error, setError] = useState("");
  const [opened, setOpened] = useState<HistoryLine | null>(null);

  useEffect(() => {
    let live = true;
    kitsetsApi.track(project)
      .then((result) => { if (live) { setLoaded({ project, entries: result.entries ?? [] }); setError(""); } })
      .catch((reason) => { if (live) setError(failureText(reason, "История проекта не загрузилась")); });
    return () => { live = false; };
  }, [project, version]);

  const entries = loaded?.project === project ? loaded.entries : null;
  const rows = useMemo(() => historyLines(historyEntries(entries, journal ?? [])), [entries, journal]);
  // Задачи разделам ERP заводит сам, их бывает больше половины (обход 26.12.2026): по умолчанию список без них, «Все» — всё.
  const presets = useMemo<DataPreset<HistoryLine>[]>(() => [
    { label: NO_TASKS, test: (row) => row.group !== "tasks" },
    ...GROUPS.filter(([group]) => rows.some((row) => row.group === group)).map(([group, label]) => ({ label, test: (row: HistoryLine) => row.group === group })),
  ], [rows]);
  const columns = useMemo<DataColumn<HistoryLine>[]>(() => [
    // Порядок — по моменту (`n`): в ячейке минуты, а у записи известен бывает только день.
    { key: "at", title: "Когда", width: 132, value: (row) => (row.at ? row.shown : ""), sortValue: (row) => (row.at ? row.n : null), render: (row) => row.shown },
    { key: "what", title: "Что", width: 176, wrap: true, maxWidth: 200, filter: true, value: (row) => row.what, render: (row) => <strong className="ph-what">{row.what}</strong> },
    { key: "kb", title: "КБ", width: 88, wrap: true, maxWidth: 150, value: (row) => ranges(row.kbs).join(", "),
      render: (row) => (row.kbs.length ? ranges(row.kbs).map((part, index) => <span key={part}>{index > 0 && ", "}<span className="ph-kb">{part}</span></span>) : <span className="cell-empty">{EMPTY}</span>) },
    { key: "change", title: "Было → стало", grow: true, wrap: true, minWidth: 260, value: words,
      exportValue: (row) => [words(row), ...row.list].filter(Boolean).join("\n"), render: (row) => <Change line={row} openList={setOpened} /> },
    { key: "who", title: "Кто", width: 128, wrap: true, maxWidth: 170, filter: true, value: (row) => row.who ?? "" },
  ], []);

  if (!entries && !error) return <div className="empty">Загрузка…</div>;
  return <div className="project-history">
    {error && <div className="error-banner" role="alert">{error}{!entries && rows.length > 0 && " Ниже — последние записи журнала проекта."}</div>}
    {rows.length > 0 ? <DataTable rows={rows} columns={columns} rowKey={(row) => String(row.n)} storageKey="kit-history-2" personalKey="kit-history-2" label="История проекта"
      presets={presets} defaultPreset={NO_TASKS} rememberAll presetHides={(count, label) => (label === NO_TASKS ? `ещё ${formatNumber(count)} в задачах` : "")} emptiesLast searchPlaceholder="КБ, событие, номер, кто" searchText={(row) => [...row.kbs, ...row.numbers, ...row.list]} exportName={`История ${project}`} />
      : !error && <div className="empty">Записей пока нет.</div>}
    {opened && <ProjectWindow title={`${opened.what} · ${opened.shown}`} label={`${opened.what} ${opened.shown}`} size="m" close={() => setOpened(null)} onSubmit={() => setOpened(null)}>
      <p className="ph-list-head">{words(opened)}</p>
      <ul className="ph-list">{opened.list.map((text, index) => <li key={index}>{text}</li>)}</ul>
    </ProjectWindow>}
  </div>;
}
