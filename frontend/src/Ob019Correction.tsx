import { useEffect, useState, type ReactNode } from "react";
import { ApiError, failureText } from "./api";
import { commandResult, machineControlApi, operatorText, type CorrectionBody, type CorrectionCase, type MachineCommand, type MachineControl,
  type TransferPlan } from "./machineControlApi";

/** «3 Проба и поправка» (макет владельца 08.12.2026): таблица из трёх строк — длина, зачистка начала, зачистка конца:
 *  «На станке» · «Получилось» (вводит оператор, что намерил) · «Что будет» словами. «Записать поправку · N» шлёт все
 *  введённые строки одной пачкой (всё или ничего; зачистка первой, длина последней). Длину станок поправляет сам своей
 *  поправкой (ПЛК считает её по импульсу), длина задания остаётся; поправка зачистки — смещение ERP: новое значение
 *  зачистки встаёт на чертёж жёлтым и уходит на станок общей кнопкой «Записать в станок». Показанное значение станка
 *  уходит как `seen`: на станке уже другое — сервер откажет (409). */

/** Что можно измерить линейкой после пробы; стягивание — режимом на чертеже (владелец 19.11.2026). */
export const MEASURABLE: [string, string][] = [
  ["length_mm", "Длина"], ["strip_front_mm", "Зачистка начала"], ["strip_back_mm", "Зачистка конца"],
];
/** Start of the server's refusal when D54 moved since the measurement (production/machine_writes.LENGTH_CORRECTION_CHANGED). */
const LENGTH_CHANGED = "Поправка длины на станке изменилась";
const ETK_CASES: [CorrectionCase, string][] =[["etk", "Только ЭТК"], ["both", "И станок, и ЭТК"]];

function decimal(text: string | null | undefined): number | null {
  if (!text) return null;
  const value = Number(text.replace(",", ".").replace(/\s/g, ""));
  return text.trim() && Number.isFinite(value) ? value : null;
}

const mm = (value: number) => value.toFixed(2).replace(".", ",");
const signed = (value: number) => `${value > 0.004 ? "+" : ""}${mm(value)}`;
const signedText = (text: string) => { const value = decimal(text); return value === null ? text : signed(value); };

/** Предпросмотр словами: «На станке 325,00, получилось 320,00 → поправка +5,00, следующая запись 330,00». */
export function correctionPreview(written: number, measured: number, base: number | null): string {
  const offset = written - measured;
  const next = base === null ? "" : `, следующая запись ${mm(Math.max(base + offset, 0))}`;
  return `На станке ${mm(written)}, получилось ${mm(measured)} → поправка ${signed(offset)} мм${next}`;
}

const sameSize = (a: number, b: number) => Math.abs(a - b) < 0.005;

