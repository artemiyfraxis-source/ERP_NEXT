import { createContext, memo, useContext, useRef, useState, type ReactNode } from "react";
import { plural, type PinUnit } from "./pinoutCheck";
import { connName, firstFreePin, occupiedPins, pinSpan, type EndValue, type PinConn, type PinRow, type SpliceLine } from "./tcGenPinTable";
import { lengthValue_, parseNumberInput_, sameWireEnd, type Side, type WireEnd, type TopologyMaterial, type TubePlacement } from "./tcGenLogic";
import { NumInput } from "./GenControls";
import "./pinTable.css";

/* «Распиновка и сростки» (владелец 25.10): одна таблица — строка на жилу, в ней оба конца. Конец выбирается в поле:
   контакт разъёма своей стороны (занятые помечены), сросток («С1» — выбрать тот же значит соединить), свободный конец.
   Под таблицей — сростки: состав, гильза, разъединение. Логика — tcGenPinTable.ts; состояние формы то же, что у схемы. */

/** Буква конца, которую читает человек, — по правилам карты (правила 7 — «Б», прежние — «В»; форма генератора подаёт свою).
 *  Ключи разъёмов («В1») и всё, по чему ищется строка, — не отсюда. */
export const PinEndLetter = createContext<(side: Side) => string>((side) => (side === "A" ? "А" : "В"));

function Swatch({ color, stripe }: { color: string | null; stripe: string | null }) {
  return <span className="pt-dot" aria-hidden="true" style={{ background: color || "var(--pin-free-bg)", boxShadow: stripe ? `inset 0 0 0 2px ${stripe}` : undefined }} />;
}

export type SleeveControl = {
  /** Гильза сростка: показывается, когда способ — опрессовка гильзой. */
  options: Array<{ id: string; label: string }>;
  valueOf: (spliceId: string) => string;
  onChange: (spliceId: string, compId: string) => void;
};

/** Число контактов разъёма в строке «Разъёмы по чертежу»: своё, из базы, по названию (подсказка) или не известно. */
const COUNT_FROM: Record<string, string> = { name: "по названию, проверьте", "": "число контактов не известно" };

/** Занятые контакты каждого разъёма — один раз на отрисовку таблицы, не на каждое из сотен полей выбора. */
type Occupancy = Map<string, { busy: Map<number, string[]>; free: number | null }>;

/** Список концов в одном поле выбора: до этого числа вариантов — полный, у крупных форм — только у поля под рукой. */
const LAZY_OPTIONS = 3000;
const armedSide = (armed: { hover: string; focus: string }, rowKey: string): Side | "both" | null => {
  const a = armed.hover === `${rowKey}|A` || armed.focus === `${rowKey}|A`;
  const b = armed.hover === `${rowKey}|B` || armed.focus === `${rowKey}|B`;
  return a && b ? "both" : a ? "A" : b ? "B" : null;
};

type RowShared = {
  rowCount: number; hasJumper: boolean; spliceIds: Array<{ id: string; label: string }>; hasDetails: boolean;
  api: { onEnd: (row: PinRow, side: Side, value: EndValue) => void; onJumper?: (row: PinRow) => void; onLength: (idx: number, mm: number) => void;
    arm: (kind: "hover" | "focus", key: string) => void; disarm: (kind: "hover" | "focus", key: string, pointerType?: string) => void };
};

/** Строка жилы: перерисовывается, только если изменилась она сама (`sig`), разъёмы (`connsKey`), занятость контактов (`occKey`),
 *  список сростков или поле выбора под рукой (`armed`). Остальные 77 строк правка одного поля не трогает. */
