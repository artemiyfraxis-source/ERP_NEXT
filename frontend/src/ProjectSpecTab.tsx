import { useEffect, useRef, useState } from "react";
import "./projectSpec.css";
import {
  ApiError,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetCard,
  type KitsetComponent,
  type KitsetIssueAssembly,
  type KitsetLot,
  type KitsetReserve,
} from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { AutoTextarea } from "./AutoTextarea";
import { countLabel, formatNumber, formatQty, plural, unitConflict } from "./format";
import { useLatestSearch } from "./useLatestSearch";
import { message } from "./projectsShared";
import { ProjectWindow } from "./ProjectWindow";
import { formatServerClock, shopNow, shopToday } from "./serverTime";
import { projectSpecApi, specSaves, type KitRequestNames } from "./projectSpecApi";
import { kbIds, KbPick, KbRail } from "./ProjectSpecRail";
import { canRecount, MadeKits, RecountWindow, REQUESTS, shortList, shortNames, StaleReason, type CardStaleKit, type MadeKit } from "./ProjectSpecRecount";
import { useFormDraft } from "./formDrafts";
import { ExcludedMark, exclusionText } from "./ProjectSostavTab";

/** «Выдаём вровень» (владелец, 10.10.2026): запас на брак пока не добавляется — как `SCRAP_APPLIED` на сервере. */
export const KIT_SCRAP_APPLIED = false;

/** Mirror of the server `KitComponent.batch`: расход × тираж (× (1 + брак/100), когда запас включён), до сотых;
 *  штучное — затем вверх до целого (половинки штуки не бывает, Василий 04.10), метры до сотых — «На партию» при вводе. */
export function kitBatch(per: string, run: string, scrap: string, unit: string) {
  const num = (value: string) => {
    const parsed = parseFloat(String(value ?? "").replace(/\s/g, "").replace(",", "."));
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const allowance = KIT_SCRAP_APPLIED ? num(scrap) / 100 : 0;
  const batch = Math.round(num(per) * num(run) * (1 + allowance) * 100) / 100;
  return unit === "шт" ? Math.ceil(batch) : batch;
}

/** Почему выбранный ГРН не в резерве: `short` — в ячейке, `text` — в подсказке. */
export type LotNote = { short: string; text: string };

/** Ячейка ГРН: выбранный ГРН и сколько из «на партию» уже в резерве под КБ; резерва нет — почему (`note` сервера).
 *  ГРН не выбран — пусто. */
export function lotLabel(lot: KitsetLot | null, reserve: KitsetReserve | null | undefined, batch: number, unit = "", note?: LotNote) {
  if (!lot?.grn) return "";
  const grn = `${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`;
  if (reserve && reserve.grn === lot.grn) return `${grn} · резерв ${formatNumber(heldBy(reserve))} из ${formatQty(batch, unit)}`;
  return `${grn} · ${note?.text ?? "данных о резерве нет"}`;
}

/** `lot_from` — место первой строки артикула, чей ГРН держит и эту строку (один резерв на все). */
type SpecComponent = KitsetComponent & { lot_from?: number; tolling?: boolean; lot_note?: LotNote };
/** Сколько держит ГРН: у строк с общим ГРН `quantity` — доля строки, `total` — всё вместе. */
const heldBy = (reserve: KitsetReserve) => (reserve as KitsetReserve & { total?: string }).total ?? reserve.quantity;

/** Вторая строка артикула без своего ГРН: почему ячейка его не предлагает. */
function noLotReason(component: SpecComponent, lead: SpecComponent) {
  if (component.printer_mark) return "в набор не идёт";
  if (component.tolling) return "давальческий материал — со склада не берётся";
  if (unitConflict(component.unit, lead.unit)) return `своя единица (${component.unit}) — резерв не ставится, партию выберите при наборе`;
  return "ГРН выбирают в первой строке";
}
/** Строки одного артикула в КБ; у каждой, кроме первой, ГРН не выбирают. */
const twinsOf = (assembly: KitsetAssembly, art: string) => assembly.components.filter((item) => item.art === art);
const placeOf = (assembly: KitsetAssembly, component: KitsetComponent) => Math.max(assembly.components.indexOf(component), 0);

/** «PLT-1M», а когда строк артикула в КБ несколько — «PLT-1M, строка 2 из 2»: какая из них. */
function rowTitle(assembly: KitsetAssembly, component: KitsetComponent) {
  const twins = twinsOf(assembly, component.art);
  return twins.length > 1 ? `${component.art}, строка ${twins.indexOf(component) + 1} из ${twins.length}` : component.art;
}

/** «КБ1», «КБ 1» и «КБ1А» — один номер: заявка на комплектацию знает только его. */
const kbNumber = (index: string) => /КБ[\s-]*(\d+)/i.exec(index)?.[1] ?? index.trim().toUpperCase();

/** «Наименование»: в строке таблицы не выше двух строк (полный текст — в подсказке), при правке раскрывается целиком. */
function NameInput({ lines, title, ...rest }: Parameters<typeof AutoTextarea>[0] & { lines: number }) {
  const [open, setOpen] = useState(false);
  return <AutoTextarea {...rest} title={title} maxRows={open ? 6 : lines}
    onFocus={() => setOpen(true)} onBlur={(event) => { setOpen(false); rest.onBlur?.(event); }} />;
}

/** «Ссылка» значком: «↗» открывает, «✎» раскрывает поле с адресом поверх строки; уход фокуса и Enter — готово. */
function LinkCell({ link, title, disabled, onChange, onDone }: {
  link: string; title: string; disabled: boolean; onChange: (link: string) => void; onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const web = /^https?:\/\//i.test(link);
  if (open) return <div className="ps-link-edit">
    <input autoFocus aria-label={`Ссылка ${title}`} value={link} placeholder="https://…" onChange={(event) => onChange(event.target.value)}
      onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); }} onBlur={() => { setOpen(false); onDone(); }} />
  </div>;
  return <div className="ps-link">
    {web ? <a href={link} target="_blank" rel="noopener" title={link} aria-label={`Открыть ссылку ${title}`}>↗</a> : <span title={link || undefined}>{link ? "…" : ""}</span>}
    {!disabled && <button type="button" className="link-button" title={link ? `Изменить ссылку: ${link}` : "Добавить ссылку"}
      aria-label={`${link ? "Изменить" : "Добавить"} ссылку ${title}`} onClick={() => setOpen(true)}>{link ? "✎" : "+"}</button>}
  </div>;
}

