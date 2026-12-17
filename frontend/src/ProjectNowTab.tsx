import { useEffect, useState, type ReactNode } from "react";
import { failureText, shippingApi } from "./api";
import { formatDay, formatNumber, toNumber } from "./format";
import { buildBoard, type BoardCard } from "./intakeBoard";
import { FOCUS_OF } from "./IntakeCardWindow";
import { intakeApi, type DispatchShipment, type IntakeRow } from "./productionIntakeApi";
import { normalizeProjectNumber } from "./projectNumber";
import type { ProjectNow, ProjectNowKb } from "./projectsApi";
import { goToSection as openSection } from "./projectsShared";
import { StatusChip } from "./StatusChip";

/* «Где сейчас» (UX-проход 09.12.2026, макет manager 02): строка на каждую КБ по пути заказа и отгрузки проекта с
   действиями менеджера. Числа — ссылки туда, откуда они взялись: «В работе» — задание цеха, «Брак» — ОТК проекта,
   «Сдано на ГП» / «Ждёт упаковки» — доска приёмки, «Упаковано» / «Отгружено» — отправка. Колонку раздела, который
   читателю не открыт, сервер не считает и экран не показывает. Действия отправки — те же, что на доске (`buildBoard`). */

const num = (value: string | null | undefined) => toNumber(value ?? "") ?? 0;

/** Слово колонки «Комплектация» — от сервера (`project_now.kit_word`, слово лестницы этапов); здесь только цвет. */
const KIT_TONE: Record<string, "success" | "warning" | "info" | "danger"> = {
  "набрана": "success", "набрана · отмечено вручную": "success", "не отправлена": "warning", "остаток закрыт": "danger",
};

function kitTitle(kb: ProjectNowKb): string | undefined {
  // Закрытый остаток — в подсказке и тогда, когда ручная отметка «КБ набрана» победила в слове строки.
  return [kb.kit_note, kb.kit_request ? `Заявка ${kb.kit_request}` : ""].filter(Boolean).join(" · ") || undefined;
}
const SENT = new Set(["Отгружена", "Закрыта"]);

/** Число-ссылка: ноль и пусто — просто текст, без перехода. */
function NumberLink({ value, go, title }: { value: string | number | null; go?: () => void; title?: string }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  const text = formatNumber(value);
  if (!go || !num(String(value))) return <>{text}</>;
  return <button type="button" className="link-button now-link" title={title} onClick={go}>{text}</button>;
}

/** Отправки проекта на доске и что по ним сделать менеджеру — по тем же правилам, что карточки доски. */
export function projectShipments(cards: BoardCard[]): Array<{ shipment: DispatchShipment; action: BoardCard["action"] }> {
  return cards.filter((card) => card.shipment).map((card) => ({ shipment: card.shipment!, action: card.action }));
}

/** Список КБ отправки в одну короткую запись: до 4 — как есть, дальше «КБ3, КБ4 +36»; полный список — в подсказке. */
const KB_SHOWN = 4;
function kbsText(list: string[]) {
  const kbs = [...list].sort((left, right) => left.localeCompare(right, "ru", { numeric: true }));
  if (!kbs.length) return "—";
  if (kbs.length <= KB_SHOWN) return kbs.join(", ");
  return <span title={kbs.join(", ")}>{kbs.slice(0, 2).join(", ")} +{kbs.length - 2}</span>;
}

function shipmentKbs(shipment: DispatchShipment, key: string) {
  return [...new Set(shipment.lines.filter((line) => normalizeProjectNumber(line.project) === key && num(line.picked) > 0).map((line) => line.item_index))];
}

function shipmentPieces(shipment: DispatchShipment, key: string) {
  return shipment.lines.filter((line) => normalizeProjectNumber(line.project) === key).reduce((sum, line) => sum + num(line.picked), 0);
}