const PinRowView = memo(function PinRowView({ row, conns, occ, shared, armed }: { row: PinRow; sig: string; conns: PinConn[]; connsKey: string; occ: Occupancy; occKey: string;
  shared: RowShared; spliceKey: string; armed: Side | "both" | "all" | null; }) {
  const { rowCount, hasJumper, spliceIds, api } = shared;
  const sideRu = useContext(PinEndLetter);
  const select = (side: Side) => {
    const cell = row.cells[side];
    const sideConns = hasJumper ? conns : conns.filter((c) => c.side === side);
    const label = `Конец ${sideRu(side)} провода № ${row.num}`;
    const full = armed === "all" || armed === "both" || armed === side;
    const value = cell.value;
    const pinOf = (c: PinConn, pin: number) => {
      const who = (occ.get(c.id)?.busy.get(pin) || []).filter((n) => !(pin === (value.startsWith(`pin:${c.id}:`) ? Number(value.split(":")[2]) : 0) && n === row.num));
      return `${connName(c)} · контакт ${pin}${who.length ? ` — занят № ${who.join(", ")}` : ""}`;
    };
    // Крупная форма, поле не под рукой: в списке только то, что выбрано — полный список (сотни контактов у каждого из сотен
    // полей) появляется, когда на поле навели, встали фокусом или нажали.
    const current = (() => {
      if (value.startsWith("pin:")) {
        const [, id, pin] = value.split(":");
        const c = sideConns.find((item) => item.id === id);
        return c && pin !== "auto" ? <option value={value}>{pinOf(c, Number(pin))}</option> : null;
      }
      if (value.startsWith("sp:")) { const found = spliceIds.find((item) => `sp:${item.id}` === value); return found ? <option value={value}>{`Сросток ${found.label}`}</option> : null; }
      return null;
    })();
    return <div className="pt-end" style={cell.value === "lug" ? { flexDirection: "column", alignItems: "stretch" } : undefined}>
      <select aria-label={label} value={cell.value} className={cell.value === "" && sideConns.length ? "is-open" : undefined}
        {...(armed === "all" ? {} : {
          onPointerEnter: () => api.arm("hover", `${row.key}|${side}`), onPointerDown: () => api.arm("hover", `${row.key}|${side}`),
          onPointerLeave: (event: { pointerType?: string }) => api.disarm("hover", `${row.key}|${side}`, event.pointerType),
          onFocus: () => api.arm("focus", `${row.key}|${side}`), onBlur: () => api.disarm("focus", `${row.key}|${side}`) })}
        onChange={(event) => event.target.value === "jumper" ? api.onJumper?.(row) : api.onEnd(row, side, event.target.value)}>
        <option value="">{sideConns.length ? "— не задан —" : "— свободный —"}</option>
        {full ? sideConns.map((c) => {
          const free = occ.get(c.id)?.free ?? null;
          const count = pinSpan(c, rowCount);
          return <optgroup key={c.id} label={`${connName(c)}${c.conn ? ` · ${c.conn}` : ""}`}>
            {free != null && <option value={`pin:${c.id}:auto`}>{`${connName(c)} · первый свободный (${free})`}</option>}
            {Array.from({ length: count }, (_, k) => k + 1).map((pin) => <option key={pin} value={`pin:${c.id}:${pin}`}>{pinOf(c, pin)}</option>)}
          </optgroup>;
        }) : current}
        {full ? <optgroup label="Сростки">
          {spliceIds.map((s) => <option key={s.id} value={`sp:${s.id}`}>{`Сросток ${s.label}`}</option>)}
          <option value="new">+ Новый сросток</option>
        </optgroup> : null}
        <option value="tail">Свободный конец</option>
        {shared.hasDetails && <option value="lug">Наконечник</option>}
        {hasJumper && side === "B" && <option value="jumper">Перемычка в одном разъёме</option>}
      </select>
      {cell.extra.length > 0 && <small className="pt-extra" title="Ответвление: провод идёт ещё и на этот контакт">+ {cell.extra.join(", ")}</small>}
    </div>;
  };
  return <tr className={`${row.first ? "pt-first" : ""}${row.problems.length ? " has-problem" : ""}`}>
    <td className="pt-num">{row.num}</td>
    <td className="pt-wire"><div className="pt-wire-in"><Swatch color={row.color} stripe={row.stripe} /><span className="pt-wire-name" title={`${row.name}${row.colorName ? ` · ${row.colorName}` : ""}`}>{row.name || "провод"}{row.colorName && <small>{row.colorName}</small>}</span></div>
      {row.cells.A.value.startsWith("pin:") && row.cells.B.value.startsWith("pin:") && row.cells.A.value.split(":")[1] === row.cells.B.value.split(":")[1] && <small className="tone-info">Перемычка в одном разъёме</small>}
    </td>
    <td className="pt-len">{row.first
      ? <NumInput length aria-label={`Длина провода № ${row.num}`} value={row.length || ""} placeholder="—" onChange={(event) => api.onLength(row.idx, lengthValue_(event.target.value))} />
      : <span className="pt-same" title="Длина общая для жил одного кабеля">″</span>}</td>
    <td>{select("A")}</td>
    <td>{select("B")}</td>
  </tr>;
}, (a, b) => a.sig === b.sig && a.connsKey === b.connsKey && a.occKey === b.occKey && a.spliceKey === b.spliceKey && a.armed === b.armed
  && a.shared.rowCount === b.shared.rowCount && a.shared.hasJumper === b.shared.hasJumper && a.shared.hasDetails === b.shared.hasDetails);