/** Ступени ширины: на ноутбуке рядом со списком КБ «Тип» уходит в «Колонки», на 27" ссылка и ГРН — одной строкой. */
function useSpecWidth(): "phone" | "narrow" | "wide" | "huge" {
  const read = (): "phone" | "narrow" | "wide" | "huge" => { const width = typeof window === "undefined" ? 1366 : window.innerWidth; return width <= 720 ? "phone" : width < 1500 ? "narrow" : width < 2200 ? "wide" : "huge"; };
  const [width, setWidth] = useState(read);
  useEffect(() => {
    const onResize = () => setWidth(read());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return width;
}

const STALE_LOT_TEXT = "Партия изменилась — обновите список ГРН";

/** «1.2» с сервера — «1,2», как во всей ERP (сервер принимает и запятую, и точку). */
export function specNumber(value: string) {
  return String(value ?? "").replace(".", ",");
}

type Draft = { per: string; scrap: string; name: string; link: string; lot: KitsetLot | null };

/** Ячейки строки, которые правят руками; ГРН выбирается отдельно и уходит своим сохранением. */
type Cell = "per" | "scrap" | "name" | "link";
const CELLS: Cell[] = ["per", "scrap", "name", "link"];
const LOT_JOB = "\u0001lot";

type SpecRow = { assembly: KitsetAssembly; component: KitsetComponent };

/** Строка, чья правка не сохранилась: текст отказа; `field` — ячейка с неверным числом (в ней вернулось прежнее
 *  значение); `conflict` — ячейку уже изменили с другого экрана (`current` — что там сейчас), иначе «Повторить». */
/** `stale` — строки КБ изменились с момента загрузки: повторять бесполезно, только «Убрать» и обновить страницу. */
/** `typed` — отклонённое число, как его ввели: в ячейке уже прежнее значение. */
type RowFailure = { text: string; field?: "per" | "scrap"; typed?: string; conflict?: { cell: Cell; current: string }; stale?: boolean };

/** Отклонённая строка, отложенная до следующего открытия карточки: черновик пользователя в оболочке (`useFormDraft`,
 *  по id пользователя; «Выйти» его стирает). `base` — что экран показывал в ячейках до правки. */
type UnsavedRow = {
  index: string; art: string; pos: number; text: string; conflict?: RowFailure["conflict"]; stale?: boolean;
  cells: Partial<Record<Cell, string>>; base: Partial<Record<Cell, string>>;
};
const EARLIER = "не сохранено с прошлого раза: ";

/** Очередь сохранений (обход 17.12, PRJ-02; ревью #1463): правки уходят по одной, следующая — после ответа на
 *  предыдущую. Уходят только изменённые ячейки строки вместе с тем, что экран в них видел (`base`) — сервер не
 *  перезапишет чужую правку той же ячейки, а правки разных ячеек сливаются. Выбор ГРН — отдельной отправкой. */
type SaveJob = { row: SpecRow; lot: boolean; waiters: Array<(failure: string) => void> };

function failureDetail(reason: unknown): Record<string, unknown> | null {
  return reason instanceof ApiError && reason.detail && typeof reason.detail === "object" ? reason.detail as Record<string, unknown> : null;
}

function lotBase(lot: KitsetLot | null) {
  return lot ? { lot_id: lot.lot_id, warehouse: lot.warehouse, grn: lot.grn, package: lot.package } : null;
}

/** Заявка, оставшаяся с прежним наименованием после правки строки: `row` — КБ и артикул этой строки, `version` — версия
 *  карточки после неё, `shown` — карточка этой версии уже пришла. */
type OldName = KitRequestNames & { row: string; version: number; shown?: boolean };

/** Одна запись на заявку: позиции всех её строк вместе. */
function byRequest(items: OldName[]): KitRequestNames[] {
  const found = new Map<string, KitRequestNames>();
  for (const item of items) {
    const known = found.get(`${item.no}\u0000${item.reason}`);
    found.set(`${item.no}\u0000${item.reason}`, { ...item, positions: [...new Set([...(known?.positions ?? []), ...item.positions])] });
  }
  return [...found.values()];
}

export function SpecTab({ card, canEdit, setNote, setWarning, reload }: {
  card: KitsetCard; canEdit: boolean; setNote: (text: string) => void; setWarning: (text: string) => void; reload: () => Promise<void>;
}) {
  const [, setDrafts] = useState<Record<string, Draft>>({});  // перерисовка; значения — в draftsRef
  const draftsRef = useRef<Record<string, Draft>>({});
  const saved = useRef<Record<string, Draft>>({});
  const dirty = useRef<Record<string, Set<Cell>>>({});
  const queue = useRef(new Map<string, SaveJob>());
  const running = useRef<Promise<void> | null>(null);
  const version = useRef(card.version);
  const [saving, setSaving] = useState(false);
  const [failures, setFailures] = useState<Record<string, RowFailure>>({});
  const failuresRef = useRef<Record<string, RowFailure>>({});
  const [staleKits, setStaleKits] = useState<Record<string, CardStaleKit>>({});
  const [oldNames, setOldNames] = useState<OldName[]>([]);
  const [lotsToCheck, setLotsToCheck] = useState<string[]>([]);  // ГРН под переименованными позициями последней правки
  const [recounting, setRecounting] = useState("");
  const [bulk, setBulk] = useState<CardStaleKit[] | null>(null);  // окно «Пересчитать N заявок»
  const [bulkDone, setBulkDone] = useState<number | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const width = useSpecWidth();
  const [autosave, setAutosave] = useState("правки сохраняются сами");
  const [picking, setPicking] = useState<{ assembly: KitsetAssembly; component: KitsetComponent } | null>(null);
  useEffect(() => { version.current = Math.max(version.current, card.version); }, [card.version]);
  // Строка — КБ + артикул + место в КБ: две строки одного артикула в КБ правятся каждая своя (ревью #1463).
  const key = (assembly: KitsetAssembly, component: KitsetComponent) =>
    `${assembly.index}\u0000${component.art}\u0000${Math.max(assembly.components.indexOf(component), 0)}`;
  const fromServer = (component: KitsetComponent): Draft => ({
    per: specNumber(component.per), scrap: specNumber(component.scrap), name: component.name, link: component.link, lot: component.lot,
  });
  const draftOf = (assembly: KitsetAssembly, component: KitsetComponent): Draft =>
    draftsRef.current[key(assembly, component)] || fromServer(component);
  const savedOf = (rowKey: string, component: KitsetComponent) => saved.current[rowKey] ?? fromServer(component);

  const rows = useRef<Record<string, SpecRow>>({});
  const rowOf = (assembly: KitsetAssembly, component: KitsetComponent) => {
    const rowKey = key(assembly, component);
    rows.current[rowKey] = { assembly, component };
    return rowKey;
  };

  // Не сохранённые строки прошлого открытия карточки (её закрыли «Назад» или другим разделом, пока строка была
  // отклонена): снова в таблице, отмеченные, с «Повторить» / «Убрать». Строка не на прежнем месте — только текстом.
  const unsavedDraft = useFormDraft<UnsavedRow[]>(`spec-unsaved:${card.project}`);
  const orphansRef = useRef<UnsavedRow[]>([]);
  const [orphans, setOrphans] = useState<UnsavedRow[]>([]);
  const restored = useRef(false);
  if (!restored.current) {
    restored.current = true;
    for (const entry of unsavedDraft.initial ?? []) {
      const assembly = card.assemblies.find((item) => item.index === entry.index);
      const component = assembly?.components[entry.pos];
      if (!assembly || !component || component.art !== entry.art || entry.stale) { orphansRef.current.push(entry); continue; }
      const rowKey = rowOf(assembly, component);
      draftsRef.current[rowKey] = { ...fromServer(component), ...entry.cells };
      saved.current[rowKey] = { ...fromServer(component), ...entry.base };
      dirty.current[rowKey] = new Set(Object.keys(entry.cells) as Cell[]);
      failuresRef.current[rowKey] = { text: EARLIER + entry.text, conflict: entry.conflict };
    }
  }
  // Открытая КБ: первая с несохранёнными строками прошлого раза, иначе первая в заказе.
  const [kb, setKb] = useState(() => Object.keys(failuresRef.current)[0]?.split("\u0000")[0] ?? "");
  const ids = kbIds(card.assemblies);
  const idOf = (assembly: KitsetAssembly) => ids[card.assemblies.indexOf(assembly)];
  const current = card.assemblies[ids.indexOf(kb)] ?? card.assemblies.find((item) => !item.excluded) ?? card.assemblies[0];
  useEffect(() => {
    if (Object.keys(failuresRef.current).length) setFailures({ ...failuresRef.current });
    if (orphansRef.current.length) setOrphans([...orphansRef.current]);
  }, []);

  // Карточка перечитана: строки без несохранённых правок показывают то, что теперь на сервере.
  useEffect(() => {
    const next = { ...draftsRef.current };
    let changed = false;
    for (const rowKey of Object.keys(next)) {
      if (dirty.current[rowKey]?.size || failuresRef.current[rowKey] || queue.current.has(rowKey) || queue.current.has(rowKey + LOT_JOB)) continue;
      delete next[rowKey];
      delete saved.current[rowKey];
      changed = true;
    }
    if (changed) { draftsRef.current = next; setDrafts(next); }
    // Открытые заявки со старым количеством — по карточке: пересчитали где угодно — предупреждение уходит.
    const fresh = (card as KitsetCard & { kit_stale?: Array<Omit<CardStaleKit, "resizable">> }).kit_stale ?? [];
    setStaleKits((current) => ({
      ...Object.fromEntries(Object.entries(current).filter(([, kit]) => !kit.resizable)),
      ...Object.fromEntries(fresh.map((kit) => [kit.index, { ...kit, resizable: true }])),
    }));
    // Ответ сохранения живёт до следующей карточки: первая — перечитанная после него самого, дальше говорит карточка.
    setOldNames((current) => current.filter((item) => card.version < item.version || (card.version === item.version && !item.shown))
      .map((item) => card.version === item.version ? { ...item, shown: true } : item));
  }, [card]);

  /** Несохранённое: отклонённая строка (кроме неверного числа — в ячейке уже прежнее значение) и правка, которая
   *  ещё не встала в очередь (ячейка в фокусе). Очередь допишет себя сама. */
  const unsaved = () => Object.values(failuresRef.current).some((failure) => !failure.field)
    || Object.entries(dirty.current).some(([rowKey, cells]) => cells.size > 0 && !queue.current.has(rowKey) && !failuresRef.current[rowKey]);
  // Карточка проекта открывает «Снабжение» после очереди сохранений.
  useEffect(() => specSaves.register(card.project, {
    idle: async () => { while (running.current) await running.current; },
    unsaved,
  }), [card.project]);
  // Карточку закрыли (другой раздел, «Назад»): правка в фокусе уходит в очередь, очередь дописывает себя сама.
  function flush() {
    for (const [rowKey, cells] of Object.entries(dirty.current)) {
      const row = rows.current[rowKey];
      if (cells.size && row && !failuresRef.current[rowKey]) void save(row.assembly, row.component);
    }
  }
  useEffect(() => flush, []);
  /** Другая КБ: таблица прежней уходит с экрана, правка в её ячейке — в очередь сохранений, отклонённые строки остаются. */
  function pickKb(id: string) { flush(); setKb(id); }
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (unsaved()) { event.preventDefault(); event.returnValue = ""; } };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  function edit(assembly: KitsetAssembly, component: KitsetComponent, patch: Partial<Draft>, { mark = true } = {}) {
    const rowKey = rowOf(assembly, component);
    const next = { ...draftsRef.current, [rowKey]: { ...draftOf(assembly, component), ...patch } };
    draftsRef.current = next;
    if (mark) {
      const cells = dirty.current[rowKey] ?? (dirty.current[rowKey] = new Set());
      CELLS.forEach((cell) => { if (cell in patch) cells.add(cell); });
    }
    setDrafts(next);
  }

  function setFailure(rowKey: string, failure: RowFailure | null) {
    const next = { ...failuresRef.current };
    if (failure) next[rowKey] = failure; else delete next[rowKey];
    failuresRef.current = next;
    setFailures(next);
    persist();
  }

  /** Отклонённые строки с правками переживают закрытие карточки: черновик пользователя в оболочке. */
  function persist() {
    const kept = Object.entries(failuresRef.current).flatMap(([rowKey, item]): UnsavedRow[] => {
      const cells = [...(dirty.current[rowKey] ?? [])];
      const draft = draftsRef.current[rowKey];
      const row = rows.current[rowKey];
      if (item.field || !cells.length || !draft || !row) return [];
      const base = savedOf(rowKey, row.component);  // что экран действительно показывал до правки
      const [index, art, pos] = rowKey.split("\u0000");
      return [{
        index, art, pos: Number(pos), text: item.text.startsWith(EARLIER) ? item.text.slice(EARLIER.length) : item.text,
        conflict: item.conflict, stale: item.stale,
        cells: Object.fromEntries(cells.map((cell) => [cell, draft[cell]])),
        base: Object.fromEntries(cells.map((cell) => [cell, base[cell]])),
      }];
    });
    const all = [...orphansRef.current, ...kept];
    unsavedDraft.save(all.length ? all : null);
  }

  function dropOrphan(entry: UnsavedRow) {
    orphansRef.current = orphansRef.current.filter((item) => item !== entry);
    setOrphans([...orphansRef.current]);
    persist();
  }

  /** «Убрать»: правка строки отменяется, в ячейках снова то, что на сервере. */
  function discard(assembly: KitsetAssembly, component: KitsetComponent) {
    const rowKey = key(assembly, component);
    delete dirty.current[rowKey];
    const next = { ...draftsRef.current };
    delete next[rowKey];
    delete saved.current[rowKey];
    draftsRef.current = next;
    setDrafts(next);
    setFailure(rowKey, null);
  }

  /* Автосохранение ОДНОЙ строки (владелец 02.09.2026): правка одной ячейки не перезаписывает соседние двадцать.
     Ответ — '' (сохранено или нечего сохранять) или текст отказа. */
  function save(assembly: KitsetAssembly, component: KitsetComponent, { lot = false } = {}): Promise<string> {
    const rowKey = key(assembly, component);
    const jobKey = lot ? rowKey + LOT_JOB : rowKey;
    if (!lot && !queue.current.has(jobKey) && !dirty.current[rowKey]?.size) return Promise.resolve("");
    return new Promise((resolve) => {
      const job = queue.current.get(jobKey);
      if (job) job.waiters.push(resolve);
      else queue.current.set(jobKey, { row: { assembly, component }, lot, waiters: [resolve] });
      void pump();
    });
  }

  function pump(): Promise<void> {
    if (running.current) return running.current;
    setSaving(true);
    setAutosave("сохраняю…");
    running.current = (async () => {
      try {
        while (queue.current.size) {
          const [jobKey, job] = queue.current.entries().next().value as [string, SaveJob];
          queue.current.delete(jobKey);
          const failure = await send(job);
          job.waiters.forEach((resolve) => resolve(failure));
        }
      } finally {
        running.current = null;
        setSaving(false);
      }
    })();
    return running.current;
  }

  async function send(job: SaveJob): Promise<string> {
    const { assembly, component } = job.row;
    const rowKey = key(assembly, component);
    const draft = draftOf(assembly, component);  // последние значения строки на момент отправки
    const base = savedOf(rowKey, component);
    const cells = job.lot ? [] : [...(dirty.current[rowKey] ?? [])];
    if (!job.lot && !cells.length) return "";
    const sent: Partial<Draft> = {};
    const seen: Record<string, unknown> = {};
    if (job.lot) { sent.lot = draft.lot; seen.lot = lotBase(base.lot); }
    cells.forEach((cell) => { sent[cell] = draft[cell]; seen[cell] = base[cell]; });
    try {
      const pos = Math.max(assembly.components.indexOf(component), 0);
      const { res } = await projectSpecApi.saveLines(card.project, [{ index: assembly.index, art: component.art, pos, ...sent, base: seen }]);
      saved.current[rowKey] = { ...savedOf(rowKey, component), ...sent };
      cells.forEach((cell) => { if (draftOf(assembly, component)[cell] === sent[cell]) dirty.current[rowKey]?.delete(cell); });
      version.current = Math.max(version.current, res.version ?? 0);
      if (!job.lot) setFailure(rowKey, null);
      if (res.kits?.length) setStaleKits((current) => ({ ...current, ...Object.fromEntries(res.kits.map((kit) => [kit.index, kit])) }));
      const names = res.names ?? [];
      setLotsToCheck([...new Set(names.flatMap((item) => item.lots ?? []))]);
      if (res.names && cells.includes("name")) {
        // Ответ — всё об этом артикуле в КБ: прежние предупреждения о нём уходят, о других позициях остаются.
        const row = `${assembly.index}\u0000${component.art}`;
        const left = names.filter((item) => item.reason).map((item) => ({ ...item, row, version: res.version ?? 0 }));
        setOldNames((current) => [...current.filter((item) => item.row !== row), ...left]);
      }
      const renamed = names.filter((item) => !item.reason).map((item) => item.no);
      setAutosave(`сохранено ${formatServerClock(shopNow())}${renamed.length ? ` · наименование обновлено и в ${renamed.length > 1 ? "заявках" : "заявке"} ${renamed.join(", ")}` : ""}`);
      if (job.lot) await reload();  // резерв под выбранный ГРН уже стоит: ячейка покажет его
      // По названию сервер решает, марка ли это маркировки; число строки под ГРН изменило её резерв.
      else if (cells.includes("name") || (cells.includes("per") && underLot(assembly, component))) void reload();
      return "";
    } catch (reason) {
      const text = message(reason, "ошибка");
      const detail = failureDetail(reason);
      setAutosave("не сохранено");
      if (job.lot) {
        // Отказ выбора ГРН показывает окно выбора; правки чисел строки идут своей отправкой и не теряются.
        return reason instanceof ApiError && reason.status === 409 && !detail?.conflict ? STALE_LOT_TEXT : text;
      }
      const field = detail?.field;
      if (reason instanceof ApiError && reason.status === 422 && (field === "per" || field === "scrap")) {
        // Неверное число не сохранено: в ячейке снова последнее сохранённое значение, отказ — над таблицей.
        if (draftOf(assembly, component)[field] === draft[field]) edit(assembly, component, { [field]: base[field] }, { mark: false });
        dirty.current[rowKey]?.delete(field);
        setFailure(rowKey, { text, field, typed: draft[field] });
        if (dirty.current[rowKey]?.size) void save(assembly, component);  // другие ячейки строки — следом
        return text;
      }
      if (reason instanceof ApiError && reason.status === 409 && detail?.conflict === "row") {
        setFailure(rowKey, { text, stale: true });  // строки КБ изменились: повтор бесполезен — обновить страницу
        return text;
      }
      const cell = detail?.conflict;
      if (reason instanceof ApiError && reason.status === 409 && typeof cell === "string" && (CELLS as string[]).includes(cell)) {
        const current = cell === "per" || cell === "scrap" ? specNumber(String(detail?.current ?? "")) : String(detail?.current ?? "");
        setFailure(rowKey, { text, conflict: { cell: cell as Cell, current } });
        return text;
      }
      setFailure(rowKey, { text });
      return text;
    }
  }

  /** Чужая правка той же ячейки: «Записать моё» — поверх неё (сервер сверит с тем, что там сейчас), «Оставить» — их. */
  function resolveConflict(assembly: KitsetAssembly, component: KitsetComponent, mine: boolean) {
    const rowKey = key(assembly, component);
    const conflict = failuresRef.current[rowKey]?.conflict;
    if (!conflict) return;
    saved.current[rowKey] = { ...savedOf(rowKey, component), [conflict.cell]: conflict.current };
    if (mine) { void save(assembly, component); return; }
    edit(assembly, component, { [conflict.cell]: conflict.current }, { mark: false });
    dirty.current[rowKey]?.delete(conflict.cell);
    setFailure(rowKey, null);
    if (dirty.current[rowKey]?.size) void save(assembly, component);
  }

  /** Выбор ГРН: пока сохранение не прошло, выбор в строке не остаётся; пустая строка — принято. */
  async function pickLot(row: SpecRow, lot: KitsetLot | null): Promise<string> {
    const before = draftOf(row.assembly, row.component).lot;
    edit(row.assembly, row.component, { lot }, { mark: false });
    const failure = await save(row.assembly, row.component, { lot: true });
    if (failure) edit(row.assembly, row.component, { lot: before }, { mark: false });
    return failure;
  }

  /** Открытая заявка на комплектацию правкой спецификации не меняется: тот же тираж ещё раз пересчитывает её. */
  async function recountOne(kit: CardStaleKit): Promise<{ note?: string; error?: string; reserve?: string }> {
    const assembly = card.assemblies.find((item) => item.index === kit.index);
    if (!assembly) return { error: "этой КБ больше нет в проекте" };
    try {
      let res;
      try {
        res = (await projectSpecApi.recountKit(card.project, assembly.index, assembly.run, version.current)).res;
      } catch (reason) {
        const detail = failureDetail(reason);
        if (!detail?.already) throw reason;  // карточка успела измениться, тираж тот же — пересчёт с её версией
        res = (await projectSpecApi.recountKit(card.project, assembly.index, String(detail.run), Number(detail.version))).res;
      }
      version.current = Math.max(version.current, res.version);
      if (res.kit_error) return { error: res.kit_error };
      setStaleKits((known) => { const { [kit.index]: _done, ...rest } = known; return rest; });
      setOldNames((known) => known.filter((item) => item.no !== kit.no));
      return {
        note: res.kit ? `Заявка ${res.kit.no} пересчитана по спецификации ${kit.index}.` : `У ${kit.index} больше нет открытой заявки на комплектацию.`,
        reserve: res.reserve_error || "",
      };
    } catch (reason) {
      return { error: message(reason, "ошибка") };
    }
  }

  /** Заявки по одной: отказ одной остальных не останавливает и называется в конце; экран закрыли — следующая не уходит. */
  async function recount(kits: CardStaleKit[]) {
    if (recounting || !kits.length) return;
    setRecounting(kits.length > 1 ? "все" : kits[0].index);
    const notes: string[] = [], refused: string[] = [], reserve = new Set<string>();
    try {
      // Нажатие уводит фокус из ячейки — её правка встаёт в очередь: пересчёт идёт после неё, по сохранённому составу.
      while (running.current) await running.current;
      for (const [place, kit] of kits.entries()) {
        if (!alive.current) return;
        if (kits.length > 1) setBulkDone(place);
        const { note, error, reserve: left } = await recountOne(kit);
        if (note) notes.push(note);
        if (error) refused.push(`Заявка ${kit.no}${kits.length > 1 ? ` (${kit.index})` : ""} не пересчитана: ${error}`);
        if (left) reserve.add(left);
      }
      if (!alive.current) return;
      if (notes.length) setNote(notes.length > 1 ? `Пересчитано ${notes.length} ${plural(notes.length, REQUESTS)} по спецификации.` : notes[0]);
      setWarning([...refused, ...(reserve.size ? [`Резерв ГРН пересчитан не полностью: ${[...reserve].join("; ")}`] : [])].join("\n"));
      await reload();
    } finally {
      setRecounting(""); setBulk(null); setBulkDone(null);
    }
  }

  const failed = Object.keys(failures).length + orphans.length;
  const lostKbs = [...new Set(Object.keys(failures).map((rowKey) => rowKey.split("\u0000")[0]))];
  const status = saving ? "сохраняю…" : failed ? `не сохранено строк: ${failed}${lostKbs.length ? ` — ${lostKbs.join(", ")}` : ""}` : autosave;
  const failureOf = (assembly: KitsetAssembly, component: KitsetComponent) => failures[key(assembly, component)];
  const failureId = (assembly: KitsetAssembly, component: KitsetComponent) => `spec-unsaved-${card.assemblies.indexOf(assembly)}-${placeOf(assembly, component)}`;
  const numberCell = (field: "per" | "scrap", label: string) => ({ assembly, component }: SpecRow) => {
    const failure = failureOf(assembly, component);
    const wrong = failure?.field === field || failure?.conflict?.cell === field;
    return <input aria-label={`${label} ${rowTitle(assembly, component)}`} inputMode="decimal" value={draftOf(assembly, component)[field]} disabled={!editable(assembly)}
      aria-invalid={wrong || undefined} aria-describedby={wrong ? failureId(assembly, component) : undefined}
      style={wrong ? { borderColor: "var(--tone-danger)" } : undefined}
      onChange={(event) => edit(assembly, component, { [field]: event.target.value })} onBlur={() => void save(assembly, component)} />;
  };
  /** Несохранённые строки КБ — над её таблицей: позиция, отказ сервера и что можно сделать: «Повторить»; при чужой
   *  правке той же ячейки — «Записать моё» или «Оставить»; неверное число правят в ячейке заново. */
  const failureList = (assembly: KitsetAssembly) => {
    const rows = assembly.components.filter((component) => failureOf(assembly, component));
    if (!rows.length) return null;
    return <div className="error-banner" role="alert">{rows.map((component) => {
      const failure = failureOf(assembly, component)!;
      const off = !editable(assembly);
      const twin = twinsOf(assembly, component.art).length > 1 ? ` (${rowTitle(assembly, component).slice(component.art.length + 2)}, «${component.name || component.art}»)` : "";
      return <div key={placeOf(assembly, component)} id={failureId(assembly, component)}>
        Не сохранено «{component.art}»{twin}: {failure.text}{failure.typed !== undefined && ` Введено: «${failure.typed}».`}{" "}
        {failure.conflict
          ? <>
            <button type="button" className="secondary small" disabled={off} onClick={() => resolveConflict(assembly, component, true)}>Записать моё</button>{" "}
            <button type="button" className="secondary small" disabled={off} onClick={() => resolveConflict(assembly, component, false)}>Оставить «{failure.conflict.current}»</button>
          </>
          : !failure.field && !failure.stale && <button type="button" className="secondary small" disabled={off} onClick={() => void save(assembly, component)}>Повторить</button>}
        {!failure.field && <>{" "}<button type="button" className="secondary small" disabled={off} onClick={() => discard(assembly, component)}>Убрать</button></>}
      </div>;
    })}</div>;
  };

  // Снятая с заказа КБ — только на чтение: ни правок строк, ни выбора ГРН.
  const editable = (assembly: KitsetAssembly) => canEdit && !assembly.excluded;
  const batchOf = (assembly: KitsetAssembly, component: KitsetComponent) => {
    const draft = draftOf(assembly, component);
    return kitBatch(draft.per, assembly.run, draft.scrap, component.unit);
  };
  /** Что держит ГРН строки: «на партию» её самой и строк артикула, которые берут тот же ГРН (`lot_from`). */
  const sharers = (assembly: KitsetAssembly, component: KitsetComponent) => {
    const place = placeOf(assembly, component);
    return assembly.components.filter((item: SpecComponent) => item === component || item.lot_from === place);
  };
  const needOf = (assembly: KitsetAssembly, component: KitsetComponent) =>
    Math.round(sharers(assembly, component).reduce((sum, item) => sum + batchOf(assembly, item), 0) * 100) / 100;
  function underLot(assembly: KitsetAssembly, component: SpecComponent) {
    const lead = component.lot_from === undefined ? component : assembly.components[component.lot_from];
    return Boolean(lead && draftOf(assembly, lead).lot);
  }
  const lotText = (assembly: KitsetAssembly, component: SpecComponent) => component.lot_from !== undefined ? "общий с первой строкой"
    : draftOf(assembly, component).lot?.grn !== component.lot?.grn ? draftOf(assembly, component).lot?.grn ?? ""  // выбран только что: о резерве скажет карточка
    : lotLabel(draftOf(assembly, component).lot, component.reserve, needOf(assembly, component), component.unit, component.lot_note);
  /** В ячейке — коротко (полностью в подсказке): «60 из 60 шт», «свободного нет». */
  const lotShort = (assembly: KitsetAssembly, component: SpecComponent) => {
    const { lot } = draftOf(assembly, component);
    if (!lot?.grn || lot.grn !== component.lot?.grn) return "";
    if (component.reserve?.grn === lot.grn) return `${formatNumber(heldBy(component.reserve))} из ${formatQty(needOf(assembly, component), component.unit)}`;
    return component.lot_note?.short ?? "";
  };
  const tight = width === "narrow";

  const specColumns: DataColumn<SpecRow>[] = [
    { key: "art", title: "Артикул КД", width: width === "huge" ? 200 : width === "wide" ? 160 : 140, wrap: true, value: ({ component }) => component.art },
    { key: "type", title: "Тип", width: 104, filter: true, hidden: tight || width === "phone", export: true, value: ({ component }) => component.type },
    { key: "name", title: "Наименование", value: ({ assembly, component }) => draftOf(assembly, component).name,
      render: ({ assembly, component }) => {
        const draft = draftOf(assembly, component);
        // One wrapper: in a phone card the cell is a flex row, the note has to stay under the input.
        return <div className="ps-name">
          <NameInput aria-label={`Наименование ${rowTitle(assembly, component)}`} lines={width === "phone" ? 6 : 2} title={draft.name || undefined} value={draft.name} disabled={!editable(assembly)} onChange={(name) => edit(assembly, component, { name })} onBlur={() => void save(assembly, component)} />
          {/* The server decides what a mark is: a changed name or a picked ГРН drops the note until the card is re-read. */}
          {component.printer_mark && !draft.lot && draft.name === component.name
            && <div className="cell-wrap muted">расходник маркиратора — в набор не идёт</div>}
        </div>;
      } },
    { key: "link", title: "Ссылка", width: width === "huge" ? 300 : width === "wide" ? 160 : 64, value: ({ assembly, component }) => draftOf(assembly, component).link, render: ({ assembly, component }) => {
      const link = draftOf(assembly, component).link;
      if (tight) return <LinkCell link={link} title={rowTitle(assembly, component)} disabled={!editable(assembly)} onChange={(next) => edit(assembly, component, { link: next })} onDone={() => void save(assembly, component)} />;
      return <div className="kit-link">
        <input aria-label={`Ссылка ${rowTitle(assembly, component)}`} value={link} title={link || undefined} placeholder="—" disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { link: event.target.value })} onBlur={() => void save(assembly, component)} />
        {/^https?:\/\//i.test(link) && <a href={link} target="_blank" rel="noopener" title="Открыть" aria-label={`Открыть ссылку ${rowTitle(assembly, component)}`}>↗</a>}
      </div>;
    } },
    { key: "per", title: "На 1 шт", width: tight ? 68 : 80, numeric: true, value: ({ assembly, component }) => draftOf(assembly, component).per,
      render: numberCell("per", "На 1 шт") },
    // Запас на брак сейчас не добавляется («выдаём вровень»): колонка ни на что не влияет — в «Колонках» и в Excel.
    { key: "scrap", title: "% брака", width: 76, numeric: true, hidden: !KIT_SCRAP_APPLIED, export: true, hint: KIT_SCRAP_APPLIED ? undefined : "Пока не добавляется к «На партию»: выдаём вровень, нехватку довыдают",
      value: ({ assembly, component }) => draftOf(assembly, component).scrap, render: numberCell("scrap", "% брака") },
    { key: "batch", title: "На партию", width: tight ? 88 : 92, numeric: true, value: ({ assembly, component }) => batchOf(assembly, component),
      render: ({ assembly, component }) => formatQty(batchOf(assembly, component), component.unit) },
    { key: "unit", title: "Ед.", width: 48, hidden: true, export: true, value: ({ component }) => component.unit },
    { key: "lot", title: "ГРН · в резерве", width: width === "huge" ? 320 : width === "wide" ? 256 : 224, value: ({ assembly, component }) => lotText(assembly, component),
      render: ({ assembly, component }: { assembly: KitsetAssembly; component: SpecComponent }) => {
        const text = lotText(assembly, component);
        const twins = twinsOf(assembly, component.art);
        if (twins[0] !== component) {
          return <span className="ps-lot-shared">{text || noLotReason(component, twins[0])}</span>;
        }
        const reserved = component.reserve && draftOf(assembly, component).lot?.grn === component.reserve.grn ? toQuantity(heldBy(component.reserve)) : null;
        const { lot } = draftOf(assembly, component);
        const held = lotShort(assembly, component);
        return <button type="button" className={(reserved !== null && reserved < needOf(assembly, component)) || component.lot_note?.short === "свободного нет" ? "secondary small ps-lot is-short" : "secondary small ps-lot"}
          title={text || undefined} disabled={!editable(assembly)} aria-label={`${text || "выбрать со склада"}${twins.length > 1 ? ` — ${component.art}, на ${twins.length} строки` : ""}`} onClick={() => setPicking({ assembly, component })}>
          {lot?.grn ? <><span>{lot.grn}{lot.package ? ` / ${lot.package}` : ""}</span>{held && <> <span className="ps-held">· {held}</span></>}</> : "выбрать со склада"}
        </button>;
      } },
  ];
  const kits = Object.values(staleKits);
  const recountable = kits.filter(canRecount);
  const made = (card as KitsetCard & { kit_made?: MadeKit[] }).kit_made ?? [];
  // Заявку, о наименованиях которой уже говорит карточка (полка выдачи, выдана частично, довыдача — `kit_names`; открытая —
  // рядом с «Пересчитать»), ответ сохранения второй раз не называет.
  const kept = (card as KitsetCard & { kit_names?: KitRequestNames[] }).kit_names ?? [];
  const told = new Set([...kept.map((item) => item.no), ...kits.filter((kit) => kit.other_names?.length).map((kit) => kit.no)]);
  const named = [...kept, ...byRequest(oldNames).filter((item) => !told.has(item.no))];
  const about = (index: string, assembly: KitsetAssembly) => kbNumber(index) === kbNumber(assembly.index);
  // О заявке говорит её КБ; КБ, которой в карточке нет, — на любой.
  const namedHere = named.filter((item) => !current || about(item.index, current) || !card.assemblies.some((assembly) => about(item.index, assembly)));
  const jumps = card.assemblies.filter((assembly) => kits.some((kit) => kit.index === assembly.index) || named.some((item) => about(item.index, assembly)));
  const marks = (assembly: KitsetAssembly) => ({
    stale: jumps.includes(assembly),
    unsaved: Object.keys(failures).filter((rowKey) => rowKey.startsWith(`${assembly.index}\u0000`)).length,
  });
  const many = card.assemblies.length > 1;
  const elsewhere = jumps.length > 1 || (jumps.length === 1 && jumps[0] !== current);

  return <div className="kit-pane ps">
    {!canEdit && <p className="page-sub">Раздел открыт на просмотр — править и отправлять нельзя.</p>}
    {orphans.length > 0 && <div className="error-banner" role="alert">{orphans.map((entry) => <div key={`${entry.index}-${entry.art}-${entry.pos}`}>
      Не сохранено «{entry.art}» ({entry.index}): {EARLIER}{entry.text} Строки КБ с тех пор изменились — обновите страницу и внесите правку заново.{" "}
      <button type="button" className="secondary small" onClick={() => dropOrphan(entry)}>Убрать</button>
    </div>)}</div>}
    {elsewhere && <div className="ps-strip">
      <b>{jumps.length > 1 ? `Заявки ${jumps.length} КБ отличаются от спецификации` : "Заявка другой КБ отличается от спецификации"}</b>
      <span className="ps-jumps">{jumps.map((assembly) => <button key={assembly.index} type="button" className="link-button" onClick={() => pickKb(idOf(assembly))}>{assembly.index}</button>)}</span>
      {canEdit && recountable.length > 1 && <button type="button" className="secondary small" disabled={Boolean(recounting)} onClick={() => setBulk(recountable)}>
        Пересчитать {recountable.length} {plural(recountable.length, ["заявку", "заявки", "заявок"])}…
      </button>}
    </div>}
    <MadeKits kits={made.filter((kit) => kit.only_marks)} />
    {bulk && <RecountWindow project={card.project} kits={bulk} done={bulkDone} close={() => setBulk(null)} run={() => void recount(bulk)} />}
    {picking && <LotPicker project={card.project} component={picking.component} batch={needOf(picking.assembly, picking.component)}
      parts={sharers(picking.assembly, picking.component).map((item) => ({ name: draftOf(picking.assembly, item).name || item.art, batch: batchOf(picking.assembly, item) }))}
      current={draftOf(picking.assembly, picking.component).lot}
      close={() => setPicking(null)}
      pick={async (lot) => {
        const failure = await pickLot(picking, lot);
        if (!failure) setPicking(null);
        return failure;
      }} />}
    {current && <div className={many ? "ps-body" : "ps-body is-single"}>
      {many && <KbRail assemblies={card.assemblies} current={idOf(current)} marks={marks} pick={pickKb} />}
      <div className={current.excluded ? "ps-main kb-off" : "ps-main"}>
        {many && <KbPick assemblies={card.assemblies} current={idOf(current)} marks={marks} pick={pickKb} />}
        <div className="ps-head">
          <h2>{current.excluded ? <><span className="kb-off-name">{current.index} · {current.name}</span> <ExcludedMark index={current.index} excluded={current.excluded} /></>
            : [current.index, current.name].filter(Boolean).join(" · ")}</h2>
          <span className="muted">кол-во {formatNumber(current.run)} · {countLabel(current.components.length, ["позиция", "позиции", "позиций"])}</span>
          {canEdit && (!current.excluded || saving || failed > 0) && <span className={failed ? "ps-status tone-danger" : "ps-status muted"} role="status">{status}</span>}
          {canEdit && !saving && !failed && lotsToCheck.length > 0 && <span className="ps-status tone-warn" role="status">под ГРН {shortList(lotsToCheck)} — проверьте, что партия та</span>}
        </div>
        {current.excluded && <p className="kb-off-note">Снята с заказа: {exclusionText(current.excluded)}. На комплектацию не отправляется, строки только для просмотра.</p>}
        {kits.filter((kit) => kit.index === current.index).map((kit) => <div key={kit.no} className="ps-stale" role="status">
          <span>Заявка {kit.no} ({kit.status})<StaleReason kit={kit} />
            {!kit.resizable && " Комплект уже на выдаче или выдан — недостающее оформите «Довыдачей» в «Комплектации»."}</span>
          {canEdit && canRecount(kit) && <button type="button" className="secondary small" disabled={Boolean(recounting)} aria-label={`Пересчитать заявку ${kit.no}`} onClick={() => void recount([kit])}>
            {recounting === kit.index ? "Пересчитываю…" : "Пересчитать заявку"}
          </button>}
        </div>)}
        {namedHere.map((item) => <div key={`${item.no}-${item.reason}`} className="ps-stale" role="status"><span>
          {item.unclear
            ? <>Наименование в заявке {item.no} ({item.status}) по {item.index} не обновлено: {item.reason}.</>
            : <>{item.kind === "extra" ? "Довыдача" : "Заявка на комплектацию"} {item.no} ({item.status}) по {item.index} осталась с прежним наименованием {shortNames(item.positions)}: {item.reason}.</>}
        </span></div>)}
        {failureList(current)}
        <DataTable
          key={idOf(current)}
          rows={current.components.map((component) => ({ assembly: current, component }))}
          columns={specColumns}
          rowKey={({ component }) => key(current, component)}
          rowClassName={({ component }) => failureOf(current, component) ? "tone-danger" : ""}
          storageKey="project-spec"
          label={`Спецификация ${current.index}`}
          exportName={`Спецификация ${card.project} ${current.index}`}
          searchPlaceholder="Поиск: артикул КД, наименование"
          emptyText="В сборке нет позиций."
        />
        {canEdit && !current.excluded && <p className="ps-quiet">ГРН резервируется сразу при выборе; без ГРН позиция ждёт поставки.</p>}
      </div>
    </div>}
    <MadeKits kits={made.filter((kit) => !kit.only_marks)} />
  </div>;
}

