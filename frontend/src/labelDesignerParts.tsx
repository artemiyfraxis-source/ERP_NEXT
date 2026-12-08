import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { formatMoment } from "./format";

/* Small parts of «Шаблоны этикеток» (render docs/design/label-editor-2026-12-04): icons, rulers, number fields,
   switches, segmented choices and the «Пример» picker. */

const PATHS: Record<string, ReactNode> = {
  field: <path d="M5 2.5C3.5 2.5 3.5 3.5 3.5 5S2.5 7.5 2 8c.5.5 1.5 1 1.5 3s0 2.5 1.5 2.5M11 2.5c1.5 0 1.5 1 1.5 2.5s1 2.5 1.5 3c-.5.5-1.5 1-1.5 3s0 2.5-1.5 2.5M6.2 5.5h3.6M8 5.5v5" />,
  text: <path d="M3 3.5h10M8 3.5v9.5M6 13h4" />,
  table: <><rect x="2" y="3" width="12" height="10" rx="1" /><path d="M2 6.5h12M2 9.8h12M6 3v10" /></>,
  qr: <><rect x="2" y="2" width="4.5" height="4.5" /><rect x="9.5" y="2" width="4.5" height="4.5" /><rect x="2" y="9.5" width="4.5" height="4.5" /><path d="M9.5 9.5h2v2M14 9.5v.5M12 14h2v-2M9.5 13.5v.5" /></>,
  code128: <path d="M2.5 3v10M4.5 3v10M7.5 3v10M9 3v10M11.5 3v10M13.5 3v10" strokeWidth="1.2" />,
  line: <path d="M2 8h12" />,
  box: <rect x="2.5" y="3.5" width="11" height="9" rx="1" />,
  logo: <><rect x="2" y="3.5" width="12" height="9" rx="2" fill="currentColor" stroke="none" /><path d="M6 6h4M6 6v4.5M6 8.2h3" stroke="#fff" /></>,
  stamp: <><circle cx="8" cy="8" r="6" /><circle cx="8" cy="8" r="3.6" /></>,
  eye: <><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z" /><circle cx="8" cy="8" r="2" /></>,
  eyeoff: <path d="M2.5 2.5l11 11M6.5 4c.5-.2 1-.3 1.5-.3 4 0 6.5 4.3 6.5 4.3s-.6 1.1-1.7 2.2M10.3 11.9c-.7.4-1.5.6-2.3.6-4 0-6.5-4.5-6.5-4.5s.9-1.6 2.5-2.9" />,
  undo: <path d="M5.5 4L2.5 7l3 3M2.5 7h7a4 4 0 010 8H8" />,
  redo: <path d="M10.5 4l3 3-3 3M13.5 7h-7a4 4 0 000 8H8" />,
  grid: <path d="M2 5.5h12M2 10.5h12M5.5 2v12M10.5 2v12" />,
  magnet: <path d="M4 2.5v5a4 4 0 008 0v-5M4 5h3M9 5h3" />,
  printer: <path d="M4.5 6V2.5h7V6M4.5 11.5h-2V6h11v5.5h-2M4.5 9.5h7v4h-7z" />,
  dup: <><rect x="5" y="5" width="8.5" height="8.5" rx="1" /><path d="M3 10.5V3.5a1 1 0 011-1h6.5" /></>,
  trash: <path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" />,
  front: <><rect x="2.5" y="2.5" width="7" height="7" rx="1" fill="currentColor" fillOpacity=".25" /><rect x="6.5" y="6.5" width="7" height="7" rx="1" /></>,
};

export type IconName = keyof typeof PATHS;

export function Icon({ name }: { name: IconName }) {
  return <svg className="ld-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"
    strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>;
}

/** «2,3» for 2.3 — millimetres as the shop writes them. */
export const decimal = (value: number) => String(Math.round(value * 100) / 100).replace(".", ",");
export const mm1 = (value: number) => (Math.round(value * 10) / 10).toFixed(1).replace(".", ",");
export const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), Math.max(low, high));

/** A ruler in mm along one side of the canvas; `mark` — the selected element's span, tinted. */
export function Ruler({ length, scale, vertical = false, mark }: { length: number; scale: number; vertical?: boolean; mark?: [number, number] | null }) {
  const thick = 22, size = length * scale;
  const ticks = [];
  for (let i = 0; i <= length; i += 1) {
    const p = i * scale + 0.5, big = i % 5 === 0, t = big ? 9 : 4;
    ticks.push(vertical ? <line key={i} x1={thick - t} x2={thick} y1={p} y2={p} /> : <line key={i} y1={thick - t} y2={thick} x1={p} x2={p} />);
    if (big && i) ticks.push(vertical
      ? <text key={`t${i}`} x={thick - 11} y={p + 3.5} textAnchor="end">{i}</text>
      : <text key={`t${i}`} x={p + 3} y={11}>{i}</text>);
  }
  const tint = mark ? (vertical
    ? <rect x={0} y={mark[0] * scale} width={thick} height={(mark[1] - mark[0]) * scale} className="ld-ruler-mark" />
    : <rect y={0} x={mark[0] * scale} height={thick} width={(mark[1] - mark[0]) * scale} className="ld-ruler-mark" />) : null;
  return <svg className="ld-ruler" width={vertical ? thick : size + 1} height={vertical ? size + 1 : thick} aria-hidden="true">{tint}{ticks}</svg>;
}

