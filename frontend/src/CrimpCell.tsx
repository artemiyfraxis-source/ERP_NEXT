// Обжим контакта по сечениям: один компонент для вкладки «Терминалы» и карточки серии разъёмов.
// Текст приходит с сервера в одном виде («28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62», см. normalize_crimp_text);
// здесь он режется на строки «сечение │ по жиле │ по изоляции │ отрыв» — сечение написано один раз.
// Owner 16.10: в ячейке только число или диапазон, всегда три колонки значений; пояснения старых записей
// («2,80–3,35 (справочно…)», «1,55 (UL1061) / 1,65 (UL1007)») уходят во всплывающую подсказку. Номинал с допуском «0,90 ± 0,05» — как записан:
// раньше из него выходил диапазон «0,05–0,90» (координатор 24.12.2026).

export const CRIMP_COLUMN_TITLE = "Обжим: AWG │ по жиле, мм │ по изоляции, мм │ отрыв, Н";

const LABELLED = /^((?:\d+(?:–\d+)? AWG)|(?:[\d,]+(?:–[\d,]+)? мм[2²]))\s*:\s*(.*)$/;
// Сечение, записанное иначе: «18 AWG (0,75 мм²)», «AWG 16 (TXL)», «1,50 мм2 (FLU)», «22+22 AWG», «сдвоенный провод 0,5+0,5 мм²».
const LABELLED_OTHERWISE = /^([^:]*(?:AWG|мм[2²])[^:]*):\s*(.*)$/i;

const WIRES = /(?<![\d,.])([2-9])\s*провод[а-яё]*\s*/i;  // «2 провода»; «1,05 провод UL1007» — не о числе проводов
const SEVERAL = /\((?=[^()]*(?<![\d,.])[2-9]\s*провод)[^()]*\)/i;

/** Подпись строки, пояснение из её скобок («(0,75 мм²)», «(TXL)») и значение записи; слова подписи остаются в ней. */
function labelled(part: string): { label: string; notes: string; value: string } {
  const usual = LABELLED.exec(part);
  if (usual) return { label: usual[1], notes: "", value: usual[2] };
  const other = LABELLED_OTHERWISE.exec(part);
  if (!other) return { label: "", notes: "", value: part };
  const label = other[1].replace(/\([^)]*\)/g, " ").replace(/\s+/g, " ").trim().replace(/^AWG (\d+)$/i, "$1 AWG");
  return { label, notes: (other[1].match(/\([^)]*\)/g) ?? []).join(" "), value: other[2].trim() };
}

/** Части записи через «;» или перевод строки; разделитель внутри скобок частью не считается. */
function splitParts(text: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = "";
  for (const char of text) {
    if (char === "(") depth += 1;
    if (char === ")") depth = Math.max(0, depth - 1);
    if (depth === 0 && (char === ";" || char === "\n")) { parts.push(current); current = ""; } else current += char;
  }
  parts.push(current);
  return parts.map((item) => item.trim()).filter((item) => item && item !== "—");
}

/** Сечение → значение; значения без сечения («0,85–0,90») лежат под пустым ключом. */
export function parseCrimp(text: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const part of splitParts(text)) {
    const { label, notes, value } = labelled(part);
    // «18 AWG (0,75 мм²)» рядом с «18 AWG (0,85 мм²)» — две строки: иначе вторая высота не помещается в ячейку и её не видно. «22 AWG: 1,10 (2 провода)» — всегда
    // своя строка: рядом с «22 AWG: 1,05» из двух высот вышел бы один диапазон «1,05–1,10».
    const several = label && SEVERAL.exec(value)?.[0];
    const key = several ? `${label} ${several}` : notes && out.has(label) ? `${label} ${notes}` : label;
    const said = notes && key === label ? `${value} ${notes}` : value;  // пояснение подписи — в подсказке значения
    out.set(key, out.has(key) ? `${out.get(key)} / ${said}` : said);
  }
  return out;
}

// Одно значение в конце записи: число, диапазон «0,65–0,70» или номинал с допуском «0,90 ± 0,05», после него — единица.
const VALUE = /(?<![\p{L}\d.,–—-])(\d+(?:[.,]\d+)?)(?:\s*([-–—±])\s*(\d+(?:[.,]\d+)?))?\s*(?:мм|Н)?\.?$/u;
const WORDS = /\p{L}[\p{L}\d.]*/gu;  // «макс.», «UL1007»: цифры обозначения — не значение

/** Значение записи; перед ним — только слова и знак «≥». Другие цифры перед ним — запись не значение. */
function valueOf(text: string): RegExpExecArray | null {
  const found = VALUE.exec(text);
  return found && /^[\s.≥≤<>~]*$/.test(text.slice(0, found.index).replace(WORDS, "")) ? found : null;
}

