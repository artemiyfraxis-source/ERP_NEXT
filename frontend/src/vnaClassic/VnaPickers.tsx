import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { formatNumber } from "../format";
import type { AdhocCableType, AdhocChoices, AdhocConnector } from "./vnaBenchApi";

/* «Своя сборка» на стенде ВАЦ (владелец 02.12.2026: «выбор максимально ужасный» — простыня артикулов из <datalist>):
   выбор в два шага — тип кабеля → изготовитель, серия разъёма → артикул; список — всплывающий, с поиском, стрелками и
   Enter, видимыми колонками; первая строка второго шага — «изготовитель неизвестен — общий стандарт» серии или типа. */

export interface PickOption {
  key: string;
  /** Ячейки строки — колонки списка (тип, артикул, изготовитель, кабель). */
  cells: ReactNode[];
  /** Что ищет поле поиска. */
  search: string;
  /** Подзаголовок перед строкой: «Под этот кабель», «Под другой кабель». */
  section?: string;
}

/** Выпадающий список с поиском: кнопка показывает выбранное, список — ниже, ↑/↓, Enter, Esc; без нативного <datalist>. */
export function ListPicker({ label, value, placeholder, options, onPick, disabled = false, header, wide = false }: {
  label: string; value: string; placeholder: string; options: PickOption[]; onPick: (key: string) => void;
  disabled?: boolean; header?: string[]; wide?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  // The list floats over the window (fixed, never clipped by its scroll box) — below the button, or above when no room.
  const [place, setPlace] = useState<{ left: number; top?: number; bottom?: number; maxHeight: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const id = useId();
  const shown = useMemo(() => {
    const words = query.trim().toLocaleLowerCase("ru").split(/\s+/).filter(Boolean);
    return options.filter((option) => words.every((word) => option.search.toLocaleLowerCase("ru").includes(word)));
  }, [options, query]);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  useEffect(() => { setActive(0); }, [query, open]);
  useEffect(() => {
    if (!open) { setPlace(null); return; }
    const measure = () => {
      const rect = button.current?.getBoundingClientRect();
      if (!rect) return;
      const below = window.innerHeight - rect.bottom - 12, above = rect.top - 12;
      setPlace(below >= 300 || below >= above
        ? { left: rect.left, top: rect.bottom + 4, maxHeight: Math.max(160, below) }
        : { left: rect.left, bottom: window.innerHeight - rect.top + 4, maxHeight: Math.max(160, above) });
    };
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => { window.removeEventListener("resize", measure); window.removeEventListener("scroll", measure, true); };
  }, [open]);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [active]);
  const choose = (key: string) => { onPick(key); setOpen(false); setQuery(""); };
  function keys(event: KeyboardEvent) {
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((index) => Math.min(index + 1, shown.length - 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((index) => Math.max(index - 1, 0)); }
    else if (event.key === "Enter") { event.preventDefault(); if (shown[active]) choose(shown[active].key); }
    // Esc closes only the list — not the window it sits in (PageWindow closes on Esc too).
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); event.nativeEvent.stopImmediatePropagation(); setOpen(false); }
  }
  let section = "";
  return <div className={`vnac-pick${wide ? " wide" : ""}`} ref={root}>
    <button type="button" ref={button} className={`vnac-pick-button${value ? "" : " empty"}`} aria-haspopup="listbox" aria-expanded={open}
      aria-label={`${label}: ${value || placeholder}`} disabled={disabled}
      onClick={() => setOpen((now) => !now)} onKeyDown={(event) => {
        if (!open && (event.key === "ArrowDown" || event.key === "Enter")) { event.preventDefault(); setOpen(true); }
      }}>
      <span>{value || placeholder}</span><span aria-hidden="true">▾</span>
    </button>
    {open && <div className="vnac-pick-pop" role="dialog" aria-label={label}
      style={place ? { position: "fixed", left: Math.min(place.left, window.innerWidth - 16 - (wide ? 560 : 240)), top: place.top, bottom: place.bottom,
        maxHeight: place.maxHeight } : undefined}>
      <input autoFocus className="vnac-pick-search" aria-label={`${label}: поиск`} placeholder="Поиск: артикул, изготовитель…"
        role="combobox" aria-expanded="true" aria-controls={id} aria-activedescendant={shown[active] ? `${id}-${active}` : undefined}
        value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={keys} autoComplete="off" spellCheck={false} />
      {header && <div className="vnac-pick-head" aria-hidden="true">{header.map((title) => <span key={title}>{title}</span>)}</div>}
      <ul className="vnac-pick-list" role="listbox" id={id} aria-label={label} ref={list}>
        {shown.length === 0 && <li className="vnac-pick-none" role="presentation">Ничего не найдено — измените поиск</li>}
        {shown.flatMap((option, index) => {
          const divider = option.section && option.section !== section
            ? <li key={`s-${option.section}`} className="vnac-pick-section" role="presentation">{option.section}</li> : null;
          section = option.section ?? section;
          const row = <li key={option.key} id={`${id}-${index}`} data-index={index} role="option" aria-selected={index === active}
            className={`vnac-pick-row${index === active ? " active" : ""}`} onMouseEnter={() => setActive(index)}
            onMouseDown={(event) => { event.preventDefault(); choose(option.key); }}>
            {option.cells.map((cell, cellIndex) => <span key={cellIndex}>{cell}</span>)}
          </li>;
          return divider ? [divider, row] : [row];
        })}
      </ul>
    </div>}
  </div>;
}

