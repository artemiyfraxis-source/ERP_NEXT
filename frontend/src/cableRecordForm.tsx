import { useEffect, useState, type ReactNode } from "react";
import type { CableKind, CableRow } from "./api";
import { CATEGORIES, CATEGORY_CELL, cableCategory } from "./cableCategory";
import { sortCableColumns } from "./cableColumnOrder";
import { markInUse, staleFields, windowFailure, type FieldEdit, type MarkChange, type MarkInUse } from "./cableRecordsApi";
import { countLabel } from "./format";
import { fieldTitle } from "./referenceLabels";
import { groupRecordFields } from "./recordFields";
import { ServerSaid } from "./ServerSaid";
import { useConfirm } from "./useConfirm";
import { existingOf } from "./RecordWindow";
import { ColorPicker, MakersInput } from "./WireFieldWidgets";
import { MAKERS, STANDARD, joinMakers, parseMakers } from "./wireMakers";
import "./cableRecord.css";

/* Общее у окон записи кабелей (REF-W14): подписи и группы полей, свои редакторы (цвет, производители, перенос в другой
   список), отказ и чужая правка этих полей. Сами поля, вопрос при уходе и кнопки — у RecordWindow. */

export const CABLE_KIND_LABELS: Record<CableKind, string> = {
  coax: "Коаксиальные кабели", wire: "Монтажные провода", multi: "Многожильные кабели", lan: "Кабели Ethernet",
};
export const MARK = "Марка";
export const COLOR = "Цвет";
export const STRANDS = "Жила: проволок × диаметр, мм";
export const DIAMETERS = ["D1", "D2", "D3"] as const;
export type Diameter = (typeof DIAMETERS)[number];
// СПР.КАБ coax table: D1 — центральная жила, D2 — по диэлектрику, D3 — по оплётке (not the jacket).
export const DIA_TITLES: Record<Diameter, string> = { D1: "D1 жила, мм", D2: "D2 диэлектрик, мм", D3: "D3 оплётка, мм" };

/** Подпись столбца и поля кабеля: «мм²» и «даташит», как в остальных таблицах; ключ не меняется (REF-W21). */
export const cableLabel = (name: string): string => DIA_TITLES[name as Diameter] ?? fieldTitle(name).replace(/мм2/g, "мм²");
const FORM_LABELS: Record<string, string> = {
  [STANDARD]: "Стандарт (ГОСТ / ТУ / UL)", series: "Серия", gauge_id: "Сечение", outer_d_mm: "Ø наружный, мм", voltage_v: "Напряжение, В",
  temp_min_c: "Темп. от, °C", temp_max_c: "Темп. до, °C",
};
export const formLabel = (name: string): string => FORM_LABELS[name] ?? cableLabel(name);

// Подписи, которых не знает общее правило групп: к какому слову они относятся.
const GROUP_AS: Record<string, string> = {
  [CATEGORY_CELL]: "Тип", [STANDARD]: "Тип", "Прокладка": "Материал", "Погонная ёмкость, пФ/м": "Частота",
  "Радиус изгиба неподвижно, мм": "Размер", "Радиус изгиба многократно, мм": "Размер",
};
// Поля строения провода стоят там же, где столбец, который они заполняют.
const ORDER_AS: Record<string, string> = { gauge_id: "awg", outer_d_mm: "outer", voltage_v: "voltage" };

/** Поля окна группами, как колонки списка; `own` — свой столбец владельца, которого порядок списков не знает. */
export function cableGroups(names: string[], own: (name: string) => boolean) {
  const keyOf = new Map(names.map((name) => [ORDER_AS[name] ?? name, name]));
  const sorted = sortCableColumns([...keyOf.keys()].map((key) => ({ key, title: key, value: () => "" }))).map((column) => keyOf.get(column.key)!);
  return groupRecordFields(sorted, (name) => GROUP_AS[name] ?? formLabel(name), new Set(names.filter(own)));
}

/** «Категория» многожильного кабеля — выбор; у Ethernet это Cat5e / Cat6 текстом. */
export const categoryChoices = (kind: CableKind, cells: Record<string, string>) => (field: string) =>
  field === CATEGORY_CELL && kind !== "lan" ? [
    { value: "", label: cells[MARK] ? `по правилу: ${cableCategory({ ...cells, [CATEGORY_CELL]: "" }).category}` : "по правилу" },
    ...CATEGORIES.map((name) => ({ value: name, label: name })),
  ] : undefined;

