// Отдельно от `tcGenLogic`: названия операций нужны спискам и доскам, генератор им не нужен.

/** Русское название операции генератора по её `type` (как `OPERATION_TYPE_NAMES` на сервере): когда в конфиге нет `label`. */
const OP_TYPE_NAMES: Record<string, string> = {
  cutWire: "Резка", cutWireStrip: "Резка с разделкой", cutWireCrimp: "Резка с обжимом", cutTut: "Резка ТУТ",
  prsTerm: "Опрессовка терминалов", prsTermA: "Опрессовка терминалов (А)", prsTermB: "Опрессовка терминалов (В)",
  insTerm: "Монтаж терминалов", insTermA: "Монтаж терминалов (А)", insTermB: "Монтаж терминалов (В)",
  insHousing: "Монтаж в корпус", insTut: "Надеть ТУТ", heatTut: "Усадка ТУТ", insWrap: "Обмотка", insMark: "Маркировка",
  tin: "Лужение", twist: "Свивка", splice: "Сращивание", seal: "Герметизация", solderConn: "Пайка разъёма",
  stripCable: "Разделка кабеля", foldCore: "Загибка жил", endCap: "Установка заглушек", coaxCut: "Резка кабеля",
  coaxCutTut: "Резка ТУТ", coaxStrip: "Разделка коаксиала", coaxShield: "Опрессовка втулки экрана",
  coaxSolderShield: "Пайка экрана", coaxPin: "Пайка центрального контакта", coaxPinCrimp: "Опрессовка центрального контакта", coaxCapCrimp: "Монтаж крышки (обжим)",
  coaxSupportCrimp: "Обжим опорной гильзы HFM", coaxConnColor: "Цветовая маркировка разъёмов", coaxCapScrew: "Монтаж крышки (винт)", coaxHousing: "Монтаж корпуса", coaxInsSleeve: "Монтаж втулки экрана",
  coaxInsTut: "Монтаж ТУТ", coaxHeat: "Усадка ТУТ",
};
export const opTypeName = (type: string) => OP_TYPE_NAMES[type] || "Операция";