export const GENERIC = "общий стандарт";
const typeOf = (types: AdhocCableType[], cable: string) => types.find((group) => group.generic === cable || group.type === cable
  || group.cards.some((card) => card.name === cable))?.type ?? "";

/** Кабель: тип → изготовитель / артикул; первая строка — «изготовитель неизвестен — общий стандарт <тип>». */
export function CablePicker({ choices, cable, onCable, disabled }: {
  choices: AdhocChoices; cable: string; onCable: (cable: string) => void; disabled: boolean;
}) {
  const types = choices.cable_types ?? [];
  const [kind, setKind] = useState(() => typeOf(types, cable));
  useEffect(() => { if (cable) setKind(typeOf(types, cable) || kind); }, [cable]);   // eslint-disable-line react-hooks/exhaustive-deps
  const group = types.find((item) => item.type === kind) ?? null;
  const makers = useMemo<PickOption[]>(() => !group ? [] : [
    { key: group.generic ?? group.type, search: `${group.type} неизвестен ${GENERIC}`,
      cells: [group.generic ? `Изготовитель неизвестен — ${GENERIC} ${group.type}` : `${group.type} — карточки кабеля нет`, ""] },
    ...group.cards.map((card) => ({ key: card.name, search: `${card.name} ${card.maker} ${card.article}`,
      cells: [card.maker, card.article || card.name] })),
  ], [group]);
  function pickType(next: string) {
    setKind(next);
    const chosen = types.find((item) => item.type === next);
    // Один вариант — выбран сам; иначе изготовителя выбирают (общий стандарт — первая строка).
    if (chosen && chosen.cards.length === 0) onCable(chosen.generic ?? chosen.type);
    else onCable("");
  }
  const label = (name: string) => {
    if (!group || !name) return "";
    if (name === group.generic || name === group.type) return group.generic ? `${GENERIC} ${group.type}` : group.type;
    const card = group.cards.find((item) => item.name === name);
    return card ? `${card.maker} ${card.article}`.trim() : name;
  };
  return <div className="vnac-pick-pair">
    <ListPicker label="Тип кабеля" value={kind} placeholder="тип" disabled={disabled} onPick={pickType}
      options={types.map((item) => ({ key: item.type, search: `${item.type} ${item.cards.map((card) => `${card.maker} ${card.article}`).join(" ")}`,
        cells: [item.type, item.cards.length ? `${item.cards.length} изг.` : ""] }))} />
    <ListPicker label="Изготовитель кабеля" value={label(cable)} placeholder={kind ? "изготовитель" : "сначала тип"} wide
      disabled={disabled || !group} options={makers} onPick={onCable} header={["Изготовитель", "Артикул"]} />
  </div>;
}

