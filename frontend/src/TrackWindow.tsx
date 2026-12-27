import { shipmentTitle } from "./shipmentTitle";
import { useState } from "react";
import { PageWindow } from "./PageWindow";
import { intakeApi, type DispatchShipment } from "./productionIntakeApi";
import { Banners, readyForTrack, useMutate } from "./ShipmentCard";
import { ShipmentStageChip } from "./ShipmentStageChip";
import { Readiness } from "./ShipmentData";
import { compareShipments, shipmentDateKind, shipmentDay } from "./shipmentOrder";
import { formatDay } from "./format";
import { canonicalTrack, trackProblem, trackWarning } from "./phone";

/* «Трек…» (владелец 29.10.2026): трек-номер ТК кладовщик вписывает, когда у упакованной отправки есть УПД и ТК —
   раньше сервер его не примет. Одна строка на отправку КБ. */

export function TrackWindow({ title, shipments, reload, close }: {
  title: string; shipments: DispatchShipment[]; reload: () => Promise<void> | void; close: () => void;
}) {
  const { busy, error, notice, said, mutate } = useMutate(reload);
  const [tracks, setTracks] = useState<Record<string, string>>(() => Object.fromEntries(shipments.map((shipment) => [shipment.id, shipment.track_number])));
  return <PageWindow label={`Трек ${title}`} close={close} size="table">
    <section className="panel intake-window intake-track">
      <header className="page-head"><h2>Трек-номер · {title}</h2><button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      <Banners error={error} notice={notice} said={said} />
      {shipments.length === 0 && <div className="empty">Упакованных отправок с доставкой ТК нет.</div>}
      {shipments.slice().sort(compareShipments).map((shipment) => {
        const ready = readyForTrack(shipment) || Boolean(shipment.track_number);
        const gaps = shipment.missing_ship.filter((gap) => gap !== "трек-номер");
        const value = tracks[shipment.id] ?? "";
        const problem = value.trim() && value.trim() !== shipment.track_number ? trackProblem(value) : "";
        const clean = canonicalTrack(value) ?? value.trim();
        return <div key={shipment.id} className="intake-track-row" role="group" aria-label={`Трек ${shipmentTitle(shipment)}`}>
          <div className="intake-track-head"><strong>{shipmentTitle(shipment)}</strong><ShipmentStageChip shipment={shipment} />
            <span>{formatDay(shipmentDay(shipment))} · {shipmentDateKind(shipment)}</span>
            {shipment.carrier && <span className="muted">{shipment.carrier}</span>}
            <Readiness source={shipment} gaps={shipment.missing_ship} withTrack /></div>
          <div className="intake-window-actions">
            {!ready && <span className="tone-warn">Трек вносится, когда есть УПД и ТК{gaps.length ? ` — не хватает: ${gaps.join(", ")}` : ""}</span>}
            <label className="ship-inline">Трек-номер<input aria-label={`Трек-номер ${shipmentTitle(shipment)}`} autoComplete="off" maxLength={255} disabled={!ready}
              value={value} aria-invalid={problem ? true : undefined} onChange={(event) => setTracks({ ...tracks, [shipment.id]: event.target.value })}
              onBlur={() => setTracks({ ...tracks, [shipment.id]: clean })} /></label>
            {problem && <span className="field-error tone-danger" role="alert">{problem}</span>}
            {!problem && value.trim() !== shipment.track_number && trackWarning(value) && <span className="field-error tone-warn" role="status">{trackWarning(value)}</span>}
            <button type="button" className="primary" disabled={!ready || Boolean(busy) || !value.trim() || clean === shipment.track_number || Boolean(problem)}
              onClick={() => void mutate(`track:${shipment.id}`, () => intakeApi.saveTrack(shipment, clean), `Трек сохранён: ${shipmentTitle(shipment)} · ${clean}`)}>Сохранить трек</button>
          </div>
        </div>;
      })}
    </section>
  </PageWindow>;
}