/** Чистое значение записи без пояснений в скобках: число «0,65», диапазон «0,65–0,70» от меньшего к большему, номинал с допуском «0,90 ± 0,05» —
    как записан, из него диапазон не собирается. Без чисел — "". Числа, которые не прочесть как значение («single-wire-seal 964971-1, …»), — запись целиком:
    в таблице не бывает числа, которого нет в норме. */
export function cleanCrimpValue(raw: string): string {
  const text = raw.replace(/\([^)]*\)?/g, " ").trim();
  if (!/\d/.test(text)) return "";
  const comma = (item: string) => item.replace(".", ",");
  const values = text.split("/").map((item) => valueOf(item.trim()));
  if (values.some((item) => !item)) return raw.trim();
  if (values.some((item) => item![2] === "±")) {
    return values.map((item) => !item![3] ? comma(item![1]) : `${comma(item![1])}${item![2] === "±" ? " ± " : "–"}${comma(item![3])}`).join(" / ");
  }
  const numbers = values.flatMap((item) => [item![1], item![3]]).filter((item): item is string => Boolean(item))
    .map((item) => ({ text: comma(item), value: Number(item.replace(",", ".")) }));
  const low = numbers.reduce((best, item) => (item.value < best.value ? item : best));
  const high = numbers.reduce((best, item) => (item.value > best.value ? item : best));
  return low.value === high.value ? low.text : `${low.text}–${high.text}`;
}

/** Подпись строки в узкой колонке — без слов, которые в ней повторяются: у второй записи того же AWG её сечение («0,85 мм²»), у записи о нескольких проводах — провода
    («2×18 AWG», «1,0+0,5 мм²»): такая высота — не для одного провода. Подпись как записана — в подсказке. */
function shortLabel(key: string): string {
  const [label, note] = /^(.+?)\s*\(([^()]+)\)$/.exec(key)?.slice(1) ?? [key, ""];
  const wires = (WIRES.exec(note) ?? WIRES.exec(label))?.[1];
  if (wires) return `${wires}×${label.replace(WIRES, "").trim()}`;
  return note || (/[\d,]+(?:\+[\d,]+)+\s*(?:AWG|мм[2²])/i.exec(label)?.[0] ?? label);
}

export interface CrimpValues { conductor?: string; insulation?: string; pull?: string }

const PARTS = [
  { key: "conductor", title: "Высота обжима по жиле, мм" },
  { key: "insulation", title: "Высота обжима по изоляции, мм" },
  { key: "pull", title: "Усилие отрыва, Н" },
] as const;

/** Одна строка текста для поиска, сортировки и выгрузки — исходные записи, чтобы искалось и «UL1007». */
export function crimpText(values: CrimpValues): string {
  return PARTS.map((part) => (values[part.key] ?? "").trim()).filter(Boolean).join(" | ");
}

/** `only` — одна из трёх величин отдельной колонкой (карточка серии правит их по одной): строки «сечение │ значение». */
export function CrimpCell({ values, only }: { values: CrimpValues; only?: keyof CrimpValues }) {
  const parsed = PARTS.filter((part) => !only || part.key === only).map((part) => ({ ...part, map: parseCrimp(values[part.key] ?? "") }));
  if (parsed.every((part) => part.map.size === 0)) return <span className="muted">—</span>;
  const keys: string[] = [];
  for (const part of parsed) for (const key of part.map.keys()) if (!keys.includes(key)) keys.push(key);
  // Значение без сечения («8» к «30 AWG: 0,52–0,56») относится ко всем сечениям строки, отдельной строкой не идёт.
  const withAwg = keys.some((key) => key !== "");
  if (withAwg) keys.splice(0, keys.length, ...keys.filter((key) => key !== ""));
  // Колонка сечения есть всегда (пустая у записей без AWG), значения — всегда три: столбцы ровные во всей таблице.
  return <span className="crimp">
    {keys.map((key) => <span key={key} className={`${withAwg ? "crimp-row has-awg" : "crimp-row"}${only ? " crimp-one" : ""}`}>
      {withAwg ? <b className="crimp-awg" title={key}>{shortLabel(key)}</b> : <span className="crimp-awg-gap" aria-hidden="true" />}
      {parsed.map((part) => {
        const raw = (part.map.get(key) ?? (withAwg ? part.map.get("") : undefined))?.trim() ?? "";
        const shown = raw ? cleanCrimpValue(raw) : "";
        // Подсказка — исходная запись целиком: пояснение старой записи и значение, если ячейка его обрезала.
        const title = raw ? `${part.title}: ${raw}` : part.title;
        return <span key={part.key} className={shown ? "crimp-val" : "crimp-val crimp-none"} title={title}>
          {shown || "—"}{part.key === "pull" && /^[\d,–± /]+$/.test(shown) && <i className="crimp-unit"> Н</i>}
        </span>;
      })}
    </span>)}
  </span>;
}
