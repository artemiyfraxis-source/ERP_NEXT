import { formatNumber } from "./format";
import { formatServerClock } from "./serverTime";
import type { VnaBenchState } from "./vnaBenchApi";
import { calibrationLeft, MEASUREMENTS_STOPPED, type StandStatus } from "./vnaStandModel";
import "./VnaStand.css";

/** Одна строка состояния под шапкой (машинный экран, правило «статус один раз и сверху»): слева одним предложением, что со
 *  стендом; справа — ВАЦ на связи, прогрев, калибровка АКМ с полоской оставшегося времени и «Пора проверить ВАЦ» (из шапки
 *  сюда, VNA-T1b). Цвет — только у отклонения. */
export function VnaStatusStrip({ status, state, now, onChecks }: { status: StandStatus; state: VnaBenchState; now?: number;
  /** «проверить» у «Пора проверить ВАЦ» и «открыть» у непройденной: окно проверок; нет — только надпись. */
  onChecks?: () => void }) {
  const { device, calibration } = state;
  const left = calibrationLeft(calibration, now ?? Date.now());
  const online = device.agent_online && device.vna_online !== false;
  const checks = (state.due ?? []).filter((due) => due.kind !== "flex");
  const failed = checks.some((due) => due.status === "failed");
  const due = checks.some((due) => due.status === "due" || due.status === "overdue");
  const warmup = device.warmup_min === null || device.warmup_min === undefined || device.warmup_min >= 40 ? ""
    : `прогрев ${formatNumber(device.warmup_min)} из 40 мин`;
  return <div className="vna-strip" data-tone={status.tone} role="status">
    <span className="vna-strip-dot" aria-hidden="true" />
    <strong className="vna-strip-text">{status.text}</strong>
    <span className="vna-strip-side">
      <span className={online ? undefined : "tone-danger"}>ВАЦ {online ? "на связи" : "не на связи"}</span>
      {warmup && <span className="tone-warn">{warmup}</span>}
      {calibration.valid && calibration.valid_until
        ? <span className="vna-strip-calibration">Калибровка АКМ{calibration.calibrated_at ? ` ${formatServerClock(calibration.calibrated_at)} →` : ""} до <b>{formatServerClock(calibration.valid_until)}</b>
          {left !== null && <span className="vna-strip-bar" aria-hidden="true"><i style={{ width: `${Math.round(left * 100)}%` }} /></span>}</span>
        : <span className="machine-muted">Калибровки нет</span>}
      {failed ? <span className="tone-danger vna-strip-due">проверка ВАЦ не пройдена{status.text !== MEASUREMENTS_STOPPED && " — замеры остановлены"}{onChecks
        ? <> — <button type="button" className="link-button" onClick={onChecks}>открыть</button></> : null}</span>
        : due ? <span className="tone-warn vna-strip-due">⚠ Пора проверить ВАЦ{onChecks
          ? <> — <button type="button" className="link-button" onClick={onChecks}>проверить</button></> : null}</span> : null}
    </span>
  </div>;
}
