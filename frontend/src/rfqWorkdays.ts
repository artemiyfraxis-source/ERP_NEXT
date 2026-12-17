/** Working days for the RFQ supplier-letter reply deadline.
 *
 *  Same rule as the stand's `workdays.ts` / `work_calendar.по_правилу`: Mon–Fri except
 *  non-working holidays of ТК РФ art. 112 (1–8 January, 23 February, 8 March, 1 and 9 May,
 *  12 June, 4 November). Cabinet weekend transfers are not hardcoded — they change yearly. */

const TK_HOLIDAYS = new Set([
  "1-1", "1-2", "1-3", "1-4", "1-5", "1-6", "1-7", "1-8",
  "2-23", "3-8", "5-1", "5-9", "6-12", "11-4",
]);

function shiftDay(iso: string, days: number): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const moment = new Date(Date.UTC(y, m - 1, d + days));
  return moment.toISOString().slice(0, 10);
}

/** Weekday and not a ТК РФ art. 112 holiday. Saturday and Sunday are off. */
export function isBusinessDay(iso: string): boolean {
  const day = iso.slice(0, 10);
  const [y, m, d] = day.split("-").map(Number);
  const weekday = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  if (weekday === 0 || weekday === 6) return false;
  return !TK_HOLIDAYS.has(`${m}-${d}`);
}

/** Nearest business day on or after `iso`. Weekends/holidays snap forward so the planned
 *  window is never shortened (preference: RFQ supplier letter deadline). */
export function nextBusinessDay(iso: string): string {
  let day = iso.slice(0, 10);
  for (let i = 0; i < 16 && !isBusinessDay(day); i += 1) day = shiftDay(day, 1);
  return day;
}
