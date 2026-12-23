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
  // Перенос — только между счётчиками: «брак 1» не разрывается.
  const text = [["принято", otk.accepted], ["на доработке", otk.rework], ["брак", otk.rejected], ["без решения", otk.undecided]]
    .map(([word, count]) => `${word} ${formatNumber(count as number)}`.replace(/ /g, NBSP)).join(`${NBSP}· `);
  return <span className={otk.defects_taken ? "intake-otk tone-warn" : "intake-otk"}
    title={otk.defects_taken ? "Среди принятого складом есть изделия на доработке или с браком ОТК" : undefined}>{text}</span>;
}
