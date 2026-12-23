import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { api, type Principal } from "./api";
import { BLOCKS, canSee, hasNavAccess, NAV, openPlace, type Section, type NavCapabilities } from "./navigation";
import { REFERENCE_TAB_GROUPS, referenceTabKey } from "./referenceTabs";

/** Глобальный поиск: Ctrl+K или «/» вне поля ввода. Результаты приходят из /api/search уже
 *  отфильтрованными по правам; «Команды» — переходы по разделам, открытым этому человеку. */
/** `rank`: 0 — the name is what was typed, 1 — starts with it, 2 — contains it (the server orders by it). */
export type SearchResult = { group: string; title: string; subtitle: string; section: string; params: Record<string, string>; rank?: number };
/** `variants` — the query as typed on the other layout / in Latin letters; `shown_for` — the one the results are for. */
type SearchPayload = { query: string; results: SearchResult[]; ms: number; variants?: string[]; shown_for?: string | null };

// `search`: offered only once something is typed (the short list on an empty field stays the daily jumps).
type Command = { label: string; section: Section; params?: Record<string, string>; words?: string; search?: boolean; permission?: string };

// Order = order in the list.
const COMMANDS: Command[] = [
  { label: "Оформить заявку", section: "newrequest" },
  { label: "Сегодня", section: "procurement", params: { tab: "today" }, words: "закупка" },
  { label: "Запросы КП", section: "procurement", params: { tab: "rfq" }, words: "коммерческое предложение" },
  { label: "Закупка", section: "procurement", params: { tab: "buy" }, words: "решения кп запросить счёт оплата пп" },
  { label: "Счета и поставки", section: "procurement", params: { tab: "orders" }, words: "заказы поставщикам оплата доставка" },
  { label: "Склад", section: "stock", words: "остатки ГРН" },
  { label: "Склад → Оборудование", section: "stock", params: { view: "equipment" }, words: "тсд терминал сбора данных проверка сканера", search: true },
  { label: "Приёмка", section: "receiving", words: "входной контроль" },
  { label: "Поставщики", section: "purchasingrefs", params: { tab: "directory" }, words: "справочники закупка" },
  { label: "Номенклатура", section: "purchasingrefs", params: { tab: "items" }, words: "справочники закупка" },
  { label: "УПД", section: "primarydocs", params: { tab: "upd" }, words: "первичная документация документы" },
  // No menu items since Витя's edits 2–3: the register and own requests are one search away.
  { label: "Мои заявки", section: "myrequests", words: "личная карточка" },
  { label: "Моя карточка", section: "card", words: "профиль пароль пин отпуск документы личная карточка", search: true },
  { label: "Реестр заявок", section: "requests", words: "заявки передать в закупку" },
  { label: "Внутренние проекты", section: "projects", params: { tab: "internal" }, words: "ВП" },
  { label: "Счета (документация)", section: "primarydocs", params: { tab: "invoices" }, words: "счёт оплата платёжка kaiten", search: true },
  { label: "Цепочка документов", section: "primarydocs", params: { tab: "chain" }, words: "упд счёт заказ", search: true },
  // Экран «Отгрузка» убран (владелец 29.10): отправки и журнал — на «Приёмке с производства».
  // Команда называется так же, как вид, который открывает (23.12.2026).
  { label: "Отправки", section: "intake", params: { view: "data" }, words: "данные отправок отгрузка упаковка накладная трек перевозчик упд", search: true },
  { label: "Доска: упаковано", section: "intake", params: { tab: "packed" }, words: "отправки отгрузка упаковка места", search: true },
  { label: "Журнал отправок", section: "intake", params: { view: "journal" }, words: "журнал отгрузки отгрузок движения готовой продукции", search: true },
  { label: "Позиции отправок", section: "intake", params: { view: "positions" }, words: "все позиции журнал отгрузки кб excel", search: true },

];