export function Ob019Correction({ inventory, control, plan, machine, linkUp, onSaved, quiet = "", children }: {
  inventory: string; control: MachineControl; plan: TransferPlan | null;
  /** Значения на станке сейчас, мм (по ключу параметра). */
  machine: Record<string, number | null>;
  linkUp: boolean;
  /** Refresh after correction; only strip corrections may stage a recalculated setpoint. */
  onSaved: (parameter: string) => Promise<string>;
  /** Станок режет или нет связи: раздел одной строкой с причиной, без таблицы. */
  quiet?: string;
  children?: ReactNode;
}) {
  const [measured, setMeasured] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<{ tone: "ok" | "danger"; text: string }[]>([]);
  const [lengthCommand, setLengthCommand] = useState<MachineCommand | null>(null);
  const [etkOpen, setEtkOpen] = useState(false);
  const [etkParameter, setEtkParameter] = useState("strip_front_mm");
  const [etkCase, setEtkCase] = useState<CorrectionCase>("etk");
  const [etkValue, setEtkValue] = useState("");
  const polledLengthCommand = lengthCommand ? control.commands.find((item) => item.id === lengthCommand.id) : undefined;
  const correctionCommand = polledLengthCommand ?? lengthCommand;
  // The server keeps only recent commands; retain the observed outcome when later writes leave it out of history.
  useEffect(() => {
    if (polledLengthCommand && polledLengthCommand !== lengthCommand) setLengthCommand(polledLengthCommand);
  }, [polledLengthCommand, lengthCommand]);
  const correctionPending = !!correctionCommand && ["queued", "taken"].includes(correctionCommand.status);
  // Applied («done») or maybe applied («unknown»: the answer was lost) — the measurement is spent either way: the PLC
  // may already hold the new correction, and the same measurement sent again would correct the length twice.
  const lengthUnknown = correctionCommand?.status === "unknown";
  useEffect(() => {
    if (correctionCommand?.status === "done" || correctionCommand?.status === "unknown") setMeasured((current) => ({ ...current, length_mm: "" }));
  }, [correctionCommand?.id, correctionCommand?.status]);

  const stored = (key: string) => control.offsets.find((item) => item.key === key);
  const lengthNow = linkUp ? decimal(control.length_correction?.value) : null;
  // D54 as it was when the length was measured — captured with the first keystroke of the measurement (or, if the
  // machine had not sent it yet, as soon as it does — nothing can be sent before), cleared with the measurement. The
  // panel re-polls every 1–3 s: the live value at the click would already hold a pulse whose answer was lost, and the
  // server's «поправка станка изменилась» guard would let the same measurement correct the length twice.
  const [lengthSeen, setLengthSeen] = useState<string | null>(null);
  // After the server refused the length because D54 moved (LENGTH_CORRECTION_CHANGED), the old D54 is stale: a NEW
  // measurement (text other than the refused one) re-captures it — replacing «320» with «319,5» in one action must not
  // stay refused forever. Any other refusal («на станок уже идёт запись» from a second tablet) keeps the captured D54:
  // re-reading it then would take the already-corrected value and correct the length twice. Holds the refused text.
  const [lengthRefused, setLengthRefused] = useState<string | null>(null);
  const lengthEntered = (measured.length_mm ?? "").trim() !== "";
  const liveCorrection = lengthNow !== null ? control.length_correction?.value || null : null;
  useEffect(() => {
    if (!lengthEntered) setLengthSeen(null);
    else if (lengthSeen === null && liveCorrection !== null) setLengthSeen(liveCorrection);
  }, [lengthEntered, lengthSeen, liveCorrection]);
  const etkKeys = MEASURABLE.filter(([key]) => !!stored(key)?.etk && key !== "length_mm");
  const etkAllowed = !!plan?.group_id && etkKeys.length > 0;

  /** Строки таблицы: что на станке, что намерили, что будет — словами. */
  const rows = MEASURABLE.map(([key, label]) => {
    const length = key === "length_mm";
    const written = linkUp ? machine[key] ?? null : null;
    const text = measured[key] ?? "";
    const got = decimal(text);
    const entered = text.trim() !== "";
    const planRow = plan?.rows.find((item) => item.key === key);
    const base = planRow ? (planRow.offset === null ? null : decimal(planRow.nominal))
      : written === null ? null : written - (decimal(stored(key)?.offset) ?? 0);
    const storedOffset = length ? 0 : decimal(stored(key)?.offset) ?? 0;
    const same = got !== null && written !== null && sameSize(got, written);
    // The strip came out as the machine holds it: the right offset is 0 (offset = W − M). With a stored offset left
    // from another wire the row still goes — the server takes the offset back to 0; with none there is nothing to send.
    const equal = same && (length || Math.abs(storedOffset) < 0.005);
    let say: ReactNode = "";
    let mute = true;
    let problem = "";
    if (entered && got === null) problem = "введите число";
    else if (length && got !== null && got <= 0) problem = "Измеренная длина должна быть больше нуля";
    else if (got !== null && written === null) problem = "Нужна связь со станком: поправка считается от значения на станке";
    if (problem) say = problem;
    else if (got !== null && written !== null) {
      mute = equal;
      if (equal) say = "совпадает — без поправки";
      else if (same) say = `совпадает; поправка станка ${signed(storedOffset)} будет снята${base === null ? "" : `, следующая запись ${mm(Math.max(base, 0))}`}`;
      else if (length) {
        const now = lengthNow ?? 0;
        say = <>Станок сам пересчитает поправку длины (сейчас <span className="tnum">{signed(now)}</span> мм); длина
          задания <span className="tnum">{mm(written)}</span> мм остаётся</>;
      } else say = correctionPreview(written, got, base);
    } else if (length) say = lengthNow !== null ? `поправка длины станка сейчас ${signed(lengthNow)} мм` : "";
    else {
      const offset = decimal(stored(key)?.offset);
      say = offset ? `поправка зачистки сейчас ${signed(offset)} мм` : "";
    }
    return { key, label, length, written, got, entered, equal, say, mute, problem };
  });
  // Strips first, the length (a PLC pulse) last: the same order the server keeps.
  const toSend = rows.filter((row) => row.got !== null && row.written !== null && !row.equal && !row.problem)
    .sort((a, b) => Number(a.length) - Number(b.length));
  const lengthSending = toSend.some((row) => row.length);
  const why = !control.can_edit ? "Запись поправок вам не разрешена"
    : lengthSending && (correctionPending || control.commands.some((item) => ["queued", "taken"].includes(item.status))) ? "Дождитесь результата записи на станок"
    : lengthSending && control.problem ? control.problem.startsWith("Записывать можно, когда")
      ? "Поправка — после остановки и готовности станка" : operatorText(control.problem)
    : rows.some((row) => row.problem) ? rows.find((row) => row.problem)!.problem
    : lengthSending && lengthSeen === null ? "Станок не прислал поправку длины — дождитесь данных"
    : !toSend.length ? "Введите, сколько получилось" : "";

  const save = async () => {
    setBusy(true);
    setResults([]);
    try {
      const items: CorrectionBody[] = toSend.map((row) => ({ parameter: row.key, case: "machine" as const,
        measured: measured[row.key].trim(), seen: mm(row.written!),
        // The PLC correction as it was when the piece was measured: the server refuses a repeat over a changed one.
        ...(row.length && lengthSeen !== null ? { seen_correction: lengthSeen } : {}) }));
      const answer = await machineControlApi.correctBatch(inventory, items);
      const out: { tone: "ok" | "danger"; text: string }[] = [];
      for (const [index, item] of items.entries()) {
        const row = toSend[index];
        const result = answer.items[index];
        if (row.length) {
          if (!result?.command) {
            // The strips above are already applied: show them next to the failure.
            setResults([...out, { tone: "danger", text: "Станок не подтвердил приём поправки — обновите карточку" }]);
            return;
          }
          setLengthCommand(result.command);
          await onSaved(item.parameter);
          continue;
        }
        const done = await onSaved(item.parameter);
        out.push({ tone: "ok", text: `${row.label}: ${result?.offset === null || result?.offset === undefined ? "без изменений"
          : `поправка ${signedText(result.offset)} мм`}${done ? `. ${done[0].toUpperCase()}${done.slice(1)}` : ""}` });
      }
      setMeasured((current) => Object.fromEntries(Object.entries(current).filter(([key]) => key === "length_mm")));
      setResults(out);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409 && reason.message.startsWith(LENGTH_CHANGED)
        && toSend.some((row) => row.length)) setLengthRefused(measured.length_mm ?? "");
      setResults([{ tone: "danger", text: failureText(reason, "Не удалось записать поправку") }]);
    } finally {
      setBusy(false);
    }
  };

  const saveEtk = async () => {
    setBusy(true);
    setResults([]);
    try {
      const row = rows.find((item) => item.key === etkParameter)!;
      const answer = await machineControlApi.correct(inventory, {
        parameter: etkParameter, case: etkCase, measured: etkCase === "both" ? measured[etkParameter]?.trim() || undefined : undefined,
        seen: etkCase === "both" && row.written !== null ? mm(row.written) : undefined,
        etk_value: etkValue.trim(), group_id: plan?.group_id ?? undefined,
      });
      const parts = [answer.offset === null ? "" : `поправка ${signedText(answer.offset)} мм`,
        ...answer.etk.map((item) => `ЭТК ${item.project}, ревизия ${item.revision}`)].filter(Boolean);
      setEtkValue("");
      setMeasured((current) => ({ ...current, [etkParameter]: "" }));
      const done = await onSaved(etkParameter);
      setResults([{ tone: "ok", text: `Размер в ЭТК исправлен: ${parts.join("; ") || "без изменений"}${done ? `. ${done[0].toUpperCase()}${done.slice(1)}` : ""}` }]);
    } catch (reason) {
      setResults([{ tone: "danger", text: failureText(reason, "Не удалось исправить ЭТК") }]);
    } finally {
      setBusy(false);
    }
  };
  const etkWhy = !control.can_edit ? "Запись поправок вам не разрешена" : !etkValue.trim() ? "Введите верный размер ЭТК"
    : etkCase === "both" && !decimal(measured[etkParameter]) ? "Для «И станок, и ЭТК» введите, сколько получилось" : "";

  const legacy = control.length_correction?.legacy_offset ?? control.offsets.find((item) => item.key === "length_mm")?.offset;
  const lengthFeedback = correctionCommand ? commandResult(correctionCommand) : null;
  if (quiet) return <section className="sec" aria-label="Проба и поправка">
    <div className="sec-head"><span className="step">3</span><h3>Проба и поправка</h3><span className="hint">{quiet}</span></div>
  </section>;
  return <section className={`sec${toSend.length ? " focus" : ""}`} aria-label="Проба и поправка">
    <div className="sec-head"><span className="step">3</span><h3>Проба и поправка</h3><span className="sp" />
      <span className="hint">отрежьте 1–3 шт в режиме «Один цикл», измерьте линейкой, введите, что получилось</span></div>
    <div className="trial" role="table" aria-label="Проба">
      <div className="tr h" role="row"><span role="columnheader">Что мерили</span><span className="num" role="columnheader">На станке</span>
        <span className="num" role="columnheader">Получилось</span><span role="columnheader">Что будет</span></div>
      {rows.map((row) => <div className="tr" role="row" key={row.key}>
        <span role="rowheader">{row.label}</span>
        <span className="num tnum" role="cell">{row.written === null ? "—" : `${mm(row.written)} мм`}</span>
        <span className="num" role="cell"><input inputMode="decimal" autoComplete="off" placeholder="мм" aria-label={`${row.label}: получилось, мм`}
          value={measured[row.key] ?? ""} disabled={busy || (row.length && correctionPending)}
          onChange={(event) => {
            if (row.length && lengthRefused !== null && event.target.value.trim() !== lengthRefused.trim()) {
              setLengthRefused(null); setLengthSeen(null);
            }
            setMeasured((current) => ({ ...current, [row.key]: event.target.value }));
          }} /></span>
        <span className={`say${row.mute ? " mute" : ""}${row.problem ? " tone-danger" : ""}`} role="cell">{row.say}</span>
      </div>)}
    </div>
    {etkOpen && etkAllowed && <div className="etk-form" role="group" aria-label="Размер в ЭТК неверный">
      <label className="machine-input"><span className="machine-input-label">Что исправить в ЭТК</span>
        <select value={etkParameter} onChange={(event) => setEtkParameter(event.target.value)}>
          {etkKeys.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label className="machine-input"><span className="machine-input-label">Что не так</span>
        <select value={etkCase} onChange={(event) => setEtkCase(event.target.value as CorrectionCase)}>
          {ETK_CASES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select></label>
      <label className="machine-input"><span className="machine-input-label">Верный размер ЭТК, мм</span>
        <input inputMode="decimal" value={etkValue} onChange={(event) => setEtkValue(event.target.value)}
          placeholder={plan?.rows.find((item) => item.key === etkParameter)?.nominal ? `сейчас ${plan.rows.find((item) => item.key === etkParameter)!.nominal}` : ""} /></label>
      <button type="button" className="secondary" disabled={busy || Boolean(etkWhy)} onClick={() => void saveEtk()}>Исправить ЭТК</button>
      {etkWhy && <span className="machine-muted">{etkWhy}</span>}
    </div>}
    <div className="trial-foot">
      <span className="hint">{why && toSend.length === 0 ? "Поправка считается от значения на станке, пустые строки не трогаются" : why || "После записи отрежьте ещё 1 шт и проверьте"}</span>
      <span className="sp" />
      {etkAllowed && <button type="button" className="link" aria-expanded={etkOpen} onClick={() => setEtkOpen(!etkOpen)}>Размер в ЭТК неверный…</button>}
      <button type="button" className={`big${toSend.length ? " primary" : " secondary"}`} disabled={busy || Boolean(why)} onClick={() => void save()}>
        {toSend.length ? `Записать поправку · ${toSend.length}` : "Записать поправку"}</button>
    </div>
    {(results.length > 0 || lengthFeedback) && <div className="trial-foot">
      {results.map((item) => <span key={item.text} className={item.tone === "ok" ? "tone-ok" : "tone-danger"} role="status">{item.text}</span>)}
      {lengthFeedback && <span className={`tone-${lengthUnknown ? "warn" : lengthFeedback.tone}`} role="status">
        Поправка длины: {lengthUnknown ? "результат неизвестен — проверьте поправку станка, отрежьте 1 шт и перемерьте" : lengthFeedback.text}
        {correctionCommand?.status === "done" && correctionCommand.length_correction_after != null
          && `. Поправка станка: ${correctionCommand.length_correction_after} мм`}
      </span>}
    </div>}
    {legacy && decimal(legacy) !== 0 && <p className="machine-muted">Длина провода: старая поправка ERP {signedText(legacy)} мм — больше не применяется</p>}
    {children}
  </section>;
}
