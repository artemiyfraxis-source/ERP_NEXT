import { useEffect, useState, type ReactNode } from "react";
import { failureText } from "./api";
import { formatMoment, formatNumber } from "./format";
import { formatServerClock } from "./serverTime";
import { vnaBenchApi, type VnaBenchIdent, type VnaHistoryRow } from "./vnaBenchApi";
import { type ReplaceSpec, type StandChain, type StandLink, type StandPart, type StandPort } from "./vnaStandModel";
import "./VnaStand.css";

/* Окно ВАЦ как сам стенд (концепция A «Схема стенда», docs/design/vna-bench-2026-12-21): поперёк экрана — «Порт 1 → переходы →
   ИЗДЕЛИЕ ← переходы ← Порт 2» так, как стоит на столе. Кабели портов с постоянными переходами — один тёмный блок «в
   калибровке» (их никто не меняет); пунктир за ним — плоскость калибровки. Каждое звено: номер · артикул · зав. № · ГРН ·
   настоящая серия разъёма. */

/** «заменить ▾» у звена: список подходящих по разъёмам с артикулом, зав. № и ГРН (переходы «Не используется» сюда не попадают). */
export function ReplaceMenu({ label, summary, items }: {
  label: string; summary: string;
  items: { key: string; number: string; text: string; note: string; on: boolean; pick: () => void; ident?: VnaBenchIdent }[];
}) {
  return <details className="vna-replace">
    <summary aria-label={label}>{summary} ▾</summary>
    <div className="vna-replace-menu" role="group" aria-label={label}>
      {items.map((entry) => <button key={entry.key || "direct"} type="button" aria-pressed={entry.on} className={entry.on ? "on" : ""}
        onClick={(event) => { (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open"); if (!entry.on) entry.pick(); }}>
        <b>{entry.number}</b><span className="vna-replace-cell" title={entry.ident?.article}>{entry.ident?.article ?? ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.serial_number ? `зав. № ${entry.ident.serial_number}` : ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.grn ? `ГРН ${entry.ident.grn}` : ""}</span>
        <span className="vna-replace-cell" title={entry.text}>{entry.text}</span>
        <span className="machine-muted">{entry.note}</span>
      </button>)}
    </div>
  </details>;
}

const replaceControl = (spec: ReplaceSpec | null): ReactNode => spec ? <ReplaceMenu label={spec.label} summary={spec.summary} items={spec.items} /> : null;

/** Звено пятью строками (владелец 21.12.2026: артикул — чтобы различать переходы, поэтому ничего не обрезается):
 *  номер жирным · артикул целиком · «зав. №» · «ГРН» · настоящая серия. Пара «метка значение» не рвётся; пустое — «—». */
function PartLines({ part }: { part: StandPart }) {
  return <>
    <b className="vna-stand-number">{part.number || "—"}</b>
    {part.article && <span className="vna-stand-article">{part.article}</span>}
    <span className="vna-stand-ident vna-stand-pair">зав. № {part.serial_number || "—"}</span>
    <span className="vna-stand-ident vna-stand-pair">ГРН {part.grn || "—"}</span>
    {part.text && <span className="vna-stand-text">{part.text}</span>}
  </>;
}

function PortBlock({ port, source }: { port: StandPort; source: StandChain["source"] }) {
  const known = port.cables.length > 0 || port.permanent.length > 0;
  return <div className="vna-stand-port" data-port={port.port}>
    <b>Порт {port.port}</b>
    {known ? <>
      {port.cables.map((cable, index) => <div key={`c${index}`} className="vna-stand-part">
        <span className="vna-stand-kind">кабель</span><PartLines part={cable} /></div>)}
      {port.permanent.map((adapter, index) => <div key={`p${index}`} className="vna-stand-part">
        <span className="vna-stand-kind">+ постоянный переход</span><PartLines part={adapter} /></div>)}
      <span className="vna-stand-calib">в калибровке</span>
    </> : <span className="vna-stand-kind">{source === "none" ? "ВАЦ" : "кабель не найден в карточке ВАЦ"}</span>}
  </div>;
}

function LinkCell({ link }: { link: StandLink }) {
  return <div className="vna-stand-cell vna-stand-link" data-auto={link.auto || undefined}>
    <span className="vna-stand-label"><span>Переход</span>{replaceControl(link.replace)}</span>
    <PartLines part={link} />
    {link.note && <span className="vna-stand-quiet">{link.note}</span>}
    {link.auto && <span className="vna-chip" data-tone="ok">подобран по разъёмам</span>}
  </div>;
}

/** Ширина группы до переноса: порт с пунктиром (206) + по 154 на переход со стрелкой; растёт пропорционально числу переходов. */
const halfSize = (links: number, arrow = 0) => ({ flexGrow: links, flexBasis: 206 + arrow + links * 154 });

/** Схема стенда. Изделия нет — в середине «Сканируйте изделие или СИ»; сеанса нет — кабели берутся из карточки ВАЦ.
 *  Три группы: порт 1 со своими переходами · изделие · переходы порта 2 с портом. Не помещаются — группа переносится целиком,
 *  а внутри группы переход уходит на вторую строку; ничего не обрезается. */
export function VnaStandChain({ chain }: { chain: StandChain }) {
  const arrow = (direction: "→" | "←", key: string) => <span key={`a-${key}`} className="vna-stand-arrow" aria-hidden="true">{direction}</span>;
  const slot = (node: ReactNode, direction: "→" | "←", key: string) => [arrow(direction, key), <div className="vna-stand-slot" key={key}>{node}</div>];
  const direct = (spec: ReplaceSpec | null) => spec
    ? <div className="vna-stand-cell vna-stand-direct"><span className="vna-stand-label">Без перехода</span>{replaceControl(spec)}</div> : null;
  const item = chain.item;
  const leftEmpty = direct(chain.left.length ? null : chain.direct.left);
  const rightEmpty = direct(chain.right.length ? null : chain.direct.right);
  return <section className="vna-stand" aria-label="Стенд">
    <div className="vna-stand-head"><b>Стенд</b><span className="machine-muted">что стоит на портах и что меряем</span>
      {chain.swap && <button type="button" className="link-button vna-stand-swap" aria-label="Поменять переходы портов местами" onClick={chain.swap}>⇄ поменять порты местами</button>}</div>
    <div className="vna-stand-chain" role="group" aria-label="Цепочка подключения">
      <div className="vna-stand-half" style={halfSize(chain.left.length + (leftEmpty ? 1 : 0))}>
        <PortBlock port={chain.ports[0]} source={chain.source} />
        <span className="vna-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
        {chain.left.flatMap((link) => slot(<LinkCell link={link} />, "→", link.key))}
        {leftEmpty && slot(leftEmpty, "→", "dl")}
      </div>
      <div className="vna-stand-mid">
        {arrow("→", "item")}
        <div className="vna-stand-slot vna-stand-slot-item">
          {item ? <div className="vna-stand-cell vna-stand-item">
            <span className="vna-stand-label">Изделие · {item.ends}</span>
            <h2 className="vna-stand-title">{item.title}</h2>
            {item.article && <span className="vna-stand-article">{item.article}</span>}
            {item.kind === "instrument" && <span className="vna-stand-ident vna-stand-pair">зав. № {item.serial_number || "—"}</span>}
            {item.kind === "instrument" && <span className="vna-stand-ident vna-stand-pair">ГРН {item.grn || "—"}</span>}
          </div> : <div className="vna-stand-cell vna-stand-empty">
            <span className="vna-stand-label">Что меряем</span>
            <h2 className="vna-stand-title">Сканируйте изделие или СИ</h2>
            <span className="vna-stand-ident">сторона А → порт 1, сторона Б → порт 2</span>
          </div>}
        </div>
      </div>
      <div className="vna-stand-half vna-stand-half-right" style={halfSize(chain.right.length + (rightEmpty ? 1 : 0), 24)}>
        {[...chain.right].reverse().flatMap((link) => slot(<LinkCell link={link} />, "←", link.key))}
        {rightEmpty && slot(rightEmpty, "←", "dr")}
        {arrow("←", "p2")}
        <span className="vna-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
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
  return <section className="vna-recent" aria-label="Последние замеры">
    <h3>Последние замеры</h3>
    {error ? <p className="vna-recent-note tone-warn" role="status">{error}</p>
      : rows === null ? <p className="vna-recent-note machine-muted" role="status">Загрузка…</p>
        : rows.length === 0 ? <p className="vna-recent-note machine-muted">Замеров на этом приборе пока нет — отсканируйте изделие.</p>
          : <table className="vna-recent-table"><thead><tr><th>Время</th><th>Изделие</th><th className="num">КСВН</th><th>Итог</th></tr></thead>
            <tbody>{rows.slice(0, limit).map((row) => {
              const word = VERDICT_WORD[row.verdict] ?? { word: "—", tone: "neutral" };
              return <tr key={row.id}>
                <td className="num">{whenText(row.measured_at)}</td>
                <td className="vna-recent-name" title={[row.product, row.item].filter(Boolean).join(" · ")}>{row.factory_number || row.serial_number || row.product || "—"}</td>
                <td className="num">{row.max_vswr != null ? formatNumber(row.max_vswr, { digits: 2 }) : "—"}</td>
                <td className={`tone-${word.tone}`}>{word.word}</td>
              </tr>;
            })}</tbody></table>}
  </section>;
}
