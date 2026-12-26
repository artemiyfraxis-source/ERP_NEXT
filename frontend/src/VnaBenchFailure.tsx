import { ConfirmWindow } from "./TaskCardWindows";
import { formatServerClock } from "./serverTime";
import type { VnaBenchCalibration, VnaBenchFailureView, VnaBenchSession, VnaBenchTarget, VnaRetrySaid } from "./vnaBenchApi";
import { calibrationDone, linksKey, onCables, otherLinks, retriesChosen, retrySaid, type BenchChosen } from "./vnaBenchWorkflow";
import "./VnaBenchFailure.css";

/* Неудачная команда прибора и остановка сеанса (22.12.2026). В тот день рядом с «Повторить» стояла «Восстановить»: её
   нажали, и действующая калибровка стёрлась. Теперь рядом с «Повторить» ничего нет, остановка называется тем, что делает,
   живёт в меню «···» и перед калиброванным сеансом говорит, что будет потеряно. */

export const STOP_LABEL = "Прервать сеанс и вернуть прибор в состояние до сеанса";

/** Старый ответ сервера (до 22.12.2026) не знает `failure`: слова — здешние, причина — как пришла. */
function saidFailure(session: VnaBenchSession): VnaBenchFailureView | null {
  if (session.failure !== undefined) return session.failure;
  if (session.state !== "recovery_required") return null;
  return { text: session.can_retry ? "ВАЦ не выполнил шаг. Нажмите «Повторить» — калибровка сохранится, если она цела на приборе."
    : `ВАЦ не выполнил шаг. Нажмите «${STOP_LABEL}».`, detail: session.error ?? null };
}

const nameOf = (target: VnaBenchTarget) => target.kind === "assembly" ? String(target.serial || "") || `${target.item || "КБ"} № ${target.position}`
  : target.kind === "instrument" ? [target.number, target.pair_number].filter(Boolean).join(" + ") : target.factory_number || target.name || "своя сборка";
/** Сервер постарше потерянное не называет — тогда это последнее изделие сеанса, замер которого не закончен. */
function failureOf(session: VnaBenchSession): VnaBenchFailureView | null {
  const failure = saidFailure(session), last = session.items.at(-1);
  if (!failure || failure.name !== undefined || !session.can_retry || !last || last.verdict?.final || !calibrationDone(session)) return failure;
  return { ...failure, name: nameOf(last.target), target: last.target };
}
/** Что потеряно, если на экране сейчас другое (или ничего); "" — на экране то самое либо у шага нет изделия. */
export function lostElsewhere(session: VnaBenchSession, chosen: BenchChosen): string {
  const failure = failureOf(session);
  return failure && !retriesChosen(failure, chosen) ? failure.name ?? "проверки" : "";
}

/** Полоса неудачной команды: что случилось, что сделать и одна кнопка. Исходный текст агента — в «Подробностях».
 *  Кнопка называет, что снимет: шаг помнит своё изделие, а на кабелях — то, что выбрано на экране (`chosen`). Выбрано другое —
 *  кнопка не главная и не нажимается: его кривая записалась бы под чужим именем. */
