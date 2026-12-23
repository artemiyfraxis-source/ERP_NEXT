import { useEffect, useRef, useState, type ReactNode } from "react";
import { failureText } from "../api";
import { formatMoment, formatNumber } from "../format";
import { formatServerClock } from "../serverTime";
import { vnaBenchApi, type VnaBenchIdent, type VnaHistoryRow } from "./vnaBenchApi";
import { REGISTRY_HREF, type ReplaceItem, type ReplaceSpec, type StandChain, type StandLink, type StandPart, type StandPort } from "./vnaStandModel";

/* Окно ВАЦ как сам стенд (концепция A «Схема стенда», docs/design/vna-bench-2026-12-21): поперёк экрана — «Порт 1 → переходы →
   ИЗДЕЛИЕ ← переходы ← Порт 2» так, как стоит на столе. Кабели портов с постоянными переходами — один тёмный блок «в
   калибровке» (их никто не меняет); пунктир за ним — плоскость калибровки. Каждое звено: номер · артикул · зав. № · ГРН ·
   настоящая серия. Не помещается в одну строку (три перехода на сторону или узкий экран) — переходы каждой стороны идут
   столбиком под своим портом: порт 1 | изделие | порт 2, оба порта всегда на экране (VNA-T1b). */

/** «заменить ▾» у звена: список подходящих по разъёмам с артикулом, зав. № и ГРН (переходы «Не используется» сюда не попадают). */
export function ReplaceMenu({ label, summary, items }: {
  label: string; summary: string;
  items: { key: string; number: string; text: string; note: string; on: boolean; pick: () => void; ident?: VnaBenchIdent }[];
}) {
  return <details className="vnac-replace">
    <summary aria-label={label}>{summary} ▾</summary>
    <div className="vnac-replace-menu" role="group" aria-label={label}>
      {items.map((entry) => <button key={entry.key || "direct"} type="button" aria-pressed={entry.on} className={entry.on ? "on" : ""}
        onClick={(event) => { (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open"); if (!entry.on) entry.pick(); }}>
        <b>{entry.number}</b><span className="vnac-replace-cell" title={entry.ident?.article}>{entry.ident?.article ?? ""}</span>
        <span className="vnac-replace-cell machine-muted">{entry.ident?.serial_number ? `зав. № ${entry.ident.serial_number}` : ""}</span>
        <span className="vnac-replace-cell machine-muted">{entry.ident?.grn ? `ГРН ${entry.ident.grn}` : ""}</span>
        <span className="vnac-replace-cell" title={entry.text}>{entry.text}</span>
        <span className="machine-muted">{entry.note}</span>
      </button>)}
    </div>
  </details>;
}

/** Подходящие на место звена — таблицей, одно значение в колонке, «поставить» в строке (VNA-T1b). Стоящий сейчас — «стоит». */
export function ReplaceTable({ label, items }: { label: string; items: ReplaceItem[] }) {
  const notes = items.some((entry) => entry.note);
  return <table className="vnac-replace-table" aria-label={label}>
    <thead><tr><th scope="col">Номер</th><th scope="col">Артикул</th><th scope="col">Зав. №</th><th scope="col">ГРН</th><th scope="col">Разъёмы</th>
      {notes && <th scope="col">Поправка</th>}<th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
    <tbody>{items.map((entry) => <tr key={entry.key || "direct"} className={entry.on ? "on" : undefined}>
      <td><b>{entry.number}</b></td>
      <td>{entry.ident?.article || (entry.key ? "—" : "")}</td>
      <td>{entry.ident?.serial_number || (entry.key ? "—" : "")}</td>
      <td>{entry.ident?.grn || (entry.key ? "—" : "")}</td>
      <td>{entry.text}</td>
      {notes && <td className="machine-muted">{entry.note}</td>}
      <td>{entry.on ? <span className="machine-muted">стоит</span>
        : <button type="button" className="secondary small" onClick={(event) => {
          (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open");
          entry.pick();
        }}>поставить</button>}</td>
    </tr>)}</tbody>
  </table>;
}

/** Зав. № и ГРН одной компактной строкой (пара «метка значение» не рвётся; пустое — «—»): видны без наведения. */
function Idents({ part }: { part: VnaBenchIdent }) {
  return <span className="vnac-stand-idents">
    <span className="vnac-stand-ident vnac-stand-pair">зав. № {part.serial_number || "—"}</span>
    <span className="vnac-stand-ident vnac-stand-pair">ГРН {part.grn || "—"}</span>
  </span>;
}

/** Звено (владелец 21.12.2026: артикул — чтобы различать переходы, поэтому ничего не обрезается): номер жирным, артикул
 *  целиком, зав. № и ГРН одной строкой, настоящая серия. */
function PartLines({ part }: { part: StandPart }) {
  return <span className="vnac-stand-lines">
    <span className="vnac-stand-name"><b className="vnac-stand-number">{part.number || "—"}</b>
      {part.article && <span className="vnac-stand-article">{part.article}</span>}</span>
    <Idents part={part} />
    {part.text && <span className="vnac-stand-text">{part.text}</span>}
  </span>;
}

/** Тёмный блок порта не выше карточки перехода: «Порт 1 · в калибровке», кабель и постоянный переход — по строке «номер ·
 *  артикул» и строке «зав. № · ГРН». */
function PortBlock({ port, source }: { port: StandPort; source: StandChain["source"] }) {
  const known = port.cables.length > 0 || port.permanent.length > 0;
  const line = (part: StandPart, kind: string, key: string) => <div key={key} className="vnac-stand-part">
    <span className="vnac-stand-name"><span className="vnac-stand-kind">{kind}</span><b className="vnac-stand-number">{part.number || "—"}</b>
      {part.article && <span className="vnac-stand-article">{part.article}</span>}</span>
    <Idents part={part} />
  </div>;
  return <div className="vnac-stand-port" data-port={port.port}>
    <div className="vnac-stand-port-head"><b>Порт {port.port}</b>{known && <span className="vnac-stand-calib">в калибровке</span>}</div>
    {known ? <>
      {port.cables.map((cable, index) => line(cable, "кабель", `c${index}`))}
      {port.permanent.map((adapter, index) => line(adapter, "+ переход", `p${index}`))}
    </> : <span className="vnac-stand-kind">{source === "none" ? "ВАЦ" : "кабель не найден в карточке ВАЦ"}</span>}
  </div>;
}

/** Звено с заменой: вся карточка — место нажатия (≥ 44 px, без наведения), под ней — подходящие строками. */
function Pickable({ spec, className, fault, children }: { spec: ReplaceSpec; className: string; fault?: boolean; children: ReactNode }) {
  return <details className={`${className} vnac-stand-pick`} data-fault={fault || undefined}>
    <summary>{children}</summary>
    <div className="vnac-replace-menu" role="group" aria-label={spec.label}><ReplaceTable label={spec.label} items={spec.items} /></div>
  </details>;
}

function LinkCell({ link }: { link: StandLink }) {
  const body = <>
    <span className="vnac-stand-label"><span>Переход</span>{link.replace && <span className="vnac-stand-cue">{link.replace.summary} ▾</span>}</span>
    <PartLines part={link} />
    {link.fault && <span className="vnac-stand-fault" role="status">{link.fault}</span>}
    {link.note && <span className="vnac-stand-quiet"><span>{link.fault ? "нет другого подходящего" : link.note}</span>
      {" "}<a href={REGISTRY_HREF} target="_blank" rel="noreferrer">{link.fault ? "проверьте реестр СИ" : "реестр СИ"}</a></span>}
  </>;
  return link.replace ? <Pickable spec={link.replace} className="vnac-stand-cell vnac-stand-link" fault={Boolean(link.fault)}>{body}</Pickable>
    : <div className="vnac-stand-cell vnac-stand-link" data-fault={link.fault ? true : undefined}>{body}</div>;
}

/** Нужная ширина схемы в одну строку: порт с пунктиром, звено со стрелкой, изделие. Меньше — переходы столбиком под портом. */
const rowWidth = (links: number) => 2 * 214 + links * 170 + 260;

/** Схема стенда. Изделия нет — в середине «Сканируйте изделие или СИ»; сеанса нет — кабели берутся из карточки ВАЦ. */
export function VnaStandChain({ chain }: { chain: StandChain }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => setWidth(Math.round(entries[0]?.contentRect.width ?? 0)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const most = Math.max(chain.left.length, chain.right.length);
  const layout = most >= 3 || (width > 0 && width < rowWidth(chain.left.length + chain.right.length)) ? "stacked" : "row";
  const arrow = (direction: "→" | "←", key: string) => <span key={`a-${key}`} className="vnac-stand-arrow" aria-hidden="true">{direction}</span>;
  const slot = (node: ReactNode, direction: "→" | "←", key: string) => [arrow(direction, key), <div className="vnac-stand-slot" key={key}>{node}</div>];
  const block = chain.block;
  // Пустая сторона: «добавить переход» (есть что поставить) или жёлтое «не хватает перехода» (отказ плана «no_adapter»).
  const empty = (side: "left" | "right") => {
    const spec = chain.direct[side];
    const missing = block?.kind === "incomplete" && block.side === side;
    if (!spec && !missing) return null;
    const body = <>
      <span className="vnac-stand-label"><span>{missing ? "Нет перехода" : "Без перехода"}</span>{spec && <span className="vnac-stand-cue">{spec.summary} ▾</span>}</span>
      {missing && <span className="vnac-stand-missing-text">{block.cause}</span>}
      {missing && !spec && <span className="vnac-stand-quiet"><span>подходящего на складе СИ нет</span>{" "}
        <a href={REGISTRY_HREF} target="_blank" rel="noreferrer">проверьте реестр СИ</a></span>}
    </>;
    const className = `vnac-stand-cell vnac-stand-direct${missing ? " vnac-stand-missing" : ""}`;
    return spec ? <Pickable spec={spec} className={className}>{body}</Pickable> : <div className={className}>{body}</div>;
  };
  const item = chain.item;
  const leftEmpty = chain.left.length ? null : empty("left");
  const rightEmpty = chain.right.length ? null : empty("right");
  return <section className="vnac-stand" aria-label="Стенд">
    <div className="vnac-stand-head"><b>Стенд</b><span className="machine-muted">что стоит на портах и что меряем</span>
      {chain.swap && <button type="button" className="link-button vnac-stand-swap" aria-label="Поменять переходы портов местами" onClick={chain.swap}>⇄ поменять порты местами</button>}</div>
    <div ref={ref} className="vnac-stand-chain" data-layout={layout} role="group" aria-label="Цепочка подключения">
      <div className="vnac-stand-side vnac-stand-side-1">
        <PortBlock port={chain.ports[0]} source={chain.source} />
        <span className="vnac-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
        {chain.left.flatMap((link) => slot(<LinkCell link={link} />, "→", link.key))}
        {leftEmpty && slot(leftEmpty, "→", "dl")}
      </div>
      <div className="vnac-stand-mid">
        {arrow("→", "item")}
        <div className="vnac-stand-slot vna-stand-slot-item">
          {item ? <div className="vnac-stand-cell vnac-stand-item">
            <span className="vnac-stand-label">{item.kind === "instrument" ? "Проверяемый СИ" : "Изделие"} · {item.ends}</span>
            <h2 className="vnac-stand-title">{item.title}</h2>
            {item.article && <span className="vnac-stand-article">{item.article}</span>}
            {item.kind === "instrument" && <Idents part={item} />}
          </div> : <div className="vnac-stand-cell vnac-stand-empty">
            <span className="vnac-stand-label">Что меряем</span>
            <h2 className="vnac-stand-title">Сканируйте изделие или СИ</h2>
            <span className="vnac-stand-ident">сторона А → порт 1, сторона Б → порт 2</span>
          </div>}
        </div>
        {arrow("←", "item-r")}
      </div>
      <div className="vnac-stand-side vnac-stand-side-2">
        {/* От изделия к порту 2: звено, стрелка к изделию, следующее звено… (стрелка от изделия — в середине). */}
        {[...(rightEmpty ? [{ key: "dr", node: rightEmpty }] : []), ...[...chain.right].reverse().map((link) => ({ key: link.key, node: <LinkCell link={link} /> }))]
          .flatMap((entry) => [<div className="vnac-stand-slot" key={entry.key}>{entry.node}</div>, arrow("←", entry.key)])}
        <span className="vnac-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
        <PortBlock port={chain.ports[1]} source={chain.source} />
      </div>
    </div>
  </section>;
}

/** Сегодняшний замер — «14:12», прежний — «20.12 14:12». */
const whenText = (moment: string): string => {
  const full = formatMoment(moment);
  return full.slice(0, 5) === formatMoment(new Date().toISOString()).slice(0, 5) ? formatServerClock(moment) : full;
};

const VERDICT_WORD: Record<string, { word: string; tone: string }> = {
  pass: { word: "Годен", tone: "ok" }, fail: { word: "Не годен", tone: "danger" }, border: { word: "На границе", tone: "warn" },
  held: { word: "Ждёт контролёра", tone: "warn" }, not_assessed: { word: "Не оценено", tone: "warn" },
};

/** «Последние замеры» (журнал ВАЦ, новые сверху). Здесь же позже встанет очередь ОТК — этот блок её место. */
export function RecentMeasures({ refresh, limit = 8 }: { refresh: string; limit?: number }) {
  const [rows, setRows] = useState<VnaHistoryRow[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => vnaBenchApi.history()).then((result) => { if (active) { setRows(result?.rows ?? []); setError(""); } })
      .catch((reason) => { if (active) setError(failureText(reason, "Не удалось прочитать журнал замеров")); });
    return () => { active = false; };
  }, [refresh]);
  return <section className="vnac-recent" aria-label="Последние замеры">
    <h3>Последние замеры</h3>
    {error ? <p className="vnac-recent-note tone-warn" role="status">{error}</p>
      : rows === null ? <p className="vnac-recent-note machine-muted" role="status">Загрузка…</p>
        : rows.length === 0 ? <p className="vnac-recent-note machine-muted">Замеров на этом приборе пока нет — отсканируйте изделие.</p>
          : <table className="vnac-recent-table"><thead><tr><th>Время</th><th>Изделие</th><th className="num">КСВН</th><th>Итог</th></tr></thead>
            <tbody>{rows.slice(0, limit).map((row) => {
              const word = VERDICT_WORD[row.verdict] ?? { word: "—", tone: "neutral" };
              return <tr key={row.id}>
                <td className="num">{whenText(row.measured_at)}</td>
                <td className="vnac-recent-name" title={[row.product, row.item].filter(Boolean).join(" · ")}>{row.factory_number || row.serial_number || row.product || "—"}</td>
                <td className="num">{row.max_vswr != null ? formatNumber(row.max_vswr, { digits: 2 }) : "—"}</td>
                <td className={`tone-${word.tone}`}>{word.word}</td>
              </tr>;
            })}</tbody></table>}
  </section>;
}