export function PinoutTable({ summary, rows, conns, units, splices, spliceIds, sleeve, methodControl, endDetails, connectorActions, onJumper, onEnd, onLength, onLabel, onPinCount, onQuickPins, onSplit, onRemoveSplice, onRenameSplice }: {
  summary: string;
  rows: PinRow[];
  conns: PinConn[];
  units: PinUnit[];
  splices: SpliceLine[];
  /** Сростки по порядку для выбора: id и подпись. */
  spliceIds: Array<{ id: string; label: string }>;
  sleeve: SleeveControl | null;
  methodControl: ReactNode;
  endDetails?: (row: PinRow, side: Side) => ReactNode;
  connectorActions?: (id: string) => ReactNode;
  onJumper?: (row: PinRow) => void;
  onEnd: (row: PinRow, side: Side, value: EndValue) => void;
  onLength: (idx: number, mm: number) => void;
  /** Обозначение разъёма по чертежу («XS1»). */
  onLabel: (epId: string, label: string) => void;
  /** Контактов в корпусе, заданное технологом (разъём не из базы); пусто — из базы или по названию. */
  onPinCount?: (epId: string, value: string) => void;
  /** «Контакты по порядку» разъёма («1-48» или таблица из чертежа): итог для строки разъёма. */
  onQuickPins?: (epId: string, text: string, doubles?: boolean) => { note: string; error: boolean; confirm?: string };
  onSplit: (end: WireEnd) => void;
  onRemoveSplice: (id: string) => void;
  /** Своё название сростка по чертежу («Spl1»); пустое — по порядку («С1»). */
  onRenameSplice: (id: string, name: string) => void;
}) {
  const sideRu = useContext(PinEndLetter);
  const [quick, setQuick] = useState<Record<string, { text: string; note: string; error: boolean; confirm?: string }>>({});
  const runQuick = (epId: string, text: string, doubles = false) => {
    if (!onQuickPins) return;
    const result = onQuickPins(epId, text, doubles);
    setQuick((current) => ({ ...current, [epId]: { text: result.error ? text : "", ...result } }));
  };
  // Обработчики строк читают свежие свойства через ссылку: строки не должны перерисовываться из-за новых функций родителя.
  const latest = useRef({ onEnd, onJumper, onLength });
  latest.current = { onEnd, onJumper, onLength };
  // Полный список — у поля, где стоит фокус, и у поля под указателем (оба сразу: фокус не снимается, если мышь задела соседнее).
  const [armed, setArmed] = useState({ hover: "", focus: "" });
  const shared = useRef<RowShared["api"] | null>(null);
  if (!shared.current) {
    shared.current = {
      onEnd: (row, side, value) => latest.current.onEnd(row, side, value),
      onJumper: (row) => latest.current.onJumper?.(row),
      onLength: (idx, mm) => latest.current.onLength(idx, mm),
      arm: (kind, key) => setArmed((current) => (current[kind] === key ? current : { ...current, [kind]: key })),
      // Касание: pointerleave приходит сразу после pointerup, раньше фокуса, — список не сворачиваем, пока поле не потеряло фокус.
      disarm: (kind, key, pointerType) => {
        if (kind === "hover" && pointerType === "touch") return;
        setArmed((current) => (current[kind] !== key ? current : { ...current, [kind]: "", ...(kind === "focus" ? { hover: current.hover === key ? "" : current.hover } : {}) }));
      },
    };
  }
  const occupancy: Occupancy = new Map(conns.map((c) => [c.id, { busy: occupiedPins(c, units), free: firstFreePin(c, units) }]));
  const occKey = JSON.stringify([...occupancy].map(([id, item]) => [id, [...item.busy], item.free]));
  const connsKey = JSON.stringify(conns);
  const spliceKey = JSON.stringify(spliceIds);
  const weight = rows.length * 2 * conns.reduce((sum, c) => sum + pinSpan(c, rows.length), 0);
  const lazy = weight > LAZY_OPTIONS;
  const rowShared: RowShared = { rowCount: rows.length, hasJumper: !!onJumper, spliceIds, hasDetails: !!endDetails, api: shared.current };
  return <div className="pt" aria-label="Распиновка и сростки" role="group">
    <div className="pt-head">
      <span className="pt-summary" role="status" aria-live="polite">{summary}</span>
    </div>
    <div className="pt-conns" role="group" aria-label="Разъёмы по чертежу">
      {conns.map((c) => {
        const q = quick[c.id];
        const name = connName(c);
        return <div className="pt-conn" key={c.id} id={`pinout-table-${c.id}`} style={onQuickPins ? { flexBasis: "100%", flexWrap: "wrap" } : undefined}>
          <b className="ep-badge">{c.name ?? c.key}</b>
          <input aria-label={`Обозначение разъёма ${c.key}`} autoComplete="off" spellCheck={false} value={c.designation} placeholder="XS1, XP1…" onChange={(event) => onLabel(c.id, event.target.value)} />
          <span className="pt-conn-art" title={c.conn}>{c.conn || "разъём не выбран"}</span>
          {connectorActions?.(c.id)}
          {onPinCount && <>
            <NumInput integer min={1} style={{ width: 56 }} aria-label={`Контактов в разъёме ${name}`}
              title={c.countFrom === "base" ? `Контактов в корпусе: ${c.count}, из базы разъёмов` : "Контактов в корпусе: разъём не из базы — задайте по чертежу"}
              value={c.own || ""} placeholder={c.countFrom && c.countFrom !== "own" && c.count ? String(c.count) : "—"} onChange={(event) => onPinCount(c.id, event.target.value)} />
            {(c.countFrom === "name" || c.countFrom === "") && <small className="tone-warn" style={{ fontWeight: 600 }}>{c.countFrom === "name" ? `${c.count} — ${COUNT_FROM.name}` : COUNT_FROM[""]}</small>}
          </>}
          {onQuickPins && <>
            <input aria-label={`Контакты по порядку ${name}`} autoComplete="off" spellCheck={false} style={{ width: 96, fontWeight: 400 }}
              title="«1-48», «2, 5, 3» — по порядку на жилы без контакта этой стороны; таблица из чертежа (№ провода и контакт) — вставкой"
              placeholder={c.count ? `1-${c.count}` : "1-6, 8"} value={q?.text ?? ""}
              onChange={(event) => setQuick((current) => ({ ...current, [c.id]: { text: event.target.value, note: "", error: false } }))}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); runQuick(c.id, event.currentTarget.value); } }}
              onPaste={(event) => { const text = event.clipboardData.getData("text"); if (/[\n\t]/.test(text.trim())) { event.preventDefault(); runQuick(c.id, text); } }} />
            <button type="button" className="secondary small" disabled={!(q?.text || "").trim()} onClick={() => runQuick(c.id, q?.text || "")}>Расставить</button>
            {q?.note && <small className={q.error ? "tone-danger" : "tone-ok"} role={q.error ? "alert" : "status"}>{q.note}</small>}
            {q?.confirm && <button type="button" className="secondary small" onClick={() => runQuick(c.id, q.text, true)}>{q.confirm}</button>}
          </>}
        </div>;
      })}
    </div>
    <div className="pt-scroll">
      <table className="pt-table">
        <thead><tr><th scope="col" className="pt-num">№</th><th scope="col">Провод</th><th scope="col" className="pt-len">Длина, мм</th><th scope="col">Конец А</th><th scope="col">Конец {sideRu("B")}</th></tr></thead>
        <tbody>
          {rows.map((row) => [
            <PinRowView key={row.key} row={row} sig={JSON.stringify(row)} conns={conns} connsKey={connsKey} occ={occupancy} occKey={occKey} shared={rowShared} spliceKey={spliceKey}
              armed={!lazy ? "all" : armedSide(armed, row.key)} />,
            (row.cells.A.value === "lug" || row.cells.B.value === "lug") && <tr key={`${row.key}-lugs`}><td colSpan={5}>
              {endDetails?.(row, "A")}{endDetails?.(row, "B")}
            </td></tr>,
            row.problems.length > 0 && <tr key={`${row.key}!`} className="pt-note"><td /><td colSpan={4}>{row.problems.map((text) => <span className="tone-danger" key={text}>{text}</span>)}</td></tr>,
            (row.notes?.length ?? 0) > 0 && <tr key={`${row.key}i`} className="pt-note"><td /><td colSpan={4}>{row.notes!.map((text) => <span className="tone-info" key={text}>{text}</span>)}</td></tr>,
          ])}
        </tbody>
      </table>
    </div>
    <div className="pt-splices">
      <div className="pt-splices-head"><b>Сростки</b>{methodControl}</div>
      {!splices.length && <p className="pt-none">Сростков нет. Выберите «+ Новый сросток» у конца провода, затем «Сросток С1» у остальных концов — они соединятся.</p>}
      {splices.map((line) => <div className="pt-splice" key={line.id}>
        <input className="pt-splice-name" aria-label={`Название сростка ${line.label}`} title="Название сростка по чертежу (Spl1); пусто — по порядку" value={line.name} placeholder={line.label}
          onChange={(event) => onRenameSplice(line.id, event.target.value)} />
        <span className="pt-splice-count">{line.ends.length} {plural(line.ends.length, "конец", "конца", "концов")}</span>
        {sleeve ? <select className="pt-sleeve" aria-label={`Гильза ${line.label}`} value={sleeve.valueOf(line.id)} onChange={(event) => sleeve.onChange(line.id, event.target.value)}>
          <option value="">— гильза не выбрана —</option>
          {sleeve.options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select> : <span />}
        <button type="button" className="btn-remove" title={`Разъединить ${line.label}: концы станут не заданными`} aria-label={`Разъединить ${line.label}`} onClick={() => onRemoveSplice(line.id)}>×</button>
        <span className="pt-splice-ends">{line.ends.map((item) => <span className="pt-chip" key={`${item.end.idx}.${item.end.unit}${item.end.side}`}>
          <span>№ {item.num} {item.text} · {sideRu(item.end.side)}</span>{item.where && <small>{item.where}</small>}
          <button type="button" className="btn-remove" title={`Убрать из ${line.label}`} aria-label={`Убрать № ${item.num} конец ${sideRu(item.end.side)} из ${line.label}`} onClick={() => onSplit(item.end)}>×</button>
        </span>)}</span>
        {line.problem && <small className="tone-danger pt-splice-problem">{line.problem}</small>}
      </div>)}
    </div>
  </div>;
}

