import { useEffect, useRef, useState } from "react";
import { ApiError, failureText, shippingApi, type PackPermission } from "./api";
import { num } from "./intakeStages";
import { PageWindow } from "./PageWindow";
import { parseDecimal } from "./decimalInput";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { formatNumber } from "./format";
import { useCanAct } from "./rights";
import "./deliveryFields.css";
import "./packWindow.css";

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

const SAVED_MS = 5000;
/** Итог после закрытия окна — тостом поверх экрана: самого окна уже нет, а экран под ним о разрешении не знает. */
function savedToast(text: string) {
  document.querySelector(".pack-toast")?.remove();
  const toast = document.createElement("div");
  toast.className = "pack-toast"; toast.setAttribute("role", "status");
  document.body.append(toast);
  toast.textContent = text;
  window.setTimeout(() => toast.remove(), SAVED_MS);
}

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
  // Окно закрыли, пока сохраняется: ответ уже никого не закрывает — на его месте может стоять окно другого проекта.
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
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
  };
  // Только добавляем штуки — кнопка называет, сколько разрешит; иначе (лимит уменьшают, ошибка в поле) — «Сохранить».
  const grants = chosen.every((row) => !rowProblem(row) && Number(plain(draft[row.item_index])) > num(row.remaining));
  // Кнопка называет всё, что разрешит: сумму по единицам и чью (одну КБ — по номеру).
  const totals = chosen.reduce((sums, row) => sums.set(row.unit || "шт", (sums.get(row.unit || "шт") ?? 0n) + (micros(draft[row.item_index]) ?? 0n)), new Map<string, bigint>());
  const totalText = [...totals].map(([unit, sum]) => `${quantityText(sum).replace(".", ",")} ${unit}`).join(" + ");
  const kbText = chosen.length === 1 ? chosen[0].item_index : `${chosen.length} КБ`;
  const saveText = !chosen.length ? "Разрешить" : !grants ? `Сохранить разрешения · ${chosen.length} КБ` : `Разрешить ${totalText} · ${kbText}`;
  async function save() {
    if (busy || !editable || !chosen.length) return;
    const invalid = chosen.find((row) => rowProblem(row) !== "" || totalCap(row) === null);
    if (invalid) { setError(`Не сохранено: ${invalid.item_index} — ${rowProblem(invalid) || "укажите количество"}`); return; }
    setBusy(true); setError("");
    const done = grants ? `Разрешено упаковать: ${totalText} · ${kbText}` : "Разрешения упаковки сохранены";
    try {
      await shippingApi.savePackPermissions(project, chosen.map((row) => ({ item_index: row.item_index, quantity: totalCap(row)!, version: row.version })));
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        setError("Разрешения изменились. Проверьте обновлённые количества и повторите сохранение. Ваш ввод сохранён.");
        try { await load(); } catch (reloadReason) { setRows(null); setError(failureText(reloadReason, "Разрешения не обновлены")); }
      } else setError(failureText(reason, "Разрешения не сохранены"));
      setBusy(false);
      return;
    }
    savedToast(done);
    // Экран не перечитался — разрешение всё равно записано: окно закрывается, а не говорит «не сохранено».
    try { await saved?.(); } catch { /* об этом скажет сам экран */ }
    if (live.current) close();
  }
  return <PageWindow label={`Разрешения упаковки ${project}`} close={close} size="table" replace={replace} dirty={Object.keys(edited).length > 0}>
    <section className="panel intake-window pack-window">
      <header className="page-head"><h2>{editable ? "Разрешить упаковку" : "Разрешения упаковки"} · {project}</h2><button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {error && <div role="alert" className="error-banner">{error}</div>}
      <div className="pack-body">
        {!rows ? <div className="empty">{error ? "Не удалось загрузить разрешения" : "Загрузка…"}</div> : !rows.length ? <div className="empty">В проекте нет КБ.</div> : <div className="table-scroll pack-scroll"><table className="pack-table pack-kbs pack-permits">
          <thead><tr><th aria-label="Отметка" /><th>КБ</th><th>Наименование</th><th className="num" title="Вместе с отгруженным">Упаковано</th><th className="num" title="Принято и ещё не упаковано">На складе</th><th className="num" title="Осталось от выданного разрешения">Разрешено</th><th className="num">Разрешить ещё</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.item_index}>
            <td className="pack-tick"><input type="checkbox" aria-label={`Изменить ${row.item_index}`} disabled={!editable || busy} checked={Boolean(marked[row.item_index])} onChange={(event) => select(row, event.target.checked)} /></td>
            <td className="pack-kb"><strong>{row.item_index}</strong></td>
            <td className="pack-name">{row.name}
              {editable && row.version > 0 && unpermitted(row) && !marked[row.item_index] && <small className="tone-warn pack-note">разрешение уже выдавалось — отметьте, если нужно ещё</small>}</td>
            <td className="num" data-label="Упаковано">{formatNumber(row.consumed)}</td><td className="num" data-label="На складе">{formatNumber(row.physical_remaining)}</td><td className="num" data-label="Разрешено">{formatNumber(row.remaining)}</td>
            <td className="num pack-qty">{editable ? <><input className={`pack-input pack-number${rowProblem(row) ? " invalid" : ""}`} type="text" inputMode="decimal" aria-invalid={rowProblem(row) ? true : undefined} name={`pack-remaining-${row.item_index}`} autoComplete="off" aria-label={`Разрешить ещё ${row.item_index}`} disabled={busy} value={draft[row.item_index] ?? ""} onChange={(event) => { setDraft({ ...draft, [row.item_index]: event.target.value }); setEdited({ ...edited, [row.item_index]: true }); setMarked({ ...marked, [row.item_index]: true }); }} />{rowProblem(row) && <small className="tone-danger pack-note" role="alert">{rowProblem(row)}</small>}</> : formatNumber(row.remaining)}</td>
          </tr>)}</tbody>
        </table></div>}
      </div>
      <div className="pack-foot">{editable ? <button type="button" className="primary" disabled={busy || !chosen.length || chosen.some((row) => rowProblem(row) !== "")} onClick={() => void save()}>{busy ? "Сохраняем…" : saveText}</button> : <span className="muted">Только просмотр</span>}</div>
    </section>
  </PageWindow>;
}
