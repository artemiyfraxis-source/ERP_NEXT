import { useEffect, useState } from "react";
import { ApiError, failureText, shippingApi, type PackPermission } from "./api";
import { num } from "./intakeStages";
import { PageWindow } from "./PageWindow";
import { parseDecimal } from "./decimalInput";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { useCanAct } from "./rights";
import "./deliveryFields.css";

/** Набранное «1,5» / «1 000,5» → «1.5» / «1000.5» для точного счёта; не число или отрицательное — null. */
const plain = (text: string | undefined): string | null => {
  const value = parseDecimal(text);
  if (value === null || value < 0) return null;
  const clean = String(text).trim().replace(/[ \u00a0\u202f]/g, "").replace(",", ".").replace(/^\+/, "");
  return clean.startsWith(".") ? `0${clean}` : clean;
};
const micros = (raw: string | undefined): bigint | null => {
  const text = plain(raw);
  if (text === null || !/^\d+(?:\.\d{0,6})?$/.test(text)) return null;
  const [whole, fraction = ""] = text.split(".");
  return BigInt(whole) * 1000000n + BigInt(fraction.padEnd(6, "0"));
};
const quantityText = (value: bigint) => `${value / 1000000n}.${String(value % 1000000n).padStart(6, "0")}`.replace(/\.?0+$/, "");

