import { useEffect, useState } from "react";
import {
  fulfillmentApi,
  type FulfillmentCandidate,
} from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { CANDIDATE_LEGEND, candidateTone, matchText } from "./stockCandidates";
import { supplyApi, type SupplyLine } from "./supplyApi";
import { message } from "./projectsShared";
import { formatQty } from "./format";
import { serverDay, shopToday } from "./serverTime";
import "./projectSupply.css";

/* «Стадия» одним словом (владелец 12.10.2026): счётчики сверху идут в том же порядке и тех же цветах. */
const SUPPLY_STATES: Array<[key: string, label: string, tone: string]> = [
  ["short", "Не хватает", "danger"], ["procurement", "В закупке", "warn"], ["outside", "Куплено вне системы", "neutral"],
  ["stock", "Со склада", "info"], ["kitting", "В комплектации", "ok"], ["issued", "Выдано в производство", "ok"],
  ["received", "Принято на склад", "ok"],
];

/* Ширина экрана: ниже 1600 px разбивка «Без ГРН / В закупке / В комплектации» скрыта (она в «Колонки»). */
const WIDE_SCREEN = 1600;
/* «КБ1, КБ2, КБ3»; больше трёх — «КБ1, КБ2 +38», полный список — в подсказке. */
export function kbsText(kbs: string[]): string {
  return kbs.length > 3 ? `${kbs.slice(0, 2).join(", ")} +${kbs.length - 2}` : kbs.join(", ");
}

type Maybe = { items: FulfillmentCandidate[]; more: number };

/* «Снабжение»: Нужно / Свободно / Без ГРН / В закупке / Не хватает по каждой позиции. Позиции, где не хватает, отмечаются
   галочкой, и одна кнопка «Заказать недостающее» оформляет на них заявки на закупку (ничего не отмечено — на все).
   Тому, кому открыт склад, строки нехватки окрашены «Возможно есть» — как в комплектации. */