const toQuantity = (value: string) => Number(String(value).replace(",", ".")) || 0;

export function LotPicker({ project, component, batch, parts = [], current, close, pick }: {
  project: string; component: KitsetComponent; batch: number;
  /** Строки артикула, которые возьмут этот ГРН (одна — не называется). */
  parts?: Array<{ name: string; batch: number }>; current: KitsetLot | null; close: () => void; pick: (lot: KitsetLot | null) => Promise<string>;
}) {
  // Склад ищет по всем словам сразу: партия, принятая под другим названием, находится по артикулу — начинаем с него.
  const first = component.art || component.name;
  const [query, setQuery] = useState(first);
  const [unbinding, setUnbinding] = useState(false);
  const [pickError, setError] = useState("");
  const [stamp, setStamp] = useState(0);
  const [busy, setBusy] = useState(false);
  const search = useRef<HTMLInputElement>(null);
  // Окно само берёт фокус при открытии (PageWindow) — после него фокус на поиск, чтобы можно было сразу печатать.
  useEffect(() => { const timer = window.setTimeout(() => search.current?.focus(), 0); return () => window.clearTimeout(timer); }, []);
  // Only the answer to the current query/project is shown; «Выбрать» waits while the list belongs to an older one.
  const found = useLatestSearch(async () => {
    const lots = (await kitsetsApi.lots(query, project)).lots;
    // По артикулу пусто, а название есть — один раз ищем по названию и говорим об этом.
    if (!lots.length && query === first && component.art && component.name && component.name !== component.art) {
      const byName = (await kitsetsApi.lots(component.name, project)).lots;
      return { lots: byName, note: byName.length ? `по артикулу ${component.art} не найдено — показано по названию` : "" };
    }
    return { lots, note: "" };
  }, [query, project, stamp], { fallback: "Склад не ответил" });
  const lots = found.data?.lots ?? null;
  const note = found.data?.note ?? "";
  const error = pickError || found.error;
  /* Отказ сохранения (партия изменилась): окно остаётся, текст отказа сверху, список ГРН перечитывается. */
  async function choose(lot: KitsetLot | null) {
    if (busy) return;
    setBusy(true); setError("");
    const failure = await pick(lot);
    if (failure) { setError(failure); setUnbinding(false); setStamp((value) => value + 1); setBusy(false); }
  }
  const names = [...new Set(parts.map((part) => part.name.trim()))];
  const unbind = current ? <button type="button" className="danger" disabled={busy} onClick={() => setUnbinding(true)}>Снять привязку</button> : undefined;
  return <ProjectWindow title={`ГРН для «${component.name || component.art}»`} label="Выбор ГРН" size="table" busy={busy} close={close}
    onSubmit={() => undefined} danger={unbind}
    confirming={unbinding ? { text: "ГРН перестанет быть зарезервирован под позицию.", verb: "Снять привязку", run: () => void choose(null), back: () => setUnbinding(false) } : null}>
    <p className="page-sub">Нужно на партию: {formatQty(batch, component.unit)}{parts.length > 1 && ` — на ${countLabel(parts.length, ["строку", "строки", "строк"])} этого артикула (${parts.map((part) => formatQty(part.batch, component.unit)).join(" + ")})`}. Выбранный ГРН резервируется сразу при выборе.</p>
    {names.length > 1 && <div className="warning-inline">Строки названы по-разному: {shortNames(names)}. Партия пойдёт на все — если это разные детали, исправьте артикул в расчёте.</div>}
    <input aria-label="Поиск по складу" autoFocus ref={search} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="наименование, артикул, ГРН" />
    {error && <div className="error-banner" role="alert">{error}</div>}
    {note && !found.loading && <p className="muted" role="status">{note}</p>}
    <div className="table-wrap"><table className="lot-table">
      <thead><tr><th>Склад</th><th>ГРН</th><th>Пакет</th><th>Наименование</th><th>Место</th><th>Доступно</th><th /></tr></thead>
      <tbody>{(lots || []).map((lot) => <tr key={lot.lot_id} className={current?.grn === lot.grn && (current?.package || "") === lot.package ? "selected" : ""}>
        <td className="lot-wh">{lot.warehouse}</td><td className="lot-grn">{lot.grn}</td><td className="lot-pkg">{lot.package}</td><td className="lot-name">{lot.name}</td><td className="lot-loc">{lot.storage_location}</td>
        <td className="num lot-avail">{formatQty(lot.available, lot.unit)}{lot.reserved && <div className="muted">из них резерв проекта {formatQty(lot.reserved, lot.unit)}</div>}</td>
        <td className="lot-act"><button type="button" className="secondary small" disabled={busy || found.loading} onClick={() => void choose({ lot_id: lot.lot_id, warehouse: lot.warehouse, grn: lot.grn, package: lot.package, version: lot.version })}>Выбрать</button></td>
      </tr>)}</tbody>
    </table></div>
    {found.loading && <div className="empty" role="status">Ищу…</div>}
    {lots && !found.loading && !lots.length && <div className="empty">Ничего не нашлось — сократите запрос или ищите по артикулу.</div>}
  </ProjectWindow>;
}