export type MaterialOption = { label: string; material: TopologyMaterial };
const materialKey = (m: TopologyMaterial) => "compId" in m ? `kit:${m.compId}` : `art:${m.art}`;

/** Both catalog materials and kit rows retain their identity in the C1 contract. */
export function TopologyMaterialSelect({ label, value, options, onChange }: {
  label: string; value: TopologyMaterial; options: MaterialOption[]; onChange: (value: TopologyMaterial) => void;
}) {
  const key = materialKey(value);
  const choices = [...new Map(options.map((o) => [materialKey(o.material), o])).values()];
  const listed = choices.some((o) => materialKey(o.material) === key);
  return <div className="gfield">
    <select aria-label={label} style={{ minHeight: 40 }} value={listed ? key : "article"}
      onChange={(event) => onChange(choices.find((o) => materialKey(o.material) === event.target.value)?.material ?? { art: "", name: "" })}>
      {choices.map((o) => <option key={materialKey(o.material)} value={materialKey(o.material)}>{o.label}</option>)}
      <option value="article">Указать артикул</option>
    </select>
    {!listed && <>
      <input style={{ minHeight: 40 }} aria-label={`${label}: артикул`} placeholder="Артикул" value={"art" in value ? value.art : ""}
        onChange={(event) => onChange({ art: event.target.value, name: "name" in value ? value.name : "" })} />
      <input style={{ minHeight: 40 }} aria-label={`${label}: название`} placeholder="Название" value={"name" in value ? value.name : ""}
        onChange={(event) => onChange({ art: "art" in value ? value.art : "", name: event.target.value })} />
    </>}
  </div>;
}

