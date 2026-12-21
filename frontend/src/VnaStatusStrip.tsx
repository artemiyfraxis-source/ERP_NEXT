import { formatServerClock } from "./serverTime";
import type { VnaBenchState } from "./vnaBenchApi";
import { calibrationLeft, type StandStatus } from "./vnaStandModel";
import "./VnaStand.css";

/** Одна строка состояния под шапкой (машинный экран, правило «статус один раз и сверху»): слева одним предложением, что со
 *  стендом; справа — ВАЦ на связи, прогрев, калибровка АКМ с полоской оставшегося времени. Цвет — только у отклонения. */
export function VnaStatusStrip({ status, state, now }: { status: StandStatus; state: VnaBenchState; now?: number }) {
  const { device, calibration } = state;
  const left = calibrationLeft(calibration, now ?? Date.now());
  const online = device.agent_online && device.vna_online !== false;
  return <div className="vna-strip" data-tone={status.tone} role="status">
    <span className="vna-strip-dot" aria-hidden="true" />
    <strong className="vna-strip-text">{status.text}</strong>
    <span className="vna-strip-side">
      <span className={online ? undefined : "tone-danger"}>ВАЦ {online ? "на связи" : "не на связи"}</span>
      {calibration.valid && calibration.valid_until
        ? <span className="vna-strip-calibration">Калибровка АКМ{calibration.calibrated_at ? ` ${formatServerClock(calibration.calibrated_at)} →` : ""} до <b>{formatServerClock(calibration.valid_until)}</b>
          {left !== null && <span className="vna-strip-bar" aria-hidden="true"><i style={{ width: `${Math.round(left * 100)}%` }} /></span>}</span>
        : <span className="machine-muted">Калибровки нет</span>}
    </span>
  </div>;
}
