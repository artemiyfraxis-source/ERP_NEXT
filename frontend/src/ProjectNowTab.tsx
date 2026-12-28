import { useEffect, useState } from "react";
import { failureText, kitsetsApi, shippingApi, type KitsetCard } from "./api";
import { formatDay, formatNumber, toNumber } from "./format";
import { buildBoard, type BoardCard } from "./intakeBoard";
import { FOCUS_OF } from "./intakeFocus";
import { intakeApi, type DispatchShipment, type IntakeRow } from "./productionIntakeApi";
import { PartnerQuestions } from "./PartnerQuestions";
import { normalizeProjectNumber } from "./projectNumber";
import type { ProjectNow } from "./projectsApi";
import { KbTable } from "./ProjectSostavTab";
import { ShipmentStageChip } from "./ShipmentStageChip";
import { goToSection as openSection } from "./projectsShared";
import { StageChangeDialog } from "./StageChangeDialog";

/* «Где сейчас» (UX-проход 09.12.2026; обход 26.12.2026: одна таблица КБ вместо двух вкладок): строка на каждую КБ — этап,
   комплектация, ТК, количества и действия (`KbTable`), под ней — отгрузки проекта с действиями менеджера. Числа — ссылки туда,
   откуда они взялись. Колонку раздела, который читателю не открыт, сервер не считает и экран не показывает. Действия отправки —
   те же, что на доске (`buildBoard`). */

const num = (value: string | null | undefined) => toNumber(value ?? "") ?? 0;

const SENT = new Set(["Отгружена", "Закрыта"]);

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

const CLOSED_STAGE = "Отгружено";

/** «Закрыть проект» — этап «Отгружено» всему проекту через то же окно, что и меню этапа; само ничего не закрывается (PRJ-15). */
export function CloseProjectWindow({ project, status, close, done }: { project: string; status: string; close: () => void; done: (text: string) => void }) {
  return <StageChangeDialog project={project} current={status} value={CLOSED_STAGE} onClose={close}
    loadPreview={() => kitsetsApi.stagePreview(project, CLOSED_STAGE)}
    apply={async (reason, token, confirmCancel, confirmNotReady) => {
      await kitsetsApi.setStatus(project, { action: "status", value: CLOSED_STAGE, reason, preview_token: token,
        ...(confirmCancel ? { confirm_cancel: true } : {}), ...(confirmNotReady ? { confirm_not_ready: true } : {}) });
      done(`Проект ${project} закрыт: этап «${CLOSED_STAGE}».`);
    }} />;
}

/** Сделанное уехало: что с проектом дальше. Весь тираж — закрывает главная кнопка карточки; остаток решает человек, кнопка — здесь. */
function ShippedNotice({ now, canEdit, closeProject }: { now: ProjectNow; canEdit: boolean; closeProject: () => void }) {
  if (now.next_place !== "close") return null;
  const [ordered, shipped, over] = [num(now.ordered), num(now.shipped), num(now.over_shipped)];
  const all = shipped >= ordered;
  return <div className="now-notice" role="status">
    <span><strong>{all ? "Весь тираж отгружен" : "Всё сделанное отгружено"}:</strong> {formatNumber(now.shipped)} из {formatNumber(now.ordered)} шт.
      {all ? "" : ` Остаток ${formatNumber(ordered - shipped)} шт: доделать или закрыть проект.`}
      {over > 0 && ` Сверх тиража уехало ${formatNumber(over)} шт.`}</span>
    {!canEdit ? <span className="muted">Закрывает менеджер проекта.</span>
      : !all && <button type="button" className="secondary small" aria-haspopup="dialog" onClick={closeProject}>Закрыть проект…</button>}
  </div>;
}

const NO_RIGHTS = { work: false, quality: false, shipping: false, kitting: false };