/** Открытая строка списка. Перечитали список после чужой правки, а строки в нём нет (или список не пришёл) — окно
    остаётся с последней известной строкой и введённым; «В архив» и перенос закрывают его как прежде. */
export function useOpenRow(rows: CableRow[]) {
  const [openId, setOpenId] = useState("");
  const [held, setHeld] = useState<CableRow | null>(null);
  const live = rows.find((row) => row.id === openId) ?? null;
  const row = live ?? (held && held.id === openId ? held : null);
  useEffect(() => { if (held && rows.some((item) => item.id === held.id)) setHeld(null); }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps
  return {
    row, gone: Boolean(row && !live),
    open: (id: string) => { setHeld(null); setOpenId(id); },
    close: () => { setHeld(null); setOpenId(""); },
    /** Перечитать список, не теряя окна. */
    reread: async (read: () => Promise<void> | void) => { if (live) setHeld(live); await read(); },
  };
}

/** Слова о марке, которую сменили: какие D1–D3 у кабеля теперь и какие разъёмы остались на прежней. */
export function markChangeSaid(change: MarkChange): { done: string; said: string[] } {
  const dia = change.dia ? DIAMETERS.map((name) => change.dia?.[name] || "—").join(" · ") : "";
  const articles = change.connectors.map((item) => `«${item.article}»`).join(", ");
  return {
    done: `Марка «${change.old}» изменена на «${change.new}»${dia ? `. D1 · D2 · D3 кабеля: ${dia} мм` : ""}`,
    said: [
      ...(change.dia ? [] : [`У «${change.new}» нет D1–D3 — внесите их, если они нужны генератору`]),
      ...(change.connectors.length ? [`Прежнюю марку «${change.old}» называют разъёмы: ${articles} — поправьте у них кабель в «Коаксиальные разъёмы»`] : []),
    ],
  };
}

type Touched = { base: string; value: string };

/** Всё, что в окне записи кабеля не поле: цвет и производители со своими редакторами, перенос, отказ сменить марку.
    `pair` — редакторы цвета и производителей отдельно, для окна, которое ставит их в группу полей. */
export function useCableForm({ row, kind, extras, gone = false, seriesColors = "", makerNames, kindSelect, reread }: {
  row: CableRow | null;
  kind: CableKind;
  /** Какие из «Цвет», «Производители» есть у записи. */
  extras: string[];
  gone?: boolean;
  seriesColors?: string;
  makerNames: string[];
  kindSelect?: (row: CableRow, value: CableKind, onChange: (kind: CableKind) => void) => ReactNode;
  reread: () => Promise<void>;
}) {
  const [touched, setTouched] = useState<Record<string, Touched>>({});
  const [maker, setMaker] = useState(""); // typed in «Производители», not yet a chip
  const [moveTo, setMoveTo] = useState<CableKind>(row?.kind ?? kind);
  const [inUse, setInUse] = useState<{ mark: string; answer: MarkInUse } | null>(null);
  const [confirm, confirmWindow] = useConfirm();
  const stored = (name: string) => (row?.record?.fields[name] ?? "").trim();
  const valueOf = (name: string) => touched[name]?.value ?? stored(name);
  const drop = (name: string) => setTouched((now) => { const next = { ...now }; delete next[name]; return next; });
  const set = (name: string, value: string) => {
    if (value.trim() === stored(name)) drop(name);
    else setTouched((now) => ({ ...now, [name]: { base: now[name]?.base ?? stored(name), value } }));
  };
  const edits: FieldEdit[] = extras.filter((name) => touched[name] && touched[name].value.trim() !== stored(name))
    .map((name) => ({ field: name, old: touched[name].base, value: touched[name].value }));
  // Коллега поправил то же поле: чьё значение оставить, решает человек — до этого запись не уходит.
  const clashes = edits.filter((edit) => edit.old !== stored(edit.field)).map((edit) => edit.field);
  const moves = Boolean(row?.record) && moveTo !== row?.kind;
  // The typed maker is input too: Esc asks before it goes. Any click on a button makes it a chip first (blur).
  const names = parseMakers(valueOf(MAKERS));
  const typing = extras.includes(MAKERS) && !edits.some((edit) => edit.field === MAKERS)
    && joinMakers([...names, ...parseMakers(maker)]) !== joinMakers(names);

  /** Вопрос о переносе окном ERP; `false` — человек передумал, ничего не ушло. */
  const agreed = async (name: string) => !moves || confirm({
    title: `Перенести «${name}» в «${CABLE_KIND_LABELS[moveTo]}»?`,
    text: "Заполненные значения строки сохранятся, у списка будут свои столбцы.", action: "Перенести" });

  /** Одна запись; отказ — исключение словами для окна. */
  async function send<T>(run: () => Promise<T>, wire: boolean): Promise<T> {
    setInUse(null);
    try { return await run(); } catch (reason) {
      const named = markInUse(reason);
      if (named) {
        const mark = row?.cable ?? "";
        setInUse({ mark, answer: named });
        // карточка изготовителя названа только в тексте отказа
        const count = named.places.length + named.connectors.length + (/карточка кабеля «/.test(named.text) ? 1 : 0);
        throw new Error(count
          ? `Марка: «${mark}» не меняется — эту марку называют ${countLabel(count, ["место", "места", "мест"])}; какие именно — внизу окна`
          : `Марка: ${named.text}`);
      }
      const failure = windowFailure(reason, wire ? "wire" : "cable", "Запись не сохранена");
      const theirs = staleFields(failure.message, extras);
      if (theirs.length) {
        await reread();
        throw new Error(`${theirs.map((name) => `«${name}»`).join(", ")} поправил коллега, пока шла правка — чьё значение оставить, выберите под полем`);
      }
      // «уже есть» keeps the row it names: the window shows «Открыть …» under the words.
      const existing = existingOf(reason);
      throw existing ? Object.assign(failure, { body: { existing } }) : failure;
    }
  }

  const clash = (name: string) => clashes.includes(name) && <small className="rw-conflict" role="alert">
    у коллеги: «{stored(name) || "—"}» · у вас: «{valueOf(name) || "—"}»
    <button type="button" className="link-button" onClick={() => drop(name)}>взять значение коллеги</button>
    <button type="button" className="link-button" onClick={() => setTouched((now) => ({ ...now, [name]: { base: stored(name), value: now[name].value } }))}>оставить моё</button>
  </small>;
  const pair = extras.length > 0 && <div className="cr-pair">
    {extras.includes(COLOR) && <div className="rw-group"><ColorPicker single label="Цвет" value={valueOf(COLOR)} onChange={(value) => set(COLOR, value)} seriesColors={seriesColors} />{clash(COLOR)}</div>}
    {extras.includes(MAKERS) && <div className="rw-group"><MakersInput value={valueOf(MAKERS)} onChange={(value) => set(MAKERS, value)} onDraft={setMaker} suggestions={makerNames} />{clash(MAKERS)}</div>}
  </div>;
  const extra = (own?: ReactNode, withPair = true) => <div className="rw-extra cr-extra">
    {gone && <p className="error-banner cr-gone" role="alert">Записи больше нет в этом списке: её перенесли, убрали в архив или список не прочитался. Введённое осталось в окне.</p>}
    {inUse && <ServerSaid said={[inUse.answer.text, /* в тексте — первые имена; длиннее — список целиком */
      ...(/ и ещё \d/.test(inUse.answer.text) ? [...inUse.answer.places, ...(inUse.answer.connectors.length ? [`Все разъёмы (${inUse.answer.connectors.length}): ${inUse.answer.connectors.map((item) => `«${item.article}»`).join(", ")}`] : [])] : [])]} />}
    {own}
    {withPair && pair}
    {row?.record && kindSelect?.(row, moveTo, setMoveTo)}
  </div>;

  return { edits, valueOf, blocked: clashes.length > 0, moves, moveTo, agreed, send, pair, extra, confirmWindow,
    pending: edits.length + (moves ? 1 : 0) + (typing ? 1 : 0),
    pendingLabel: moves && !edits.length && !typing ? `Перенести в «${CABLE_KIND_LABELS[moveTo]}»` : undefined };
}
