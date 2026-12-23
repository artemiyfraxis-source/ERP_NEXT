import { formatServerClock } from "./serverTime";
import type { VnaBenchCalibration } from "./vnaBenchApi";
import "./VnaKeptCalibration.css";

/* Калибровка живёт весь свой срок, что бы ни случилось с сеансом (владелец, 22.12.2026: «так надо чтобы калибровка сохранялась,
   а не затиралась»). ERP хранит её на ПК ВАЦ и возвращает сама, без вопроса; здесь — только слова. Сервер не прислал `kept`,
   `continued` и `not_continued` (выключено или старый сервер) — экран прежний. */

/** «Калибровка 09:33 сохранится до 13:33.» — для остановки и закрытия сеанса; "" — калибровка не хранится. */
export function keptLine(calibration: VnaBenchCalibration): string {
  return calibration.kept ? `Калибровка ${formatServerClock(calibration.kept.calibrated_at)} сохранится до ${formatServerClock(calibration.kept.valid_until)}.` : "";
}

/** Почему сеанс открылся без прошлой калибровки, хотя она ещё не истекла; "" — говорить не о чем. */
export function notContinuedLine(calibration: VnaBenchCalibration): string {
  const said = calibration.not_continued;
  if (!said) return "";
  // «Температура ВАЦ…» — со строчной; «ВАЦ…», «АКМ…» — как есть.
  const reason = /^[А-ЯЁ][а-яё]/.test(said.reason) ? said.reason.charAt(0).toLowerCase() + said.reason.slice(1) : said.reason;
  return `Калибровка ${formatServerClock(said.calibrated_at)} не продолжена: ${reason}.`;
}

/** Строка под состоянием стенда: калибровка — из прошлого сеанса. Чего ERP увидеть не может — снимали ли кабель — сказано
 *  рядом с кнопкой, без вопроса. Время калибровки — в строке состояния, здесь не повторяется. */
export function ContinuedCalibration({ calibration, canRedo, disabled, onRedo }: {
  calibration: VnaBenchCalibration; canRedo: boolean; disabled: boolean; onRedo: () => void;
}) {
  if (!calibration.valid || !calibration.continued) return null;
  const { operator } = calibration.continued;
  return <div className="vna-continued" role="note">
    <span>Калибровка продолжена из прошлого сеанса{operator ? ` (${operator})` : ""} — АКМ подключать не нужно.{" "}
      <span className="machine-muted">Снимали кабель или переход порта — калибруйте заново.</span></span>
    {canRedo && <button type="button" className="secondary small" disabled={disabled} onClick={onRedo}>Откалибровать заново</button>}
  </div>;
}
