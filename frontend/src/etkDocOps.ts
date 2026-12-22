import type { ProjectTechcard } from "./api";
import { pinCoreColor, pinCoreName, pinCoreNet, withCoreColors } from "./etkCoreColors";
import { etkOperationName, recordCategory } from "./etkOperation";
import { parseColors } from "./wireColors";
import { etkConnectorText } from "./etkEndpoint";
import { etkConnectorShown } from "./etkEndLetter";

/* Операции собранного документа ЭТК так, как их показывают схема ПФ и маршрут: техкарта (ProjectEtk) и схема ПФ
   генератора (GenPfScheme) читают их одними функциями. */

/** То, что эти функции читают у операции ЭТК; у экрана техкарты операция шире. */
export type EtkDocOperation = {
  position?: number;
  type?: string;
  code?: string;
  side?: string;
  title?: string;
  connector?: string;
  connector_article?: string;
  edited?: { at?: string; by?: string };
  card?: null | { name?: string };
  fields?: { wires?: Array<{ name?: string; art?: string; pins?: number[] }>; twist?: { pitch?: string | number } };
};

const WITH_COLORS = new WeakMap<object, unknown[]>();

/** Операции документа; провода монтажа несут цвета жил из `build_config` (как в «Схеме связей»), без пересборки карты. */
export function etkDocOperations<T extends EtkDocOperation = EtkDocOperation>(document: ProjectTechcard["document"]): T[] {
  const value = document?.operations;
  if (!Array.isArray(value)) return [];
  const known = WITH_COLORS.get(document as object);
  if (known) return known as T[];
  const list = withCoreColors(value as T[], document);
  WITH_COLORS.set(document as object, list);
  return list;
}

/** Распиновка из операций монтажа — по узлу схемы «артикул разъёма::сторона»: провода видны в своих гнёздах. */
export function harnessPins(list: EtkDocOperation[]): Record<string, Record<number, string>> {
  const out: Record<string, Record<number, string>> = {};
  list.forEach((operation) => {
    const article = String(operation.connector_article || "").trim();
    if (!article) return;
    (operation.fields?.wires ?? []).forEach((wire) => (wire.pins ?? []).forEach((pin) => {
      (out[`${article}::${operation.side || ""}`] ||= {})[pin] = pinCoreColor(wire as Record<string, unknown>, pin) || wire.art || wire.name || "";
    }));
  });
  return out;
}

/** Код карты операции; «БЕЗ КОДА» из старых ТК — это пустой код. */
export function opCode(operation: EtkDocOperation): string {
  const code = String(operation.code || "").trim();
  return /^без кода$/i.test(code) ? "" : code;
}

/** Текст пометки «Нужна проверка технолога» без её собственного начала: заголовок плашки уже его говорит. */
export function reviewNoteText(note: string): string {
  return note.replace(/^\s*нужна проверка технолога:\s*/i, "");
}

/** Вторая строка пункта маршрута: код карты операции и сторона/разъём; номер разъёма без букв не показываем. */
export function navSub(operation: EtkDocOperation, withCode = true): string {
  return [withCode ? opCode(operation) : "", etkConnectorText(operation as Record<string, unknown>)].filter(Boolean).join(" · ");
}

/** Русское название операции: имя карты → название шаблона без кода («CUT_WIRE+1crimp | Автомат резка…») →
 *  категория по коду карты. Код и тип операции (cutWireCrimp) названием не бывают. */
export function etkTitle(operation: EtkDocOperation): string {
  const last = String(operation.title || "").split("|").map((part) => part.trim()).filter(Boolean).at(-1) || "";
  // Название из одного кода карты («INS_terminal_1.00») названием не бывает.
  const title = /[А-Яа-яЁё]/.test(last) || !/^[A-Za-z]+_\S+$/.test(last) ? last : "";
  const category = opCode(operation) ? recordCategory(opCode(operation)) : "";
  return etkOperationName(operation.card?.name || "", operation.type) || title || (category && category !== "Прочее" ? category : "") || "Операция";
}

/** Короткая человеческая пометка операции в блоке ПФ, справа и приглушённо: шаг свивки («шаг 20 мм»). Кода карты и
 *  типа операции здесь нет: их на экране не показывают (Василий 01.12). */
export function etkOpNote(operation: EtkDocOperation): string {
  const pitch = String(operation.fields?.twist?.pitch ?? "").trim();
  return pitch ? `шаг ${pitch} мм` : "";
}

export type EtkPinRow = { connector: string; pin: number; wire: string; color: string; section: string; net?: string };

/** Сечение из названия провода: отдельное число («НВ4 0,12 белый, синий» → «0,12»); марка «НВ4» числом не считается. */
export function wireSection(name: string): string {
  return /(?:^|\s)(\d+(?:[.,]\d+)?(?:\s*[xх×]\s*\d+(?:[.,]\d+)?)?)(?=\s|,|$)/i.exec(name)?.[1].replace(/\s+/g, "") ?? "";
}

/** Куда какой провод встаёт: строка на контакт разъёма — «провод · цвет · сечение → № контакта» — по операциям монтажа
 *  контактов (`fields.wires[].pins`) только этих операций ПФ, то есть только его разъёмов и сторон. */
export function etkPfPinRows(operations: EtkDocOperation[]): EtkPinRow[] {
  const rows: EtkPinRow[] = [];
  operations.forEach((operation) => {
    // Служебный перечень концов сборщика («провод 1, жила 1, конец А; …») — не имя разъёма: тогда артикул колодки.
    const own = etkConnectorText(operation as Record<string, unknown>) || String((operation as Record<string, unknown>).connector_article ?? "").trim();
    const connector = [own, etkConnectorShown(operation, operation.side || "").trim()].filter(Boolean).join(" · ");
    (operation.fields?.wires ?? []).forEach((wire) => {
      const name = String(wire.art || wire.name || "").trim();
      const tail = name.replace(/^.*?\d(?:[.,]\d+)?\s+(?=\D)/, "");
      const own = tail === name ? [] : parseColors(tail);
      (wire.pins ?? []).forEach((pin, at) => {
        const net = pinCoreNet(wire as Record<string, unknown>, pin);
        rows.push({
          connector, pin, wire: String(wire.name || wire.art || "").trim(),
          color: pinCoreName(wire as Record<string, unknown>, pin) || own[at] || "", section: wireSection(name),
          ...(net ? { net } : {}),
        });
      });
    });
  });
  return rows.sort((left, right) => left.connector.localeCompare(right.connector, "ru") || left.pin - right.pin);
}
