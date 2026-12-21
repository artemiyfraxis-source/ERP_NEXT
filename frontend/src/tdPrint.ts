// Печать комплекта ТД (ЕСТД), СТО типовых дефектов и сопроводительного листа. Сигнатуры — контракт: их зовёт блок
// «Комплект ТД» в ЭТК. Вёрстка — tdPrintSheets.ts, stoPrint.ts, routeSheetPrint.ts.
import { openPrintHtml } from "./print";
import { buildRouteSheetHtml } from "./routeSheetPrint";
import { buildStoSetHtml } from "./stoPrint";
import { buildTdKitHtml } from "./tdPrintSheets";
import type { RouteSheetOptions, Sto, TdPrintModel } from "./tdTypes";

/** Аннулированный выпуск не печатается (обход 21.12, TC-05): на листах нет отметки статуса, он вышел бы действующим. */
export const ANNULLED_NO_PRINT = "Выпуск аннулирован — комплект ТД и сопроводительный лист не печатаются";
function refuseAnnulled(model: TdPrintModel): void {
  if (model.issue.status === "annulled") throw new Error(ANNULLED_NO_PRINT);
}

export function openTdKitPrint(model: TdPrintModel): void {
  refuseAnnulled(model);
  openPrintHtml(buildTdKitHtml(model));
}

export function openStoPrint(sto: Sto | Sto[]): void {
  openPrintHtml(buildStoSetHtml(Array.isArray(sto) ? sto : [sto]));
}

export function openRouteSheetPrint(model: TdPrintModel, options: RouteSheetOptions): void {
  refuseAnnulled(model);
  openPrintHtml(buildRouteSheetHtml(model, options));
}