// What else a person types to find a menu section (the section's own label and subtitle are searched as well).
const SECTION_WORDS: Partial<Record<Section, string>> = {
  intake: "приёмка с производства готовая продукция упаковка отправка отгрузка",
  stock: "оборудование принтер этикеток тсд сканер",
  operations: "журнал аудит события",
  production: "ресурсное планирование операторы смены",
  prodplan: "план проекты блокеры сроки",
  myops: "мои задания операции цех",
  quality: "отк брак контроль",
  staff: "люди сотрудники отделы",
  access: "права уровни пароли",
  references: "бд справочники",
  customers: "справочники заказчик отгрузка адрес доставки телефон инн тк",
  kitting: "комплектация выдача списание в цех набрать кб возврат довыдача",
};

/** Every menu section plus the explicit jumps above; an explicit jump to the same place wins. */
function allCommands(): Command[] {
  const taken = new Set(COMMANDS.filter((command) => !command.params).map((command) => command.section));
  const fromMenu: Command[] = NAV.filter((item) => item.id !== "card" && !taken.has(item.id)).map((item) => ({
    label: item.label, section: item.id, words: `${item.sub ?? ""} ${SECTION_WORDS[item.id] ?? ""}`, search: true,
  }));
  const fromReferences: Command[] = REFERENCE_TAB_GROUPS.flatMap((group) => group.tabs.map((tab) => ({
    label: `База данных → ${tab.label}`, section: "references", params: { tab: tab.id },
    words: `${group.title} ${tab.words ?? ""}`, search: true, permission: referenceTabKey(tab.id),
  })));
  return [...COMMANDS, ...fromReferences, ...fromMenu];
}

// A GRN as the label prints it: «PPM.26.0000001», with a package «FRX.26.0000003-П2».
const GRN_LIKE = /^[a-zа-яё]{2,6}\.\d{2}\.\d{3,}(?:[-\s]\S{1,6})?$/i;
const COMMAND_GROUP = "Разделы";
const DEBOUNCE_MS = 120;

const OPEN_EVENT = "erp:open-search";

/** Открыть палитру из любого места (строка поиска в меню, кнопка в верхней полосе планшета). */
export function openSearch() {
  window.dispatchEvent(new Event(OPEN_EVENT));
}

/** Видимый вход в общий поиск: над меню, с подсказкой «Ctrl+K». */
export function SearchEntry() {
  return (
    <button type="button" className="search-entry" aria-label="Поиск по ERP" onClick={openSearch}>
      <span className="search-entry-label">Поиск по ERP</span>
      <kbd>Ctrl+K</kbd>
    </button>
  );
}

function fold(text: string): string {
  return text.toLowerCase().replace(/ё/g, "е");
}

const WORD_SPLIT = /[^0-9a-zа-я]+/;

/** A long word without its last one or two letters («заявка» → «заявк»), so a word form still finds the section. */
function stems(word: string): string[] {
  if (word.length < 5) return [];
  return [word.slice(0, -1), word.slice(0, -2)].filter((stem) => stem.length >= 4);
}

/** How well a section answers the typed words (lower is better), null — not at all. One scale with the data rows
 *  (`resultScore`): a section named so leads, one whose name starts so beats a row that merely contains the words;
 *  a section found by its extra words comes after rows named so, a bare substring after everything (SHELL-06). */
export function commandScore(label: string, words: string, query: string[]): number | null {
  if (!query.length) return null;
  const name = fold(label);
  const haystack = `${name} ${fold(words)}`;
  const direct = query.every((word) => haystack.includes(word));
  if (!direct && !query.every((word) => haystack.includes(word) || stems(word).some((stem) => haystack.includes(stem)))) return null;
  // A word form found by its stem ranks below an exact name and a prefix (SH-06).
  const rank = (score: number) => (direct ? score : Math.max(score, 3));
  const typed = query.join(" ");
  if (name === typed || name.split(WORD_SPLIT).filter(Boolean).join(" ") === typed) return rank(0);
  const starts = (text: string) => query.every((word) => text.split(WORD_SPLIT).some((part) => part.startsWith(word) || stems(word).some((stem) => part.startsWith(stem))));
  if (name.startsWith(typed) || starts(name)) return rank(2);
  if (starts(haystack)) return rank(4);
  return rank(6);
}

/** A data row on the same scale: its name is the query 1, starts with it 3, contains it 5. */
function resultScore(result: SearchResult): number {
  return 1 + 2 * Math.min(Math.max(result.rank ?? 2, 0), 2);
}

