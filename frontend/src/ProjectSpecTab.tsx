import { useEffect, useRef, useState } from "react";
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
import { plural } from "./format";
import { useLatestSearch } from "./useLatestSearch";
import { message } from "./projectsShared";
import { ProjectWindow } from "./ProjectWindow";
import { formatServerClock, shopNow, shopToday } from "./serverTime";
import { projectSpecApi, specSaves, type KitRequestNames, type StaleKitRequest } from "./projectSpecApi";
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

/** Ячейка «ГРН склада»: выбранный ГРН и сколько из «на партию» уже в резерве под КБ. Выбран ГРН, а резерва нет
 *  (единицы партии и позиции не сходятся) — «резерв при комплектации». ГРН не выбран — пусто. */
export function lotLabel(lot: KitsetLot | null, reserve: KitsetReserve | null | undefined, batch: number) {
  if (!lot?.grn) return "";
  const grn = `${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`;
  return reserve && reserve.grn === lot.grn
    ? `${grn} · резерв ${reserve.quantity} из ${batch}`
    : `${grn} · резерв при комплектации`;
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
type RowFailure = { text: string; field?: "per" | "scrap"; conflict?: { cell: Cell; current: string }; stale?: boolean };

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

/** Карточка называет и заявки, где ждут строки маркировки: `marks` — сколько их, `old_quantities` — старые ли ещё и
 *  другие количества, `only_marks` — кроме них в заявке ничего нет (пересчёт её опустошил бы, сервер откажет). Ключей
 *  нет — причина одна, старое количество. */
type CardStaleKit = StaleKitRequest & { marks?: number; other_names?: string[]; old_quantities?: boolean; only_marks?: boolean };

const NAMES_SHOWN = 5;
function shortList(items: string[]): string {
  const rest = items.length - NAMES_SHOWN;
  return items.slice(0, NAMES_SHOWN).join(", ") + (rest > 0 ? ` и ещё ${rest}` : "");
}
const shortNames = (names: string[]) => shortList(names.map((name) => `«${name}»`));

function staleReason(kit: CardStaleKit): string {
  if (kit.only_marks) return ": в наборе только маркировка — расходник маркиратора, набирать нечего. Отмените заявку в «Комплектации».";
  const marks = kit.marks
    ? `в наборе ${kit.marks} ${plural(kit.marks, ["строка", "строки", "строк"])} маркировки — расходник маркиратора, пересчёт уберёт ${plural(kit.marks, ["её", "их", "их"])}.` : "";
  const names = kit.other_names?.length
    ? `${kit.other_names.length} поз. ${plural(kit.other_names.length, ["названа", "названы", "названы"])} не как в спецификации (${shortNames(kit.other_names)}). «Пересчитать» заменит ожидающие; позиции под ГРН сначала освободите в «Комплектации».` : "";
  const other = [names, marks].filter(Boolean).join(" Ещё ");
  if (other && !kit.old_quantities) return `: ${other}`;
  return ` осталась со старым количеством — правка количества в спецификации её не меняет.${other ? ` Ещё ${other}` : ""}`;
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
  const [autosave, setAutosave] = useState("правки сохраняются сами");
  const [picking, setPicking] = useState<{ assembly: KitsetAssembly; component: KitsetComponent } | null>(null);
  const [issuing, setIssuing] = useState(false);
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
  useEffect(() => () => {
    for (const [rowKey, cells] of Object.entries(dirty.current)) {
      const row = rows.current[rowKey];
      if (cells.size && row && !failuresRef.current[rowKey]) void save(row.assembly, row.component);
    }
  }, []);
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
      else if (cells.includes("name")) void reload();  // по названию сервер решает, марка ли это маркировки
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
        setFailure(rowKey, { text, field });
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
  async function recount(kit: StaleKitRequest) {
    const assembly = card.assemblies.find((item) => item.index === kit.index);
    if (!assembly || recounting) return;
    setRecounting(kit.index);
    try {
      // Нажатие уводит фокус из ячейки — её правка встаёт в очередь: пересчёт идёт после неё, по сохранённому составу.
      while (running.current) await running.current;
      let res;
      try {
        res = (await projectSpecApi.recountKit(card.project, assembly.index, assembly.run, version.current)).res;
      } catch (reason) {
        const detail = failureDetail(reason);
        if (!detail?.already) throw reason;  // карточка успела измениться, тираж тот же — пересчёт с её версией
        res = (await projectSpecApi.recountKit(card.project, assembly.index, String(detail.run), Number(detail.version))).res;
      }
      version.current = Math.max(version.current, res.version);
      if (res.kit_error) {
        setWarning(`Заявка ${kit.no} не пересчитана: ${res.kit_error}`);
      } else {
        setStaleKits((current) => { const { [kit.index]: _done, ...rest } = current; return rest; });
        setOldNames((current) => current.filter((item) => item.no !== kit.no));
        setNote(res.kit ? `Заявка ${res.kit.no} пересчитана по спецификации ${kit.index}.` : `У ${kit.index} больше нет открытой заявки на комплектацию.`);
        setWarning(res.reserve_error ? `Резерв ГРН пересчитан не полностью: ${res.reserve_error}` : "");
      }
      await reload();
    } catch (reason) {
      setWarning(`Заявка ${kit.no} не пересчитана: ${message(reason, "ошибка")}`);
    } finally {
      setRecounting("");
    }
  }

  const failed = Object.keys(failures).length + orphans.length;
  const status = saving ? "сохраняю…" : failed ? `не сохранено строк: ${failed} — см. над таблицей` : autosave;
  const failureOf = (assembly: KitsetAssembly, component: KitsetComponent) => failures[key(assembly, component)];
  const failureId = (assembly: KitsetAssembly, component: KitsetComponent) => `spec-unsaved-${assembly.index}-${component.art}`;
  const numberCell = (field: "per" | "scrap", label: string) => ({ assembly, component }: SpecRow) => {
    const failure = failureOf(assembly, component);
    const wrong = failure?.field === field || failure?.conflict?.cell === field;
    return <input aria-label={`${label} ${component.art}`} inputMode="decimal" value={draftOf(assembly, component)[field]} disabled={!editable(assembly)}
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
      return <div key={component.art} id={failureId(assembly, component)}>
        Не сохранено «{component.art}»: {failure.text}{" "}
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
  const specRows: SpecRow[] = card.assemblies.flatMap((assembly) => assembly.components.map((component) => ({ assembly, component })));
  const specColumns: DataColumn<SpecRow>[] = [
    { key: "art", title: "Артикул КД", width: 170, wrap: true, value: ({ component }) => component.art },
    { key: "type", title: "Тип", width: 90, filter: true, value: ({ component }) => component.type },
    { key: "name", title: "Наименование", value: ({ assembly, component }) => draftOf(assembly, component).name,
      render: ({ assembly, component }) => {
        const draft = draftOf(assembly, component);
        // One wrapper: in a phone card the cell is a flex row, the note has to stay under the input.
        return <div style={{ flex: 1, minWidth: 0 }}>
          <input aria-label={`Наименование ${component.art}`} value={draft.name} disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { name: event.target.value })} onBlur={() => void save(assembly, component)} />
          {/* The server decides what a mark is: a changed name or a picked ГРН drops the note until the card is re-read. */}
          {component.printer_mark && !draft.lot && draft.name === component.name
            && <div className="cell-wrap muted">расходник маркиратора — в набор не идёт</div>}
        </div>;
      } },
    { key: "link", title: "Ссылка", width: 180, value: ({ assembly, component }) => draftOf(assembly, component).link, render: ({ assembly, component }) => {
      const link = draftOf(assembly, component).link;
      return <div className="kit-link">
        <input aria-label={`Ссылка ${component.art}`} value={link} placeholder="—" disabled={!editable(assembly)} onChange={(event) => edit(assembly, component, { link: event.target.value })} onBlur={() => void save(assembly, component)} />
        {/^https?:\/\//i.test(link) && <a href={link} target="_blank" rel="noopener" title="Открыть">↗</a>}
      </div>;
    } },
    { key: "per", title: "На 1 шт", width: 72, numeric: true, value: ({ assembly, component }) => draftOf(assembly, component).per,
      render: numberCell("per", "На 1 шт") },
    { key: "scrap", title: "% брака", width: 72, numeric: true, value: ({ assembly, component }) => draftOf(assembly, component).scrap,
      render: numberCell("scrap", "% брака") },
    { key: "batch", title: "На партию", width: 84, numeric: true, value: ({ assembly, component }) => {
      const draft = draftOf(assembly, component);
      return kitBatch(draft.per, assembly.run, draft.scrap, component.unit);
    } },
    { key: "unit", title: "Ед.", width: 44, value: ({ component }) => component.unit },
    { key: "lot", title: "ГРН склада", width: 300, value: ({ assembly, component }) => lotLabel(
      draftOf(assembly, component).lot, component.reserve, kitBatch(draftOf(assembly, component).per, assembly.run, draftOf(assembly, component).scrap, component.unit),
    ), render: ({ assembly, component }) => {
      const draft = draftOf(assembly, component);
      const text = lotLabel(draft.lot, component.reserve, kitBatch(draft.per, assembly.run, draft.scrap, component.unit));
      return <button className="secondary small" disabled={!editable(assembly)} onClick={() => setPicking({ assembly, component })}>
        {text || "выбрать со склада"}
      </button>;
    } },
  ];
  const kits = Object.values(staleKits);
  // Заявку, о наименованиях которой уже говорит карточка (полка выдачи, выдана частично, довыдача — `kit_names`; открытая —
  // рядом с «Пересчитать»), ответ сохранения второй раз не называет.
  const kept = (card as KitsetCard & { kit_names?: KitRequestNames[] }).kit_names ?? [];
  const told = new Set([...kept.map((item) => item.no), ...kits.filter((kit) => kit.other_names?.length).map((kit) => kit.no)]);
  const named = [...kept, ...byRequest(oldNames).filter((item) => !told.has(item.no))];

  return <div className="kit-pane">
    <p className="page-sub">«ГРН склада» резервируется сразу при выборе; без ГРН позиция ждёт поставки. Правки сохраняются сами.{KIT_SCRAP_APPLIED ? "" : " Выдаём вровень: «% брака» пока не добавляется к «На партию», нехватку довыдают."}</p>
    {canEdit
      ? <div className="page-actions"><button className="secondary" onClick={() => setIssuing(true)}>Отправить на комплектацию…</button><span className={failed ? "kit-autosave tone-danger" : "muted kit-autosave"} role="status">{status}</span>
        {!saving && !failed && lotsToCheck.length > 0 && <span className="tone-warn kit-autosave" role="status">под ГРН {shortList(lotsToCheck)} — проверьте, что партия та</span>}</div>
      : <p className="page-sub">Раздел открыт на просмотр — править и отправлять нельзя.</p>}
    {orphans.length > 0 && <div className="error-banner" role="alert">{orphans.map((entry) => <div key={`${entry.index}-${entry.art}-${entry.pos}`}>
      Не сохранено «{entry.art}» ({entry.index}): {EARLIER}{entry.text} Строки КБ с тех пор изменились — обновите страницу и внесите правку заново.{" "}
      <button type="button" className="secondary small" onClick={() => dropOrphan(entry)}>Убрать</button>
    </div>)}</div>}
    {kits.map((kit) => <div key={kit.index} className="warning-inline" role="status">
      Заявка на комплектацию {kit.no} ({kit.status}) по {kit.index}{staleReason(kit)}{" "}
      {kit.only_marks ? null : kit.resizable
        ? <button type="button" className="secondary small" disabled={Boolean(recounting)} onClick={() => void recount(kit)}>
          {recounting === kit.index ? "Пересчитываю…" : `Пересчитать заявку ${kit.no}`}
        </button>
        : "Комплект уже на выдаче или выдан — недостающее оформите «Довыдачей» в «Комплектации»."}
    </div>)}
    {named.map((item) => <div key={`${item.no}-${item.reason}`} className="warning-inline" role="status">
      {item.unclear
        ? <>Наименование в заявке {item.no} ({item.status}) по {item.index} не обновлено: {item.reason}.</>
        : <>{item.kind === "extra" ? "Довыдача" : "Заявка на комплектацию"} {item.no} ({item.status}) по {item.index} осталась с прежним наименованием {shortNames(item.positions)}: {item.reason}.</>}
    </div>)}
    {issuing && <IssueKitWindow project={card.project} deadline={card.deadline} close={() => setIssuing(false)} done={(text, reserveError) => {
      setIssuing(false); setNote(text);
      setWarning(reserveError ? `Резерв ГРН пересчитан не полностью: ${reserveError}` : "");
      void reload();
    }} />}
    {picking && <LotPicker project={card.project} component={picking.component} batch={kitBatch(draftOf(picking.assembly, picking.component).per, picking.assembly.run, draftOf(picking.assembly, picking.component).scrap, picking.component.unit)}
      current={draftOf(picking.assembly, picking.component).lot}
      close={() => setPicking(null)}
      pick={async (lot) => {
        const failure = await pickLot(picking, lot);
        if (!failure) setPicking(null);
        return failure;
      }} />}
    {card.assemblies.map((assembly) => <div key={assembly.index} className={assembly.excluded ? "kit-spec kb-off" : "kit-spec"}>
      {assembly.excluded
        ? <>
          <p><strong className="kb-off-name">{assembly.index}</strong> <span className="kb-off-name">{assembly.name}</span> <span className="muted">кол-во {assembly.run}</span> <ExcludedMark index={assembly.index} excluded={assembly.excluded} /></p>
          <p className="kb-off-note">Снята с заказа: {exclusionText(assembly.excluded)}. На комплектацию не отправляется, строки только для просмотра.</p>
        </>
        : <p><strong>{assembly.index}</strong> {assembly.name} <span className="muted">кол-во {assembly.run}</span></p>}
      {failureList(assembly)}
      <DataTable
        rows={specRows.filter((row) => row.assembly.index === assembly.index)}
        columns={specColumns}
        rowKey={({ component }) => key(assembly, component)}
        rowClassName={({ component }) => failureOf(assembly, component) ? "tone-danger" : ""}
        storageKey="kit-spec"
        label={`Спецификация ${assembly.index}`}
        exportName={`Спецификация ${card.project} ${assembly.index}`}
        emptyText="В сборке нет позиций."
      />
    </div>)}
  </div>;
}

export function LotPicker({ project, component, batch, current, close, pick }: {
  project: string; component: KitsetComponent; batch: number; current: KitsetLot | null; close: () => void; pick: (lot: KitsetLot | null) => Promise<string>;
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
  const unbind = current ? <button type="button" className="danger" disabled={busy} onClick={() => setUnbinding(true)}>Снять привязку</button> : undefined;
  return <ProjectWindow title={`ГРН для «${component.name || component.art}»`} label="Выбор ГРН" size="table" busy={busy} close={close}
    onSubmit={() => undefined} danger={unbind}
    confirming={unbinding ? { text: "ГРН перестанет быть зарезервирован под позицию.", verb: "Снять привязку", run: () => void choose(null), back: () => setUnbinding(false) } : null}>
    <p className="page-sub">Нужно на партию: {batch}. Выбранный ГРН резервируется сразу при выборе.</p>
    <input aria-label="Поиск по складу" autoFocus ref={search} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="наименование, артикул, ГРН" />
    {error && <div className="error-banner" role="alert">{error}</div>}
    {note && !found.loading && <p className="muted" role="status">{note}</p>}
    <div className="table-wrap"><table className="lot-table">
      <thead><tr><th>Склад</th><th>ГРН</th><th>Пакет</th><th>Наименование</th><th>Место</th><th>Доступно</th><th /></tr></thead>
      <tbody>{(lots || []).map((lot) => <tr key={lot.lot_id} className={current?.grn === lot.grn && (current?.package || "") === lot.package ? "selected" : ""}>
        <td className="lot-wh">{lot.warehouse}</td><td className="lot-grn">{lot.grn}</td><td className="lot-pkg">{lot.package}</td><td className="lot-name">{lot.name}</td><td className="lot-loc">{lot.storage_location}</td>
        <td className="num lot-avail">{lot.available} {lot.unit}{lot.reserved && <div className="muted">из них резерв проекта {lot.reserved} {lot.unit}</div>}</td>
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
  useEffect(() => {
    let live = true;
    kitsetsApi.issueState(project)
      .then((result) => {
        if (!live) return;
        if (!Array.isArray(result.assemblies)) { setLoadFailed(true); return; }
        setKbs(result.assemblies);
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
  async function submit() {
    if (busy || !chosen.length) return;
    if (!deadline) { setError("Укажите дедлайн."); return; }
    if (deadline < today) { setError("Дедлайн уже прошёл — выберите сегодня или позже."); return; }
    setBusy(true); setError("");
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
  const label = chosen.length ? `Отправить: ${chosen.join(", ")}` : "Отправить";
  const hint = chosen.length ? undefined
    : loadFailed ? "список КБ не загрузился — закройте окно и откройте снова"
    : kbs === null ? "загружаю список КБ"
    : nothingLeft ? "отправлять нечего" : "отметьте КБ";
  return <ProjectWindow title={`Отправить на комплектацию · ${project}`} label="Отправить на комплектацию" size="m" busy={busy} close={close}
    onSubmit={() => void submit()} primary={{ label: busy ? "Отправляю…" : label, disabled: !chosen.length, hint }}>
    <p className="page-sub">По заявке на каждую отмеченную КБ. Позиции с ГРН встают в резерв, остальные ждут поставки.</p>
    {kbs === null && !loadFailed && <div className="empty" role="status">Загрузка…</div>}
    {loadFailed && <div className="error-banner" role="alert">Нет списка КБ проекта — окно не может показать, что уйдёт.</div>}
    {kbs && kbs.length > 0 && <ul className="issue-kbs" aria-label="КБ проекта">
      {kbs.map((item) => {
        const sendable = !item.request && item.has_items && !item.nothing_to_pick;
        const run = item.run ? ` · тираж ${item.run}` : "";
        return <li key={item.index} className={sendable ? undefined : "muted"}>
          {sendable
            ? <input type="checkbox" aria-label={`Отправить ${item.index}`} checked={ticked.includes(item.index)} onChange={() => toggle(item.index)} />
            : <span aria-hidden="true" />}
          <strong>{item.index}</strong> <span>{item.name}{run}</span>
          <span className={sendable ? "issue-kb-state tone-ok" : "issue-kb-state"}>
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


