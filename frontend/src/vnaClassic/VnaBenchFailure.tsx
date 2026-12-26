import { ConfirmWindow } from "../TaskCardWindows";
import { formatServerClock } from "../serverTime";
import type { VnaBenchCalibration, VnaBenchFailureView, VnaBenchSession, VnaRetrySaid } from "./vnaBenchApi";
import { CURVE_ELSEWHERE, linksKey, onCables, otherLinks, retriesChosen, retrySaid, type BenchChosen } from "./vnaBenchWorkflow";
import "../VnaBenchFailure.css";

/* Неудачная команда прибора и остановка сеанса (22.12.2026). В тот день рядом с «Повторить» стояла «Восстановить»: её
   нажали, и действующая калибровка стёрлась. Теперь рядом с «Повторить» ничего нет, остановка называется тем, что делает,
   живёт в меню «···» и перед калиброванным сеансом говорит, что будет потеряно. */

export const STOP_LABEL = "Прервать сеанс и вернуть прибор в состояние до сеанса";

/** Старый ответ сервера (до 22.12.2026) не знает `failure`: слова — здешние, причина — как пришла. */
function failureOf(session: VnaBenchSession): VnaBenchFailureView | null {
  if (session.failure !== undefined) return session.failure;
  if (session.state !== "recovery_required") return null;
  return { text: session.can_retry ? "ВАЦ не выполнил шаг. Нажмите «Повторить» — калибровка сохранится, если она цела на приборе."
    : `ВАЦ не выполнил шаг. Нажмите «${STOP_LABEL}».`, detail: session.error ?? null };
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
  const links = other && otherLinks(failure, chosen);
  // Другие — потому что их сменили на схеме; иначе программа подобрала другие или сменился файл: возвращать нечего.
  const replaced = links && linksKey(chosen.target!) !== linksKey(failure.target!);
  // Потерян замер изделия, а на кабелях, может быть, мера проверки: повтор измерил бы её. Сначала — слово оператора, потом «Повторить».
  const left = onCables(session), lost = [failure.name, failure.through].filter(Boolean).join(" ");
  const first = left && stuck && session.can_retry && (failure.target || failure.capture) ? `${left.text} и подтвердите${other ? "" : `, потом подключите ${lost} и нажмите «Повторить»`}.` : "";
  // Жирным — что случилось; что с прибором и что нажать — обычным текстом.
  const [what, rest] = failure.text.split(/(?<=\.)\s(.*)/s);
  return <div className="vna-failure" role="alert" data-tone={stuck && !session.can_retry ? "danger" : "warn"}>
    <div className="vna-failure-text">
      <strong>{what}</strong>{" "}{first ? <span>{first}{other && ` Потерян замер ${lost}.`}</span> : rest && !other && <span>{rest}</span>}
      {other && !first && <span>{failure.mode === "reference" ? `${CURVE_ELSEWHERE} — повторите там.` : links
        ? `На экране другие переходы или их файлы, а «Повторить» снимет ${[failure.name, failure.through].filter(Boolean).join(" ")}. Измерьте заново${replaced ? " — или верните прежние переходы" : ""}.`
        : failure.check_id ? `На экране выбрано другое, а «Повторить» снимет фазу проверки: ${failure.name}. ${left ? "Начните" : "Измерьте выбранное — или начните"} проверку заново.`
          : `На экране выбрано другое, а «Повторить» снимет ${failure.name}. Измерьте выбранное — или подключите ${failure.name} и выберите его снова.`}</span>}
      {failure.go_on && !other && !first && <span className="machine-muted">Можно и просто продолжить: {failure.check_id ? "начать проверку заново" : "выбрать другое изделие или измерить это"}. Не помогает — «···», «Прервать сеанс».</span>}
      {failure.detail && <details><summary>Подробности</summary><code>{failure.detail}</code></details>}
    </div>
    {stuck && canRecover && <div className="vna-failure-act">
      {session.can_retry ? <>
        <button type="button" className={other || first ? "secondary" : "primary"} disabled={busy || other || Boolean(first) || chosen.planning} onClick={() => onRetry(retrySaid(failure, chosen))}>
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
