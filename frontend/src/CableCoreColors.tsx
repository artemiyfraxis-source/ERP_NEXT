import { useEffect, useRef, useState } from "react";
import { PaletteGroups } from "./ColorPalette";
import { coreColorKnown, coreParts, sameCores, schemeOf, schemesFor, twoColorName } from "./coreSchemes";
import { coreColor } from "./pinoutCheck";
import { EARTH, PALETTE } from "./wireColors";

/* «Цвета жил» в строке «Кабели» (владелец 14.10: «цвета многожильного так и не добавил»; 10.12: «цвета многожильного
   провода не могу настроить»): подписанная кнопка «Цвета жил: 4 из 4 · DIN 47100 ▾» в строке кабеля, окно рядом задаёт
   все жилы разом — типовой схемой одним щелчком или по жиле, с полосой (двухцветная жила «белый/синий»). Цвета —
   из «Цвета жил» записи кабеля в «База данных», поверх — свои для этой КБ (у партий кабеля они бывают разные)
   с «Вернуть из справочника». */

/** Фон точки жилы: один цвет, двухцветная — пополам по диагонали; не цвет — null («?»). */
export function coreBackground(name: string): string | null {
  const own = name ? coreColor(name) : null;
  if (!own) return null;
  return own.stripe ? `linear-gradient(135deg, ${own.hex} 50%, ${own.stripe} 50%)` : own.hex;
}

const Dot = ({ name }: { name: string }) => {
  const bg = coreBackground(name);
  return <span className={bg ? "pin-swatch" : "pin-swatch is-ask"} style={bg ? { background: bg } : undefined} aria-hidden="true">{bg ? null : "?"}</span>;
};