const kindText = (item: AdhocConnector) => [item.gender, item.angle, item.mount].filter(Boolean).join(", ");
export const connectorLabel = (item: AdhocConnector) => item.generic
  ? `${GENERIC} ${item.series} ${item.gender}`.trim() : item.article;

/** Разъём: серия → артикул. Колонки: тип, артикул, изготовитель, под какой кабель; подходящие к выбранному кабелю — первыми. */
export function ConnectorPicker({ side, choices, article, cableType, onArticle, disabled, same }: {
  side: "А" | "Б"; choices: AdhocChoices; article: string; cableType: string; onArticle: (article: string) => void;
  disabled: boolean; same?: { article: string; onSame: () => void } | null;
}) {
  const current = choices.connectors.find((item) => item.article === article) ?? null;
  const [series, setSeries] = useState(current?.series ?? "");
  useEffect(() => { if (current) setSeries(current.series); }, [current?.article]);   // eslint-disable-line react-hooks/exhaustive-deps
  const allSeries = useMemo(() => [...new Set(choices.connectors.map((item) => item.series).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, "ru", { numeric: true })), [choices]);
  const inSeries = useMemo(() => choices.connectors.filter((item) => item.series === series), [choices, series]);
  const fits = (item: AdhocConnector) => Boolean(cableType) && (item.cable_types ?? []).includes(cableType);
  const options = useMemo<PickOption[]>(() => {
    const generic = inSeries.filter((item) => item.generic);
    const makers = inSeries.filter((item) => !item.generic)
      .sort((a, b) => Number(fits(b)) - Number(fits(a)) || a.article.localeCompare(b.article, "ru", { numeric: true }));
    const row = (item: AdhocConnector, section?: string): PickOption => ({
      key: item.article, section,
      search: `${item.article} ${item.maker} ${kindText(item)} ${(item.cable_types ?? []).join(" ")} ${item.generic ? GENERIC : ""}`,
      cells: item.generic ? [kindText(item), `Изготовитель неизвестен — ${GENERIC}`, "", "любой"]
        : [kindText(item), item.article, item.maker || "—", (item.cable_types ?? []).join(", ") || "—"],
    });
    return [...generic.map((item) => row(item)),
      ...makers.map((item) => row(item, cableType ? (fits(item) ? `Под ${cableType}` : "Под другой кабель") : undefined))];
    // fits reads cableType.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inSeries, cableType]);
  function pickSeries(next: string) {
    setSeries(next);
    // Подходит одна статья серии под выбранный кабель — она и выбрана; иначе артикул выбирают.
    const fitting = choices.connectors.filter((item) => item.series === next && !item.generic && fits(item));
    onArticle(fitting.length === 1 ? fitting[0].article : "");
  }
  return <div className="vnac-pick-pair">
    <ListPicker label={`Серия разъёма ${side}`} value={series} placeholder="серия" disabled={disabled} onPick={pickSeries}
      options={allSeries.map((name) => ({ key: name, search: name, cells: [name] }))} />
    <ListPicker label={`Разъём ${side}`} value={current ? connectorLabel(current) : ""} wide
      placeholder={series ? "артикул" : "сначала серия"} disabled={disabled || !series} options={options} onPick={onArticle}
      header={["Тип", "Артикул", "Изготовитель", "Кабель"]} />
    {same && <button type="button" className="secondary small vnac-pick-same" disabled={disabled || !same.article}
      onClick={same.onSame}>как А</button>}
  </div>;
}

/** Строка под разъёмом: тип и КСВ; у общего стандарта — без источника (владелец 02.12.2026). */
export function connectorNote(item: AdhocConnector | null): string {
  if (!item) return "";
  const vswr = item.vswr_text ? `КСВ ${item.vswr_text}` : item.generic ? "КСВ по стандарту серии" : "КСВ нет в базе";
  return [kindText(item), vswr, item.max_ghz !== null ? `до ${formatNumber(item.max_ghz, { digits: 1 })} ГГц` : ""]
    .filter(Boolean).join(" · ");
}