/* «Отправить на комплектацию» уходит по одной заявке на КБ; КБ с живой заявкой (не «Отменена») второй раз не уходит
   (прод 180К.11, 10.10.2026: двойное нажатие задвоило КБ1 и её резерв) — окно показывает их с номером заявки.
   Окно по стандарту 09.12.2026 (Esc, ×, строка действий внизу); срок по умолчанию — дедлайн проекта, если он ещё впереди
   (PJ-SPEC PRJ-16), раньше сегодняшнего не ставится. Открывается главной кнопкой карточки и со вкладки «Спецификация». */
export function IssueKitWindow({ project, deadline: projectDeadline, close, done }: {
  project: string; deadline?: string | null; close: () => void; done: (text: string, reserveError: string) => void;
}) {
  const today = shopToday();
  const [deadline, setDeadline] = useState(projectDeadline && projectDeadline >= today ? projectDeadline : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [kbs, setKbs] = useState<KitsetIssueAssembly[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [ticked, setTicked] = useState<string[]>([]);
  // Закрытый проект («Отменён»): предупредить и переспросить, не запрещать. Нет поля — ответ прежней версии сервера.
  const [closed, setClosed] = useState("");
  const [asking, setAsking] = useState(false);
  useEffect(() => {
    let live = true;
    kitsetsApi.issueState(project)
      .then((result) => {
        if (!live) return;
        if (!Array.isArray(result.assemblies)) { setLoadFailed(true); return; }
        setKbs(result.assemblies);
        setClosed((result as { closed?: string }).closed ?? "");
        // Молча ничего не отмечается (прод 663К.3, 09.12.2026) — кроме единственной КБ, которую вообще можно отправить.
        const sendable = result.assemblies.filter((item) => !item.request && item.has_items && !item.nothing_to_pick);
        if (sendable.length === 1) setTicked([sendable[0].index]);
      })
      .catch(() => { if (live) setLoadFailed(true); });
    return () => { live = false; };
  }, [project]);
  const sent = (kbs ?? []).filter((item) => item.request);
  const toSend = (kbs ?? []).filter((item) => !item.request && item.has_items && !item.nothing_to_pick);
  const nothingLeft = kbs !== null && !toSend.length;
  const chosen = toSend.filter((item) => ticked.includes(item.index)).map((item) => item.index);
  function toggle(index: string) {
    setTicked((current) => current.includes(index) ? current.filter((item) => item !== index) : [...current, index]);
    setError("");
  }
  async function submit(sure = false) {
    if (busy || !chosen.length) return;
    if (!deadline) { setError("Укажите дедлайн."); return; }
    if (deadline < today) { setError("Дедлайн уже прошёл — выберите сегодня или позже."); return; }
    if (closed && !sure) { setAsking(true); return; }
    setAsking(false); setBusy(true); setError("");
    try {
      const result = await kitsetsApi.issue(project, deadline, chosen);
      const numbers = result.created.map((item) => `${item.index} — ${item.no}${item.shortfall.length ? " (недобор)" : ""}`).join(", ");
      done(`${result.message} ${numbers}`.trim(), result.reserve_error || "");
    } catch (reason) {
      setError(message(reason, "Заявки не созданы"));
      // Часть заявок могла уже уйти до отказа (КБ сняли с заказа посреди отправки): список перечитывается.
      kitsetsApi.issueState(project).then((result) => {
        if (!Array.isArray(result.assemblies)) return;
        setKbs(result.assemblies);
        // Отметки остаются, кроме КБ, которые после перечитывания уже нельзя отправить (заявка создана, КБ снята).
        const open = result.assemblies.filter((item) => !item.request && item.has_items && !item.nothing_to_pick).map((item) => item.index);
        setTicked((current) => current.filter((index) => open.includes(index)));
      }).catch(() => undefined);
    }
    finally { setBusy(false); }
  }
  const label = !chosen.length ? "Отправить" : chosen.length > 3 ? `Отправить: ${chosen.length} КБ` : `Отправить: ${chosen.join(", ")}`;
  const hint = chosen.length ? undefined
    : loadFailed ? "список КБ не загрузился — закройте окно и откройте снова"
    : kbs === null ? "загружаю список КБ"
    : nothingLeft ? "отправлять нечего" : "отметьте КБ";
  return <ProjectWindow title={`Отправить на комплектацию · ${project}`} label="Отправить на комплектацию" size="m" busy={busy} close={close}
    onSubmit={() => void submit()} primary={{ label: busy ? "Отправляю…" : label, disabled: !chosen.length, hint }}
    confirming={asking ? { text: `Проект «${closed}». Отправить ${chosen.length > 3 ? `${chosen.length} КБ` : chosen.join(", ")} на комплектацию всё равно?`, verb: "Отправить всё равно", run: () => void submit(true), back: () => setAsking(false) } : null}>
    {closed && <div className="warning-inline">Проект «{closed}»: заявка всё равно встанет на доску комплектации и займёт резерв на складе.</div>}
    <p className="page-sub">По заявке на каждую отмеченную КБ. Позиции с ГРН встают в резерв, остальные ждут поставки.</p>
    {kbs === null && !loadFailed && <div className="empty" role="status">Загрузка…</div>}
    {loadFailed && <div className="error-banner" role="alert">Нет списка КБ проекта — окно не может показать, что уйдёт.</div>}
    {kbs && kbs.length > 0 && <ul className="issue-kbs" aria-label="КБ проекта">
      {toSend.length > 1 && <li className="ps-all">
        <input id="issue-all" type="checkbox" checked={chosen.length === toSend.length} ref={(box) => { if (box) box.indeterminate = chosen.length > 0 && chosen.length < toSend.length; }}
          onChange={() => { setTicked(chosen.length === toSend.length ? [] : toSend.map((item) => item.index)); setError(""); }} />
        <label htmlFor="issue-all">{toSend.length === kbs.length ? "Все" : "Все неотправленные"}: {toSend.length} КБ</label>
      </li>}
      {kbs.map((item) => {
        const sendable = !item.request && item.has_items && !item.nothing_to_pick;
        const run = item.run ? ` · тираж ${item.run}` : "";
        return <li key={item.index} className={sendable ? undefined : "muted"}>
          {sendable
            ? <input type="checkbox" aria-label={`Отправить ${item.index}`} checked={ticked.includes(item.index)} onChange={() => toggle(item.index)} />
            : <span aria-hidden="true" />}
          <strong>{item.index}</strong> <span>{item.name}{run}</span>
          <span className={sendable ? "issue-kb-state tone-warn" : "issue-kb-state"}>
            {item.request ? `уже отправлена: ${item.request.no} · ${item.request.status}` : item.nothing_to_pick ? item.nothing_to_pick : item.has_items ? "не отправлена" : "нет состава — отправить нельзя"}
          </span>
        </li>;
      })}
    </ul>}
    {nothingLeft
      ? sent.length > 0 && <div className="warning-inline">Все КБ уже отправлены: {sent.map((item) => `${item.index} (${item.request!.no})`).join(", ")}. Чтобы отправить КБ заново, отмените её заявку в «Комплектации».</div>
      : <label>Дедлайн<input type="date" min={today} value={deadline} onChange={(event) => { setDeadline(event.target.value); setError(""); }} /></label>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}