type TubeTarget = { label: string; target: TubePlacement["target"]; ends: WireEnd[] };
const targetKey = (t: TubePlacement["target"]) => t.kind === "splice" ? `splice:${t.spliceId}` : `${t.kind}:${t.end.idx}:${t.end.unit}:${t.end.side}`;
const endKey = (e: WireEnd) => `${e.idx}:${e.unit}:${e.side}`;

export function TopologyTubes({ tubes, materials, targets, endLabel, onChange, onAdd }: {
  tubes: TubePlacement[]; materials: MaterialOption[]; targets: TubeTarget[];
  endLabel: (end: WireEnd) => string; onChange: (tubes: TubePlacement[]) => void; onAdd: () => void;
}) {
  const patch = (id: string, change: Partial<TubePlacement>) => onChange(tubes.map((t) => t.id === id ? { ...t, ...change } : t));
  return <section className="gsec full" aria-label="Трубки по месту установки">
    <div className="gsec-head"><h3>Трубки по месту установки</h3>
      <button type="button" className="secondary small" style={{ minHeight: 40 }} disabled={!targets.length} onClick={onAdd}>Добавить трубку</button></div>
    {!tubes.length && <p className="pt-none">Добавьте трубку на ветвь, сросток или паяльную чашку.</p>}
    {tubes.map((tube, i) => {
      const target = targets.find((t) => targetKey(t.target) === targetKey(tube.target));
      const access = tube.preloadEnd ?? (tube.target.kind !== "splice" ? tube.target.end : undefined);
      return <div key={tube.id} className="form-grid" role="group" aria-label={`Трубка ${i + 1}`}>
        <div className="gfield"><span>Материал</span><TopologyMaterialSelect label={`Материал трубки ${i + 1}`} value={tube.material} options={materials} onChange={(material) => patch(tube.id, { material })} /></div>
        <label className="gfield"><span>Длина, мм</span><NumInput style={{ minHeight: 40 }} aria-label={`Длина трубки ${i + 1}, мм`} min={0.01} value={tube.lengthMm || ""} onChange={(e) => patch(tube.id, { lengthMm: parseNumberInput_(e.target.value).value || 0 })} /></label>
        <label className="gfield"><span>Количество</span><NumInput integer min={1} style={{ minHeight: 40 }} aria-label={`Количество трубок ${i + 1}`} value={tube.count || ""} onChange={(e) => patch(tube.id, { count: parseNumberInput_(e.target.value).value || 0 })} /></label>
        <label className="gfield"><span>Место установки</span><select style={{ minHeight: 40 }} aria-label={`Место трубки ${i + 1}`} value={targetKey(tube.target)} onChange={(e) => {
          const picked = targets.find((t) => targetKey(t.target) === e.target.value);
          if (picked) patch(tube.id, { target: picked.target, preloadEnd: tube.phase === "preload" ? picked.ends[0] : undefined });
        }}>
          {!target && <option value={targetKey(tube.target)}>Место удалено — выберите заново</option>}
          {targets.map((t) => <option key={targetKey(t.target)} value={targetKey(t.target)}>{t.label}</option>)}
        </select></label>
        <label className="gfield"><span>Порядок установки</span><select style={{ minHeight: 40 }} aria-label={`Порядок установки трубки ${i + 1}`} value={tube.phase} onChange={(e) => {
          const phase = e.target.value as TubePlacement["phase"];
          patch(tube.id, { phase, preloadEnd: phase === "preload" ? target?.ends[0] : undefined });
        }}><option value="preload">Надеть до соединения</option><option value="afterJoin">После соединения</option></select></label>
        {tube.phase === "preload" && <label className="gfield"><span>Конец для надевания</span><select style={{ minHeight: 40 }} aria-label={`Конец надевания трубки ${i + 1}`} value={access ? endKey(access) : ""} onChange={(e) => patch(tube.id, { preloadEnd: target?.ends.find((end) => endKey(end) === e.target.value) })}>
          {(!access || !target?.ends.some((end) => sameWireEnd(end, access))) && <option value={access ? endKey(access) : ""}>Выберите конец</option>}
          {(target?.ends || []).map((end) => <option key={endKey(end)} value={endKey(end)}>{endLabel(end)}</option>)}
        </select></label>}
        <button type="button" className="btn-link" style={{ minHeight: 40 }} aria-label={`Удалить трубку ${i + 1}`} onClick={() => onChange(tubes.filter((t) => t.id !== tube.id))}>Удалить трубку</button>
      </div>;
    })}
  </section>;
}