export function BenchFailure({ session, chosen, canRecover, busy, busyKey, onRetry, onRestoreLinks, onStop, onReleaseUnrestored }: {
  session: VnaBenchSession; chosen: BenchChosen; canRecover: boolean; busy: boolean; busyKey: string;
  onRetry: (said: VnaRetrySaid) => void; onStop: () => void;
  /** То же изделие с другими переходами: поставить на схему переходы потерянного шага. */
  onRestoreLinks: () => void;
  /** Администратору: закрыть сеанс, когда возврат настроек не проходит; null — нельзя. */
  onReleaseUnrestored: (() => void) | null;
}) {
  const failure = session.command ? null : failureOf(session)
    ?? (session.state === "recovery_required" ? { text: `Сеанс остановлен на полпути. Нажмите «${STOP_LABEL}».`, detail: session.error ?? null } : null);
  if (!failure) return null;
  const stuck = session.state === "recovery_required";
  const other = stuck && Boolean(session.can_retry) && !retriesChosen(failure, chosen);
  const lost = [failure.name, failure.through].filter(Boolean).join(" ");   // «СИ.050 через СИ.061 (порт 1)»
  const links = other && otherLinks(failure, chosen);
  const left = onCables(session), held = Boolean(left);   // на кабелях, может быть, мера проверки: советовать замер нельзя, сервер в нём откажет
  // Потерян замер изделия: пока её не сняли, повтор измерил бы её. Сначала — слово оператора, потом «Повторить».
  const first = left && stuck && session.can_retry && (failure.target || failure.capture) ? `${left.text} и подтвердите${other ? "" : `, потом подключите ${lost} и нажмите «Повторить»`}.` : "";
  // Другие — потому что их сменили на схеме; иначе программа подобрала другие или сменился файл: возвращать нечего.
  const replaced = links && linksKey(chosen.target!) !== linksKey(failure.target!);
  // Жирным — что случилось; что с прибором и что нажать — обычным текстом.
  const [what, rest] = failure.text.split(/(?<=\.)\s(.*)/s);
  return <div className="vna-failure" role="alert" data-tone={stuck && !session.can_retry ? "danger" : "warn"}>
    <div className="vna-failure-text">
      <strong>{what}</strong>{" "}{first ? <span>{first}{other && ` Потерян замер ${lost}.`}</span> : rest && !other && <span>{rest}</span>}
      {!first && !other && failure.name && failure.through && <span>{" "}Потерян замер {lost}.</span>}
      {other && !first && <span>{failure.check_id && chosen.target ? `На экране выбрано другое, а «Повторить» снимет фазу проверки: ${failure.name}. ${failure.go_on === false || held ? "Уберите" : "Измерьте выбранное — или уберите"} изделие со схемы.`
        : links ? `На экране другие переходы или их файлы, а «Повторить» снимет ${lost}. ${failure.go_on === false ? replaced ? "Верните прежние переходы." : "" : `Измерьте заново${replaced ? " — или верните прежние переходы" : ""}.`}`
        : chosen.target || chosen.capture ? `На экране выбрано другое, а «Повторить» снимет ${lost}. ${failure.go_on === false ? "Подключите" : "Измерьте выбранное — или подключите"} ${failure.name} и выберите его снова.`
        : `«Повторить» снимет ${lost}: подключите его и выберите на экране.`}</span>}
      {failure.go_on && !other && <span className="machine-muted">{held ? "" : "Можно и просто продолжить: выбрать другое изделие, измерить это или сменить переход на стенде — «Повторить» тогда пропадёт. "}Не помогает — «···» → «Прервать сеанс».</span>}
      {failure.detail && <details><summary>Подробности</summary><code>{failure.detail}</code></details>}
    </div>
    {stuck && canRecover && <div className="vna-failure-act">
      {other && failure.check_id && chosen.target && chosen.clear && <button type="button" className={held ? "primary" : "secondary"} disabled={busy} onClick={chosen.clear}>Убрать изделие</button>}
      {session.can_retry ? <>
        <button type="button" className={other || first ? "secondary" : "primary"} disabled={busy || other || Boolean(first) || chosen.planning} onClick={() => onRetry(session.failure?.name === undefined ? {} : retrySaid(failure, chosen))}>
          {busyKey === "retry" ? "Повторяем…" : failure.name ? `Повторить: ${failure.name}` : "Повторить"}</button>
        {replaced && <button type="button" className="secondary" disabled={busy} onClick={onRestoreLinks}>Вернуть переходы потерянного шага</button>}
      </>
        : <>
          <button type="button" className="primary danger" disabled={busy} onClick={onStop}>{STOP_LABEL}</button>
          {onReleaseUnrestored && <button type="button" className="secondary" disabled={busy} onClick={onReleaseUnrestored}>
            {busyKey === "release-unrestored" ? "Закрываем…" : "Закрыть без восстановления"}</button>}
        </>}
    </div>}
  </div>;
}

/** Подтверждение остановки: что остановится, во что вернётся прибор и что станет с калибровкой. */
export function StopWindow({ session, calibration, busy, onConfirm, close }: {
  session: VnaBenchSession; calibration: VnaBenchCalibration; busy: boolean; onConfirm: () => void; close: () => void;
}) {
  const running = session.command && session.state !== "aborting" ? session.command.label : "";
  const lines = [
    running ? `Остановится «${running}» — результат не сохранится.` : "",
    "Сеанс закроется, прибор вернётся к настройкам, которые были до сеанса.",
    calibration.valid ? `Калибровка ${formatServerClock(calibration.calibrated_at)} (действует до ${formatServerClock(calibration.valid_until)}) будет стёрта: `
      + "для следующего замера АКМ калибруют заново." : "",
    calibration.valid && running ? "Если прибор просто долго отвечает — подождите: ERP сама предложит «Повторить», калибровка сохранится." : "",
  ].filter(Boolean);
  return <ConfirmWindow title="Прервать сеанс?" lines={lines} warn={calibration.valid} danger confirmLabel="Прервать сеанс"
    cancelLabel="Не прерывать" busy={busy} onConfirm={onConfirm} close={close} />;
}