export function CableCoreColors({ label, colors, refColors = [], customs, onCustom, onSet, onReset }: {
  /** Свои цвета карты и «Свой цвет…» (название → hex). */
  customs?: Record<string, string>;
  onCustom?: (name: string, hex: string) => void;
  /** Подпись кабеля для доступных имён: «кабель 1». */
  label: string;
  /** Цвет жил одного кабеля по порядку ("" — не задан). */
  colors: string[];
  /** «Цвета жил» записи кабеля в «База данных» по порядку ("" — нет); пусто — в справочнике цветов нет. */
  refColors?: string[];
  onSet: (patch: Record<number, string | null>) => void;
  /** «Вернуть из справочника»: снять цвета этой КБ. */
  onReset?: () => void;
}) {
  const [open, setOpen] = useState(false);
  /** Жила, которой сейчас выбирают цвет (одна палитра на все жилы окна). */
  const [active, setPick] = useState(0);
  /** Что ставит палитра: основной цвет жилы или её полосу. */
  const [layer, setLayer] = useState<"base" | "stripe">("base");
  const pick = Math.min(active, Math.max(0, colors.length - 1));
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return undefined;
    const down = (event: MouseEvent) => { if (box.current && !box.current.contains(event.target as Node)) setOpen(false); };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", down);
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("mousedown", down); window.removeEventListener("keydown", key); };
  }, [open]);
  const n = colors.length;
  // Название не из палитры и не свой цвет (опечатка «белй») — не задано: кнопка янтарная, «3 из 4».
  const set = colors.filter(coreColorKnown).length;
  const scheme = schemeOf(colors);
  const schemes = schemesFor(n);
  const hasRef = refColors.some(Boolean);
  const fromRef = hasRef && sameCores(colors, refColors.slice(0, n));
  const named = n <= 6;
  const current = colors[pick] ?? "";
  const parts = coreParts(current);
  // Полоса бывает только у одноцветной жилы палитры: у PE («жёлто-зелёный» — уже два цвета), у чёрной с номером и у своего
  // цвета её нет; полоса цвета основы — не полоса.
  const striped = !!parts && !parts.label && parts.base !== EARTH;
  const choose = (name: string) => {
    if (layer === "base") {
      const keep = parts?.stripe && name !== parts.stripe && name !== EARTH && PALETTE.some((color) => color.name === name);
      return onSet({ [pick]: keep ? twoColorName(name, parts.stripe!) : name });
    }
    if (!striped || parts.base === name) return;
    onSet({ [pick]: twoColorName(parts.base, name) });
  };
  const source = !hasRef ? "в справочнике цветов нет" : fromRef ? "из справочника" : "изменено для этой КБ";
  return <div className="cable-colors" ref={box}>
    <button type="button" className={set < n ? "cable-colors-btn is-warn" : "cable-colors-btn"} aria-expanded={open} aria-label={`Цвета жил: ${label}`}
      title={colors.map((c, k) => `${k + 1} — ${c || "цвет не задан"}`).join("\n")} onClick={() => setOpen(!open)}>
      <span className="cable-colors-cap">Цвета жил:</span>
      <span className="cable-colors-sum">{set} из {n}{scheme ? ` · ${scheme.title}` : ""}</span>
      {colors.map((c, k) => <span className="cable-colors-core" key={k}><span className="pin-num">{k + 1}</span><Dot name={c} />{named && c && <span>{c}</span>}</span>)}
      <span className="cable-colors-caret" aria-hidden="true">▾</span>
    </button>
    {open && <div className="pin-color-pop cable-colors-pop" role="dialog" aria-label={`Цвета жил ${label}`}>
      <div className="cable-colors-source">
        <span className={fromRef ? "muted" : hasRef ? "tone-warn" : "muted"}>{source}</span>
        {hasRef && !fromRef && onReset && <button type="button" className="btn-link" onClick={onReset}>Вернуть из справочника</button>}
      </div>
      {schemes.length > 0 && <div className="cable-colors-presets" role="group" aria-label="Типовые схемы">
        {schemes.map((item) => <button type="button" key={item.id} className="cable-colors-scheme" aria-pressed={scheme?.id === item.id}
          aria-label={`Схема ${item.title}: ${item.list.join(", ")}`} title={item.list.join(", ")}
          onClick={() => onSet(Object.fromEntries(item.list.map((c, k) => [k, c])))}>
          <span className="cable-colors-scheme-name">{item.title}</span>
          <span className="cable-colors-scheme-dots" aria-hidden="true">{item.list.slice(0, 12).map((c, k) => <Dot key={k} name={c} />)}{item.list.length > 12 && "…"}</span>
        </button>)}
      </div>}
      <div className="cable-colors-list">
        {colors.map((value, k) => <div className={k === pick ? "cable-colors-row is-active" : "cable-colors-row"} role="group" aria-label={`Жила ${k + 1}`} key={k}>
          <span className="pin-num">{k + 1}</span><Dot name={value} />
          <button type="button" className={value ? "cable-colors-name" : "cable-colors-name muted"} aria-pressed={k === pick} aria-label={`Выбрать жилу ${k + 1}`}
            onClick={() => { setPick(k); setLayer("base"); }}>{value || "не задан"}</button>
          <button type="button" className="btn-link" aria-label={`Сбросить цвет жилы ${k + 1}`} title="Сбросить цвет" disabled={!value} onClick={() => onSet({ [k]: null })}>×</button>
        </div>)}
      </div>
      <div className="cable-colors-layer">
        <span>Жила {pick + 1}:</span>
        <div className="gseg" role="radiogroup" aria-label="Что выбирает палитра">
          <button type="button" role="radio" aria-checked={layer === "base"} className={layer === "base" ? "on" : ""} onClick={() => setLayer("base")}>Основной цвет</button>
          <button type="button" role="radio" aria-checked={layer === "stripe"} className={layer === "stripe" ? "on" : ""} disabled={!striped}
            title={striped ? `второй цвет — полоса или кольцо: «${twoColorName("белый", "синий")}»` : parts?.base === EARTH ? "у жилы PE (жёлто-зелёной) полосы нет"
              : parts?.label ? "у чёрной жилы с номером полосы нет" : "сначала основной цвет из палитры"} onClick={() => setLayer("stripe")}>Полоса</button>
        </div>
        {parts?.stripe && <button type="button" className="btn-link" onClick={() => { onSet({ [pick]: parts.base }); setLayer("base"); }}>Без полосы</button>}
      </div>
      <PaletteGroups label={layer === "base" ? `Жила ${pick + 1}` : `Полоса жилы ${pick + 1}`} value={layer === "base" ? parts?.base ?? current : parts?.stripe ?? ""}
        customs={layer === "base" ? customs : undefined} onCustom={layer === "base" ? onCustom : undefined} withEarth={layer === "base"} onPick={choose}
        disabled={layer === "stripe" && parts ? (name) => name === parts.base : undefined} />
      <div className="pin-color-foot">
        <span className={set < n ? "tone-warn" : "muted"}>задано {set} из {n}</span>
        {!hasRef && <button type="button" className="btn-link" disabled={!set} onClick={() => onSet(Object.fromEntries(colors.map((_, k) => [k, null])))}>Сбросить все</button>}
        <button type="button" className="btn-link" onClick={() => setOpen(false)}>Закрыть</button>
      </div>
    </div>}
  </div>;
}