/** A number in mm: typed with a comma or a dot, applied as soon as it reads as a number within [min, max] — so «0,3»
 *  can be typed through «0» — and brought into the range when the field is left. */
export function NumField({ label, value, min, max, onChange, unit = "мм", short, disabled }: {
  label: string; value: number; min: number; max: number; onChange: (value: number) => void; unit?: string; short?: string; disabled?: boolean;
}) {
  const [text, setText] = useState(decimal(value));
  useEffect(() => { setText((old) => Number(old.replace(",", ".")) === value ? old : decimal(value)); }, [value]);
  return <span className="ld-inp">
    <input aria-label={label} inputMode="decimal" value={text} disabled={disabled}
      onBlur={() => {
        const number = Number(text.replace(",", ".").trim());
        const kept = text.trim() !== "" && Number.isFinite(number) ? clamp(number, min, max) : value;
        if (kept !== value) onChange(kept);
        setText(decimal(kept));
      }}
      onChange={(event) => {
        setText(event.target.value);
        const number = Number(event.target.value.replace(",", ".").trim());
        if (event.target.value.trim() !== "" && Number.isFinite(number) && number >= min && number <= max) onChange(number);
      }} />
    {unit && <span className="ld-unit">{short ?? unit}</span>}
  </span>;
}

export function Switch({ label, on, text, onChange, disabled }: { label: string; on: boolean; text: string; onChange: (on: boolean) => void; disabled?: boolean }) {
  return <label className={on ? "ld-switch on" : "ld-switch"}>
    <input type="checkbox" role="switch" aria-label={label} checked={on} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
    <i aria-hidden="true" />{text}
  </label>;
}

export function Seg<T extends string>({ label, value, options, onChange, full = false, disabled }: {
  label: string; value: T; options: [T, string][]; onChange: (value: T) => void; full?: boolean; disabled?: boolean;
}) {
  return <span className={full ? "ld-seg full" : "ld-seg"} role="radiogroup" aria-label={label}>
    {options.map(([key, text]) => <button key={key} type="button" role="radio" aria-checked={value === key} className={value === key ? "on" : undefined}
      disabled={disabled} onClick={() => onChange(key)}>{text}</button>)}
  </span>;
}

export type Sample = {
  id: string; number: string; text: string; note: string; group: "recent" | "check" | "builtin"; at?: string | null;
  values: Record<string, string>; stamp: string;
};
/** `test_print` — false: this user may not test-print the real samples (the picker starts on the built-in one). */
export type SamplesAnswer = { samples: Sample[]; builtin: Sample; test_print?: boolean };

const GROUPS: [Sample["group"], string][] = [["recent", "Недавно напечатанные"], ["check", "Проверить, что всё влезает"], ["builtin", "Образец ERP"]];

/** «Пример:» — the label the canvas is drawn with: a real one printed lately, one that tests the fit, or the built-in. */
export function SamplePicker({ answer, chosen, onChoose, findText }: {
  answer: SamplesAnswer | null; chosen: Sample | null; onChoose: (sample: Sample) => void; findText: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const all = useMemo(() => answer ? [...answer.samples, answer.builtin] : [], [answer]);
  const found = all.filter((item) => `${item.number} ${item.text}`.toLowerCase().includes(query.trim().toLowerCase()));
  const pick = (item: Sample) => { onChoose(item); setOpen(false); setQuery(""); };
  return <div className="ld-sample" ref={box}>
    <button type="button" className={open ? "ld-sample-box open" : "ld-sample-box"} aria-expanded={open}
      aria-label="Пример" disabled={!answer} onClick={() => setOpen((value) => !value)}>
      {chosen ? <><b>{chosen.number}</b><span className="ld-sample-text">{chosen.text ? ` · ${chosen.text}` : ""}</span></> : "Загрузка…"}
      <span className="ld-caret" aria-hidden="true">▾</span>
    </button>
    {open && <div className="ld-dd" onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setOpen(false); } }}>
      <input className="ld-dd-find" autoFocus placeholder={findText} aria-label="Найти пример" value={query} onChange={(event) => setQuery(event.target.value)} />
      <div role="listbox" aria-label="Примеры">
        {GROUPS.map(([group, title]) => {
          const items = found.filter((item) => item.group === group);
          return items.length ? <div key={group}>
            <div className="ld-dd-g">{title}</div>
            {items.map((item) => <button key={`${group}:${item.id}`} type="button" role="option" aria-selected={chosen?.id === item.id}
              className={chosen?.id === item.id ? "ld-dd-o on" : "ld-dd-o"} onClick={() => pick(item)}>
              <b>{item.number}</b><span className="ld-dd-t">{item.text}</span>
              <span className="ld-dd-m">{item.note || (item.at ? `напечатана ${formatMoment(item.at)}` : "")}</span>
            </button>)}
          </div> : null;
        })}
        {!found.length && <p className="ld-dd-empty">Ничего не нашлось</p>}
      </div>
    </div>}
  </div>;
}
