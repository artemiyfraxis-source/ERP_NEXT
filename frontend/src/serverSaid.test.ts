import { expect, it } from "vitest";
import { notClosed, serverWords } from "./ServerSaid";

/* Слова сервера («перепечатайте PL…», «прежняя доставка осталась в…») — просьба что-то сделать. На экранах отгрузки они стоят
   отдельной жёлтой плашкой, каждое своей строкой (`ServerSaid`), а не внутри зелёной строки успеха. Тест перечисляет по
   исходникам все места, где ответ сервера их несёт: новое место, которое их теряет, рисует само или склеивает, его роняет. */

/** Исходник без импортов и примечаний (`image/*` в `accept` — не начало примечания). */
const body = (text: string) => text.replace(/^import [\s\S]*?;$/gm, "").replace(/(?<!\w)\/\*[\s\S]*?\*\//g, "").replace(/(^|\s)\/\/.*$/gm, "$1");
const files = Object.fromEntries(Object.entries(import.meta.glob("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>)
  .filter(([path]) => !/\.test\.tsx?$/.test(path)).map(([path, text]) => [path.slice(2), body(text)]));

const API = ["api.ts", "productionIntakeApi.ts"];
/** Запросы отгрузки, в ответе которых есть `warning` / `warnings`, — из самих исходников. */
const wordy = API.flatMap((name) => files[name].split(/^ {2}(?=\w+: )/m).filter((block) => block.includes("/api/shipping/") && /\bwarnings?\?:/.test(block)).map((block) => block.match(/^\w+/)![0]));
const count = (text: string, pattern: RegExp) => text.match(pattern)?.length ?? 0;
const calls = (text: string) => count(text, new RegExp(`\\b(?:shippingApi|intakeApi)\\.(?:${wordy.join("|")})\\b`, "g"));
/** Экраны отгрузки: ходят в её API или сохраняют отправку. */
const screens = Object.entries(files).filter(([name, text]) => !API.includes(name) && name !== "ServerSaid.tsx" && (/\b(?:shippingApi|intakeApi)\.|\bsaveShipment\(/.test(text) || name === "ItemCorrection.tsx"));

/** Почему слова ответа здесь не показывают: сейчас таких мест нет. */
const SILENT: Record<string, [calls: number, why: string]> = {};
/** Свой показ: не итог действия, а последствия до кнопки. */
const OWN: Record<string, string> = { "ItemCorrection.tsx": "исправление позиции: последствия списком под числами, каждое своей строкой, до «Исправить»" };

/** Чтение слов мимо `serverWords`: `answer.warnings`, `const { warning } = …`. */
const raw = (text: string) => /\.warnings?\b/.test(text) || /\{[^{}]*\bwarnings?\b[^{}]*\}\s*=(?![=>])/.test(text);
/** Слова, склеенные в одну строку. */
const glued = (text: string) => /\b(?:said|serverWords\([^)]*\))[^\n;]{0,40}\.join\(/.test(text) || /\$\{[^}\n]*\b(?:said|serverWords)\b/.test(text);

it("запросы отгрузки, в ответе которых есть слова сервера", () => {
  expect(wordy.sort()).toEqual(["boxes", "create", "head", "projectShip", "saveAddressee", "saveDispatch", "saveItemAddressee", "saveItemAddressees"]);
  expect(screens.map(([name]) => name)).toEqual(expect.arrayContaining(["DispatchCard.tsx", "IntakeCardWindow.tsx", "IntakeShipmentInfo.tsx", "PackWindow.tsx", "ProductionIntakePage.tsx", "ProjectData.tsx", "ShipmentData.tsx", "ShipmentDataTable.tsx"]));
});

it("слова читаются только через `serverWords` и ни один такой ответ не остаётся без чтения", () => {
  expect(screens.filter(([name, text]) => raw(text) && !OWN[name]).map(([name]) => name)).toEqual([]);
  // «Взять данные КБ» читает их в `refreshed`.
  const lost = screens.filter(([, text]) => count(text, /\bserverWords\(|\brefreshed\b/g) < calls(text)).map(([name, text]) => [name, calls(text)]);
  expect(lost).toEqual(Object.entries(SILENT).map(([name, [times]]) => [name, times]));
});

it("прочитанное показывает общий `ServerSaid` (или `Banners` и `OutcomeLines` с ним): своей зелёной и жёлтой плашки итога у экрана нет", () => {
  const reading = screens.filter(([name, text]) => name !== "shipmentSaves.ts" && (/\bserverWords\(|\brefreshed\b|\bsaveShipment\(/.test(text)));
  expect(reading.length).toBeGreaterThan(6);
  for (const [name, text] of reading) {
    expect([name, /<ServerSaid\b|<Banners\b[^>]*\bsaid=|<OutcomeLines\b/.test(text)]).toEqual([name, true]);
    expect([name, text.includes('className="success-banner"')]).toEqual([name, false]);
  }
});

it("слова сервера нигде не склеены в строку", () => {
  expect(screens.filter(([, text]) => glued(text)).map(([name]) => name)).toEqual([]);
});

it("молчать о словах при сохранении отправки может только трек в окне упаковки: шапку он не меняет", () => {
  expect(screens.filter(([, text]) => /\bsaveShipment\([^;]*\(\) => undefined\)/.test(text)).map(([name]) => name)).toEqual(["PackWindow.tsx"]);
  expect(count(files["PackWindow.tsx"], /saveShipment\(shipment, \{ track_number: track \}, \{\}, \(\) => undefined\)/g)).toBe(1);
});

it("охрана ловит то, что ловить должна", () => {
  for (const text of ["setNotice(answer.warnings.join(\" \"))", "const { shipment, warnings } = await shippingApi.head(id, {});", "const { warning } = await send(true);"]) expect(raw(text)).toBe(true);
  for (const text of ["setNotice(`Упаковано. ${said.join(\". \")}`)", "setNote(serverWords(answer).join(\". \"))", "`${[...said].map((text) => text)}`"]) expect(glued(text)).toBe(true);
});

it("почему отправка не закрылась — тоже слово сервера: из ответа и из самой отправки", () => {
  const shipment = { status: "Отгружена", not_closed_why: "не УПД" };
  expect(serverWords({ shipment, warnings: ["а"] })).toEqual(["а", "не УПД"]);
  expect(notClosed(shipment)).toEqual(["не УПД"]);
  for (const silent of [{ shipment: { status: "Закрыта" } }, { shipment: null }]) expect(serverWords(silent)).toEqual([]);
});

/* Отправку закрывают или правят её № УПД и трек: `documents`, `ship`, файл УПД, история. Ответ разбирает `serverWords` или
   общее сохранение, а причину, оставшуюся в самой отправке, — `notClosed`. */
it("каждый экран, который может закрыть отправку, показывает, почему она не закрылась", () => {
  const closing = /\b(?:shippingApi\.(?:documents|correctHistory|action)\([^)]*(?:"ship"|payload|\{)|shippingApi\.shipWithoutData\b|attachUpdFile\(|saveShipment\()/;
  const found = screens.filter(([, text]) => closing.test(text)).map(([name]) => name);
  expect(found.sort()).toEqual(["IntakeShipmentInfo.tsx", "PackWindow.tsx", "ProductionIntakePage.tsx", "ShipmentCard.tsx", "ShipmentData.tsx", "ShipmentDataTable.tsx", "shipmentSaves.ts", "updSheets.ts"]);
  // `updSheets.ts` — общая запись УПД без экрана: причину она отдаёт в самой отправке, показывают карточка и окно сканера.
  for (const name of found.filter((name) => name !== "updSheets.ts")) expect([name, /\bserverWords\(|\bnotClosed\(|\bsaveShipment\(/.test(files[name])]).toEqual([name, true]);
});

it("ответ с `warnings`, с одиночным `warning` и прежний без них", () => {
  expect(serverWords({ warnings: ["а", "б"] })).toEqual(["а", "б"]);
  expect(serverWords({ warning: "в" })).toEqual(["в"]);
  for (const silent of [{}, { warning: "" }, { warnings: null }, null, undefined]) expect(serverWords(silent)).toEqual([]);
});
