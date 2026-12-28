import type { MachineRow } from "./machinesApi";

// Отдельно от карточки анализатора: список «Оборудования» спрашивает это до того, как карточку открыли.

const sameNumber = (a: string, b: string) => a.replace(/\s+/g, "").toUpperCase() === b.replace(/\s+/g, "").toUpperCase();

/** Этим прибором управляет рабочее место ВАЦ: Planar, номер СИ которого назвал сервер рабочего места. */
export function drivesBench(row: MachineRow, benchNumber: string | null): boolean {
  return row.kind === "device" && row.vna === "s2vna" && Boolean(benchNumber) && sameNumber(row.inventory, benchNumber!);
}