export function ProjectNowTab({ now, canManage, permitPacking, refreshKey }: {
  now: ProjectNow; canManage: boolean; permitPacking: () => void; refreshKey: number;
}) {
  const key = normalizeProjectNumber(now.project);
  const [board, setBoard] = useState<{ rows: IntakeRow[]; shipments: DispatchShipment[]; cards: BoardCard[] } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!now.rights?.shipping) return;
    let live = true;
    Promise.all([intakeApi.rows(), intakeApi.shipments(), shippingApi.addressees([now.project])]).then(([rows, shipments, addressees]) => {
      if (!live) return;
      const ownRows = (rows.rows ?? []).filter((row) => normalizeProjectNumber(row.project) === key);
      const ownShipments = (shipments.shipments ?? []).filter((shipment) => shipment.lines.some((line) => normalizeProjectNumber(line.project) === key)) as DispatchShipment[];
      const cards = buildBoard({ rows: ownRows, shipments: ownShipments, addressees: addressees.addressees ?? [],
        rights: { canManage, canWarehouse: false, canDispatch: canManage } });
      setBoard({ rows: ownRows, shipments: ownShipments, cards }); setError("");
    }).catch((reason) => { if (live) setError(failureText(reason, "Отгрузки проекта не загружены")); });
    return () => { live = false; };
  }, [now.project, now.rights?.shipping, canManage, refreshKey, key]);

  const shipments = board ? projectShipments(board.cards) : [];
  // Отправка КБ в состоянии: одна — ссылка прямо на её окно, несколько — на доску (журнал — для уехавших).
  const shipmentOf = (index: string, sent: boolean) => {
    const found = (board?.shipments ?? []).filter((shipment) => SENT.has(shipment.status) === sent && shipmentKbs(shipment, key).includes(index));
    return found.length === 1 ? found[0] : null;
  };
  const toShipment = (index: string, sent: boolean) => () => {
    const one = shipmentOf(index, sent);
    if (one) openSection("intake", { shipment: one.id });
    else openSection("intake", sent ? { tab: "journal" } : { q: now.project });
  };
  // «Разрешить упаковку…» в строке КБ: принято на склад, а упаковывать нельзя — как плашка карточки «Принято» доски.
  const permitOf = (index: string) => board?.cards.some((card) => card.column === "accepted" && !card.shipment && card.action?.id === "permit"
    && card.kbRows.some((row) => row.index === index && row.pill?.text === "нет разрешения")) ?? false;

  const rights = now.rights ?? { work: false, quality: false, shipping: false, kitting: false };
  const toIntake = () => openSection("intake", { q: now.project });
  // Заголовки короткие (полное имя — в подсказке), чтобы строка с действием помещалась на 1366 без прокрутки вбок.
  const columns: Array<{ key: string; title: string; show: boolean; cell: (kb: ProjectNowKb) => ReactNode; numeric?: boolean; hint?: string }> = [
    { key: "kit", title: "Комплектация", show: rights.kitting, hint: "Набрана ли КБ — то же слово, что у этапа проекта «КБ набрана»",
      cell: (kb) => kb.kit ? <StatusChip status={kb.kit} tone={KIT_TONE[kb.kit] ?? "info"} title={kitTitle(kb)} /> : <span className="muted">—</span> },
    { key: "in_work", title: "В работе", show: rights.work, numeric: true, hint: "Запущено в цех и ещё не принято на склад ГП (в цеху, в ОТК, ждёт приёмки) — открывает задание цеха",
      cell: (kb) => <NumberLink value={kb.in_work} title={kb.tasks > 1 ? `Заданий: ${kb.tasks} — откроется первое` : "Открыть задание цеха"} go={kb.task_id ? () => openSection("production", { task: kb.task_id! }) : undefined} /> },
    { key: "accepted", title: "На ГП", show: rights.shipping, numeric: true, hint: "Сдано на склад готовой продукции — открывает доску приёмки",
      cell: (kb) => <NumberLink value={kb.accepted} title="Открыть доску приёмки с производства" go={toIntake} /> },
    { key: "defects", title: "Брак", show: rights.quality, numeric: true, hint: "Забраковано ОТК — открывает проект в ОТК",
      cell: (kb) => <NumberLink value={kb.defects} title="Открыть проект в ОТК" go={() => openSection("quality", { project: now.project })} /> },
    // Действие строки — в ячейке, к которой оно относится (§3): «Разрешить упаковку…» стоит у числа «Ждёт упаковки».
    { key: "waiting_pack", title: "Ждёт упаковки", show: rights.shipping, numeric: true, hint: "Принято на склад ГП и ещё не упаковано",
      cell: (kb) => <span className="now-cell-act">
        {permitOf(kb.index) && canManage && <button type="button" className="secondary small" onClick={permitPacking}>Разрешить упаковку…</button>}
        <NumberLink value={kb.waiting_pack} title="Открыть доску приёмки с производства" go={toIntake} />
      </span> },
    { key: "packed", title: "Упаковано", show: rights.shipping, numeric: true, hint: "В отправках, ещё не уехало",
      cell: (kb) => <NumberLink value={kb.packed} title="Открыть отправку" go={toShipment(kb.index, false)} /> },
    { key: "sent", title: "Отгружено", show: rights.shipping, numeric: true,
      cell: (kb) => <NumberLink value={kb.sent} title="Открыть отправку" go={toShipment(kb.index, true)} /> },
  ];
  const shown = columns.filter((column) => column.show);

  return <div className="kit-pane now-pane">
    <div className="now-table-wrap">
      <table className="now-table" aria-label="Где сейчас по КБ">
        <thead><tr>
          <th>КБ</th><th>Наименование</th><th className="num">Тираж</th>
          {shown.map((column) => <th key={column.key} className={column.numeric ? "num" : undefined} title={column.hint}>{column.title}</th>)}
        </tr></thead>
        <tbody>
          {(now.kbs ?? []).map((kb) => <tr key={kb.index}>
            <td><strong>{kb.index}</strong></td>
            <td className="now-name" title={kb.name}>{kb.name}</td>
            <td className="num">{formatNumber(kb.run)}</td>
            {shown.map((column) => <td key={column.key} className={column.numeric ? "num" : undefined}>{column.cell(kb)}</td>)}
          </tr>)}
          {!(now.kbs ?? []).length && <tr><td colSpan={3 + shown.length} className="empty">В проекте нет КБ — обновите проект из расчёта.</td></tr>}
        </tbody>
      </table>
    </div>
    {shown.length < columns.length && <p className="muted now-note">Часть колонок скрыта: разделы {[
      !rights.work && "«Ресурсное планирование»", !rights.quality && "«ОТК»", !rights.shipping && "«Приёмка с производства»", !rights.kitting && "«Комплектация»",
    ].filter(Boolean).join(", ")} вам не открыты.</p>}
    {rights.shipping && <section className="now-shipments" aria-label="Отгрузки проекта">
      <header className="now-shipments-head">
        <h2>Отгрузки <span className="page-count">{shipments.length}</span></h2>
        <button type="button" className="link-button" onClick={toIntake}>Все на доске отгрузки →</button>
      </header>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!board && !error && <div className="empty">Загрузка…</div>}
      {board && !shipments.length && <div className="empty">Отправок по проекту пока нет.</div>}
      {shipments.length > 0 && <table className="now-table">
        <thead><tr><th>PL</th><th>КБ</th><th className="num">Шт</th><th>Статус</th><th className="num">Отгружена</th><th>Трек</th><th>Тип УПД</th><th>УПД</th><th /></tr></thead>
        <tbody>{shipments.map(({ shipment, action }) => <tr key={shipment.id}>
          <td><button type="button" className="link-button" onClick={() => openSection("intake", { shipment: shipment.id })}><strong>{shipment.pl_number || shipment.number}</strong></button></td>
          <td>{kbsText(shipmentKbs(shipment, key))}</td>
          <td className="num">{formatNumber(shipmentPieces(shipment, key))}</td>
          <td><StatusChip status={shipment.status} /></td>
          <td className="num">{shipment.shipped_at ? formatDay(shipment.shipped_at) : <span className="muted">—</span>}</td>
          <td>{shipment.track_number || <span className="muted">—</span>}</td>
          <td>{shipment.upd_type || <span className="muted">—</span>}</td>
          <td>{shipment.upd_number ? `№ ${shipment.upd_number}` : <span className="muted">—</span>}</td>
          <td className="now-action">{action && !action.disabled
            ? <button type="button" className="secondary small" onClick={() => openSection("intake", { shipment: shipment.id, ...(FOCUS_OF[action.id] ? { focus: FOCUS_OF[action.id]! } : {}) })}>{action.label}</button>
            : null}</td>
        </tr>)}</tbody>
      </table>}
    </section>}
  </div>;
}
