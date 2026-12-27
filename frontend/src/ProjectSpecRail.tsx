import type { KitsetAssembly } from "./api";
import { countLabel } from "./format";
import { exclusionText } from "./ProjectSostavTab";

/** Чем КБ отличается от остальных в списке: общее начало названий убрано («Кабельная сборка АБВГ.002.00000.» → «207.00»).
 *  Полное название — в заголовке КБ и в подсказке. Общего мало или КБ одна — как есть. */
export function shortKbNames(names: string[]): string[] {
  const known = names.filter(Boolean);
  if (known.length < 2 || known.length < names.length) return names;
  let same = 0;
  while (same < known[0].length && known.every((name) => name[same] === known[0][same])) same += 1;
  const cut = Math.max(known[0].lastIndexOf(" ", same - 1), known[0].lastIndexOf(".", same - 1)) + 1;
  return cut >= 8 && known.every((name) => name.length > cut) ? known.map((name) => name.slice(cut)) : names;
}

/** Чем КБ узнаётся на экране: индекс, а у второй с тем же индексом (расчёт может назвать его дважды) — ещё и место. */
export function kbIds(assemblies: KitsetAssembly[]): string[] {
  const seen = new Map<string, number>();
  return assemblies.map(({ index }) => {
    const count = (seen.get(index) ?? 0) + 1;
    seen.set(index, count);
    return count > 1 ? `${index}\u0000${count}` : index;
  });
}

export type KbMarks = { stale: boolean; unsaved: number };
const STALE = "заявка отличается от спецификации";
const STALE_SHORT = "заявка отличается";
const UNSAVED = "есть несохранённые строки";
const UNSAVED_SHORT = "не сохранено";

/** Список КБ проекта слева; на планшете и телефоне — поле выбора с «‹» и «›» (`KbPick`). */
export function KbRail({ assemblies, current, marks, pick }: {
  assemblies: KitsetAssembly[]; current: string; marks: (assembly: KitsetAssembly) => KbMarks; pick: (id: string) => void;
}) {
  const ids = kbIds(assemblies);
  const names = shortKbNames(assemblies.map((assembly) => assembly.name));
  const all = assemblies.map(marks);
  return <nav className="ps-rail" aria-label="КБ проекта">
    <div className="ps-rail-box">
      <div className="ps-rail-head" aria-hidden="true"><span>КБ</span><span>поз.</span></div>
      <ul className="ps-rail-list">
        {assemblies.map((assembly, i) => {
          const said = [assembly.excluded ? `снята с заказа: ${exclusionText(assembly.excluded)}` : "", all[i].stale ? STALE : "", all[i].unsaved ? UNSAVED : ""].filter(Boolean);
          return <li key={ids[i]}>
            <button type="button" className={assembly.excluded ? "ps-kb is-off" : "ps-kb"} aria-current={ids[i] === current}
              aria-label={[assembly.index, assembly.name, countLabel(assembly.components.length, ["позиция", "позиции", "позиций"]), ...said].filter(Boolean).join(", ")}
              title={[assembly.name, ...said].filter(Boolean).join(" — ")} onClick={() => pick(ids[i])}>
              <b>{assembly.index}</b>
              <span className="ps-kb-name">{names[i]}</span>
              <span className="ps-dots">{all[i].unsaved > 0 && <i className="ps-dot is-lost" />}{all[i].stale && <i className="ps-dot" />}</span>
              {assembly.excluded ? <span className="ps-kb-off">снята</span> : <span className="ps-kb-count">{assembly.components.length}</span>}
            </button>
          </li>;
        })}
      </ul>
    </div>
    {all.some((item) => item.stale || item.unsaved) && <ul className="ps-legend">
      {all.some((item) => item.unsaved) && <li><i className="ps-dot is-lost" aria-hidden="true" />{UNSAVED_SHORT}</li>}
      {all.some((item) => item.stale) && <li><i className="ps-dot" aria-hidden="true" />{STALE_SHORT}</li>}
    </ul>}
  </nav>;
}

export function KbPick({ assemblies, current, marks, pick }: Parameters<typeof KbRail>[0]) {
  const names = shortKbNames(assemblies.map((assembly) => assembly.name));
  const ids = kbIds(assemblies);
  const at = ids.indexOf(current);
  const off = assemblies.filter((assembly, i) => assembly.excluded && ids[i] !== current);
  const step = (by: number) => { const next = ids[at + by]; if (next) pick(next); };
  return <div className="ps-pick">
    <button type="button" className="secondary" aria-label="Предыдущая КБ" disabled={at <= 0} onClick={() => step(-1)}>‹</button>
    <select aria-label="КБ проекта" value={current} onChange={(event) => pick(event.target.value)}>
      {assemblies.map((assembly, i) => {
        const mark = marks(assembly);
        return <option key={ids[i]} value={ids[i]}>
          {[assembly.index, names[i], `${assembly.components.length} поз.`, assembly.excluded ? "снята с заказа" : "",
            mark.unsaved ? "не сохранено" : "", mark.stale ? "заявка отличается" : ""].filter(Boolean).join(" · ")}
        </option>;
      })}
    </select>
    <button type="button" className="secondary" aria-label="Следующая КБ" disabled={at >= assemblies.length - 1} onClick={() => step(1)}>›</button>
    {/* Поле закрыто — о снятых говорит строка под ним; кто, когда и почему — в самой КБ. */}
    {off.length > 0 && <p className="ps-pick-off">{off.length > 1 ? "Сняты" : "Снята"} с заказа: {off.map((assembly) => assembly.index).join(", ")}</p>}
  </div>;
}
