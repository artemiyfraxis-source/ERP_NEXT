import { QualityChip } from "./GrnFields";
import { StatusChip } from "./StatusChip";
import { formatNumber, NBSP } from "./format";
import type { IntakeAct, IntakeRow } from "./productionIntakeApi";

/* ОТК в «Приёмке с производства»: акт ГП «выпускает» сам кладовщик — это «Принято складом», не «годен»; что сказал ОТК,
   видно отдельно, по КБ. Только справка: ничего не запрещает. */

/** Состояние акта приёмки ГП: `RELEASED` ставит кладовщик при приёмке; прочие — как у партий склада. */
export function ActState({ act }: { act: IntakeAct }) {
  if (act.quality_state === "RELEASED") return <StatusChip tone="neutral" title={act.quality_basis ?? undefined}>Принято складом</StatusChip>;
  return <QualityChip passport={act} quietLegacy />;
}

/** Решения ОТК по изделиям КБ под подписью «ОТК»; нет изделий в ERP — нейтрально, это не предупреждение. Ответ старого
 *  сервера (без `otk`) — «—»: про ОТК ничего не известно. */
export function OtkFactsText({ row }: { row: Pick<IntakeRow, "otk" | "unit"> }) {
  const otk = row.otk;
  if (otk === undefined) return <span className="muted">—</span>;
  if (otk === null) return <span className="muted">в ERP не ведётся</span>;
  const excess = Number(otk.excess), outside = Number(otk.outside);
  // Перенос — только между счётчиками: «брак 1» не разрывается. Последняя часть длиннее — она переносится по словам.
  const parts = [["принято", otk.accepted], ["на доработке", otk.rework], ["брак", otk.rejected], ["без решения", otk.undecided]]
    .map(([word, count]) => `${word} ${formatNumber(count as number)}`.replace(/ /g, NBSP));
  if (excess > 0) parts.push(`принято складом на${NBSP}${formatNumber(excess)} больше, чем${NBSP}годных`);
  if (otk.cancelled > 0) parts.push(`${formatNumber(otk.cancelled)}${NBSP}${row.unit} из${NBSP}отменённых заданий`);
  if (outside > 0) parts.push(`${formatNumber(outside)}${NBSP}${row.unit} вне${NBSP}заданий${NBSP}ERP`);
  return <span className={excess > 0 ? "intake-otk tone-warn" : "intake-otk"}
    title={excess > 0 ? "Среди принятого складом есть изделия на доработке или с браком ОТК: остальных изделий у КБ меньше, чем принято" : undefined}>{parts.join(`${NBSP}· `)}</span>;
}