export function ProjectNowTab({ card, now, canEdit, canGen, canManage, permitPacking, closeProject, refreshKey, reload, setNote, setError, setWarning, openGen, openTc, openDrawing }: {
  card: KitsetCard;
  /** Ещё не прочитан или не прочитался — таблица стоит без чисел разделов. */
  now: ProjectNow | null; canEdit: boolean; canGen: boolean; canManage: boolean; permitPacking: () => void; closeProject: () => void; refreshKey: number;
  reload: () => Promise<void>; setNote: (text: string) => void; setError: (text: string) => void; setWarning: (text: string) => void;
  openGen: (index: string) => void; openTc: (index: string) => void; openDrawing: (index: string) => void;
}) {
  const project = card.project;
  const rights = now?.rights ?? NO_RIGHTS;
  const key = normalizeProjectNumber(project);
  const [board, setBoard] = useState<{ rows: IntakeRow[]; shipments: DispatchShipment[]; cards: BoardCard[] } | null>(null);
  const [boardError, setBoardError] = useState("");
  useEffect(() => {
    if (!rights.shipping) return;
    let live = true;
    Promise.all([intakeApi.rows(), intakeApi.shipments(), shippingApi.addressees([project])]).then(([rows, shipments, addressees]) => {
      if (!live) return;
      const ownRows = (rows.rows ?? []).filter((row) => normalizeProjectNumber(row.project) === key);
      const ownShipments = (shipments.shipments ?? []).filter((shipment) => shipment.lines.some((line) => normalizeProjectNumber(line.project) === key)) as DispatchShipment[];
      const cards = buildBoard({ rows: ownRows, shipments: ownShipments, addressees: addressees.addressees ?? [],
        rights: { canManage, canWarehouse: false, canDispatch: canManage } });
      setBoard({ rows: ownRows, shipments: ownShipments, cards }); setBoardError("");
    }).catch((reason) => { if (live) setBoardError(failureText(reason, "Отгрузки проекта не загружены")); });
    return () => { live = false; };
  }, [project, rights.shipping, canManage, refreshKey, key]);

  const shipments = board ? projectShipments(board.cards) : [];
  // Отправка КБ в состоянии: одна — ссылка прямо на её окно, несколько — на доску (журнал — для уехавших).
  const shipmentOf = (index: string, sent: boolean) => {
    const found = (board?.shipments ?? []).filter((shipment) => SENT.has(shipment.status) === sent && shipmentKbs(shipment, key).includes(index));
    return found.length === 1 ? found[0] : null;
  };
  const toShipment = (index: string, sent: boolean) => () => {
    const one = shipmentOf(index, sent);
    if (one) openSection("intake", { shipment: one.id });
    else openSection("intake", sent ? { tab: "journal" } : { q: project });
  };
  // Принято на склад, а упаковывать нельзя — как плашка карточки «Принято» доски. Разрешают окном на весь проект, поэтому
  // действие одно — над таблицей, со списком КБ, а не одинаковой кнопкой в каждой строке.
  const permitOf = (index: string) => board?.cards.some((card) => card.column === "accepted" && !card.shipment && card.action?.id === "permit"
    && card.kbRows.some((row) => row.index === index && row.pill?.text === "нет разрешения")) ?? false;

  const forbidden = canManage ? (now?.kbs ?? []).filter((kb) => permitOf(kb.index)) : [];
  const toIntake = () => openSection("intake", { q: project });
  const hidden = [!rights.work && "«Ресурсное планирование»", !rights.quality && "«ОТК»", !rights.shipping && "«Приёмка с производства»", !rights.kitting && "«Комплектация»"].filter(Boolean);

  return <div className="kit-pane now-pane">
    {now && <ShippedNotice now={now} canEdit={canEdit} closeProject={closeProject} />}
    {forbidden.length > 0 && <div className="now-notice" role="status">
      <span><strong>Упаковка не разрешена:</strong> {forbidden.map((kb) => kb.index).join(", ")} — {formatNumber(forbidden.reduce((sum, kb) => sum + num(kb.waiting_pack), 0))} шт на складе ГП.</span>
      <button type="button" className="secondary small" aria-haspopup="dialog" onClick={permitPacking}>Разрешить упаковку…</button>
    </div>}
    <PartnerQuestions project={project} version={card.version ?? 0} canEdit={canEdit} refreshKey={refreshKey} reload={reload} setNote={setNote} setWarning={setWarning} />
    <KbTable card={card} now={now} canEdit={canEdit} canGen={canGen} reload={reload} setNote={setNote} setError={setError} setWarning={setWarning}
      openGen={openGen} openTc={openTc} openDrawing={openDrawing} toShipment={toShipment} />
    {now?.rights && hidden.length > 0 && <p className="muted now-note">Часть колонок скрыта: разделы {hidden.join(", ")} вам не открыты.</p>}
    {rights.shipping && <section className="now-shipments" aria-label="Отгрузки проекта">
      <header className="now-shipments-head">
        <h2>Отгрузки <span className="page-count">{shipments.length}</span></h2>
        <button type="button" className="link-button now-link" onClick={toIntake}>Все на доске отгрузки →</button>
      </header>
      {boardError && <div className="error-banner" role="alert">{boardError}</div>}
      {!board && !boardError && <div className="empty">Загрузка…</div>}
      {board && !shipments.length && <div className="empty">Отправок по проекту пока нет.</div>}
      {shipments.length > 0 && <table className="now-table">
        <thead><tr><th>PL</th><th>КБ</th><th className="num">Шт</th><th>Этап</th><th className="num">Отгружена</th><th>Трек</th><th>Тип УПД</th><th>УПД</th><th /></tr></thead>
        <tbody>{shipments.map(({ shipment, action }) => <tr key={shipment.id}>
          <td><button type="button" className="link-button now-link" onClick={() => openSection("intake", { shipment: shipment.id })}><strong>{shipment.pl_number || shipment.number}</strong></button></td>
          <td>{kbsText(shipmentKbs(shipment, key))}</td>
          <td className="num">{formatNumber(shipmentPieces(shipment, key))}</td>
          <td><ShipmentStageChip shipment={shipment} /></td>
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