export function SupplyTab({ project, canOrder, canSeeStock, deadline }: {
  project: string; canOrder: boolean; canSeeStock: boolean; deadline?: string | null;
}) {
  const lineKey = (line: SupplyLine) => line.key || line.art;
  const choiceLabel = (line: SupplyLine) => lineKey(line) !== line.art ? `${line.art} (${line.unit})` : line.art;
  const [lines, setLines] = useState<SupplyLine[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const today = shopToday();
  // Прошедший дедлайн проекта в «Срок закупки» не подставляем: сервер такой срок отклонит.
  const deadlinePast = Boolean(deadline) && (deadline || "").slice(0, 10) < today;
  const [until, setUntil] = useState(deadline && !deadlinePast ? deadline.slice(0, 10) : "");
  const untilPast = Boolean(until) && until < today;
  const [narrow] = useState(() => typeof window !== "undefined" && Boolean(window.matchMedia?.(`(max-width: ${WIDE_SCREEN - 1}px)`).matches));
  const [ordering, setOrdering] = useState(false);
  const [result, setResult] = useState<{ text: string; bad: boolean } | null>(null);
  // «Возможно есть»: one request for the positions short of stock; a failure leaves the column empty.
  const [maybe, setMaybe] = useState<Map<string, Maybe> | null>(null);
  function load() {
    return supplyApi.lines(project).then((answer) => setLines(answer.lines)).catch((reason) => setError(message(reason, "Сервер не ответил.")));
  }
  useEffect(() => { void load(); }, [project]);  // eslint-disable-line react-hooks/exhaustive-deps
  const wanted = (lines ?? []).filter((line) => Number(line.short) > 0);
  const wantedKey = wanted.map((line) => `${lineKey(line)}\u0000${line.short}`).join("\u0001");
  useEffect(() => {
    if (!canSeeStock || !wanted.length) { setMaybe(null); return; }
    let alive = true;
    setMaybe(null);
    fulfillmentApi.candidatesFor(project, wanted.map((line) => ({ article: line.art, name: line.name, unit: line.unit })))
      .then((answer) => { if (alive) setMaybe(new Map(answer.positions.map((item) => [item.article, { items: item.candidates, more: item.more }]))); })
      .catch(() => { if (alive) setMaybe(new Map()); });
    return () => { alive = false; };
  }, [project, canSeeStock, wantedKey]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (error) return <div className="empty">{error}</div>;
  if (!lines) return <div className="empty">Считаю по заявкам и закупке…</div>;
  if (!lines.length) return <div className="empty">В спецификации проекта нет позиций с артикулом.</div>;
  const isShort = (line: SupplyLine) => Number(line.short) > 0;
  const shortLines = lines.filter(isShort);
  const chosen = shortLines.filter((line) => picked.has(lineKey(line)));
  const count = chosen.length || shortLines.length;
  const zeroDash = (value: string) => Number(value) ? value : "—";
  // Единица внутри числа («40 шт»): колонки «Ед.» на экране нет.
  const qty = (value: string, line: SupplyLine) => Number(value) ? formatQty(value, line.unit) : "—";
  // «Готово · без ГРН»: партию к строке привязывает её закупщик — подсказка говорит, где.
  const grnHint = (line: SupplyLine) => {
    const row = line.rows.find((item) => item.status.endsWith("без ГРН"));
    return row ? `ГРН привязывает закупщик: Закупка → Мои позиции → ${row.source_id} → «Привязать ГРН»` : "";
  };
  const stateHint = (line: SupplyLine) => [line.state_hint, line.rows.length ? `Цепочка: ${line.stage}` : "", grnHint(line)]
    .filter(Boolean).join("\n");
  // «Не хватает» без числа: число — в колонке «Не хватает» и в подсказке.
  const stageText = (line: SupplyLine) => line.state === "short" ? "Не хватает" : line.state_label || line.stage;
  const offered = (line: SupplyLine) => (isShort(line) && maybe ? maybe.get(line.art) : undefined);
  const candTone = (line: SupplyLine) => {
    const found = offered(line);
    return found ? candidateTone(Number(line.short), found.items) : null;
  };

  function toggle(art: string, on: boolean) {
    setPicked((current) => {
      const next = new Set(current);
      if (on) next.add(art); else next.delete(art);
      return next;
    });
  }

  async function order() {
    setOrdering(true);
    setResult(null);
    try {
      const answer = await supplyApi.orderMissing(project, { articles: chosen.map(lineKey), deadline: until || undefined });
      setResult({ text: answer.message, bad: false });
      setPicked(new Set());
      await load();
    } catch (reason) {
      setResult({ text: message(reason, "Заявки не созданы."), bad: true });
    } finally {
      setOrdering(false);
    }
  }

  const columns: DataColumn<SupplyLine>[] = [
    ...(canOrder ? [{ key: "pick", title: "Заказ", width: 56, value: (line: SupplyLine) => (picked.has(lineKey(line)) ? 1 : 0),
      render: (line: SupplyLine) => isShort(line)
        ? <label className="sel-hit"><input type="checkbox" aria-label={`Заказать ${choiceLabel(line)}`} checked={picked.has(lineKey(line))} onChange={(event) => toggle(lineKey(line), event.target.checked)} /></label>
        : null }] : []),
    { key: "art", title: "Артикул КД", width: 130, wrap: true, value: (line) => line.art, render: (line) => <strong>{choiceLabel(line)}</strong> },
    // Источник имени — подсказкой (справочник / склад / спецификация / сайт); без имени — «—» и почему.
    { key: "name", title: "Наименование", width: 210, value: (line) => line.name, wrap: true,
      render: (line) => line.name
        ? <span title={line.name_hint || undefined}>{line.name}</span>
        : <span className="supply-unknown" title={line.name_hint || undefined}>— <small>артикул неизвестен</small></span> },
    // «Стадия» одним словом сразу за именем (владелец 12.10.2026): цифры за ней — в подсказке.
    { key: "stage", title: "Стадия", width: 110, wrap: true, filter: true, value: (line) => stageText(line),
      render: (line) => <span className={`tone-${line.state_tone || "neutral"}`} title={stateHint(line) || undefined}>{stageText(line)}</span> },
    { key: "need", title: "Нужно", width: 84, value: (line) => line.need, numeric: true, render: (line) => qty(line.need, line) },
    { key: "free", title: "Свободно", width: 84, value: (line) => zeroDash(line.free), numeric: true, render: (line) => qty(line.free, line), hint: "Свободно на складе, с резервами самого проекта" },
    // Ключевые — до «Возможно есть» (влезают в 16"), разбивка «Без ГРН / В закупке / В комплектации» — за ней.
    { key: "short", title: "Не хватает", width: 100, value: (line) => zeroDash(line.short), numeric: true,
      render: (line) => isShort(line) ? <strong className="tone-danger">{qty(line.short, line)}</strong> : <span className="muted">—</span> },
    ...(canSeeStock ? [{ key: "maybe", title: "Возможно есть", width: 190, wrap: true,
      hint: "Партии склада, которые могут быть этой позицией: тот же артикул или похожий",
      value: (line: SupplyLine) => offered(line)?.items[0]?.grn ?? "",
      render: (line: SupplyLine) => {
        if (!isShort(line)) return <span className="muted">—</span>;
        if (!maybe) return <span className="t-sub">…</span>;
        const found = offered(line);
        const best = found?.items[0];
        if (!best) return <span className="cand-none-text">не найдено</span>;
        const others = (found?.items.length ?? 1) - 1 + (found?.more ?? 0);
        return <span className="supply-cand" title={`${matchText(best)} · ${best.article} · ${best.name}`}>
          <span>ГРН {best.grn} · {best.available} {best.unit}</span>
          <small>{matchText(best)} · {best.warehouse}{others > 0 ? ` · ещё ${others}` : ""}</small>
        </span>;
      } }] : []),
    { key: "off_book", title: "Без ГРН", width: 90, hidden: narrow, value: (line) => zeroDash(line.off_book || "0"), numeric: true, render: (line) => qty(line.off_book || "0", line), hint: "Закупка отметила «Есть на складе, без ГРН»: лежит на полке, но не заведено в партию и не в резерве" },
    { key: "ordered", title: "В закупке", width: 96, hidden: narrow, value: (line) => zeroDash(line.ordered), numeric: true, render: (line) => qty(line.ordered, line), hint: "Заявки и строки закупки проекта, ещё не принятые" },
    { key: "kitted", title: "В комплектации", width: 140, hidden: narrow, value: (line) => zeroDash(line.kitted), numeric: true, render: (line) => qty(line.kitted, line), hint: "В резерве или выдано по комплектации проекта" },
    { key: "unit", title: "Ед.", width: 48, hidden: true, export: true, value: (line) => line.unit },
    { key: "kbs", title: "КБ", width: 110, value: (line) => line.kbs.join(" · "),
      render: (line) => <span title={line.kbs.length > 3 ? line.kbs.join(", ") : undefined}>{kbsText(line.kbs)}</span> },
    { key: "rows", title: "Строк", width: 64, hidden: true, value: (line) => line.rows.length || "—", numeric: true },
  ];

  return <div className="kit-pane supply-pane">
    {/* Счётчики одной строкой (аудит 10.10, ПР-8): число — цветом своего тона, ноль — серым. */}
    <dl className="kit-supply-summary" aria-label="Итог по снабжению">
      {SUPPLY_STATES.map(([key, label, toneName]) => {
        const value = lines.filter((line) => line.state === key).length;
        return <div key={key} className="kit-supply-count"><dt>{label}</dt><dd className={value ? `tone-${toneName}` : "muted"}>{value}</dd></div>;
      })}
    </dl>
    {result && <div className={result.bad ? "error-banner" : "success-banner"} role={result.bad ? "alert" : "status"}>{result.text}</div>}
    {canSeeStock && shortLines.length > 0 && <div className="cand-legend" aria-label="Цвета строк">
      <span>Возможно есть на складе (для нехватки):</span>
      {CANDIDATE_LEGEND.filter((item) => item.tone !== "done").map((item) => <span key={item.tone} className={`cand-key cand-${item.tone}`}>{item.text}</span>)}
    </div>}
    <DataTable
      rows={lines}
      columns={columns}
      rowClassName={(line) => { const toneName = candTone(line); return toneName ? `cand-row cand-${toneName}` : ""; }}
      rowKey={lineKey}
      storageKey="kit-supply"
      label="Снабжение проекта"
      exportName={`Снабжение ${project}`}
      toolbar={canOrder ? <>
        <label className="check-inline">Срок закупки <input type="date" aria-label="Срок закупки" min={today} aria-invalid={untilPast} value={until} onChange={(event) => setUntil(event.target.value)} /></label>
        {untilPast ? <span className="supply-deadline-note tone-danger" role="alert">Срок закупки уже прошёл — укажите сегодняшнюю или более позднюю дату.</span>
          : !until && deadlinePast ? <span className="supply-deadline-note tone-warn">Дедлайн проекта уже прошёл — укажите срок.</span> : null}
        <button type="button" className="primary small" disabled={ordering || !count || !until || untilPast} onClick={() => void order()}
          title={untilPast ? "Срок закупки уже прошёл" : until ? undefined : "Укажите срок закупки"}>
          {ordering ? "Оформляю заявки…" : `Заказать недостающее (${count})`}
        </button>
      </> : undefined}
    />
  </div>;
}