export function PackDecision({ project, editable, onReload }: {
  project: string; editable: boolean; onReload?: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const canManage = useCanAct("shipping"), canWarehouse = useCanAct("shipping_goods");
  const canEdit = (canManage || canWarehouse) && editable;
  return <div className="ship-pack-decision" onClick={(event) => event.stopPropagation()} onKeyDown={(event) => event.stopPropagation()}>
    <button type="button" className="secondary small" onClick={() => setOpen(true)}>{canEdit ? "Разрешить упаковку по КБ" : "Разрешения упаковки по КБ"}</button>
    {open && <PackingPermissionWindow project={project} editable={canEdit} close={() => setOpen(false)} saved={onReload} />}
  </div>;
}

export function PackingPermissionWindow({ project, items, editable, replace = false, close, saved }: {
  project: string; editable: boolean; close: () => void; saved?: () => Promise<void>;
  /** КБ, ради которых окно открыли: только они отмечены сразу. Без них не отмечено ничего. */
  items?: string[];
  /** Открыто из другого окна: встаёт на его место. */
  replace?: boolean;
}) {
  const [rows, setRows] = useState<PackPermission[] | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [marked, setMarked] = useState<Record<string, boolean>>({});
  const [edited, setEdited] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  /** КБ, ради которой открыли окно: лежит на складе, а паковать нельзя. */
  const unpermitted = (row: PackPermission) => Boolean(items?.includes(row.item_index)) && num(row.remaining) === 0 && num(row.physical_remaining) > 0;
  const load = async () => {
    const result = await shippingApi.packPermissions(project);
    setRows(result.permissions);
    setDraft((old) => Object.fromEntries(result.permissions.map((row) => [row.item_index, old[row.item_index] ?? row.remaining])));
  };
  useEffect(() => { let live = true;
    shippingApi.packPermissions(project).then((result) => {
      if (!live) return;
      // Названные КБ уже отмечены с остатком на складе: «да» — одним нажатием. Названа одна — за ней и пришли, отмечена
      // всегда. Из нескольких — только те, которым разрешения ещё не давали: выданное раньше (`version` > 0: снято нарочно
      // или израсходовано — не различить) само не возвращается.
      const single = new Set(items).size === 1;
      const blocked = editable ? result.permissions.filter((row) => unpermitted(row) && (single || row.version === 0)) : [];
      setRows(result.permissions);
      setDraft(Object.fromEntries(result.permissions.map((row) => [row.item_index, blocked.includes(row) ? row.physical_remaining : row.remaining])));
      setMarked(Object.fromEntries(blocked.map((row) => [row.item_index, true])));
    }).catch((reason) => { if (live) setError(failureText(reason, "Разрешения не загружены")); });
    return () => { live = false; };
  }, [project]);
  const totalCap = (row: PackPermission) => {
    const remaining = micros(draft[row.item_index]), consumed = micros(row.consumed);
    return remaining === null || consumed === null ? null : quantityText(consumed + remaining);
  };
  const chosen = (rows ?? []).filter((row) => marked[row.item_index] && (totalCap(row) === null || micros(totalCap(row)!) !== micros(row.quantity)));
  /** Отказ под полем: не число, меньше нуля, больше 6 знаков после запятой. */
  const rowProblem = (row: PackPermission): string => {
    const text = draft[row.item_index];
    if (text === undefined) return "";
    const checked = checkQuantity(text, { unit: row.unit, allowZero: true });
    if (isQuantityError(checked)) return checked.error === "количество должно быть больше 0" ? "количество не может быть меньше 0" : checked.error;
    return micros(text) === null ? "не более 6 знаков после запятой" : "";
  };
  const select = (row: PackPermission, checked: boolean) => {
    setMarked({ ...marked, [row.item_index]: checked });
    if (checked && !edited[row.item_index] && num(row.remaining) === 0) setDraft({ ...draft, [row.item_index]: row.physical_remaining });
    setNotice("");
  };
  // Только добавляем штуки — кнопка называет, сколько разрешит; иначе (лимит уменьшают, ошибка в поле) — «Сохранить».
  const grants = chosen.every((row) => !rowProblem(row) && Number(plain(draft[row.item_index])) > num(row.remaining));
  // Кнопка называет всё, что разрешит: сумму по единицам и чью (одну КБ — по номеру).
  const totals = chosen.reduce((sums, row) => sums.set(row.unit || "шт", (sums.get(row.unit || "шт") ?? 0n) + (micros(draft[row.item_index]) ?? 0n)), new Map<string, bigint>());
  const saveText = !chosen.length ? "Разрешить" : !grants ? `Сохранить разрешения · ${chosen.length} КБ`
    : `Разрешить ${[...totals].map(([unit, sum]) => `${quantityText(sum).replace(".", ",")} ${unit}`).join(" + ")} · ${chosen.length > 1 ? `${chosen.length} КБ` : chosen[0].item_index}`;
  async function save() {
    if (busy || !editable || !chosen.length) return;
    const invalid = chosen.find((row) => rowProblem(row) !== "" || totalCap(row) === null);
    if (invalid) { setError(`Не сохранено: ${invalid.item_index} — ${rowProblem(invalid) || "укажите количество"}`); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await shippingApi.savePackPermissions(project, chosen.map((row) => ({ item_index: row.item_index, quantity: totalCap(row)!, version: row.version })));
      setRows(result.permissions); setMarked({}); setEdited({});
      setDraft(Object.fromEntries(result.permissions.map((row) => [row.item_index, row.remaining])));
      setNotice("Разрешения упаковки сохранены"); await saved?.();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        setError("Разрешения изменились. Проверьте обновлённые количества и повторите сохранение. Ваш ввод сохранён.");
        try { await load(); } catch (reloadReason) { setRows(null); setError(failureText(reloadReason, "Разрешения не обновлены")); }
      } else setError(failureText(reason, "Разрешения не сохранены"));
    } finally { setBusy(false); }
  }
  return <PageWindow label={`Разрешения упаковки ${project}`} close={close} size="table" replace={replace} dirty={Object.keys(edited).length > 0}>
    <section className="panel intake-window pack-permission-window">
      <header className="page-head"><h2>Упаковка по КБ · {project}</h2><button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p className="muted">Для КБ без разрешения предложим неупакованный остаток. «Разрешить ещё» — количество для дальнейшей упаковки, без уже упакованного.</p>
      {error && <div role="alert" className="error-banner">{error}</div>}
      {notice && <div role="status" className="success-banner">{notice}</div>}
      {!rows ? <div className="empty">{error ? "Не удалось загрузить разрешения" : "Загрузка…"}</div> : !rows.length ? <div className="empty">В проекте нет КБ.</div> : <table className="grid compact intake-window-table">
        <colgroup><col style={{ width: "4%" }} /><col style={{ width: "36%" }} /><col style={{ width: "16%" }} /><col style={{ width: "16%" }} /><col style={{ width: "13%" }} /><col style={{ width: "15%" }} /></colgroup>
        <thead><tr><th aria-label="Отметка" /><th>КБ / наименование</th><th className="num">Уже упаковано, включая отгруженное</th><th className="num">На складе не упаковано</th><th className="num">Сейчас разрешено ещё</th><th className="num">Разрешить ещё, шт</th></tr></thead>
        <tbody>{rows.map((row) => <tr key={row.item_index}>
          <td><input type="checkbox" aria-label={`Изменить ${row.item_index}`} disabled={!editable || busy} checked={Boolean(marked[row.item_index])} onChange={(event) => select(row, event.target.checked)} /></td>
          <td><strong>{row.item_index}</strong><div title={row.name}>{row.name}</div>
            {editable && row.version > 0 && unpermitted(row) && !marked[row.item_index] && <small className="tone-warn">разрешение уже выдавалось — отметьте, если нужно ещё</small>}</td>
          <td className="num" data-label="Уже упаковано">{row.consumed}</td><td className="num" data-label="На складе не упаковано">{row.physical_remaining}</td><td className="num" data-label="Сейчас разрешено ещё">{row.remaining}</td>
          <td className="num" data-label="Разрешить ещё">{editable ? <><input className={rowProblem(row) ? "ship-qty invalid" : "ship-qty"} type="text" inputMode="decimal" aria-invalid={rowProblem(row) ? true : undefined} name={`pack-remaining-${row.item_index}`} autoComplete="off" aria-label={`Разрешить ещё ${row.item_index}`} disabled={busy} value={draft[row.item_index] ?? ""} onChange={(event) => { setDraft({ ...draft, [row.item_index]: event.target.value }); setEdited({ ...edited, [row.item_index]: true }); setMarked({ ...marked, [row.item_index]: true }); setNotice(""); }} />{rowProblem(row) ? <small className="tone-danger ship-row-error" role="alert">{rowProblem(row)}</small> : <small className="muted">Общий лимит: {totalCap(row) ?? "—"}</small>}</> : row.remaining}</td>
        </tr>)}</tbody>
      </table>}
      <div className="intake-window-actions">{editable ? <button className="primary" disabled={busy || !chosen.length || chosen.some((row) => rowProblem(row) !== "")} onClick={() => void save()}>{busy ? "Сохраняем…" : saveText}</button> : <span className="muted">Только просмотр</span>}</div>
    </section>
  </PageWindow>;
}
