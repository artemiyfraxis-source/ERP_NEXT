import { formatNumber, formatQty, plural } from "./format";
import { ProjectWindow } from "./ProjectWindow";
import type { StaleKitRequest } from "./projectSpecApi";

/** Что изменит пересчёт в одной позиции заявки. */
export type KitChange = { article: string; name: string; unit: string; was: string; need: string };

/** Карточка называет и заявки, где ждут строки маркировки: `marks` — сколько их, `old_quantities` — старые ли ещё и
 *  другие количества, `only_marks` — кроме них в заявке ничего нет (пересчёт её опустошил бы, сервер откажет). Ключей
 *  нет — причина одна, старое количество. `changes` — «было → нужно»; нет поля — ответ прежней версии сервера. */
export type CardStaleKit = StaleKitRequest & {
  marks?: number; other_names?: string[]; old_quantities?: boolean; only_marks?: boolean; changes?: KitChange[];
};
/** Заявка КБ, чей тираж уже целиком принят на склад ГП: отличается от спецификации, но пересчитывать нечего. */
export type MadeKit = { index: string; no: string; status: string; only_marks?: boolean };

/** Пересчёт этой заявки сервер примет: комплект ещё набирается и в нём есть что набирать. */
export const canRecount = (kit: CardStaleKit) => kit.resizable && !kit.only_marks;
export const REQUESTS = ["заявка", "заявки", "заявок"] as const;
const REQUESTS_ACC = ["заявку", "заявки", "заявок"] as const;

const NAMES_SHOWN = 5;
export function shortList(items: string[]): string {
  const rest = items.length - NAMES_SHOWN;
  return items.slice(0, NAMES_SHOWN).join(", ") + (rest > 0 ? ` и ещё ${rest}` : "");
}
export const shortNames = (names: string[]) => shortList(names.map((name) => `«${name}»`));

/** Изготовленные КБ: пересчитывать нечего; заявку, где осталась одна маркировка, отменяют — иначе она висит на доске. */
export function MadeKits({ kits }: { kits: MadeKit[] }) {
  const list = (items: MadeKit[]) => items.map((kit) => `${kit.index} (${kit.no})`).join(", ");
  const plain = kits.filter((kit) => !kit.only_marks), marks = kits.filter((kit) => kit.only_marks);
  return <>
    {plain.length > 0 && <p className="ps-quiet">
      {plain.length > 1 ? "Изготовлены" : "Изготовлена"} целиком: {list(plain)} — {plain.length > 1 ? "заявки отличаются" : "заявка отличается"} от спецификации, но пересчитывать {plain.length > 1 ? "их" : "её"} не нужно.
    </p>}
    {marks.length > 0 && <p className="ps-quiet">
      {marks.length > 1 ? "Изготовлены" : "Изготовлена"} целиком: {list(marks)} — в наборе только маркировка, набирать нечего. Отмените {marks.length > 1 ? "заявки" : "заявку"} в «Комплектации», иначе {marks.length > 1 ? "они останутся" : "она останется"} на доске.
    </p>}
  </>;
}

/** Почему заявку КБ надо пересчитать: старые количества, прежние наименования, лишняя маркировка. */
export function StaleReason({ kit }: { kit: CardStaleKit }) {
  if (kit.only_marks) return <>: в наборе только маркировка — расходник маркиратора, набирать нечего. Отмените заявку в «Комплектации».</>;
  const marks = kit.marks
    ? `в наборе ${kit.marks} ${plural(kit.marks, ["строка", "строки", "строк"])} маркировки — расходник маркиратора, пересчёт уберёт ${plural(kit.marks, ["её", "их", "их"])}.` : "";
  const names = kit.other_names?.length
    ? `${kit.other_names.length} поз. ${plural(kit.other_names.length, ["названа", "названы", "названы"])} не как в спецификации (${shortNames(kit.other_names)}). «Пересчитать» заменит ожидающие; позиции под ГРН сначала освободите в «Комплектации».` : "";
  const other = [names, marks].filter(Boolean).join(" Ещё ");
  if (other && !kit.old_quantities) return <>: {other}</>;
  const changes = kit.changes ?? [];
  return <> осталась со старым количеством{changes.length
    ? <>: {changes.slice(0, NAMES_SHOWN).map((change, i) => <span key={`${change.article}\u0000${change.name}`}>{i > 0 && "; "}
      {change.name || change.article} — <b>было {formatNumber(change.was)}, нужно {formatQty(change.need, change.unit)}</b></span>)}
      {changes.length > NAMES_SHOWN && ` и ещё ${changes.length - NAMES_SHOWN} поз.`}.</>
    : " — правка количества в спецификации её не меняет."}{other && ` Ещё ${other}`}</>;
}

/** «Пересчитать N заявок…»: что изменится во всех сразу, до нажатия. */
export function RecountWindow({ project, kits, done, close, run }: {
  project: string; kits: CardStaleKit[]; done: number | null; close: () => void; run: () => void;
}) {
  const label = `Пересчитать ${kits.length} ${plural(kits.length, REQUESTS_ACC)}`;
  return <ProjectWindow title={`Пересчитать заявки на комплектацию · ${project}`} label="Пересчитать заявки на комплектацию" size="m" busy={done !== null}
    close={close} onSubmit={run} primary={{ label: done === null ? label : `Пересчитываю ${Math.min(done + 1, kits.length)} из ${kits.length}…` }}>
    <p className="page-sub">Заявки примут количества спецификации. Набранное остаётся за заявкой, недостающее встаёт в ожидание.</p>
    <table className="ps-recount">
      <thead><tr><th>КБ и заявка</th><th>Позиция</th><th className="num">Было</th><th className="num">Нужно</th></tr></thead>
      <tbody>{kits.map((kit) => {
        const changes = kit.old_quantities === false ? [] : kit.changes ?? [];
        const head = <><b>{kit.index}</b> · {kit.no}</>;
        if (!changes.length) return <tr key={kit.index} className="ps-first"><td>{head}</td><td colSpan={3}>{kit.no} ({kit.status})<StaleReason kit={kit} /></td></tr>;
        return changes.map((change, i) => <tr key={`${kit.index}\u0000${change.article}\u0000${change.name}`} className={i ? undefined : "ps-first"}>
          <td>{i === 0 && head}</td><td>{change.name || change.article}</td>
          <td className="num" data-label="было">{formatNumber(change.was)}</td>
          <td className="num" data-label="нужно"><b>{formatQty(change.need, change.unit)}</b></td>
        </tr>);
      })}</tbody>
    </table>
  </ProjectWindow>;
}
