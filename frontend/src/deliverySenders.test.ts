import { expect, it } from "vitest";

/* Адрес и получатель доставки выбираются из справочника заказчика одним компонентом (`DeliveryFields` с `directory`). Тест
   перечисляет по исходникам ВСЕ места, которые шлют доставку на сервер: новая форма со своими полями, лишний вызов в старой
   или запрос мимо общих функций роняют его — форму ведут через компонент либо вписывают сюда причину. */

const files = Object.fromEntries(Object.entries(import.meta.glob("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>)
  .filter(([path]) => !/\.test\.tsx?$/.test(path)).map(([path, text]) => [path.slice(2), text]));

/** Адреса запросов, в которых сервер принимает организацию, получателя, телефон и адрес доставки. */
const ENDPOINT = /\/api\/shipping\/(?:project-addressee|item-addressee|item-addressees\/bulk|project-ship|shipments|shipments\/\$\{[^}]*\}(?:\/head|\/history-correction))["`]/;
const WRITES = /method: "(?:PUT|POST)"/;

const PICKER = "компонент";
/** Файл → чем он шлёт доставку, сколько раз и почему это не форма мимо справочника. */
const SENDERS: Record<string, Array<[call: string, times: number, why: string]>> = {
  "DispatchCard.tsx": [["saveDispatch", 1, PICKER], ["saveAddressee", 1, "только файл и тип УПД"]],
  "ProjectData.tsx": [["saveAddressee", 1, PICKER], ["saveItemAddressee", 1, PICKER], ["saveItemAddressees", 1, PICKER]],
  "ShipmentData.tsx": [["head", 2, PICKER], ["correctHistory", 1, "исправление истории уехавшего: текст бумаг, а не новая доставка"]],
  "PackWindow.tsx": [["saveShipment", 2, PICKER], ["projectShip", 1, "полей доставки не шлёт: они идут следом через saveShipment"]],
  "IntakeShipmentInfo.tsx": [["saveShipment", 1, PICKER]],
  "ShipmentRequestWindow.tsx": [["create", 1, PICKER]],
  "shipmentSaves.ts": [["head", 1, "общее сохранение: зовут формы этого списка"]],
  "ShipmentDataTable.tsx": [["saveShipment", 1, "таблица «Данные отправок»: одна ячейка — одно вписанное значение; выбор записи — в карточке отправки"]],
  "IntakeCardWindow.tsx": [["head", 1, "только «Обновить доставку» из карточек КБ, текста нет"]],
  "ProductionIntakePage.tsx": [["projectShip", 1, "«Упаковать всё» доской: полей доставки не шлёт"]],
};

/** Функции-обёртки над этими запросами — из самих исходников: новая обёртка попадёт в поиск сама. */
const API = ["api.ts", "productionIntakeApi.ts"];
const wrappers = API.flatMap((name) => files[name].split(/^ {2}(?=\w+: )/m).filter((block) => ENDPOINT.test(block) && WRITES.test(block)).map((block) => block.match(/^\w+/)![0]));

/** Исходник без импортов и примечаний (`image/*` в `accept` — не начало примечания). */
const body = (text: string) => text.replace(/^import [\s\S]*?;$/gm, "").replace(/(?<!\w)\/\*[\s\S]*?\*\//g, "").replace(/(^|\s)\/\/.*$/gm, "$1");
/** API целиком — разобранный (`const { head } = shippingApi`), переданный или переименованный — прячет вызов от перечня. */
const whole = (text: string) => body(text).match(/(?<!(?:const|let) )\b(?:shippingApi|intakeApi)\b(?!\??\.\w)/g) ?? [];

it("запросы доставки шлют только общие функции API", () => {
  expect(wrappers.sort()).toEqual(["correctHistory", "create", "head", "projectShip", "saveAddressee", "saveDispatch", "saveItemAddressee", "saveItemAddressees"]);
  const direct = Object.entries(files).filter(([name, text]) => !API.includes(name) && ENDPOINT.test(text)).map(([name]) => name);
  expect(direct).toEqual([]);
});

it("каждое место, которое шлёт доставку, известно: общий выбор из справочника или причина, почему нет", () => {
  const found: Record<string, Record<string, number>> = {};
  for (const [name, text] of Object.entries(files)) {
    if (API.includes(name)) continue;
    for (const call of [...wrappers, "saveShipment"]) {
      // `create` и `head` есть и у других API — считаются только у `shippingApi`.
      // Считается и упоминание без вызова: `onSave={shippingApi.head}` шлёт так же, как `shippingApi.head(…)`.
      const times = body(text).match(new RegExp(call === "saveShipment" ? "(?<!function )\\bsaveShipment\\b" : `\\b(?:shippingApi|intakeApi)\\??\\.${call}\\b`, "g"))?.length ?? 0;
      if (times) (found[name] ??= {})[call] = times;
    }
  }
  expect(found).toEqual(Object.fromEntries(Object.entries(SENDERS).map(([name, calls]) => [name, Object.fromEntries(calls.map(([call, times]) => [call, times]))])));
});

it("API отгрузки не разбирают и не передают целиком: каждый вызов виден по имени", () => {
  expect(Object.entries(files).filter(([, text]) => whole(text).length).map(([name]) => name)).toEqual([]);
  for (const hidden of ["const { head } = shippingApi;", "const send = shippingApi;", "save(shippingApi)", "shippingApi[name]()"]) expect(whole(hidden)).toHaveLength(1);
});

it.each(Object.entries(SENDERS).filter(([, calls]) => calls.some(([, , why]) => why === PICKER)).map(([name]) => name))("%s рисует поля доставки общим компонентом со справочником", (name) => {
  const drawn = files[name].match(/<DeliveryFields\b[\s\S]*?\/>/g) ?? [];
  expect(drawn.length).toBeGreaterThan(0);
  for (const fields of drawn) expect(fields).toContain("directory={directory}");
  expect(files[name]).toMatch(/useDirectory\(\{/);
});

it("поля проекта (`DispatchFields`) и общие поля без справочника не рисует никто", () => {
  const drawn = Object.entries(files).flatMap(([name, text]) => (body(text).match(/<(?:DispatchFields|DeliveryFields)\b[\s\S]*?\/>/g) ?? []).map((tag) => [name, tag.includes("directory={directory}")]));
  expect(drawn).toEqual(["DispatchCard.tsx", "DispatchCard.tsx", "IntakeShipmentInfo.tsx", "PackWindow.tsx", "ProjectData.tsx", "ProjectData.tsx", "ShipmentData.tsx", "ShipmentRequestWindow.tsx"].map((name) => [name, true]));
});

it("свои поля доставки вне общего компонента не рисует никто", () => {
  const own = /aria-label=(?:"|\{?`?)(?:Адрес доставки|Получатель|Организация)|\bfield\("(?:receiver|contact|phone|shipping_point)"/;
  expect(Object.entries(files).filter(([, text]) => own.test(text)).map(([name]) => name)).toEqual([]);
});