function typing(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

type Entry = { key: string; group: string; title: string; subtitle: string; go: () => void; score: number; section: string };

export function CommandPalette({ principal, capabilities = {} }: { principal: Principal; capabilities?: NavCapabilities }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [variants, setVariants] = useState<string[]>([]);
  const [answeredAs, setAnsweredAs] = useState<string | null>(null);
  const [settled, setSettled] = useState("");
  const [error, setError] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener(OPEN_EVENT, show);
    return () => window.removeEventListener(OPEN_EVENT, show);
  }, []);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const ctrlK = (event.ctrlKey || event.metaKey) && !event.altKey && (event.code === "KeyK" || event.key.toLowerCase() === "k");
      if (ctrlK) {
        event.preventDefault();
        setOpen((current) => !current);
      } else if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !typing(event.target)) {
        event.preventDefault();
        setOpen(true);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (open) {
      setQuery("");
      setResults([]);
      setVariants([]);
      setAnsweredAs(null);
      setSettled("");
      setError("");
      setActive(0);
      input.current?.focus();
    }
  }, [open]);

  // Debounced, and a stale answer never overwrites a newer one.
  useEffect(() => {
    if (!open) return;
    const text = query.trim();
    if (!text) {
      setResults([]);
      setVariants([]);
      setAnsweredAs(null);
      setSettled("");
      setError("");
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api<SearchPayload>(`/api/search?q=${encodeURIComponent(text)}`, { signal: controller.signal })
        .then((payload) => {
          setResults(payload.results);
          setVariants(payload.variants ?? []);
          setAnsweredAs(payload.shown_for ?? null);
          setSettled(text);
          setError("");
        })
        .catch((reason) => {
          if (controller.signal.aborted) return;
          setResults([]);
          setVariants([]);
          setAnsweredAs(null);
          setSettled(text);
          setError(reason instanceof Error ? reason.message : "Поиск не ответил");
        });
    }, DEBOUNCE_MS);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [open, query]);

  const entries = useMemo<Entry[]>(() => {
    const finish = (section: string, params: Record<string, string> = {}) => () => { setOpen(false); openPlace(section, params); };
    const text = query.trim();
    const list: Entry[] = results.map((result, index) => ({
      key: `r${index}`, group: result.group, title: result.title, subtitle: result.subtitle, go: finish(result.section, result.params),
      score: resultScore(result), section: result.section,
    }));
    // A typed or scanned GRN opens the warehouse on that lot even before (or without) the server's answer.
    const sees = (section: Section) => NAV.some((item) => item.id === section && hasNavAccess(principal, item, capabilities));
    if (GRN_LIKE.test(text) && sees("stock") && !list.some((entry) => entry.group === "Склад")) {
      list.push({ key: "grn", group: "Склад", title: text.toUpperCase(), subtitle: "Открыть склад с этой партией", go: finish("stock", { q: text }), score: -1, section: "stock" });
    }
    // The other readings of the text («crkfl» → «склад») count for sections only when the text as typed matches no
    // section at all (SH-05: «RG» is not «кп»; a short Latin «cl» that hits part numbers still finds «Склад»).
    const offered = allCommands().filter((command) => sees(command.section) && !(command.permission && !canSee(principal, command.permission)) && !(command.search && !text));
    const words = (reading: string) => fold(reading).split(/\s+/).filter(Boolean);
    const typedWords = words(text);
    const typedHit = offered.some((command) => commandScore(command.label, command.words ?? "", typedWords) !== null);
    const readings = [typedWords, ...(settled === text && !typedHit ? variants.map(words) : [])];
    const typed = typedWords.length > 0;
    for (const command of offered) {
      const scores = readings.map((reading) => commandScore(command.label, command.words ?? "", reading)).filter((score): score is number => score !== null);
      if (typed && !scores.length) continue;
      list.push({
        key: `c${command.section}:${command.params?.tab ?? command.params?.view ?? ""}:${command.label}`, group: COMMAND_GROUP, title: command.label, subtitle: "Перейти", go: finish(command.section, command.params), section: command.section,
        score: typed ? Math.min(...scores) : 0,
      });
    }
    // Two sections of one name («Закупка» in «Снабжение» and in «Справочники») say where each one is.
    const sameName = (title: string) => list.filter((entry) => entry.group === COMMAND_GROUP && entry.title === title).length > 1;
    for (const entry of list) {
      if (entry.group !== COMMAND_GROUP || !sameName(entry.title)) continue;
      const item = NAV.find((nav) => nav.id === entry.section);
      const block = BLOCKS.find((candidate) => candidate.id === item?.block);
      if (block) entry.subtitle = `Перейти · ${block.title}`;
    }
    // Best first; the rows of one group stay together, the group placed by its best row — so the first row is the
    // best match and Enter opens it.
    const ranked = list.map((entry, order) => ({ entry, order })).sort((a, b) => a.entry.score - b.entry.score || a.order - b.order);
    const groupOrder = [...new Set(ranked.map(({ entry }) => entry.group))];
    return groupOrder.flatMap((group) => ranked.filter(({ entry }) => entry.group === group).map(({ entry }) => entry));
  }, [results, variants, settled, query, principal, capabilities]);

  // Выбор встаёт на первую строку при новом ответе или тексте — при рендере, а не эффектом: эффект после показа ответа
  // мог сбросить уже нажатую стрелку.
  const [shownFor, setShownFor] = useState<{ results: typeof results; query: string }>({ results, query });
  if (shownFor.results !== results || shownFor.query !== query) {
    setShownFor({ results, query });
    setActive(0);
  }

  // The row picked with the arrows stays in the visible part of the list (SH-04).
  // Only after an arrow key: the mouse sets the active row too, and scrolling under the cursor would chain.
  // The flag holds the row the arrow picked: an effect of an earlier render that runs after the key (React runs effects in a
  // later task) is for another row and must not take the key's scroll.
  const activeKey = entries[active]?.key;
  const keyboardMove = useRef<string | null>(null);
  useEffect(() => {
    if (!open || !activeKey || keyboardMove.current !== activeKey) return;
    keyboardMove.current = null;
    document.getElementById(`palette-${activeKey}`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, activeKey]);

  if (!open) return null;

  function onKeyDown(event: ReactKeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!entries.length) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = (active + step + entries.length) % entries.length;
      keyboardMove.current = next === active ? null : entries[next].key;
      setActive(next);
    } else if (event.key === "Enter") {
      event.preventDefault();
      entries[active]?.go();
    }
  }

  const text = query.trim();
  const groups = [...new Set(entries.map((entry) => entry.group))];
  const searching = Boolean(text) && settled !== text;
  const nothing = Boolean(text) && !searching && !entries.length;
  return (
    <div className="palette-scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) setOpen(false); }}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Поиск" onKeyDown={onKeyDown}>
        <input
          ref={input} className="palette-input" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-label="Поиск по ERP"
          aria-activedescendant={entries[active] ? `palette-${entries[active].key}` : undefined}
          placeholder="Что найти: ГРН, проект, КБ, отгрузка, разъём, поставщик, раздел…" autoComplete="off" spellCheck={false}
          value={query} onChange={(event) => setQuery(event.target.value)}
        />
        <div className="palette-list" id="palette-list" role="listbox" aria-label="Результаты">
          {answeredAs && settled === text && <div className="palette-note" role="status">По «{text}» ничего нет — показано по «{answeredAs}»</div>}
          {groups.map((group) => (
            <div key={group} role="group" aria-label={group}>
              <div className="command-palette-group">{group}</div>
              {entries.map((entry, index) => entry.group === group && (
                <div
                  key={entry.key} id={`palette-${entry.key}`} role="option" aria-selected={index === active}
                  className={index === active ? "palette-item active" : "palette-item"}
                  onMouseMove={() => { keyboardMove.current = null; setActive(index); }} onClick={entry.go}
                >
                  <span className="palette-title">{entry.title}</span>
                  {entry.subtitle && <span className="palette-sub">{entry.subtitle}</span>}
                </div>
              ))}
            </div>
          ))}
          {searching && !entries.length && <div className="palette-note">Ищем…</div>}
          {nothing && !error && <div className="palette-note">Ничего не нашлось.</div>}
          {error && <div className="palette-note error" role="alert">{error}</div>}
        </div>
        <div className="palette-foot">↑↓ выбрать · Enter открыть · Esc закрыть</div>
      </div>
    </div>
  );
}
