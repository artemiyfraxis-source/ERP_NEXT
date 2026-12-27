import { useState, type FormEvent } from "react";
import { fulfillmentApi, type FulfillmentLine, type FulfillmentRequest } from "./api";
import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { actionFailure } from "./fulfillmentShared";
import { formatQty, unitKey } from "./format";
import { wholePiecesError } from "./FulfillmentBulkLots";
import { useHandTyped } from "./vnaScan";
import { PageWindow } from "./PageWindow";
import "./fulfillmentBoard.css";

/* «Исправить единицу позиции» (ревью #1297): потребность записана не в той единице («Компаунд 1 шт», а партия в кг).
   Новая единица и новое количество вводятся вместе — 100 шт не равны 170 м; причина обязательна. Спецификацию проекта
   окно не меняет и прямо говорит об этом. Позиция без партии, резерва и выдачи — иначе кнопки нет. */

/** Можно ли исправить единицу этой строки: ни партии, ни резерва, ни выдачи, ни отметки «есть, не заведено». */
export function canCorrectUnit(line: FulfillmentLine) {
  return !line.lot && Number(line.reserved) <= 0 && Number(line.issued) <= 0
    && !(line as FulfillmentLine & { off_book?: boolean }).off_book;
}

export function CorrectUnitWindow({ request, line, project, lotUnit = "", close, done }: {
  request: FulfillmentRequest;
  line: FulfillmentLine;
  project: string;
  /** Единица партии, которая лежит на складе: подставлена, человек вводит количество. */
  lotUnit?: string;
  close: () => void;
  done: (message: string) => void;
}) {
  const [unit, setUnit] = useState(lotUnit);
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // Скан коробки, пока открыто окно, — не единица и не причина: поле возвращает набранное руками, Enter сканера не отправляет.
  const fields = { unit: useHandTyped(unit, setUnit), quantity: useHandTyped(quantity, setQuantity), reason: useHandTyped(reason, setReason) };

  function problem() {
    if (!unit.trim()) return "Укажите новую единицу";
    if (unitKey(unit) === unitKey(line.unit)) return `Позиция уже в «${line.unit}» — исправлять нечего`;
    const number = Number(quantity.replace(",", ".").replace(/\s/g, ""));
    if (!quantity.trim() || !Number.isFinite(number) || number <= 0) return "Укажите количество в новой единице: единицу без количества не меняют";
    const whole = wholePiecesError(number, unit);
    if (whole) return whole;
    if (!reason.trim()) return "Укажите причину: почему единица позиции неверна";
    return "";
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found = problem();
    if (found) { setError(found); return; }
    setBusy(true);
    setError("");
    try {
      const amount = quantity.replace(",", ".").replace(/\s/g, "");
      await fulfillmentApi.correctUnit(request.id, line.id, request.version, unit.trim(), amount, reason.trim());
      close();
      done(`Единица позиции «${line.name || line.article}» исправлена: ${formatQty(line.requirement, line.unit)} → ${formatQty(amount, unit)}`);
    } catch (reason) {
      setError(actionFailure(reason, "Единицу позиции исправить не удалось"));
    } finally {
      setBusy(false);
    }
  }

  return <PageWindow label={`Исправить единицу позиции · ${line.name || line.article}`} close={close} size="m" replace dirty={Boolean(unit.trim() !== lotUnit || quantity.trim() || reason.trim())}>
    <form className="panel unit-fix" onSubmit={(event) => void submit(event)}>
      <header className="page-head"><h2>Исправить единицу позиции</h2>
        <button type="button" className="fb-window-x" data-window-close="" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p><strong>{line.name || line.article}</strong> · {request.number} · сейчас <strong>{formatQty(line.requirement, line.unit)}</strong></p>
      {error && <div className="error-banner" role="alert"><FulfillmentErrorText text={error} /></div>}
      {Object.values(fields).some((field) => field.refused) && <p className="warning-inline" role="alert">Скан не принят: здесь вводят руками. Закройте окно и отсканируйте коробку ещё раз.</p>}
      <div className="form-grid">
        <label>Новая единица *<input name="unit" autoComplete="off" maxLength={32} value={unit} aria-invalid={Boolean(error) && !unit.trim()} onKeyDown={fields.unit.fromScanner} onChange={(event) => setUnit(event.target.value)} /></label>
        <label>Количество в новой единице *<input name="quantity" inputMode="decimal" autoComplete="off" value={quantity} aria-invalid={Boolean(error) && (!quantity.trim() || error === wholePiecesError(quantity, unit))} onKeyDown={fields.quantity.fromScanner} onChange={(event) => setQuantity(event.target.value)} /></label>
        <label className="wide">Причина *<input name="reason" autoComplete="off" maxLength={500} value={reason} aria-invalid={Boolean(error) && !reason.trim()} onKeyDown={fields.reason.fromScanner} onChange={(event) => setReason(event.target.value)} /></label>
      </div>
      <p className="warning-inline">В спецификации проекта единица остаётся прежней («{line.unit}») — она берётся из расчёта.
        При смене тиража количество этой позиции ERP не пересчитает — его меняете вы.{project ? <>{" "}Проект: <a href={`?section=projects&project=${encodeURIComponent(project)}`}>{project}</a>.</> : null}</p>
      <div className="fulfillment-actions">
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="submit" className="primary" disabled={busy}>Исправить единицу</button>
      </div>
    </form>
  </PageWindow>;
}
